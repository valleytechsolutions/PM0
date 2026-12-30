"""Safety and lifecycle checks for the optional upstream BWM bridge."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pm0.ble_bridge import BwmBridge


class FakeProcess:
    def __init__(self, output: str, *, code=None):
        self.stdout = io.StringIO(output)
        self.code = code
        self.terminated = False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = -15

    def wait(self, timeout=None):
        return self.code


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name) / "upstream" / "client"
        root.mkdir(parents=True)
        self.client = root / "proxmark3"
        self.client.write_text("client")
        self.script = root / "pm5_ble_bridge.py"
        self.script.write_text("bridge")
        files = {"client/proxmark3": hashlib.sha256(self.client.read_bytes()).hexdigest(),
                 "client/pm5_ble_bridge.py": hashlib.sha256(self.script.read_bytes()).hexdigest()}
        fake_bundle = SimpleNamespace(client=self.client, manifest={"files": files})
        active = patch("pm0.updater.active_bundle", return_value=fake_bundle)
        active.start()
        self.addCleanup(active.stop)

    def test_start_uses_only_loopback_and_matching_bundle_script(self):
        calls = []
        process = FakeProcess("")

        def spawn(argv, **kwargs):
            calls.append((argv, kwargs))
            process.stdout = io.StringIO(
                f"[bridge] TCP listening on ('127.0.0.1', {argv[-1].split(':')[-1]})\n")
            return process

        bridge = BwmBridge(self.client, "01:23:45:67:89:ab", spawn=spawn)
        connection = bridge.start(timeout=2)
        self.assertEqual(connection.kind, "bridge")
        self.assertEqual(connection.port, f"tcp:127.0.0.1:{bridge.port}")
        self.assertTrue(bridge.alive)
        argv, kwargs = calls[0]
        self.assertEqual(argv[2], str(self.script))
        self.assertEqual(argv[3:5], ["--address", "01:23:45:67:89:AB"])
        self.assertEqual(argv[5:7], ["--tcp", f"127.0.0.1:{bridge.port}"])
        self.assertEqual(kwargs["cwd"], str(self.client.parent.parent))
        bridge.stop()
        self.assertTrue(process.terminated)
        self.assertFalse(bridge.alive)

    def test_early_upstream_failure_is_reported_and_closed(self):
        process = FakeProcess("[bridge] no BWM found in 10s\n", code=2)
        bridge = BwmBridge(self.client, "01:23:45:67:89:AB", spawn=lambda *a, **k: process)
        with self.assertRaisesRegex(RuntimeError, "no BWM found"):
            bridge.start(timeout=2)
        self.assertFalse(bridge.alive)

    def test_bridge_requires_script_next_to_selected_client(self):
        self.script.unlink()
        bridge = BwmBridge(self.client, "01:23:45:67:89:AB")
        with self.assertRaisesRegex(FileNotFoundError, "matching PM5 BLE bridge"):
            bridge.start()

    def test_changed_upstream_listener_cannot_claim_ready(self):
        process = FakeProcess("[bridge] TCP listening on ('0.0.0.0', 48231)\n")
        bridge = BwmBridge(self.client, "01:23:45:67:89:AB", spawn=lambda *a, **k: process)
        with self.assertRaisesRegex(RuntimeError, "0.0.0.0"):
            bridge.start(timeout=2)
        self.assertTrue(process.terminated)

    def test_tampered_bridge_script_is_rejected_before_launch(self):
        self.script.write_text("changed")
        bridge = BwmBridge(self.client, "01:23:45:67:89:AB", spawn=lambda *a, **k: self.fail("spawned"))
        with self.assertRaisesRegex(RuntimeError, "SHA-256 verification"):
            bridge.start()

    def test_external_client_cannot_start_a_bridge(self):
        bridge = BwmBridge(self.client, "01:23:45:67:89:AB", spawn=lambda *a, **k: self.fail("spawned"))
        with patch("pm0.updater.active_bundle", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "active PM0 bundle"):
                bridge.start()

    def test_ble_write_failure_invalidates_still_running_tcp_bridge(self):
        bridge = BwmBridge(self.client, "01:23:45:67:89:AB")
        bridge.port = 18888
        bridge.process = FakeProcess(
            "[bridge] TCP listening on ('127.0.0.1', 18888)\n"
            "[bridge] BLE write error: org.bluez.Error.Failed\n")
        bridge._read_output()
        self.assertTrue(bridge.ready)
        self.assertFalse(bridge.alive)
        self.assertIn("BLE write error", bridge.output)


if __name__ == "__main__":
    unittest.main()
