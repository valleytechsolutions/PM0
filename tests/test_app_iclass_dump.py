"""The Saved cards iCLASS view only reads bounded raw file blocks."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import ImageDraw

from pm0.app import App, MENU
from pm0.keys import Key


class AppIclassDumpTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / "PM0"
        self.dumps = self.workspace / "dumps"
        self.dumps.mkdir(parents=True)
        self.app = App(discover=lambda: [], client=False,
                       workspace=self.workspace,
                       config=self.root / "connections.json",
                       theme_file=self.root / "theme.json")
        self.addCleanup(self.app.close)
        self.app._saved_file_dirs = lambda: (self.dumps,)

    def open_saved_detail(self):
        self.app.menu_index = MENU.index("Saved cards")
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("DOWN"))
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "saved_file_detail")

    def visible_text(self):
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw_text:
            self.app.render()
        return [call.args[2] for call in draw_text.call_args_list
                if len(call.args) > 2 and isinstance(call.args[2], str)]

    def test_raw_blocks_page_and_show_exact_bytes_offline(self):
        source = self.dumps / "candidate.bin"
        raw = bytes(range(48))
        source.write_bytes(raw)
        self.open_saved_detail()
        self.assertIn("I Classic  B iCLASS  X export", self.visible_text())

        self.app.handle(Key("B", "b"))
        self.assertEqual(self.app.screen, "iclass_blocks")
        self.assertEqual(self.app.iclass_dump.block_count, 6)
        self.assertIn("iCLASS raw candidate", self.visible_text())
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.iclass_block_index, 5)
        self.app.handle(Key("LEFT"))
        self.assertEqual(self.app.iclass_block_index, 0)
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "iclass_block")
        text = self.visible_text()
        self.assertIn("00 01 02 03 04 05 06 07", text)
        self.assertIn("No credential interpretation", text)
        self.app.handle(Key("DOWN"))
        self.assertEqual(self.app.iclass_block_index, 1)
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.iclass_block_index, 5)
        self.app.handle(Key("DOWN"))
        self.assertEqual(self.app.iclass_block_index, 5)
        self.assertIn("28 29 2A 2B 2C 2D 2E 2F", self.visible_text())
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "iclass_blocks")
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "saved_file_detail")
        self.assertIsNone(self.app.iclass_dump)
        self.assertEqual(source.read_bytes(), raw)
        self.assertIsNone(self.app.terminal)

    def test_bad_candidate_reports_error_without_device_use(self):
        source = self.dumps / "invalid.bin"
        source.write_bytes(bytes(25))
        self.open_saved_detail()
        self.app.handle(Key("B", "b"))
        self.assertEqual(self.app.screen, "output")
        self.assertEqual(self.app.output_title, "Inspect unavailable")
        self.assertIsNone(self.app.iclass_dump)
        self.assertEqual(source.read_bytes(), bytes(25))
        self.assertIsNone(self.app.terminal)


if __name__ == "__main__":
    unittest.main()
