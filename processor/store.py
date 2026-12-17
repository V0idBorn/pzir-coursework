"""SQLite storage of archive-processor: event history, commands, rule state and device status.

The processor and the HTTP API open the same file; WAL mode lets the API read while the
processor writes. All queries are parameterised.
"""
import sqlite3
from contextlib import closing
from datetime import datetime

from contract import Ack, Telemetry, format_utc, parse_utc
from policy import PolicyState

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY,
  device_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  observed_at TEXT NOT NULL,
  received_at TEXT NOT NULL,
  metric TEXT NOT NULL,
  value REAL NOT NULL,
  unit TEXT NOT NULL,
  source TEXT NOT NULL,
  temperature_c REAL,
  status TEXT NOT NULL             -- accepted | late | out_of_order
);
CREATE INDEX IF NOT EXISTS events_device_time ON events(device_id, observed_at);

CREATE TABLE IF NOT EXISTS rejected_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  received_at TEXT NOT NULL,
  topic TEXT NOT NULL,
  reason TEXT NOT NULL,
  payload TEXT NOT NULL            -- first 200 characters, for the investigation
);

CREATE TABLE IF NOT EXISTS commands (
  command_id TEXT PRIMARY KEY,
  device_id TEXT NOT NULL,
  action TEXT NOT NULL,
  status TEXT NOT NULL,            -- created | sent | applied | rejected | unknown
  issued_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  trigger_event_id TEXT,
  ack_at TEXT,
  reason TEXT
);
CREATE INDEX IF NOT EXISTS commands_device_time ON commands(device_id, issued_at);

CREATE TABLE IF NOT EXISTS rule_state (
  device_id TEXT PRIMARY KEY,
  dehumidifier_on INTEGER NOT NULL,
  humid_since TEXT,
  last_observed_at TEXT
);

