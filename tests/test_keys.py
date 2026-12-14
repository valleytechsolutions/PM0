"""Built-in keyboard control sequences used by the upstream terminal."""

import unittest
from unittest.mock import patch

from pm0.keys import EvdevInput, find_keyboards


class KeyTests(unittest.TestCase):
    def test_launcher_keyboard_override_precedes_scan_and_deduplicates_symlink(self):
        devices = ("H: Handlers=sysrq kbd event3\nB: KEY=40010000\n\n"
                   "H: Handlers=sysrq kbd event9\nB: KEY=40010000\n")
        builtin = "/dev/input/by-path/cardputer-keyboard"
        external = "/dev/input/event9"

        def realpath(path):
            return "/dev/input/event3" if path == builtin else path

        with patch("pm0.keys.Path.read_text", return_value=devices), \
             patch("pm0.keys.os.path.realpath", side_effect=realpath):
            with patch.dict("pm0.keys.os.environ", {
                "LV_LINUX_KEYBOARD_DEVICE": builtin,
                "APPLAUNCH_LINUX_KEYBOARD_DEVICE": "/dev/input/ignored",
            }, clear=True):
                self.assertEqual(find_keyboards(), [builtin, "/dev/input/ignored", external])
            with patch.dict("pm0.keys.os.environ", {
                "LV_LINUX_KEYBOARD_DEVICE": builtin,
                "APPLAUNCH_LINUX_KEYBOARD_DEVICE": "/dev/input/event3",
            }, clear=True):
                self.assertEqual(find_keyboards(), [builtin, external])
            with patch.dict("pm0.keys.os.environ", {
                "APPLAUNCH_LINUX_KEYBOARD_DEVICE": builtin,
            }, clear=True):
                self.assertEqual(find_keyboards(), [builtin, external])

    def test_ctrl_left_bracket_produces_terminal_escape(self):
        keyboard = object.__new__(EvdevInput)
        keyboard.shift = False
        keyboard.ctrl = True
        keyboard.caps = False
        keyboard.symbols = {74: "["}
        self.assertEqual(keyboard.translate(74, 1, built_in=True).name, "CTRL_ESCAPE")
        self.assertEqual(keyboard.translate(26, 1, built_in=False).name, "CTRL_ESCAPE")


if __name__ == "__main__":
    unittest.main()
