"""HTTP API routes: empty state, unknown device, limit validation and the dehumidifier display state."""
import gc
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api import ApiError, dehumidifier_state, route  # noqa: E402
from store import Store  # noqa: E402

DEVICES = ("archive-01",)
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(str(Path(self.folder.name) / "archive.db"))

    def tearDown(self):
        self.store.close()
        gc.collect()
        self.folder.cleanup()

    def test_latest_is_null_for_a_known_device_without_events(self):
        self.assertEqual(route(self.store, DEVICES, "/api/devices/archive-01/latest", {}),
                         {"device_id": "archive-01", "event": None})

    def test_unknown_device_gives_404(self):
        with self.assertRaises(ApiError) as caught:
            route(self.store, DEVICES, "/api/devices/archive-99/latest", {})
        self.assertEqual(caught.exception.status, 404)

    def test_limit_outside_1_to_100_gives_400(self):
        for limit in ("0", "101", "ten"):
            with self.subTest(limit=limit), self.assertRaises(ApiError) as caught:
                route(self.store, DEVICES, "/api/devices/archive-01/events", {"limit": [limit]})
            self.assertEqual(caught.exception.status, 400)

    def test_state_is_unknown_after_a_command_expires_without_ack(self):
        self.store.create_command("cmd-1", "archive-01", "dehumidifier_on", NOW, NOW + timedelta(seconds=10), None)
        self.store.mark_sent("cmd-1")
        self.store.expire_commands(NOW + timedelta(seconds=11))
        state = route(self.store, DEVICES, "/api/devices/archive-01/state", {})
        self.assertEqual(state["dehumidifier"], "unknown")

    def test_display_state_follows_only_acknowledged_commands(self):
        self.assertEqual(dehumidifier_state({"status": "sent", "action": "dehumidifier_on"}, None), "pending")
        self.assertEqual(dehumidifier_state({"status": "applied", "action": "dehumidifier_off"}, None), "off")
        self.assertEqual(dehumidifier_state(None, {"dehumidifier": "on"}), "on")


if __name__ == "__main__":
    unittest.main()
