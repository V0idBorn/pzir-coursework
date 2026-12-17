"""HTTP API and dashboard of the archive humidity system (read-only view of the processor's SQLite).

Usage: python api.py [settings.env]

Routes:
  GET /                                  dashboard page
  GET /api/devices/<id>/latest           last accepted event, or null if the device has none yet
  GET /api/devices/<id>/events?limit=N   up to N events in time order (1..100, default 30)
  GET /api/devices/<id>/commands?limit=N up to N commands in time order
  GET /api/devices/<id>/state            dehumidifier state, rule state, device status, last command
  GET /api/rejections?limit=N            last rejected messages with the reason
An unknown device or route gives 404, a bad limit 400.
"""
import json
import re
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from contract import format_utc
from settings import load_settings
from store import Store

DEFAULT_LIMIT = 30
LIMIT_RANGE = range(1, 101)
DEVICE_ROUTE = re.compile(r"^/api/devices/([^/]+)/(latest|events|commands|state)$")
DASHBOARD = Path(__file__).with_name("dashboard.html")


class ApiError(Exception):
    def __init__(self, status: HTTPStatus, message: str):
        super().__init__(message)
        self.status = status


def dehumidifier_state(latest_command: dict | None, device_status: dict | None) -> str:
    """What the page shows: only an ACK proves a state; without it the state is unknown or pending."""
    if latest_command is None or latest_command["status"] == "rejected":
        return (device_status or {}).get("dehumidifier") or "unknown"
    if latest_command["status"] == "applied":
        return "on" if latest_command["action"] == "dehumidifier_on" else "off"
    if latest_command["status"] in ("created", "sent"):
        return "pending"
    return "unknown"


def route(store: Store, devices: tuple[str, ...], path: str, query: dict[str, list[str]]):
    """Returns the JSON body for a GET request or raises ApiError."""
    if path == "/api/rejections":
        return store.recent_rejections(parse_limit(query))
    match = DEVICE_ROUTE.match(path)
    if not match:
        raise ApiError(HTTPStatus.NOT_FOUND, f"no route {path}")
    device_id, resource = match.groups()
    if device_id not in devices:
        raise ApiError(HTTPStatus.NOT_FOUND, f"unknown device {device_id!r}")
    if resource == "latest":
        return {"device_id": device_id, "event": store.latest_event(device_id)}
    if resource == "events":
        return store.recent_events(device_id, parse_limit(query))
    if resource == "commands":
        return store.recent_commands(device_id, parse_limit(query))
    rule = store.load_rule_state(device_id)
    latest_command = store.latest_command(device_id)
    status = store.device_status(device_id)
    return {
        "device_id": device_id,
        "dehumidifier": dehumidifier_state(latest_command, status),
        "rule": {
            "dehumidifier_on": rule.dehumidifier_on,
            "humid_since": format_utc(rule.humid_since) if rule.humid_since else None,
            "last_observed_at": format_utc(rule.last_observed_at) if rule.last_observed_at else None,
        },
        "device_status": status,
        "latest_command": latest_command,
    }


def parse_limit(query: dict[str, list[str]]) -> int:
    values = query.get("limit", [str(DEFAULT_LIMIT)])
    if len(values) != 1 or not values[0].isdigit() or int(values[0]) not in LIMIT_RANGE:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"limit must be an integer {LIMIT_RANGE.start}..{LIMIT_RANGE.stop - 1}")
    return int(values[0])


def make_handler(store: Store, devices: tuple[str, ...]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/":
                self._send(HTTPStatus.OK, DASHBOARD.read_bytes(), "text/html; charset=utf-8")
                return
            try:
                body = route(store, devices, url.path, parse_qs(url.query))
                status = HTTPStatus.OK
            except ApiError as error:
                body, status = {"error": str(error)}, error.status
            self._send(status, json.dumps(body, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return Handler


def main() -> None:
    settings_file = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("settings.env")
    settings = load_settings(settings_file)
    store = Store(str(settings.db_path))
    # One thread: the SQLite connection is shared by all requests.
    server = HTTPServer(("127.0.0.1", settings.api_port), make_handler(store, settings.devices))
    print(f"API and dashboard on http://127.0.0.1:{settings.api_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        store.close()


if __name__ == "__main__":
    main()
