"""Event handling of archive-processor without the network: validation, storage, rule, commands.

ArchiveHandler receives raw MQTT messages (topic + payload) and a clock, so the tests drive it
directly; processor.py connects it to the MQTT broker.
"""
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

import policy
from contract import (ContractError, command_payload, parse_ack, parse_status, parse_telemetry, parse_topic,
                      parse_utc, topic)
from store import Store

log = logging.getLogger("processor")

Publish = Callable[[str, bytes], bool]   # (topic, payload) -> True if handed to the broker


@dataclass(frozen=True)
class Timing:
    command_ttl: timedelta = timedelta(seconds=10)
    stale_after: timedelta = timedelta(seconds=120)   # older readings are history, not rule input
    max_future: timedelta = timedelta(seconds=30)     # tolerated clock skew of the device


class ArchiveHandler:
    def __init__(self, store: Store, publish: Publish, clock: Callable[[], datetime], timing: Timing = Timing()):
        self._store = store
        self._publish = publish
        self._clock = clock
        self._timing = timing

    def handle_message(self, topic_name: str, payload: bytes) -> None:
        received_at = self._clock()
        try:
            _, kind = parse_topic(topic_name)
            if kind == "telemetry":
                self._handle_telemetry(topic_name, payload, received_at)
            elif kind == "ack":
                self._handle_ack(topic_name, payload)
            elif kind == "status":
                self._handle_status(topic_name, payload, received_at)
            else:
                raise ContractError(f"unexpected message kind {kind!r}")
        except ContractError as error:
            self._store.record_rejection(received_at, topic_name, str(error), payload)
            log.warning("rejected topic=%s reason=%s", topic_name, error)

    def check_deadlines(self) -> None:
        for command_id in self._store.expire_commands(self._clock()):
            log.warning("command=%s status=unknown reason=no ACK before expires_at", command_id)

    def recover(self) -> None:
        """After a (re)connect: expire overdue commands and resend the ones still valid.

        A resent command keeps its command_id, so the device applies it at most once.
        """
        self.check_deadlines()
        for command in self._store.open_commands():
            self._send(command["command_id"], command["device_id"], command["action"],
                       parse_utc(command["issued_at"]), parse_utc(command["expires_at"]))
            log.info("command=%s resent after reconnect", command["command_id"])

    # ---------- message kinds ----------

    def _handle_telemetry(self, topic_name: str, payload: bytes, received_at: datetime) -> None:
        event = parse_telemetry(topic_name, payload)
        if event.observed_at - received_at > self._timing.max_future:
            raise ContractError(f"observed_at {event.observed_at.isoformat()} is in the future")
        state = self._store.load_rule_state(event.device_id)
        status = self._event_status(event.observed_at, received_at, state)
        if not self._store.insert_event_once(event, received_at, status):
            log.info("duplicate event=%s ignored", event.event_id)
            return
        log.info("event=%s seq=%d value=%.1f %%RH observed_at=%s status=%s", event.event_id, event.seq,
                 event.value, event.observed_at.isoformat(), status)
        if status != "accepted":
            return
        new_state, action = policy.advance(state, event.observed_at, event.value)
        self._store.save_rule_state(event.device_id, new_state)
        if action:
            self._issue(event.device_id, action, event.event_id)

    def _handle_ack(self, topic_name: str, payload: bytes) -> None:
        ack = parse_ack(topic_name, payload)
        previous = self._store.apply_ack(ack)
        if previous is None:
            raise ContractError(f"ACK for unknown command_id {ack.command_id!r}")
        log.info("ack command=%s status=%s duplicate=%s dehumidifier=%s (was %s)", ack.command_id, ack.status,
                 ack.duplicate, ack.dehumidifier, previous)

    def _handle_status(self, topic_name: str, payload: bytes, received_at: datetime) -> None:
        status = parse_status(topic_name, payload)
        self._store.save_device_status(status.device_id, status.state, status.dehumidifier, status.firmware,
                                       received_at)
        log.info("device=%s state=%s dehumidifier=%s", status.device_id, status.state, status.dehumidifier)
        if status.state == "online" and status.dehumidifier is not None:
            self._resync(status.device_id, status.dehumidifier == "on")

    # ---------- helpers ----------

    def _event_status(self, observed_at: datetime, received_at: datetime, state: policy.PolicyState) -> str:
        if received_at - observed_at > self._timing.stale_after:
            return "late"
        if state.last_observed_at is not None and observed_at <= state.last_observed_at:
            return "out_of_order"
        return "accepted"

    def _resync(self, device_id: str, device_on: bool) -> None:
        """A rebooted device starts with the dehumidifier off; bring it back to the rule's decision."""
        wanted_on = self._store.load_rule_state(device_id).dehumidifier_on
        if wanted_on == device_on or any(c["device_id"] == device_id for c in self._store.open_commands()):
            return
        self._issue(device_id, policy.TURN_ON if wanted_on else policy.TURN_OFF, None)

    def _issue(self, device_id: str, action: str, trigger_event_id: str | None) -> None:
        command_id = f"cmd-{uuid.uuid4().hex[:12]}"
        issued_at = self._clock()
        expires_at = issued_at + self._timing.command_ttl
        self._store.create_command(command_id, device_id, action, issued_at, expires_at, trigger_event_id)
        log.info("command=%s action=%s trigger=%s", command_id, action, trigger_event_id)
        self._send(command_id, device_id, action, issued_at, expires_at)

    def _send(self, command_id: str, device_id: str, action: str, issued_at: datetime, expires_at: datetime) -> None:
        payload = command_payload(command_id, device_id, action, issued_at, expires_at)
        if self._publish(topic(device_id, "command"), payload):
            self._store.mark_sent(command_id)
            log.info("command=%s status=sent", command_id)
        else:
            log.warning("command=%s not sent: broker unavailable, stays created", command_id)
