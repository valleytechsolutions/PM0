"""The upstream Lua modules must be present in a new pinned PM0 bundle."""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from pm0.updater import BundleError, GENERATED_LUA_MODULES, _generate_lua_modules


class GeneratedLuaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.stage = Path(self.temp.name)
        (self.stage / "client/luascripts").mkdir(parents=True)
        for _, generator, input_file in GENERATED_LUA_MODULES:
            for name in (generator, input_file):
                path = self.stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(name + "\n", encoding="utf-8")

    @staticmethod
    def run_fake(argv, **kwargs):
        if argv[0] == "awk":
            output = b"return { CMD_TEST = 1 }\n" + b"-- pinned source output\n" * 8
            return subprocess.CompletedProcess(argv, 0, output, b"")
        return subprocess.CompletedProcess(argv, 0, "PM0_GENERATED_LUA_OK\n", "")

    def test_generates_both_modules_and_records_input_hashes(self):
        with patch("pm0.updater.shutil.which", return_value="/usr/bin/awk"), \
             patch("pm0.updater.subprocess.run", side_effect=self.run_fake) as run:
            recorded = _generate_lua_modules(self.stage)
        self.assertEqual(set(recorded), {item[0] for item in GENERATED_LUA_MODULES})
        self.assertEqual(run.call_count, 3)
        self.assertFalse((self.stage / "client/luascripts/pm0_ci_generated_lua.lua").exists())
        for target, generator, input_file in GENERATED_LUA_MODULES:
            with self.subTest(target=target):
                self.assertTrue((self.stage / target).is_file())
                self.assertEqual(recorded[target]["generator"], generator)
                self.assertEqual(recorded[target]["input"], input_file)
                self.assertEqual(len(recorded[target]["sha256"]), 64)

    def test_missing_pinned_input_and_existing_output_fail_closed(self):
        target, generator, input_file = GENERATED_LUA_MODULES[0]
        (self.stage / input_file).unlink()
        with patch("pm0.updater.shutil.which", return_value="/usr/bin/awk"):
            with self.assertRaisesRegex(BundleError, "Pinned Lua generator or input is missing"):
                _generate_lua_modules(self.stage)
        (self.stage / input_file).write_text("pinned\n", encoding="utf-8")
        output = self.stage / target
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("upstream output\n", encoding="utf-8")
        with patch("pm0.updater.shutil.which", return_value="/usr/bin/awk"):
            with self.assertRaisesRegex(BundleError, "Upstream now supplies"):
                _generate_lua_modules(self.stage)

    def test_client_smoke_must_prove_modules_load(self):
        def smoke_fails(argv, **kwargs):
            result = self.run_fake(argv, **kwargs)
            if argv[0] != "awk":
                return subprocess.CompletedProcess(argv, 0, "module not found\n", "")
            return result

        with patch("pm0.updater.shutil.which", return_value="/usr/bin/awk"), \
             patch("pm0.updater.subprocess.run", side_effect=smoke_fails):
            with self.assertRaisesRegex(BundleError, "did not load"):
                _generate_lua_modules(self.stage)
        self.assertFalse((self.stage / "client/luascripts/pm0_ci_generated_lua.lua").exists())

    def test_client_smoke_rejects_error_even_after_success_marker(self):
        def smoke_errors(argv, **kwargs):
            if argv[0] == "awk":
                return self.run_fake(argv, **kwargs)
            return subprocess.CompletedProcess(
                argv, 0, "PM0_GENERATED_LUA_OK\n", "[-] error - Lua module failed\n")

        with patch("pm0.updater.shutil.which", return_value="/usr/bin/awk"), \
             patch("pm0.updater.subprocess.run", side_effect=smoke_errors):
            with self.assertRaisesRegex(BundleError, "did not load"):
                _generate_lua_modules(self.stage)


if __name__ == "__main__":
    unittest.main()
