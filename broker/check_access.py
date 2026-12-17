"""Checks the authentication and access rules of the EMQX deployment against the expected policy.

Each check connects with the username and password of one client (archive-01, archive-processor,
archive-tester) under a separate client ID ending in "-check", so the running device and processor
stay connected. Allowed operations must succeed and forbidden ones must be refused:
- a wrong password is refused at CONNECT;
- a forbidden SUBSCRIBE gets the failure code 0x80 in SUBACK;
- a forbidden PUBLISH is dropped by the broker (MQTT 3.1.1 cannot report it), so a listener that
  may read the topic must not receive it.
Test messages on the command topic are not JSON, so the device ignores them.

Usage: python broker/check_access.py
"""
import ssl
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

REPOSITORY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPOSITORY / "processor"))
from settings import load_settings  # noqa: E402

CREDENTIALS_FILE = REPOSITORY / "broker" / "credentials.env"
BROKER_PORT = 8883
TIMEOUT_S = 10
DELIVERY_WAIT_S = 3
SUBACK_FAILURE = 0x80

DEVICE = "archive-01"
PROCESSOR = "archive-processor"
TESTER = "archive-tester"
PREFIX = f"pzir/course/{DEVICE}"
PROBE_PAYLOAD = b"access-check"


class CheckClient:
    """A connected MQTT client that records SUBACK codes and received messages."""

    def __init__(self, username: str, password: str):
        self.received: list[tuple[str, bytes]] = []
        self._subacks: dict[int, int] = {}
        self._event = threading.Event()
        self._client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{username}-check",
                                   protocol=mqtt.MQTTv311)
        self._client.tls_set(ca_certs=str(SETTINGS.ca_file), tls_version=ssl.PROTOCOL_TLS_CLIENT)
        self._client.username_pw_set(username, password)
        self._client.on_connect = self._on_connect
        self._client.on_subscribe = self._on_subscribe
        self._client.on_message = lambda client, userdata, message: self.received.append(
            (message.topic, message.payload))
        self.connect_reason = None

    def connect(self) -> bool:
        self._client.connect(SETTINGS.broker_host, BROKER_PORT, keepalive=30)
        self._client.loop_start()
        self._event.wait(TIMEOUT_S)
        return self.connect_reason is not None and not self.connect_reason.is_failure

    def subscribe(self, topic: str) -> int:
        self._event.clear()
        _, mid = self._client.subscribe(topic, qos=1)
        self._event.wait(TIMEOUT_S)
        return self._subacks.get(mid, -1)

    def publish(self, topic: str) -> None:
        self._client.publish(topic, PROBE_PAYLOAD, qos=1).wait_for_publish(TIMEOUT_S)

    def close(self) -> None:
        self._client.disconnect()
        self._client.loop_stop()

    def _on_connect(self, client, userdata, flags, reason, properties):
        self.connect_reason = reason
        self._event.set()

    def _on_subscribe(self, client, userdata, mid, reasons, properties):
        self._subacks[mid] = reasons[0].value
        self._event.set()


def load_passwords() -> dict[str, str]:
    return dict(line.split("=", 1) for line in CREDENTIALS_FILE.read_text(encoding="ascii").split() if "=" in line)


SETTINGS = load_settings(REPOSITORY / "processor" / "settings.env")
PASSWORDS = load_passwords()
results: list[tuple[str, bool]] = []


def check(description: str, passed: bool) -> None:
    results.append((description, passed))
    print(f"{'PASS' if passed else 'FAIL'}  {description}")


def connected(username: str, password: str) -> CheckClient | None:
    client = CheckClient(username, password)
    if client.connect():
        return client
    client.close()
    return None


def main() -> None:
    intruder = connected(DEVICE, "wrong-password")
    check(f"{DEVICE} with a wrong password is refused", intruder is None)
    if intruder:
        intruder.close()

    clients = {name: connected(name, PASSWORDS[name]) for name in (DEVICE, PROCESSOR, TESTER)}
    for name, client in clients.items():
        check(f"{name} connects with its password", client is not None)
    if None in clients.values():
        sys.exit("cannot continue without all three connections")
    device, processor, tester = clients[DEVICE], clients[PROCESSOR], clients[TESTER]
    try:
        for kind in ("telemetry", "ack", "status"):
            check(f"{PROCESSOR} may subscribe to {kind}", processor.subscribe(f"{PREFIX}/{kind}") != SUBACK_FAILURE)
        check(f"{PROCESSOR} may not subscribe to command", processor.subscribe(f"{PREFIX}/command") == SUBACK_FAILURE)
        check(f"{DEVICE} may subscribe to command", device.subscribe(f"{PREFIX}/command") != SUBACK_FAILURE)
        check(f"{DEVICE} may not subscribe to telemetry", device.subscribe(f"{PREFIX}/telemetry") == SUBACK_FAILURE)
        check(f"{TESTER} may not subscribe to anything", tester.subscribe("#") == SUBACK_FAILURE)

        expect_delivery(f"{PROCESSOR} may publish a command", processor, f"{PREFIX}/command", device, True)
        expect_delivery(f"{TESTER} may not publish a command", tester, f"{PREFIX}/command", device, False)
        expect_delivery(f"{DEVICE} may not send itself a command", device, f"{PREFIX}/command", device, False)
        expect_delivery(f"{TESTER} may publish telemetry", tester, f"{PREFIX}/telemetry", processor, True)
        expect_delivery(f"{PROCESSOR} may not publish telemetry", processor, f"{PREFIX}/telemetry", processor,
                        False)
    finally:
        for client in clients.values():
            client.close()

    failed = sum(1 for _, passed in results if not passed)
    print(f"\n{len(results) - failed} of {len(results)} checks passed")
    sys.exit(1 if failed else 0)


def expect_delivery(description: str, sender: CheckClient, topic: str, listener: CheckClient,
                    should_arrive: bool) -> None:
    listener.received.clear()
    sender.publish(topic)
    time.sleep(DELIVERY_WAIT_S)
    arrived = (topic, PROBE_PAYLOAD) in listener.received
    check(description, arrived == should_arrive)


if __name__ == "__main__":
    main()
