"""Message contracts between archive-01 and archive-processor: topics, telemetry and ACK.

Every check raises ContractError with a short reason that the processor stores in the
rejected_messages table, so a rejected payload is never silently dropped.
"""
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

SCHEMA_VERSION = 1
TOPIC_PREFIX = "pzir/course"
MAX_PAYLOAD_BYTES = 1024
MAX_ID_LENGTH = 40
METRIC = "relative_humidity"
UNIT = "%RH"
HUMIDITY_RANGE = (0.0, 100.0)          # physical range of relative humidity
TEMPERATURE_RANGE = (-40.0, 80.0)      # °C; covers the DHT11 (0–50 °C) and DHT22 ranges
SOURCES = {"sensor", "simulated", "modeled_adc"}
ACTIONS = {"dehumidifier_on", "dehumidifier_off"}
ACK_STATUSES = {"applied", "rejected"}
DEVICE_ID = re.compile(r"^[a-z0-9-]{1,32}$")
UTC_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")


class ContractError(ValueError):
    """A message does not follow the contract; the text is the reason that gets stored."""


@dataclass(frozen=True)
class Telemetry:
    event_id: str
    device_id: str
    seq: int
    observed_at: datetime
    value: float
    source: str
    temperature_c: float | None


@dataclass(frozen=True)
class Ack:
    command_id: str
    device_id: str
    status: str
    reason: str | None
    duplicate: bool
    dehumidifier: str
    ack_at: datetime


@dataclass(frozen=True)
class DeviceStatus:
    device_id: str
    state: str
    dehumidifier: str | None
    firmware: str | None


def topic(device_id: str, kind: str) -> str:
    return f"{TOPIC_PREFIX}/{device_id}/{kind}"


def parse_topic(name: str) -> tuple[str, str]:
    """Splits 'pzir/course/<device_id>/<kind>' into (device_id, kind)."""
    parts = name.split("/")
    if len(parts) != 4 or "/".join(parts[:2]) != TOPIC_PREFIX or not DEVICE_ID.match(parts[2]):
        raise ContractError(f"unexpected topic {name!r}")
    return parts[2], parts[3]


def parse_telemetry(topic_name: str, payload: bytes) -> Telemetry:
    body = _load_object(payload)
    topic_device, _ = parse_topic(topic_name)
    _require_schema(body)
    device_id = _string(body, "device_id")
    if device_id != topic_device:
        raise ContractError(f"device_id {device_id!r} does not match topic device {topic_device!r}")
    if _string(body, "metric") != METRIC:
        raise ContractError(f"metric must be {METRIC!r}")
    if _string(body, "unit") != UNIT:
        raise ContractError(f"unit must be {UNIT!r}")
    source = _string(body, "source")
    if source not in SOURCES:
        raise ContractError(f"unknown source {source!r}")
    temperature = body.get("temperature_c")
    if temperature is not None:
        temperature = _number_in_range(body, "temperature_c", TEMPERATURE_RANGE)
    seq = body.get("seq")
    if type(seq) is not int or seq < 0:
        raise ContractError("seq must be a non-negative integer")
    return Telemetry(
        event_id=_event_id(body),
        device_id=device_id,
        seq=seq,
        observed_at=parse_utc(_string(body, "observed_at")),
        value=_number_in_range(body, "value", HUMIDITY_RANGE),
        source=source,
        temperature_c=temperature,
    )


