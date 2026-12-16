"""Linux process checks for a flash supervisor surviving the PM0 UI."""

import json
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pm0.flash_process import DetachedFlashSession, _verify_guard, active_flash_workers


class FlashGuardTests(unittest.TestCase):
    def test_worker_rechecks_current_model_and_bwm_battery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            client = root / "client" / "proxmark3"
            client.parent.mkdir()
            client.write_bytes(b"fixture")
            manifest = root / "pm0-manifest.json"
            manifest.write_bytes(b"{}")
            port = "ble:01:23:45:67:89:AB"
            spec = {
                "cwd": str(root),
                "argv": [str(client), "--port", port, "--command", "pm5 bwm upgrade"],
                "verify_bundle": True,
                "guard": {
                    "source_sha": "a" * 40,
                    "manifest_sha256": hashlib.sha256(b"{}").hexdigest(),
                    "model": "pm5", "mode": "bwm", "probe_kind": "current",
                    "port": port, "usb_serial": None, "usb_generation": None,
                    "processor_uid": "00112233445566778899AABB",
                    "bootloader_mode": False, "legacy_capacity": None,
                },
            }
            device = SimpleNamespace(model="pm5", probe_kind="current",
                                     usb_serial=None, usb_generation=None,
                                     processor_uid="00112233445566778899AABB")
            with patch("pm0.updater.load_manifest", return_value=SimpleNamespace(client=client)), \
                 patch("pm0.flash.probe_device", return_value=device) as live, \
                 patch("pm0.flash.probe_bwm_status", return_value=SimpleNamespace(charge_percent=49)):
                with self.assertRaisesRegex(RuntimeError, "at least 50%"):
                    _verify_guard(spec)
                live.assert_called_once_with(client, port)
            with patch("pm0.updater.load_manifest", return_value=SimpleNamespace(client=client)), \
                 patch("pm0.flash.probe_device", return_value=replace_model(device, "rdv4")):
                with self.assertRaisesRegex(RuntimeError, "model or protocol changed"):
                    _verify_guard(spec)
            with patch("pm0.updater.load_manifest", return_value=SimpleNamespace(client=client)), \
                 patch("pm0.flash.probe_device", return_value=SimpleNamespace(
                     model="pm5", probe_kind="current", usb_serial=None,
                     usb_generation=None, processor_uid="FFEEDDCCBBAA998877665544")):
                with self.assertRaisesRegex(RuntimeError, "Processor Unique ID changed"):
                    _verify_guard(spec)


def replace_model(device, model):
    return SimpleNamespace(model=model, probe_kind=device.probe_kind,
                           usb_serial=device.usb_serial, usb_generation=device.usb_generation,
                           processor_uid=device.processor_uid)


