"""Check the narrow upstream CUDA lookup adaptation."""

from pathlib import Path
import hashlib
import sys
import tempfile
import types
import unittest
from unittest import mock

from PIL import Image

from patches import apply_scripts
from patches.apply_scripts import (GRAPH_SCRIPT, PM3_HEADER, PM3_INTERFACE, SCRIPT, THEREMIN_SCRIPT,
                                   _THEREMIN_EXIT, _THEREMIN_MAIN, _THEREMIN_RUN, apply)
from patches.pm0_script_graphics import show_saved_image
from pm0.graphics import decode_frame


class ScriptAdaptationTests(unittest.TestCase):
    @staticmethod
    def _script_fixtures(root: Path) -> Path:
        header = root / PM3_HEADER
        header.parent.mkdir(parents=True, exist_ok=True)
        header.write_text("int pm3_console_stream();\n", encoding="utf-8")
        path = root / GRAPH_SCRIPT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('    img = Image.open(output_path)\n    img.show()\n', encoding="utf-8")
        theremin = root / THEREMIN_SCRIPT
        theremin.write_text('import subprocess\npm3_client = "pm3"\n'
                            'pm3_tune_cmd = "hf tune --value"\n\n' + _THEREMIN_RUN
                            + '\n\nclass foo:\n' + _THEREMIN_EXIT
                            + '\n    def callback(self, line):\n        pass\n\n\n' + _THEREMIN_MAIN,
                            encoding="utf-8")
        return path

    def test_cuda_is_resolved_only_if_selected(self):
        with tempfile.TemporaryDirectory() as temp:
            graph = self._script_fixtures(Path(temp))
            path = Path(temp) / SCRIPT
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "# Copyright original author\n"
                "from pm3_resources import find_tool\n"
                "tools = {\n"
                "    \"mfulc_des_brute\": find_tool(\"mfulc_des_brute\"),\n"
                "    \"mfulc_des_brute_cuda\": find_tool(\"mfulc_des_brute_cuda\"),\n"
                "}\n"
                "brute_tool = tools[\"mfulc_des_brute_cuda\"] if use_cuda else tools[\"mfulc_des_brute\"]\n",
                encoding="utf-8",
            )
            self.assertEqual(apply(Path(temp)), path)
            adapted = path.read_text(encoding="utf-8")
            self.assertIn("# Copyright original author", adapted)
            self.assertNotIn("tools = {", adapted)
            self.assertIn('find_tool("mfulc_des_brute_cuda" if use_cuda else "mfulc_des_brute")', adapted)
            self.assertIn('show_saved_image(output_path, "PM5 battery graph")',
                          graph.read_text(encoding="utf-8"))
            self.assertIn('        img.show()', graph.read_text(encoding="utf-8"))
            theremin = (Path(temp) / THEREMIN_SCRIPT).read_text(encoding="utf-8")
            self.assertIn('device.console_stream(pm3_tune_cmd, on_output)', theremin)
            self.assertNotIn('subprocess.Popen', theremin)

    def test_changed_upstream_source_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            self._script_fixtures(Path(temp))
            path = Path(temp) / SCRIPT
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("new upstream implementation\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "changed"):
                apply(Path(temp))

    def test_changed_graph_source_fails_before_modifying_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            recovery = root / SCRIPT
            recovery.parent.mkdir(parents=True)
            recovery.write_text('tools = {\n    "mfulc_des_brute": find_tool("mfulc_des_brute"),\n'
                                '    "mfulc_des_brute_cuda": find_tool("mfulc_des_brute_cuda"),\n}\n'
                                'brute_tool = tools["mfulc_des_brute_cuda"] if use_cuda else tools["mfulc_des_brute"]\n',
                                encoding="utf-8")
            original = recovery.read_bytes()
            self._script_fixtures(root)
            graph = root / GRAPH_SCRIPT
            graph.write_text('new upstream display\n', encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "battery graph display changed"):
                apply(root)
            self.assertEqual(recovery.read_bytes(), original)

    def test_theremin_uses_current_embedded_device_and_streams_value_samples(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._script_fixtures(root)
            recovery = root / SCRIPT
            recovery.write_text('tools = {\n    "mfulc_des_brute": find_tool("mfulc_des_brute"),\n'
                                '    "mfulc_des_brute_cuda": find_tool("mfulc_des_brute_cuda"),\n}\n'
                                'brute_tool = tools["mfulc_des_brute_cuda"] if use_cuda else tools["mfulc_des_brute"]\n',
                                encoding="utf-8")
            apply(root)
            module = types.ModuleType("adapted_theremin")
            exec((root / THEREMIN_SCRIPT).read_text(encoding="utf-8"), module.__dict__)
            samples = []
            commands = []

            class CurrentDevice:
                def console_stream(self, command, callback):
                    commands.append(command)
                    callback("\r[=] 1200 mV /  1 V /  6 Vmax\r")
                    return 0

            embedded = types.ModuleType("pm3")
            embedded.pm3 = CurrentDevice
            with mock.patch.dict(sys.modules, {"pm3": embedded}):
                self.assertEqual(module.run_pm3_cmd(samples.append), 0)
            self.assertEqual(commands, ["hf tune --value"])
            self.assertEqual(samples, ["[=] 1200 mV /  1 V /  6 Vmax"])

    def test_changed_theremin_source_fails_before_modifying_other_scripts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            graph = self._script_fixtures(root)
            recovery = root / SCRIPT
            recovery.write_text('tools = {\n    "mfulc_des_brute": find_tool("mfulc_des_brute"),\n'
                                '    "mfulc_des_brute_cuda": find_tool("mfulc_des_brute_cuda"),\n}\n'
                                'brute_tool = tools["mfulc_des_brute_cuda"] if use_cuda else tools["mfulc_des_brute"]\n',
                                encoding="utf-8")
            original_recovery, original_graph = recovery.read_bytes(), graph.read_bytes()
            (root / THEREMIN_SCRIPT).write_text('different upstream client path\n', encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "theremin client launch changed"):
                apply(root)
            self.assertEqual(recovery.read_bytes(), original_recovery)
            self.assertEqual(graph.read_bytes(), original_graph)

    def test_reviewed_stable_keeps_upstream_theremin(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            graph = self._script_fixtures(root)
            recovery = root / SCRIPT
            recovery.write_text('tools = {\n    "mfulc_des_brute": find_tool("mfulc_des_brute"),\n'
                                '    "mfulc_des_brute_cuda": find_tool("mfulc_des_brute_cuda"),\n}\n'
                                'brute_tool = tools["mfulc_des_brute_cuda"] if use_cuda else tools["mfulc_des_brute"]\n',
                                encoding="utf-8")
            header = root / PM3_HEADER
            header.write_text("int pm3_console();\n", encoding="utf-8")
            interface = root / PM3_INTERFACE
            interface.parent.mkdir(parents=True, exist_ok=True)
            interface.write_text("int console();\n", encoding="utf-8")
            theremin = root / THEREMIN_SCRIPT
            original = theremin.read_bytes()
            with mock.patch.object(apply_scripts, "STABLE_PM3_HEADER_SHA256",
                                   hashlib.sha256(header.read_bytes()).hexdigest()), \
                 mock.patch.object(apply_scripts, "STABLE_PM3_INTERFACE_SHA256",
                                   hashlib.sha256(interface.read_bytes()).hexdigest()), \
                 mock.patch.object(apply_scripts, "STABLE_THEREMIN_SHA256",
                                   hashlib.sha256(original).hexdigest()):
                apply(root)
            self.assertEqual(theremin.read_bytes(), original)
            self.assertIn('subprocess.Popen', theremin.read_text(encoding="utf-8"))
            self.assertNotIn('tools = {', recovery.read_text(encoding="utf-8"))
            self.assertIn('show_saved_image', graph.read_text(encoding="utf-8"))

    def test_theremin_audio_closes_once_on_normal_and_interrupted_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._script_fixtures(root)
            recovery = root / SCRIPT
            recovery.write_text('tools = {\n    "mfulc_des_brute": find_tool("mfulc_des_brute"),\n'
                                '    "mfulc_des_brute_cuda": find_tool("mfulc_des_brute_cuda"),\n}\n'
                                'brute_tool = tools["mfulc_des_brute_cuda"] if use_cuda else tools["mfulc_des_brute"]\n',
                                encoding="utf-8")
            apply(root)
            module = types.ModuleType("adapted_theremin")
            exec((root / THEREMIN_SCRIPT).read_text(encoding="utf-8"), module.__dict__)
            audio_class = module.foo

            def make_audio():
                audio = object.__new__(audio_class)
                audio.stream = mock.Mock()
                audio.p = mock.Mock()
                return audio

            normal = make_audio()
            module.foo = lambda: normal
            module.run_pm3_cmd = lambda callback: None
            module.main()
            normal.stream.stop_stream.assert_called_once_with()
            normal.stream.close.assert_called_once_with()
            normal.p.terminate.assert_called_once_with()

            interrupted = make_audio()
            module.foo = lambda: interrupted

            def interrupt(_callback):
                interrupted.__exit__()  # same cleanup path used by the signal handler
                raise KeyboardInterrupt

            module.run_pm3_cmd = interrupt
            with self.assertRaises(KeyboardInterrupt):
                module.main()
            interrupted.stream.stop_stream.assert_called_once_with()
            interrupted.stream.close.assert_called_once_with()
            interrupted.p.terminate.assert_called_once_with()

    def test_battery_graph_preview_uses_pm0_picture_protocol(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "battery.png"
            Image.new("RGB", (2, 2), "green").save(path)
            with mock.patch.dict("os.environ", {}, clear=True):
                self.assertFalse(show_saved_image(path, "PM5 battery graph"))
            with mock.patch.dict("os.environ", {"PM0_GRAPH_SOCKET": "pm0-test.sock"}, clear=True), \
                 mock.patch("patches.pm0_script_graphics.socket.AF_UNIX", 1, create=True), \
                 mock.patch("patches.pm0_script_graphics.socket.socket") as factory:
                self.assertTrue(show_saved_image(path, "PM5 battery graph"))
            connection = factory.return_value.__enter__.return_value
            self.assertEqual(connection.connect.call_args.args, ("pm0-test.sock",))
            frame = connection.sendall.call_args.args[0]
            self.assertEqual(len(frame) - 10, int.from_bytes(frame[6:10], "little"))
            self.assertEqual(frame[:6], b"PM0G\x01\x02")
            event = decode_frame(frame[5], frame[10:])
            self.assertEqual(event.picture.title, "PM5 battery graph")
            self.assertEqual(event.picture.image().size, (2, 2))


if __name__ == "__main__":
    unittest.main()
