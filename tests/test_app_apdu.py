"""The APDU explorer delegates one selected command to the live RRG client."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import ImageDraw

from pm0.app import App, MENU
from pm0.apdu_templates import APDU_TEMPLATES
from pm0.backend import Connection
from pm0.keys import Key
from pm0.terminal import TerminalEvent, TerminalScreen


class AppApduTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.app = App(discover=lambda: [], client=False,
                       config=root / "connections.json",
                       theme_file=root / "settings.json",
                       workspace=root / "workspace")
        self.addCleanup(self.app.close)
        self.device = Connection("Proxmark USB", "/dev/ttyACM0", "usb")
        self.app.active = self.device
        self.app.client = root / "proxmark3"
        self.app.terminal = Mock(alive=True)
        self.app.terminal.poll.return_value = []
        self.app.terminal_port = self.device.port
        self.app.terminal_screen = TerminalScreen(cols=50, rows=8)
        self.app.terminal_screen.feed("pm3 -->")
        self.app.catalog = Mock()
        self.app.catalog.get.return_value = object()

    def open_entry(self):
        self.app.menu_index = MENU.index("APDU explorer")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "apdu")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "entry_apdu")

    def test_single_apdu_selects_card_and_displays_upstream_reply(self):
        self.open_entry()
        self.app.entry = "00 A4 04 00 00"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "apdu_result")
        self.app.terminal.send_line.assert_called_once_with(
            "hf 14a apdu --select -d 00A4040000")
        output = "[+] >>> 00 A4 04 00 00\r\n[+] <<< 90 00 | ..\r\n[+] <<< status: 90 00 - Success\r\npm3 -->"
        self.app.terminal.poll.return_value = [TerminalEvent("output", output)]
        self.assertTrue(self.app.tick())
        self.assertIn("<<< 90 00", self.app.field_session.snapshot().raw_text)
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw_text:
            self.app.render()
        visible = [call.args[2] for call in draw_text.call_args_list if isinstance(call.args[2], str)]
        self.assertTrue(any("9000" in item for item in visible))
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "console")
        self.assertIsNone(self.app.field_session)

    def test_invalid_hex_and_busy_client_do_not_send(self):
        self.open_entry()
        self.app.entry = "00A404000"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Check APDU input")
        self.app.terminal.send_line.assert_not_called()
        self.app.terminal_screen = TerminalScreen(cols=50, rows=8)
        self.app._run_apdu("00A4040000")
        self.assertEqual(self.app.output_title, "Client busy")
        self.app.terminal.send_line.assert_not_called()

    def test_stale_prompt_after_prior_send_does_not_admit_apdu(self):
        self.app._run_command("hw version")
        self.assertTrue(self.app._terminal_pending_command)
        self.assertTrue(any("pm3 -->" in line for line in self.app.terminal_screen.lines()))
        self.app._run_apdu("00A4040000")
        self.assertEqual(self.app.output_title, "Client busy")
        self.app.terminal.send_line.assert_called_once_with("hw version")

        # A delayed copy of the old prompt alone cannot mark the command done.
        self.app.terminal.poll.return_value = [TerminalEvent("output", "pm3 -->")]
        self.app.tick()
        self.assertTrue(self.app._terminal_pending_command)
        self.app.terminal.poll.return_value = [TerminalEvent("output", "\r\n[+] unrelated\r\npm3 -->")]
        self.app.tick()
        self.assertTrue(self.app._terminal_pending_command)
        self.app.terminal.poll.return_value = [TerminalEvent(
            "output", "pm3 --> hw version\r\n[+] ready\r\npm3 -->")]
        self.app.tick()
        self.assertFalse(self.app._terminal_pending_command)
        self.app._run_apdu("00A4040000")
        self.assertEqual(self.app.screen, "apdu_result")
        self.assertEqual(self.app.terminal.send_line.call_count, 2)

    def test_long_prior_output_still_releases_guard_at_fresh_prompt(self):
        self.app._run_command("hw version")
        self.app.terminal.poll.return_value = [TerminalEvent(
            "output", "pm3 --> hw version\r\n[+] " + "x" * 9000 + "\r\npm3 -->")]
        self.app.tick()
        self.assertFalse(self.app._terminal_pending_command)
        self.app._run_apdu("00A4040000")
        self.assertEqual(self.app.screen, "apdu_result")
        self.assertEqual(self.app.terminal.send_line.call_count, 2)

    def test_console_enter_invalidates_old_prompt_until_new_output(self):
        self.app._screen("console")
        self.app.handle(Key("ENTER"))
        self.assertTrue(self.app._terminal_pending_command)
        self.assertFalse(self.app._terminal_at_prompt())
        self.app.terminal.send.assert_called_once_with("\r")

    def test_offline_mode_blocks_apdu_without_starting_client(self):
        self.app.active = None
        self.open_entry()
        self.app.entry = "00A4040000"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Select a Proxmark")
        self.app.terminal.send_line.assert_not_called()

    def test_selected_client_catalog_must_list_apdu(self):
        self.app.catalog.get.return_value = None
        self.app._run_apdu("00A4040000")
        self.assertEqual(self.app.output_title, "Unavailable command")
        self.app.catalog.get.assert_called_once_with("hf 14a apdu")
        self.app.terminal.send_line.assert_not_called()

    def test_example_picker_prefills_but_never_sends_until_confirmed(self):
        self.app.menu_index = MENU.index("APDU explorer")
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("T", "t"))
        self.assertEqual(self.app.screen, "apdu_templates")
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.apdu_template_index, 5)
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "apdu_template_detail")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "entry_apdu")
        self.assertEqual(self.app.entry, APDU_TEMPLATES[5].apdu_hex)
        self.app.terminal.send_line.assert_not_called()
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "apdu")

    def test_result_enter_returns_to_explorer_without_sending_again(self):
        self.open_entry()
        self.app.entry = "00A4040000"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "apdu_result")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "apdu")
        self.app.terminal.send_line.assert_called_once()


if __name__ == "__main__":
    unittest.main()