@unittest.skipUnless(os.name == "posix", "flash supervisor uses Linux PTYs")
class DetachedFlashProcessTests(unittest.TestCase):
    def _until(self, condition, *, seconds=12):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            value = condition()
            if value:
                return value
            time.sleep(0.05)
        self.fail("Timed out waiting for the detached flash process")

    def test_flash_process_survives_its_ui_launcher_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "fake_flasher.py"
            started = root / "writing.txt"
            release = root / "release.txt"
            path_file = root / "job_path.txt"
            script.write_text(
                "import pathlib, sys, time\n"
                "started, release = map(pathlib.Path, sys.argv[1:3])\n"
                "started.write_text('writing')\n"
                "print('IMAGE_WRITE_STARTED', flush=True)\n"
                "deadline = time.monotonic() + 20\n"
                "while not release.exists() and time.monotonic() < deadline:\n"
                "    time.sleep(0.05)\n"
                "if not release.exists(): sys.exit(5)\n"
                "print('IMAGE_WRITE_FINISHED', flush=True)\n",
                encoding="utf-8",
            )
            launcher = (
                "import pathlib, sys\n"
                "from pm0.flash_process import DetachedFlashSession\n"
                "script, started, release, state, path_file = sys.argv[1:]\n"
                "job = DetachedFlashSession([sys.executable, '-u', script, started, release], "
                "cwd=pathlib.Path(script).parent, state_root=pathlib.Path(state), verify_bundle=False)\n"
                "job.start()\n"
                "pathlib.Path(path_file).write_text(str(job.path))\n"
            )
            launched = subprocess.run(
                [sys.executable, "-c", launcher, str(script), str(started),
                 str(release), str(root / "state"), str(path_file)],
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True, text=True, timeout=20, check=False,
            )
            self.assertEqual(launched.returncode, 0, launched.stderr)
            job_path = Path(path_file.read_text(encoding="utf-8"))
            try:
                self._until(started.exists)
                self.assertIn(job_path, active_flash_workers(root / "state"))
                self.assertFalse(release.exists())
            finally:
                release.write_text("finish", encoding="utf-8")
            self._until(lambda: (json.loads((job_path / "status.json").read_text())
                                .get("state") == "finished"))
            events = [json.loads(line) for line in (job_path / "events.jsonl")
                      .read_text(encoding="utf-8").splitlines()]
            output = "".join(item["text"] for item in events if item["kind"] == "output")
            self.assertIn("IMAGE_WRITE_STARTED", output)
            self.assertIn("IMAGE_WRITE_FINISHED", output)
            self.assertEqual([item["returncode"] for item in events
                              if item["kind"] == "exit"], [0])

    def test_supervisor_rejects_early_or_repeated_confirmation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "fake_prompt.py"
            release = root / "show_prompt.txt"
            script.write_text(
                "import pathlib, select, sys, time\n"
                "release = pathlib.Path(sys.argv[1])\n"
                "deadline = time.monotonic() + 15\n"
                "while not release.exists() and time.monotonic() < deadline:\n"
                "    time.sleep(0.05)\n"
                "if not release.exists(): sys.exit(5)\n"
                "print('Press ENTER to continue or CTRL-C to cancel...', flush=True)\n"
                "if not select.select([sys.stdin], [], [], 8)[0]: sys.exit(6)\n"
                "sys.stdin.readline()\n"
                "print('CONFIRMED', flush=True)\n",
                encoding="utf-8",
            )
            job = DetachedFlashSession(
                [sys.executable, "-u", str(script), str(release)], cwd=root,
                state_root=root / "state", verify_bundle=False,
            )
            job.start()
            try:
                duplicate = DetachedFlashSession(
                    [sys.executable, "-u", str(script), str(release)], cwd=root,
                    state_root=root / "state", verify_bundle=False,
                )
                with self.assertRaisesRegex(RuntimeError, "Another flash supervisor is active"):
                    duplicate.start()
                with self.assertRaisesRegex(RuntimeError, "No unanswered"):
                    job.send("\n")
                release.write_text("show", encoding="utf-8")

                def prompt_seen():
                    return any("Press ENTER to continue" in item.text for item in job.poll())

                self._until(prompt_seen)
                job.send("\n")
                with self.assertRaises((RuntimeError, OSError)):
                    job.send("\n")
                self._until(lambda: any(item.kind == "exit" for item in job.poll()))
                self._until(lambda: (json.loads((job.path / "status.json").read_text())
                                    .get("state") == "finished"))
            finally:
                job.close()

    def test_worker_rechecks_manifest_before_starting_a_flash_command(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundle = root / "bundle"
            bundle.mkdir()
            (bundle / "pm0-manifest.json").write_text("{}", encoding="utf-8")
            touched = root / "launched.txt"
            job = DetachedFlashSession(
                [sys.executable, "-c", "import pathlib,sys;pathlib.Path(sys.argv[1]).touch()",
                 str(touched)], cwd=bundle, state_root=root / "state",
            )
            job.configure_guard(
                source_sha="a" * 40, manifest_sha256=hashlib.sha256(b"different").hexdigest(),
                model="pm5", mode="fullimage", probe_kind="current",
                port="/dev/ttyACM0", usb_serial=None,
                usb_generation=None, bootloader_mode=False,
            )
            try:
                job.start()
            except RuntimeError as exc:
                # A fast failed guard can finish before start observes the
                # worker socket; a slower one reports through status/events.
                self.assertIn("could not start", str(exc))
            try:
                self._until(lambda: (json.loads((job.path / "status.json").read_text())
                                    .get("state") == "finished"))
                self.assertFalse(touched.exists())
                self.assertIn("manifest changed", (job.path / "events.jsonl").read_text(encoding="utf-8"))
            finally:
                job.close()

    def test_upstream_pty_restores_ctrl_c_despite_protected_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "wait_at_prompt.py"
            script.write_text(
                "import select, sys\n"
                "print('Press ENTER to continue or CTRL-C to cancel...', flush=True)\n"
                "if not select.select([sys.stdin], [], [], 10)[0]: sys.exit(6)\n"
                "sys.stdin.readline()\n",
                encoding="utf-8",
            )
            job = DetachedFlashSession(
                [sys.executable, "-u", str(script)], cwd=root,
                state_root=root / "state", verify_bundle=False,
            )
            job.start()
            try:
                self._until(lambda: any("Press ENTER to continue" in item.text
                                        for item in job.poll()), seconds=5)
                job.interrupt()
                result = []

                def exited():
                    result.extend(item for item in job.poll() if item.kind == "exit")
                    return bool(result)

                self._until(exited, seconds=5)
                self.assertNotEqual(result[0].returncode, 0)
                self._until(lambda: (json.loads((job.path / "status.json").read_text())
                                    .get("state") == "finished"))
            finally:
                job.close()


if __name__ == "__main__":
    unittest.main()
