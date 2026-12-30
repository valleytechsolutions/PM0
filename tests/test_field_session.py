"""Field records preserve upstream evidence without inventing RFID results."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from pm0.field_session import FieldSession


class FieldSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name) / "PM0"

    def test_iclass_requires_explicit_eight_byte_csn_label(self):
        session = FieldSession("iclass_reader", "hf iclass reader", "/dev/ttyACM0")
        session.feed("[=] Candidate 1122334455667788\r\n[+] CSN.............. 12 34 56 78 ")
        self.assertEqual(session.snapshot().findings, ())
        session.feed("90 AB CD EF uid\r\n")
        self.assertEqual(session.snapshot().findings, ("CSN 1234567890ABCDEF",))
        self.assertEqual(session.snapshot().summary, "CSN 1234567890ABCDEF")
        self.assertEqual(session.snapshot().status, "running")

        unrelated = FieldSession("lf_search", "lf search", "/dev/ttyACM0")
        unrelated.feed("[+] CSN.............. 12 34 56 78 90 AB CD EF\n")
        self.assertEqual(unrelated.snapshot().findings, ())

        oversized = FieldSession("iclass_reader", "hf iclass reader", "/dev/ttyACM0")
        oversized.feed("[+] CSN.............. 12 34 56 78 90 AB CD EF 99\n")
        self.assertEqual(oversized.snapshot().findings, ())

        help_text = FieldSession("iclass_reader", "hf iclass reader --help", "/dev/ttyACM0")
        help_text.feed("[+] CSN.............. 12 34 56 78 90 AB CD EF\n")
        self.assertEqual(help_text.snapshot().findings, ())

    def test_trace_and_lf_sample_facts_follow_upstream_labels(self):
        hf = FieldSession("hf_trace", "trace list -t 14a -c", "bt:AA:BB:CC:DD:EE:FF")
        hf.feed("[+] Recorded activity ( 124 bytes )\n")
        self.assertEqual(hf.snapshot().findings, ("Trace buffer 124 bytes",))
        self.assertEqual(hf.snapshot().endpoint, "bt:AA:BB:CC:DD:EE:FF")

        hf2 = FieldSession("hf_sniff", "hf 14a sniff", "/dev/ttyACM0")
        hf2.feed("[+] Recorded Activity (TraceLen = 256 bytes)\n")
        self.assertEqual(hf2.snapshot().findings, ("Trace buffer 256 bytes",))

        lf = FieldSession("lf_sniff", "lf sniff", "/dev/ttyACM0")
        lf.feed("[+] Got 4096 samples\n")
        self.assertEqual(lf.snapshot().findings, ("LF capture 4096 samples",))
        lf.feed("[+] unrelated 5000 samples\n")
        self.assertEqual(lf.snapshot().findings, ("LF capture 4096 samples",))

    def test_generic_success_word_never_becomes_operation_success(self):
        session = FieldSession("em_clone", "lf em 410x clone --id 0F0368568B", "/dev/ttyACM0")
        session.feed("[+] OK\r\n[+] card written\r\n")
        snapshot = session.snapshot()
        self.assertEqual(snapshot.findings, ())
        self.assertEqual(snapshot.summary, "Output captured; inspect raw console")
        self.assertEqual(snapshot.status, "running")
        session.mark_unknown()
        self.assertEqual(session.snapshot().status, "unknown")

    def test_client_prompt_requires_last_line_after_reader_output(self):
        session = FieldSession("lf_search", "lf search", "/dev/ttyACM0")
        session.feed("[usb] pm3 --> lf search\r\n[+] EM 410x ID 0F0368568B\r\n")
        self.assertFalse(session.at_prompt)
        session.feed("\x1b[32m[usb] pm3 --> \x1b[0m")
        self.assertTrue(session.at_prompt)
        session.feed("\r\n[+] later output\r\n")
        self.assertFalse(session.at_prompt)

    def test_raw_output_is_bounded_and_display_strips_controls(self):
        session = FieldSession("lf_search", "lf search", "/dev/ttyACM0", max_bytes=32)
        session.feed("\x1b[32mold\x1b[0m\r\n" + "é" * 25)
        snapshot = session.snapshot()
        self.assertTrue(snapshot.truncated)
        self.assertLessEqual(len(snapshot.raw_text.encode("utf-8")), 32)
        self.assertGreater(snapshot.bytes_seen, 32)
        self.assertNotIn("\x1b", "".join(snapshot.lines))

    def test_explicit_save_is_private_and_unverified(self):
        session = FieldSession("iclass_dump", "hf iclass dump --ki 0", "/dev/ttyACM0")
        session.feed("[+] CSN.............. 12 34 56 78 90 AB CD EF\n")
        path = session.save(self.workspace)
        self.assertEqual(path.parent, self.workspace / "sessions")
        self.assertEqual(session.snapshot().status, "recorded")
        self.assertEqual(session.snapshot().saved_path, path)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["format"], 1)
        self.assertEqual(data["outcome"], "unverified")
        self.assertEqual(data["findings"], ["CSN 1234567890ABCDEF"])
        self.assertIn("CSN..............", data["raw_text"])
        self.assertEqual(data["endpoint"], "/dev/ttyACM0")
        self.assertEqual(list(path.parent.glob("*.tmp")), [])
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        session.feed("more output\n")
        self.assertEqual(session.snapshot().status, "running")

    def test_save_rejects_symlink_session_directory(self):
        self.workspace.mkdir()
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        try:
            (self.workspace / "sessions").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Creating directory symlinks is unavailable")
        session = FieldSession("lf_search", "lf search", "/dev/ttyACM0")
        with self.assertRaisesRegex(OSError, "symbolic link"):
            session.save(self.workspace)
        self.assertEqual(list(outside.iterdir()), [])

    def test_failed_atomic_replace_removes_temporary_file(self):
        session = FieldSession("lf_search", "lf search", "/dev/ttyACM0")
        session.feed("sample\n")
        with patch("pm0.field_session.os.replace", side_effect=OSError("disk failure")):
            with self.assertRaisesRegex(OSError, "disk failure"):
                session.save(self.workspace)
        self.assertEqual(list((self.workspace / "sessions").iterdir()), [])
        self.assertEqual(session.snapshot().status, "running")


if __name__ == "__main__":
    unittest.main()
