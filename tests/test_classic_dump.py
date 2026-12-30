"""Classic inspector checks layout and literal bytes without card decoding."""

from pathlib import Path
import tempfile
import unittest

from pm0.classic_dump import inspect_classic_dump, inspect_classic_file


class ClassicDumpTests(unittest.TestCase):
    def test_1k_layout_and_trailers(self):
        raw = bytes(range(256)) * 4
        report = inspect_classic_dump(raw)
        self.assertEqual((report.candidate_layout, report.byte_length), ("1K", 1024))
        self.assertEqual((len(report.sectors), report.block_count), (16, 64))
        self.assertEqual([len(sector.blocks) for sector in report.sectors], [4] * 16)
        self.assertEqual(report.sectors[0].first_block, 0)
        self.assertEqual(report.sectors[15].trailer.number, 63)
        self.assertEqual(report.sectors[15].trailer.offset, 1008)
        self.assertTrue(all(sector.trailer.is_trailer for sector in report.sectors))
        self.assertEqual(report.sectors[2].blocks[1].data, raw[9 * 16:10 * 16])
        self.assertEqual(report.sectors[2].blocks[1].hex_bytes,
                         raw[9 * 16:10 * 16].hex(" ").upper())

    def test_4k_changes_sector_width_after_31(self):
        report = inspect_classic_dump(bytes(4096))
        self.assertEqual((report.candidate_layout, len(report.sectors), report.block_count),
                         ("4K", 40, 256))
        self.assertEqual([len(sector.blocks) for sector in report.sectors[:32]], [4] * 32)
        self.assertEqual([len(sector.blocks) for sector in report.sectors[32:]], [16] * 8)
        self.assertEqual(report.sectors[31].trailer.number, 127)
        self.assertEqual(report.sectors[32].first_block, 128)
        self.assertEqual(report.sectors[32].trailer.number, 143)
        self.assertEqual(report.sectors[39].first_block, 240)
        self.assertEqual(report.sectors[39].trailer.number, 255)
        self.assertEqual(report.sectors[39].trailer.offset, 4080)

    def test_ascii_preview_is_literal_and_suppressed_for_trailers(self):
        raw = bytearray(1024)
        raw[:16] = b"ABC \x00\x1f\x7f\x80!1234567"
        raw[48:64] = b"hotelpassKEY1234"
        report = inspect_classic_dump(bytes(raw))
        self.assertEqual(report.sectors[0].blocks[0].ascii_preview, "ABC ....!1234567")
        self.assertIsNone(report.sectors[0].trailer.ascii_preview)
        self.assertEqual(report.sectors[0].trailer.hex_bytes,
                         b"hotelpassKEY1234".hex(" ").upper())

    def test_non_exact_lengths_and_non_bytes_are_rejected(self):
        for length in (0, 320, 1023, 1025, 2048, 4095, 4097):
            with self.subTest(length=length), self.assertRaises(ValueError):
                inspect_classic_dump(bytes(length))
        with self.assertRaises(TypeError):
            inspect_classic_dump(bytearray(1024))

    def test_file_reader_is_bounded_and_never_writes_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "saves"
            directory.mkdir()
            source = directory / "card.bin"
            raw = bytes(range(256)) * 4
            source.write_bytes(raw)
            report = inspect_classic_file(source, allowed_directories=(directory,))
            self.assertEqual(report.sectors[0].blocks[0].data, raw[:16])
            self.assertEqual(source.read_bytes(), raw)
            self.assertEqual(sorted(path.name for path in directory.iterdir()), ["card.bin"])

            source.write_bytes(bytes(4097))
            with self.assertRaises(ValueError):
                inspect_classic_file(source, allowed_directories=(directory,))
            source.rename(directory / "card.json")
            with self.assertRaises(ValueError):
                inspect_classic_file(directory / "card.json", allowed_directories=(directory,))
            with self.assertRaises(ValueError):
                inspect_classic_file(directory / "card.json", allowed_directories=())

    def test_file_reader_rejects_symlink_and_parent_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "saves"
            directory.mkdir()
            source = directory / "card.bin"
            source.write_bytes(bytes(1024))
            with self.assertRaises(ValueError):
                inspect_classic_file(directory / ".." / "saves" / "card.bin",
                                     allowed_directories=(directory,))
            linked = directory / "linked.bin"
            try:
                linked.symlink_to(source)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks unavailable on this host")
            with self.assertRaises(ValueError):
                inspect_classic_file(linked, allowed_directories=(directory,))
            other = root / "other.bin"
            other.write_bytes(bytes(1024))
            with self.assertRaises(ValueError):
                inspect_classic_file(other, allowed_directories=(directory,))


if __name__ == "__main__":
    unittest.main()
