"""Publishes faulty telemetry of archive-01 through the EMQX Cloud broker for tests T5, T6 and T9.

It connects as archive-tester, whose access rules allow only publishing to the archive-01 telemetry
topic, so the messages reach archive-processor over the same path as the device's own ones.
Each case prints the payload it sent; the processor log, /api/rejections and the events table
show how each was handled.

Usage: python tools/inject_faults.py [t5|t6|t9 ...]   (no argument: all cases)
"""
import json
import ssl
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import paho.mqtt.client as mqtt

REPOSITORY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPOSITORY / "processor"))
from contract import METRIC, SCHEMA_VERSION, UNIT, format_utc, topic  # noqa: E402
from settings import load_settings  # noqa: E402

CLIENT_ID = "archive-tester"
DEVICE = "archive-01"
CREDENTIALS_FILE = REPOSITORY / "broker" / "credentials.env"
BROKER_PORT = 8883
STALE_AGE = timedelta(minutes=10)
PUBACK_TIMEOUT_S = 10
INJECTED_SEQ = 0  # the tester has no sequence of its own


def valid_reading(observed_at: datetime) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": str(uuid.uuid4()),
        "device_id": DEVICE,
        "seq": INJECTED_SEQ,
        "observed_at": format_utc(observed_at),
        "metric": METRIC,
        "value": 60.0,
        "unit": UNIT,
        "source": "simulated",
    }


def fault_cases(now: datetime) -> dict[str, list[tuple[str, dict]]]:
    """Each case: (description, payload). Every payload differs from a valid reading in one field."""
    return {
        "t5": [
            ("value is text", {**valid_reading(now), "value": "sixty"}),
            ("unknown unit", {**valid_reading(now), "unit": "percent"}),
        ],
        "t6": [("device_id differs from the topic", {**valid_reading(now), "device_id": "archive-02"})],
        "t9": [("reading observed 10 min ago, 80 %RH",
                {**valid_reading(now - STALE_AGE), "value": 80.0})],
    }


def main() -> None:
    cases = fault_cases(datetime.now(timezone.utc))
    selected = sys.argv[1:] or list(cases)
    unknown = [name for name in selected if name not in cases]
    if unknown:
        sys.exit(f"unknown case {', '.join(unknown)}; choose from {', '.join(cases)}")

    client = connect_tester()
    try:
        for name in selected:
            for description, payload in cases[name]:
                state = "PUBACK" if publish_reading(client, payload) else "no PUBACK"
                print(f"{name.upper()} {description}: {state}\n  {json.dumps(payload)}")
    finally:
        disconnect(client)


def connect_tester() -> mqtt.Client:
    """Connects as archive-tester and starts the network loop in a background thread."""
    settings = load_settings(REPOSITORY / "processor" / "settings.env")
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT_ID,
                         protocol=mqtt.MQTTv311)
    client.tls_set(ca_certs=str(settings.ca_file), tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.username_pw_set(CLIENT_ID, tester_password())
    client.connect(settings.broker_host, BROKER_PORT, keepalive=30)
    client.loop_start()
    return client


def publish_reading(client: mqtt.Client, payload: dict) -> bool:
    """Publishes one archive-01 telemetry payload with QoS 1; returns whether PUBACK arrived."""
    message = client.publish(topic(DEVICE, "telemetry"), json.dumps(payload), qos=1)
    message.wait_for_publish(timeout=PUBACK_TIMEOUT_S)
    return message.is_published()


def disconnect(client: mqtt.Client) -> None:
    client.disconnect()
    client.loop_stop()


def tester_password() -> str:
    for line in CREDENTIALS_FILE.read_text(encoding="ascii").split():
        name, _, password = line.partition("=")
        if name == CLIENT_ID:
            return password
    raise KeyError(f"no password for {CLIENT_ID} in {CREDENTIALS_FILE}")


if __name__ == "__main__":
    main()