def parse_ack(topic_name: str, payload: bytes) -> Ack:
    body = _load_object(payload)
    topic_device, _ = parse_topic(topic_name)
    _require_schema(body)
    device_id = _string(body, "device_id")
    if device_id != topic_device:
        raise ContractError(f"device_id {device_id!r} does not match topic device {topic_device!r}")
    status = _string(body, "status")
    if status not in ACK_STATUSES:
        raise ContractError(f"unknown ACK status {status!r}")
    reason = body.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise ContractError("reason must be a string or null")
    duplicate = body.get("duplicate", False)
    if not isinstance(duplicate, bool):
        raise ContractError("duplicate must be a boolean")
    dehumidifier = _string(body, "dehumidifier")
    if dehumidifier not in {"on", "off"}:
        raise ContractError("dehumidifier must be 'on' or 'off'")
    return Ack(
        command_id=_short_id(body, "command_id"),
        device_id=device_id,
        status=status,
        reason=reason,
        duplicate=duplicate,
        dehumidifier=dehumidifier,
        ack_at=parse_utc(_string(body, "ack_at")),
    )


def parse_status(topic_name: str, payload: bytes) -> DeviceStatus:
    """Parses the retained status; the offline Last Will is static, so only the state is required."""
    body = _load_object(payload)
    topic_device, _ = parse_topic(topic_name)
    _require_schema(body)
    device_id = _string(body, "device_id")
    if device_id != topic_device:
        raise ContractError(f"device_id {device_id!r} does not match topic device {topic_device!r}")
    state = _string(body, "state")
    if state not in {"online", "offline"}:
        raise ContractError(f"unknown device state {state!r}")
    dehumidifier = body.get("dehumidifier")
    if dehumidifier not in (None, "on", "off"):
        raise ContractError("dehumidifier must be 'on', 'off' or absent")
    firmware = body.get("firmware")
    if firmware is not None and not isinstance(firmware, str):
        raise ContractError("firmware must be a string")
    return DeviceStatus(device_id=device_id, state=state, dehumidifier=dehumidifier, firmware=firmware)


def command_payload(command_id: str, device_id: str, action: str, issued_at: datetime,
                    expires_at: datetime) -> bytes:
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    return json.dumps({
        "schema_version": SCHEMA_VERSION,
        "command_id": command_id,
        "device_id": device_id,
        "action": action,
        "issued_at": format_utc(issued_at),
        "expires_at": format_utc(expires_at),
    }, separators=(",", ":")).encode()


def parse_utc(text: str) -> datetime:
    """Parses an RFC 3339 UTC time with the 'Z' suffix, the only form the contract allows."""
    if not UTC_TIME.match(text):
        raise ContractError(f"time {text!r} is not RFC 3339 UTC with 'Z'")
    try:
        return datetime.fromisoformat(text[:-1]).replace(tzinfo=timezone.utc)
    except ValueError as error:
        raise ContractError(f"time {text!r} is not a valid date: {error}") from error


def format_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _load_object(payload: bytes) -> dict:
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ContractError(f"payload of {len(payload)} bytes exceeds {MAX_PAYLOAD_BYTES}")
    try:
        body = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ContractError(f"payload is not JSON: {error}") from error
    if not isinstance(body, dict):
        raise ContractError("payload must be a JSON object")
    return body


def _require_schema(body: dict) -> None:
    if body.get("schema_version") != SCHEMA_VERSION:
        raise ContractError(f"schema_version must be {SCHEMA_VERSION}")


def _string(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value:
        raise ContractError(f"{key} must be a non-empty string")
    return value


def _short_id(body: dict, key: str) -> str:
    value = _string(body, key)
    if len(value) > MAX_ID_LENGTH:
        raise ContractError(f"{key} is longer than {MAX_ID_LENGTH} characters")
    return value


def _event_id(body: dict) -> str:
    value = _string(body, "event_id")
    try:
        uuid.UUID(value)
    except ValueError as error:
        raise ContractError(f"event_id {value!r} is not a UUID") from error
    return value


def _number_in_range(body: dict, key: str, bounds: tuple[float, float]) -> float:
    value = body.get(key)
    # bool is a subclass of int in Python, but true/false is not a measurement.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError(f"{key} must be a number")
    low, high = bounds
    if not low <= value <= high:
        raise ContractError(f"{key} {value} is outside {low}..{high}")
    return float(value)
