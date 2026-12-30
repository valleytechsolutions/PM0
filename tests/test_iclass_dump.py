"""The offline iCLASS viewer shows only bounded raw blocks."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from pm0.iclass_dump import (
    IclassDump,
    MAX_DUMP_BYTES,
    inspect_iclass_dump,
    inspect_iclass_file,
)


class IclassDumpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder = self.root / "dumps"
        self.folder.mkdir()

    def test_raw_blocks_retain_exact_bytes_without_credential_guess(self):
        # Header blocks 0–2 are enough for a non-secure raw dump candidate.
        raw = bytes.fromhex("01 02 03 04 05 06 07 08"
                            " 18 FF FF FF 7F 1F FF 3C"
                            " 00 11 22 33 44 55 66 77")
        dump = inspect_iclass_dump(raw)
        self.assertIsInstance(dump, IclassDump)
        self.assertEqual((dump.byte_length, dump.block_count), (24, 3))
        self.assertEqual([(block.number, block.offset) for block in dump.blocks],
                         [(0, 0), (1, 8), (2, 16)])
        self.assertEqual(dump.blocks[2].hex_bytes, "00 11 22 33 44 55 66 77")
        self.assertEqual(b"".join(block.data for block in dump.blocks), raw)
        self.assertFalse(hasattr(dump, "credential"))

    def test_maximum_and_non_aligned_or_oversized_input(self):
        dump = inspect_iclass_dump(bytes(range(256)) * 8)
        self.assertEqual((dump.byte_length, dump.block_count), (MAX_DUMP_BYTES, 256))
        for raw in (b"", bytes(16), bytes(25), bytes(MAX_DUMP_BYTES + 8)):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                inspect_iclass_dump(raw)
        with self.assertRaises(TypeError):
            inspect_iclass_dump(bytearray(24))

    def test_direct_bin_in_allowed_folder_only(self):
        source = self.folder / "hf-iclass-test-dump.bin"
        raw = bytes(range(48))
        source.write_bytes(raw)
        dump = inspect_iclass_file(source, allowed_directories=(self.folder,))
        self.assertEqual(dump.block_count, 6)
        self.assertEqual(b"".join(block.data for block in dump.blocks), raw)
        self.assertEqual(source.read_bytes(), raw)

        with self.assertRaisesRegex(ValueError, "known save folder"):
            inspect_iclass_file(source, allowed_directories=(self.root,))
        other = self.folder / "dump.json"
        other.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "raw .bin"):
            inspect_iclass_file(other, allowed_directories=(self.folder,))

    def test_rejects_symlink_and_oversized_file(self):
        outside = self.root / "outside.bin"
        outside.write_bytes(bytes(48))
        link = self.folder / "linked.bin"
        try:
            link.symlink_to(outside)
        except OSError:
            pass  # Windows may not allow symlink creation for this user.
        else:
            with self.assertRaisesRegex(ValueError, "symbolic link"):
                inspect_iclass_file(link, allowed_directories=(self.folder,))

        large = self.folder / "large.bin"
        large.write_bytes(bytes(MAX_DUMP_BYTES + 8))
        with self.assertRaisesRegex(ValueError, "candidate"):
            inspect_iclass_file(large, allowed_directories=(self.folder,))


if __name__ == "__main__":
    unittest.main()
