"""Offline Saved cards UI views raw Classic layouts without device commands."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import ImageDraw

from pm0.app import App, MENU
from pm0.keys import Key


class AppClassicDumpTests(unittest.TestCase):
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

    @staticmethod
    def visible_text(app):
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw_text:
            app.render()
        return [call.args[2] for call in draw_text.call_args_list
                if len(call.args) > 2 and isinstance(call.args[2], str)]

    def test_viewer_reads_exact_1k_dump_and_pages_sectors_offline(self):
        source = self.dumps / "capture.bin"
        raw = b"ABC\x00EFGHabcdefgh" + bytes(1024 - 16)
        source.write_bytes(raw)
        self.open_saved_detail()
        self.app.handle(Key("I", "i"))
        self.assertEqual(self.app.screen, "classic_sectors")
        self.assertEqual(self.app.classic_dump.candidate_layout, "1K")
        self.assertIn("Classic 1K candidate", self.visible_text(self.app))

        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.classic_sector_index, 5)
        self.app.handle(Key("LEFT"))
        self.assertEqual(self.app.classic_sector_index, 0)
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "classic_block")
        text = self.visible_text(self.app)
        self.assertTrue(any("ASCII: ABC.EFGHabcdefgh" in line for line in text))
        self.assertTrue(any("41 42 43 00" in line for line in text))
        self.app.handle(Key("DOWN"))
        self.assertEqual(self.app.classic_block_index, 1)
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.classic_sector_index, 1)
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "classic_sectors")
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "saved_file_detail")
        self.assertIsNone(self.app.classic_dump)
        self.assertEqual(source.read_bytes(), raw)
        self.assertFalse((self.workspace / "exports").exists())

    def test_4k_trailer_hides_ascii_and_block_navigation_crosses_sector(self):
        source = self.dumps / "large.bin"
        raw = bytearray(4096)
        raw[48:64] = b"secretKEY1234567"
        source.write_bytes(raw)
        self.open_saved_detail()
        self.app.handle(Key("I", "i"))
        self.assertEqual(len(self.app.classic_dump.sectors), 40)
        self.app.classic_sector_index = 0
        self.app.handle(Key("ENTER"))
        for _ in range(3):
            self.app.handle(Key("DOWN"))
        self.assertEqual(self.app.classic_block_index, 3)
        text = self.visible_text(self.app)
        self.assertIn("ASCII hidden for trailer", text)
        self.assertFalse(any("ASCII: secret" in line for line in text))
        self.app.handle(Key("DOWN"))
        self.assertEqual((self.app.classic_sector_index, self.app.classic_block_index), (1, 0))
        self.app.classic_sector_index = 32
        self.app.classic_block_index = 15
        self.app.handle(Key("RIGHT"))
        self.assertEqual((self.app.classic_sector_index, self.app.classic_block_index), (33, 15))
        self.assertEqual(source.read_bytes(), bytes(raw))

    def test_non_classic_file_is_rejected_without_writing_or_device_use(self):
        source = self.dumps / "short.bin"
        source.write_bytes(bytes(1025))
        self.open_saved_detail()
        self.app.handle(Key("I", "i"))
        self.assertEqual(self.app.screen, "output")
        self.assertEqual(self.app.output_title, "Inspect unavailable")
        self.assertIsNone(self.app.classic_dump)
        self.assertEqual(source.read_bytes(), bytes(1025))
        self.assertIsNone(self.app.terminal)


if __name__ == "__main__":
    unittest.main()