CREATE TABLE IF NOT EXISTS device_status (
  device_id TEXT PRIMARY KEY,
  state TEXT NOT NULL,             -- online | offline
  dehumidifier TEXT,
  firmware TEXT,
  reported_at TEXT NOT NULL
);
"""
PAYLOAD_EXCERPT = 200
OPEN_STATUSES = ("created", "sent")
COUNTED_TABLES = {"events", "commands", "rejected_messages"}


class Store:
    def __init__(self, path: str):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    # ---------- events ----------

    def insert_event_once(self, event: Telemetry, received_at: datetime, status: str) -> bool:
        """Stores the event unless its event_id is already known; returns True if it was new."""
        with self._db:
            cursor = self._db.execute(
                "INSERT OR IGNORE INTO events VALUES (?, ?, ?, ?, ?, 'relative_humidity', ?, '%RH', ?, ?, ?)",
                (event.event_id, event.device_id, event.seq, format_utc(event.observed_at),
                 format_utc(received_at), event.value, event.source, event.temperature_c, status))
        return cursor.rowcount == 1

    def record_rejection(self, received_at: datetime, topic: str, reason: str, payload: bytes) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO rejected_messages (received_at, topic, reason, payload) VALUES (?, ?, ?, ?)",
                (format_utc(received_at), topic, reason, payload[:PAYLOAD_EXCERPT].decode(errors="replace")))

    def latest_event(self, device_id: str) -> dict | None:
        row = self._db.execute(
            "SELECT * FROM events WHERE device_id = ? AND status = 'accepted' ORDER BY observed_at DESC LIMIT 1",
            (device_id,)).fetchone()
        return dict(row) if row else None

    def recent_events(self, device_id: str, limit: int) -> list[dict]:
        rows = self._db.execute(
            "SELECT * FROM (SELECT * FROM events WHERE device_id = ? ORDER BY observed_at DESC LIMIT ?) "
            "ORDER BY observed_at", (device_id, limit)).fetchall()
        return [dict(row) for row in rows]

    def recent_rejections(self, limit: int) -> list[dict]:
        rows = self._db.execute("SELECT * FROM rejected_messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    # ---------- rule state ----------

    def load_rule_state(self, device_id: str) -> PolicyState:
        row = self._db.execute("SELECT * FROM rule_state WHERE device_id = ?", (device_id,)).fetchone()
        if row is None:
            return PolicyState()
        return PolicyState(
            dehumidifier_on=bool(row["dehumidifier_on"]),
            humid_since=_optional_time(row["humid_since"]),
            last_observed_at=_optional_time(row["last_observed_at"]),
        )

    def save_rule_state(self, device_id: str, state: PolicyState) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO rule_state VALUES (?, ?, ?, ?) ON CONFLICT(device_id) DO UPDATE SET "
                "dehumidifier_on = excluded.dehumidifier_on, humid_since = excluded.humid_since, "
                "last_observed_at = excluded.last_observed_at",
                (device_id, int(state.dehumidifier_on), _optional_text(state.humid_since),
                 _optional_text(state.last_observed_at)))

    # ---------- commands ----------

    def create_command(self, command_id: str, device_id: str, action: str, issued_at: datetime,
                       expires_at: datetime, trigger_event_id: str | None) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO commands (command_id, device_id, action, status, issued_at, expires_at, "
                "trigger_event_id) VALUES (?, ?, ?, 'created', ?, ?, ?)",
                (command_id, device_id, action, format_utc(issued_at), format_utc(expires_at), trigger_event_id))

    def mark_sent(self, command_id: str) -> None:
        with self._db:
            self._db.execute("UPDATE commands SET status = 'sent' WHERE command_id = ? AND status = 'created'",
                             (command_id,))

    def apply_ack(self, ack: Ack) -> str | None:
        """Stores the ACK result; returns the previous status, or None for an unknown command_id."""
        with self._db:
            row = self._db.execute("SELECT status FROM commands WHERE command_id = ? AND device_id = ?",
                                   (ack.command_id, ack.device_id)).fetchone()
            if row is None:
                return None
            if row["status"] in ("applied", "rejected"):
                return row["status"]   # a repeated ACK does not change a final status
            self._db.execute("UPDATE commands SET status = ?, ack_at = ?, reason = ? WHERE command_id = ?",
                             (ack.status, format_utc(ack.ack_at), ack.reason, ack.command_id))
        return row["status"]

    def expire_commands(self, now: datetime) -> list[str]:
        """Marks open commands past their deadline as unknown and returns their ids."""
        with self._db:
            rows = self._db.execute(
                "SELECT command_id FROM commands WHERE status IN (?, ?) AND expires_at < ?",
                (*OPEN_STATUSES, format_utc(now))).fetchall()
            ids = [row["command_id"] for row in rows]
            self._db.executemany(
                "UPDATE commands SET status = 'unknown', reason = 'no ACK before expires_at' WHERE command_id = ?",
                [(command_id,) for command_id in ids])
        return ids

    def open_commands(self) -> list[dict]:
        rows = self._db.execute("SELECT * FROM commands WHERE status IN (?, ?) ORDER BY issued_at",
                                OPEN_STATUSES).fetchall()
        return [dict(row) for row in rows]

    def latest_command(self, device_id: str) -> dict | None:
        row = self._db.execute("SELECT * FROM commands WHERE device_id = ? ORDER BY issued_at DESC LIMIT 1",
                               (device_id,)).fetchone()
        return dict(row) if row else None

    def recent_commands(self, device_id: str, limit: int) -> list[dict]:
        rows = self._db.execute(
            "SELECT * FROM (SELECT * FROM commands WHERE device_id = ? ORDER BY issued_at DESC LIMIT ?) "
            "ORDER BY issued_at", (device_id, limit)).fetchall()
        return [dict(row) for row in rows]

    # ---------- device status ----------

    def save_device_status(self, device_id: str, state: str, dehumidifier: str | None, firmware: str | None,
                           reported_at: datetime) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO device_status VALUES (?, ?, ?, ?, ?) ON CONFLICT(device_id) DO UPDATE SET "
                "state = excluded.state, dehumidifier = excluded.dehumidifier, firmware = excluded.firmware, "
                "reported_at = excluded.reported_at",
                (device_id, state, dehumidifier, firmware, format_utc(reported_at)))

    def count(self, table: str) -> int:
        """Row count of one table, for tests and the run summary."""
        if table not in COUNTED_TABLES:
            raise ValueError(f"unknown table {table!r}")
        with closing(self._db.execute(f"SELECT COUNT(*) FROM {table}")) as cursor:
            return cursor.fetchone()[0]

    def device_status(self, device_id: str) -> dict | None:
        row = self._db.execute("SELECT * FROM device_status WHERE device_id = ?", (device_id,)).fetchone()
        return dict(row) if row else None


def _optional_time(text: str | None) -> datetime | None:
    return parse_utc(text) if text else None


def _optional_text(moment: datetime | None) -> str | None:
    return format_utc(moment) if moment else None
