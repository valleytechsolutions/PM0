"""PM0 UI checks for the optional local BWM bridge fallback."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pm0.app import App, load_endpoints
from pm0.backend import Connection
from pm0.keys import Key


ADDRESS = "01:23:45:67:89:AB"


class FakeBridge:
    def __init__(self, client, address):
        self.address = address
        self.port = 48231
        self.connection = Connection("BWM bridge", "tcp:127.0.0.1:48231", "bridge")
        self.alive = True
        self.ready = True
        self.stopped = False

    def start(self):
        return self.connection

    def stop(self):
        self.alive = False
        self.stopped = True


class BridgeAppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.config = root / "connections.json"
        self.app = App(discover=lambda: [], client=root / "client" / "proxmark3",
                       config=self.config, theme_file=root / "theme.json",
                       workspace=root / "workspace")
        self.addCleanup(self.app.close)
        self.app.endpoints = [f"ble:{ADDRESS}"]
        self.app.refresh()

    def test_bridge_is_transient_and_stops_from_connections(self):
        self.app.screen = "devices"
        self.app.row_index = 0
        with patch("pm0.app.BwmBridge", FakeBridge), patch.object(self.app, "_task") as task:
            self.app.handle(Key("B", "b"))
        self.assertEqual(task.call_args.args[0], "bridge_start")
        bridge = self.app.bridge
        self.app.results.put(("bridge_start", bridge.connection, None))
        self.app.tick()
        self.assertEqual(self.app.active.port, "tcp:127.0.0.1:48231")
        self.assertEqual(load_endpoints(self.config), [])
        self.app.screen = "devices"
        self.app.row_index = next(i for i, item in enumerate(self.app.connections) if item.kind == "bridge")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.active.kind, "bridge")
        self.assertEqual(load_endpoints(self.config), [])
        self.app.screen = "devices"
        self.app.row_index = next(i for i, item in enumerate(self.app.connections) if item.kind == "bridge")
        self.app.handle(Key("B", "b"))
        self.assertTrue(bridge.stopped)
        self.assertIsNone(self.app.bridge)
        self.assertEqual(self.app.active.port, f"ble:{ADDRESS}")
        self.assertNotIn("tcp:127.0.0.1:48231", [item.port for item in self.app.connections])

    def test_guided_flash_rejects_bridge_endpoint(self):
        self.app.active = Connection("BWM bridge", "tcp:127.0.0.1:48231", "bridge")
        with patch.object(self.app, "_task") as task:
            self.app._prepare_flash(("PM5 later full image", "pm5", "fullimage", False))
        task.assert_not_called()
        self.assertEqual(self.app.output_title, "Select a direct link")

    def test_guided_flash_rejects_saved_alias_of_live_bridge(self):
        bridge = FakeBridge(None, ADDRESS)
        self.app.bridge = bridge
        self.app.active = Connection("Saved local address", bridge.connection.port, "tcp")
        with patch.object(self.app, "_task") as task:
            self.app._prepare_flash(("PM5 later full image", "pm5", "fullimage", False))
        task.assert_not_called()
        self.assertEqual(self.app.output_title, "Select a direct link")

    def test_unexpected_disconnect_closes_bridge(self):
        bridge = FakeBridge(None, ADDRESS)
        self.app.bridge = bridge
        self.app.active = bridge.connection
        bridge.alive = False
        self.app.tick()
        self.assertTrue(bridge.stopped)
        self.assertIsNone(self.app.bridge)
        self.assertEqual(self.app.output_title, "BWM bridge disconnected")

    def test_stopping_bridge_clears_a_saved_alias_as_active(self):
        bridge = FakeBridge(None, ADDRESS)
        self.app.bridge = bridge
        self.app.endpoints.append(bridge.connection.port)
        self.app.active = Connection("Saved alias", bridge.connection.port, "tcp")
        self.app._stop_bridge()
        self.assertEqual(self.app.active.port, f"ble:{ADDRESS}")
        self.assertTrue(bridge.stopped)


if __name__ == "__main__":
    unittest.main()
