"""Test matrix T1–T10 of the coursework manual, adapted to variant 12, run against ArchiveHandler.

The broker is replaced by a list of published messages and the clock by a settable value;
the SQLite store is a real file in a temporary folder.
"""
import gc
import json
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contract import format_utc  # noqa: E402
from handler import ArchiveHandler  # noqa: E402
from store import Store  # noqa: E402

DEVICE = "archive-01"
TELEMETRY = f"pzir/course/{DEVICE}/telemetry"
ACK = f"pzir/course/{DEVICE}/ack"
STATUS = f"pzir/course/{DEVICE}/status"
START = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
PERIOD = timedelta(seconds=10)
NETWORK_DELAY = timedelta(milliseconds=300)


def telemetry(value, observed_at, seq=0, event_id=None, **overrides):
    body = {"schema_version": 1, "event_id": event_id or str(uuid.uuid4()), "device_id": DEVICE, "seq": seq,
            "observed_at": format_utc(observed_at), "metric": "relative_humidity", "value": value, "unit": "%RH",
            "source": "simulated", "temperature_c": 21.5}
    body.update(overrides)
    return json.dumps(body).encode()


def ack(command_id, at, status="applied", duplicate=False, dehumidifier="on"):
    return json.dumps({"schema_version": 1, "command_id": command_id, "device_id": DEVICE, "status": status,
                       "reason": None, "duplicate": duplicate, "dehumidifier": dehumidifier,
                       "ack_at": format_utc(at)}).encode()


class Harness:
    """Handler + store + fake broker + fake clock."""

    def __init__(self, db_path, connected=True):
        self.now = START
        self.connected = connected
        self.published = []
        self.store = Store(db_path)
        self.handler = ArchiveHandler(self.store, self._publish, lambda: self.now)

    def _publish(self, topic, payload):
        if not self.connected:
            return False
        self.published.append((topic, json.loads(payload)))
        return True

    def send_reading(self, value, index, **kwargs):
        """Delivers reading number `index` of a 10 s series, observed at START + index * 10 s."""
        observed_at = START + index * PERIOD
        self.now = observed_at + NETWORK_DELAY
        payload = telemetry(value, observed_at, seq=index, **kwargs)
        self.handler.handle_message(TELEMETRY, payload)
        return payload

    def send_series(self, values, first_index=0):
        for offset, value in enumerate(values):
            self.send_reading(value, first_index + offset)

    def commands(self):
        return [body for topic, body in self.published if topic.endswith("/command")]


class HandlerTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.folder.name) / "archive.db")
        self.h = Harness(self.db_path)

    def tearDown(self):
        self.h.store.close()
        gc.collect()        # sqlite3 on Windows keeps the file open until the connection is collected
        self.folder.cleanup()

    def test_t1_one_command_after_five_minutes_above_65(self):
        self.h.send_series([50.0] + [66.0] * 31)
        commands = self.h.commands()
        self.assertEqual([c["action"] for c in commands], ["dehumidifier_on"])
        self.assertEqual(self.h.store.latest_command(DEVICE)["status"], "sent")

    def test_t2_no_command_at_the_threshold(self):
        self.h.send_series([65.0] * 36)
        self.assertEqual(self.h.commands(), [])

    def test_t3_off_only_after_a_reading_below_55(self):
        self.h.send_series([66.0] * 31 + [55.0, 55.0])
        self.assertEqual([c["action"] for c in self.h.commands()], ["dehumidifier_on"])
        self.h.send_reading(54.9, 33)
        self.assertEqual([c["action"] for c in self.h.commands()], ["dehumidifier_on", "dehumidifier_off"])

    def test_t4_duplicate_event_is_stored_once_and_sends_no_command(self):
        self.h.send_series([66.0] * 30)
        last = self.h.send_reading(66.0, 30)
        self.h.handler.handle_message(TELEMETRY, last)
        self.assertEqual(self.h.store.count("events"), 31)
        self.assertEqual(len(self.h.commands()), 1)

    def test_t5_text_value_and_unknown_unit_are_rejected_without_state_change(self):
        self.h.send_series([66.0] * 5)
        before = self.h.store.load_rule_state(DEVICE)
        self.h.send_reading("66.0", 5)
        self.h.send_reading(66.0, 6, unit="%")
        reasons = [r["reason"] for r in self.h.store.recent_rejections(10)]
        self.assertIn("unit must be '%RH'", reasons)
        self.assertIn("value must be a number", reasons)
        self.assertEqual(self.h.store.load_rule_state(DEVICE), before)
        self.assertEqual(self.h.store.count("events"), 5)

    def test_t6_device_id_differing_from_topic_is_rejected_with_reason(self):
        self.h.send_reading(66.0, 0, device_id="archive-02")
        [rejection] = self.h.store.recent_rejections(10)
        self.assertEqual(rejection["reason"], "device_id 'archive-02' does not match topic device 'archive-01'")
        self.assertEqual(self.h.store.count("events"), 0)

    def test_t7_no_ack_within_ten_seconds_gives_unknown_not_applied(self):
        self.h.send_series([66.0] * 31)
        self.h.now += timedelta(seconds=11)
        self.h.handler.check_deadlines()
        command = self.h.store.latest_command(DEVICE)
        self.assertEqual(command["status"], "unknown")
        self.assertIsNone(command["ack_at"])

    def test_ack_with_matching_command_id_marks_applied(self):
        self.h.send_series([66.0] * 31)
        command_id = self.h.commands()[0]["command_id"]
        self.h.handler.handle_message(ACK, ack(command_id, self.h.now))
        self.assertEqual(self.h.store.latest_command(DEVICE)["status"], "applied")

    def test_ack_for_unknown_command_is_rejected(self):
        self.h.handler.handle_message(ACK, ack("cmd-000000000000", self.h.now))
        [rejection] = self.h.store.recent_rejections(10)
        self.assertEqual(rejection["reason"], "ACK for unknown command_id 'cmd-000000000000'")

    def test_t8_command_created_while_broker_down_is_resent_once_with_same_id(self):
        self.h.connected = False
        self.h.send_series([66.0] * 31)
        self.assertEqual(self.h.store.latest_command(DEVICE)["status"], "created")
        self.h.connected = True
        self.h.now += timedelta(seconds=2)
        self.h.handler.recover()
        [command] = self.h.commands()
        self.assertEqual(command["command_id"], self.h.store.latest_command(DEVICE)["command_id"])
        self.h.handler.handle_message(ACK, ack(command["command_id"], self.h.now))
        self.h.handler.handle_message(ACK, ack(command["command_id"], self.h.now, duplicate=True))
        self.assertEqual(self.h.store.latest_command(DEVICE)["status"], "applied")
        self.assertEqual(self.h.store.count("commands"), 1)

    def test_t9_stale_reading_is_kept_as_late_and_ignored_by_the_rule(self):
        self.h.send_series([66.0] * 30)
        observed_at = START + 30 * PERIOD
        self.h.now = observed_at + timedelta(minutes=3)
        self.h.handler.handle_message(TELEMETRY, telemetry(66.0, observed_at, seq=30))
        self.assertEqual(self.h.store.recent_events(DEVICE, 1)[0]["status"], "late")
        self.assertEqual(self.h.commands(), [])

    def test_reading_from_the_future_is_rejected(self):
        self.h.now = START
        self.h.handler.handle_message(TELEMETRY, telemetry(50.0, START + timedelta(minutes=5)))
        self.assertIn("is in the future", self.h.store.recent_rejections(1)[0]["reason"])

    def test_t10_restarted_processor_continues_the_humid_run_from_the_database(self):
        self.h.send_series([66.0] * 20)
        self.h.store.close()
        restarted = Harness(self.db_path)
        restarted.send_series([66.0] * 11, first_index=20)
        self.assertEqual([c["action"] for c in restarted.commands()], ["dehumidifier_on"])
        self.h = restarted

    def test_rebooted_device_reporting_off_is_switched_back_on(self):
        self.h.send_series([66.0] * 31)
        command_id = self.h.commands()[0]["command_id"]
        self.h.handler.handle_message(ACK, ack(command_id, self.h.now))
        status = {"schema_version": 1, "device_id": DEVICE, "state": "online", "dehumidifier": "off",
                  "firmware": "1.0.0"}
        self.h.handler.handle_message(STATUS, json.dumps(status).encode())
        self.assertEqual([c["action"] for c in self.h.commands()], ["dehumidifier_on", "dehumidifier_on"])


if __name__ == "__main__":
    unittest.main()
