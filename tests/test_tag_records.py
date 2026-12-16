"""LF records keep decoder evidence and verify by a separate explicit read."""

from pathlib import Path
import json
import os
import stat
import tempfile
import unittest

from pm0.tag_records import (
    TagNotebook, clone_command, compare_readback, readback_command, simulation_command,
)


EM_LINE = "[+] EM 410x ID 0F0368568B\n"
HID_RAW = "000000000000002006EC0C86"
HID_SEARCH = f"[=] raw: {HID_RAW}\n[+] Valid HID Prox ID found!\n"
INDALA_LINE = "[+] Indala (len 64)  Raw: a0000000a0002021\n"
HF_UID = "04221DCAA36581"
HF_READER_LINE = "[+]  UID: 04 22 1D CA A3 65 81\n"
HF_INFO_LINE = "[+]  UID: 04 22 1D CA A3 65 81 ( random )\n"


class TagNotebookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "tags" / "records.json"
        self.notebook = TagNotebook(self.path, workspace_root=self.root)

    def test_streaming_ansi_em_id_and_duplicate_count(self):
        self.assertFalse(self.notebook.observe("lf search", "[+] EM 410x ID \x1b[32m0F03"))
        self.assertTrue(self.notebook.observe("lf search", "68568B\x1b[0m\n"))
        self.assertEqual(len(self.notebook.records), 1)
        record = self.notebook.records[0]
        self.assertEqual((record.protocol, record.identifier, record.raw),
                         ("EM410X", "0F0368568B", "0F0368568B"))
        self.assertIn("\x1b[32m", record.raw_output)
        self.assertTrue(self.notebook.observe("lf search", EM_LINE))
        self.assertEqual(self.notebook.records[0].count, 2)
        self.assertEqual(clone_command(record), "lf em 410x clone --id 0F0368568B")
        self.assertEqual(simulation_command(record), "lf em 410x sim --id 0F0368568B")

    def test_hid_search_requires_valid_marker_after_raw(self):
        self.assertFalse(self.notebook.observe("lf search", f"[=] raw: {HID_RAW}\n"))
        self.assertEqual(self.notebook.records, ())
        self.assertTrue(self.notebook.observe("lf search", "[+] Valid HID Prox ID found!\n"))
        record = self.notebook.records[0]
        self.assertEqual((record.protocol, record.identifier), ("HID", HID_RAW))
        self.assertIn("raw:", record.raw_output)
        self.assertIn("Valid HID Prox ID found!", record.raw_output)
        self.assertEqual(clone_command(record), "lf hid clone -r " + HID_RAW)
        self.assertEqual(simulation_command(record), "lf hid sim -r " + HID_RAW)

        second = TagNotebook(self.root / "other.json", workspace_root=self.root)
        self.assertTrue(second.observe("lf hid watch", f"[+] raw: {HID_RAW}\n"))
        self.assertEqual(second.records[0].protocol, "HID")

        stale = TagNotebook(self.root / "stale.json", workspace_root=self.root)
        stale.observe("lf search", f"[=] raw: {HID_RAW}\n")
        stale.observe("lf search", "[usb] pm3 --> lf search\n")
        self.assertFalse(stale.observe("lf search", "[+] Valid HID Prox ID found!\n"))
        self.assertEqual(stale.records, ())

    def test_repeated_command_starts_with_fresh_decoder_context(self):
        self.notebook.observe("lf search", f"[=] raw: {HID_RAW}\n")
        self.notebook.begin_command("lf search")
        self.assertFalse(self.notebook.observe("lf search", "[+] Valid HID Prox ID found!\n"))
        self.assertEqual(self.notebook.records, ())

    def test_indala_and_command_echo_rejection(self):
        self.assertFalse(self.notebook.observe("lf indala clone -r a0000000a0002021", INDALA_LINE))
        self.assertFalse(self.notebook.observe("lf search --help", INDALA_LINE))
        self.assertTrue(self.notebook.observe("lf search", INDALA_LINE))
        record = self.notebook.records[0]
        self.assertEqual((record.protocol, record.identifier), ("INDALA", "A0000000A0002021"))
        self.assertEqual(clone_command(record), "lf indala clone -r A0000000A0002021")
        self.assertEqual(simulation_command(record), "lf indala sim --raw A0000000A0002021")

        short = TagNotebook(self.root / "short.json", workspace_root=self.root)
        self.assertTrue(short.observe("lf indala reader",
                                      "[+] Indala (len 64) Raw: 1a0002021\n"))
        self.assertEqual(short.records[0].raw, "00000001A0002021")
        self.assertEqual(clone_command(short.records[0]),
                         "lf indala clone -r 00000001A0002021")
        long_raw = "1" + "0" * 48
        self.assertTrue(short.observe("lf indala reader",
                                      f"[+] Indala (len 224) Raw: {long_raw}\n"))
        self.assertEqual(short.records[1].raw, long_raw.zfill(56))
        self.assertFalse(short.observe("lf indala reader",
                                       "[+] Indala (len 64) Raw: " + long_raw + "\n"))

    def test_iso14443a_reader_and_info_uid_history_is_conservative(self):
        self.assertFalse(self.notebook.observe("hf 14a reader -@", "[+] UID: 04 22 1D "))
        self.assertTrue(self.notebook.observe("hf 14a reader -@", "CA A3 65 81\n"))
        record = self.notebook.records[0]
        self.assertEqual((record.protocol, record.identifier, record.raw),
                         ("ISO14443A", HF_UID, HF_UID))
        self.assertEqual(record.source_command, "hf 14a reader")
        self.assertEqual(readback_command(record), "hf 14a reader")
        self.assertIsNone(clone_command(record))
        self.assertIsNone(simulation_command(record))
        self.assertTrue(self.notebook.observe("hf 14a info", HF_INFO_LINE))
        self.assertEqual(self.notebook.records[0].count, 2)
        self.assertEqual(compare_readback(record, HF_READER_LINE,
                                          read_command="hf 14a reader"), "matched")
        self.assertEqual(compare_readback(record, "[+] UID: 11223344\n",
                                          read_command="hf 14a reader"), "mismatched")
        self.assertEqual(compare_readback(record, HF_READER_LINE + "[+] UID: 11223344\n",
                                          read_command="hf 14a reader"), "unverified")

    def test_hf_uid_rejects_wrong_commands_help_echo_and_nonstandard_lengths(self):
        for command, output in (
            ("hf search", HF_READER_LINE),
            ("hf 14a reader -h", HF_READER_LINE),
            ("hf 14a sim -t 1", HF_READER_LINE),
            ("hf 14a reader", "[usb] pm3 --> hf 14a reader UID: 04 22 1D CA A3 65 81\n"),
            ("hf 14a reader", "UID: 04 22 1D CA A3 65 81\n"),
            ("hf 14a reader", "[+] UID: 04 22 1D CA A3 65\n"),
            ("hf 14a reader", "[+] UID: 04 22 1D CA A3 65 81 01 02 03 04 05\n"),
            ("hf 14a reader", "[+] UID: 04 22 1D CA A3 65 81 02\n"),
            ("hf 14a reader", "[+] SAK: 04 22 1D CA A3 65 81\n"),
        ):
            with self.subTest(command=command, output=output):
                notebook = TagNotebook(self.root / "other.json", workspace_root=self.root)
                self.assertFalse(notebook.observe(command, output))
                self.assertEqual(notebook.records, ())
        for value in ("11223344", "04112233445566", "04112233445566778899"):
            with self.subTest(value=value):
                notebook = TagNotebook(self.root / "other.json", workspace_root=self.root)
                self.assertTrue(notebook.observe("hf 14a reader", f"[+] UID: {value}\n"))
                self.assertEqual(notebook.records[0].identifier, value)

    def test_hf_uid_private_roundtrip_and_source_validation(self):
        self.notebook.observe("hf 14a info", HF_INFO_LINE)
        self.notebook.save()
        restored = TagNotebook(self.path, workspace_root=self.root)
        self.assertEqual(restored.load(), 1)
        self.assertEqual(restored.records[0].protocol, "ISO14443A")
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        payload["records"][0]["source_command"] = "lf search"
        self.path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "record"):
            restored.load()

    def test_memory_only_fallback_keeps_observations_and_refuses_disk_save(self):
        notebook = TagNotebook(None)
        self.assertIsNone(notebook.path)
        self.assertEqual(notebook.load(), 0)
        self.assertFalse(notebook.observe("hf 14a reader", "[+] UID: 04 22"))
        self.assertTrue(notebook.observe("hf 14a reader", " 1D CA A3 65 81\n"))
        self.assertEqual(notebook.records[0].identifier, HF_UID)
        self.assertFalse(notebook.flush())
        with self.assertRaisesRegex(OSError, "unavailable"):
            notebook.save()
        self.assertFalse(self.path.exists())

    def test_missing_corrupt_and_private_atomic_roundtrip(self):
        self.assertEqual(self.notebook.load(), 0)
        self.notebook.observe("lf search", EM_LINE)
        self.notebook.observe("lf search", INDALA_LINE)
        saved = self.notebook.save()
        self.assertEqual(saved, self.path)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["records.json"])
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        restored = TagNotebook(self.path, workspace_root=self.root)
        self.assertEqual(restored.load(), 2)
        self.assertEqual(restored.records, self.notebook.records)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["format"], 1)
        self.path.write_text("not JSON", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "valid JSON"):
            restored.load()
        self.path.write_text('{"format":1,"records":[{"protocol":"HID","identifier":"DEADBEEF"}]}',
                             encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "record"):
            restored.load()

    def test_symlink_and_traversal_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            TagNotebook(self.root.parent / "other.json", workspace_root=self.root)
        with self.assertRaisesRegex(ValueError, "traversal"):
            TagNotebook(self.root / "tags" / ".." / "other.json", workspace_root=self.root)
        other = self.root / "actual.json"
        other.write_text('{"format":1,"records":[]}', encoding="utf-8")
        linked = self.root / "linked.json"
        try:
            linked.symlink_to(other)
        except (OSError, NotImplementedError):
            self.skipTest("Symlink creation unavailable on this host")
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            TagNotebook(linked, workspace_root=self.root).load()

    def test_readback_requires_one_explicit_same_protocol_id(self):
        self.notebook.observe("lf search", EM_LINE)
        record = self.notebook.records[0]
        self.assertEqual(compare_readback(record, "[+] ok\n"), "unverified")
        self.assertEqual(compare_readback(record, EM_LINE), "matched")
        self.assertEqual(compare_readback(record, "[+] EM 410x ID 1111111111\n"), "mismatched")
        self.assertEqual(compare_readback(record, EM_LINE + "[+] EM 410x ID 1111111111\n"),
                         "unverified")
        self.assertEqual(compare_readback(record, INDALA_LINE), "unverified")

        hid = TagNotebook(self.root / "hid.json", workspace_root=self.root)
        hid.observe("lf search", HID_SEARCH)
        hid_record = hid.records[0]
        self.assertEqual(compare_readback(hid_record, HID_SEARCH), "matched")
        self.assertEqual(compare_readback(hid_record, f"[+] raw: {HID_RAW}\n",
                                          read_command="lf hid reader"), "matched")
        self.assertEqual(compare_readback(hid_record, "[+] raw: 000000000000002006EC0C87\n",
                                          read_command="lf hid reader"), "mismatched")


if __name__ == "__main__":
    unittest.main()
