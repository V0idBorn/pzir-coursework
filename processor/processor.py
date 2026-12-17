"""archive-processor: connects ArchiveHandler to the EMQX Cloud broker over MQTT 3.1.1 + TLS.

Usage: python processor.py [settings.env]

Runs in one thread: the MQTT network loop, the ACK deadline check and the reconnect logic
share it, so the SQLite store is never used concurrently.
"""
import logging
import ssl
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt

from contract import topic
from handler import ArchiveHandler
from settings import Settings, load_settings
from store import Store

BROKER_PORT = 8883  # MQTT over TLS
KEEPALIVE_S = 30
LOOP_TIMEOUT_S = 0.5
RECONNECT_DELAYS_S = (1, 2, 5, 10, 30)
SUBSCRIBED_KINDS = ("telemetry", "ack", "status")
QOS = 1

log = logging.getLogger("processor")


def main() -> None:
    settings_file = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("settings.env")
    settings = load_settings(settings_file)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s.%(msecs)03d %(levelname)s %(message)s",
                        datefmt="%Y-%m-%dT%H:%M:%S")
    logging.Formatter.converter = time.gmtime
    store = Store(str(settings.db_path))
    client = connect_client(settings)
    handler = ArchiveHandler(store, lambda name, payload: publish(client, name, payload), utc_now)
    client.on_connect = lambda c, userdata, flags, reason, properties: on_connect(c, reason, settings, handler)
    client.on_disconnect = lambda c, userdata, flags, reason, properties: log.warning("disconnected: %s", reason)
    client.on_message = lambda c, userdata, message: handler.handle_message(message.topic, message.payload)
    try:
        run(client, handler)
    except KeyboardInterrupt:
        log.info("stopped by the user")
    finally:
        client.disconnect()
        store.close()


def connect_client(settings: Settings) -> mqtt.Client:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=settings.client_id,
                         protocol=mqtt.MQTTv311, clean_session=True)
    client.tls_set(ca_certs=str(settings.ca_file), tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.username_pw_set(settings.client_id, settings.password)
    log.info("connecting to %s:%d as %s", settings.broker_host, BROKER_PORT, settings.client_id)
    client.connect(settings.broker_host, BROKER_PORT, keepalive=KEEPALIVE_S)
    return client


def on_connect(client: mqtt.Client, reason, settings: Settings, handler: ArchiveHandler) -> None:
    if reason.is_failure:
        log.error("connection refused: %s", reason)
        return
    subscriptions = [(topic(device, kind), QOS) for device in settings.devices for kind in SUBSCRIBED_KINDS]
    client.subscribe(subscriptions)
    log.info("connected; subscribed to %s", ", ".join(name for name, _ in subscriptions))
    handler.recover()


def run(client: mqtt.Client, handler: ArchiveHandler) -> None:
    failures = 0
    while True:
        result = client.loop(timeout=LOOP_TIMEOUT_S)
        handler.check_deadlines()
        if result == mqtt.MQTT_ERR_SUCCESS:
            failures = 0
            continue
        delay = RECONNECT_DELAYS_S[min(failures, len(RECONNECT_DELAYS_S) - 1)]
        log.warning("network loop returned %s; reconnecting in %d s", mqtt.error_string(result), delay)
        time.sleep(delay)
        failures += 1
        try:
            client.reconnect()
        except OSError as error:
            log.warning("reconnect failed: %s", error)


def publish(client: mqtt.Client, name: str, payload: bytes) -> bool:
    if not client.is_connected():
        return False
    return client.publish(name, payload, qos=QOS).rc == mqtt.MQTT_ERR_SUCCESS


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


if __name__ == "__main__":
    main()
