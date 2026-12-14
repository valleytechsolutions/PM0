"""Verify the checked upstream HF tuning progress bridge."""

from pathlib import Path
import hashlib
import tempfile
import unittest
from unittest import mock

from patches import apply_tune_stream
from patches.apply_tune_stream import ORIGINAL_VALUE_CASE, PM3_HEADER, TUNE_SOURCE, apply


class TuneStreamPatchTests(unittest.TestCase):
    def test_value_samples_are_forwarded_to_the_embedded_stream(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / TUNE_SOURCE
            path.parent.mkdir(parents=True)
            path.write_text("pthread_mutex_t g_print_lock;\n"
                            "static void output_cb_emit(const char *text, bool linefeed, bool inplace);\n"
                            + ORIGINAL_VALUE_CASE, encoding="utf-8")
            header = root / PM3_HEADER
            header.parent.mkdir(parents=True)
            header.write_text("int pm3_console_stream();\n", encoding="utf-8")
            self.assertEqual(apply(root), path)
            adapted = path.read_text(encoding="utf-8")
            self.assertIn('output_cb_emit(sample, false, true);', adapted)
            self.assertIn('pthread_mutex_lock(&g_print_lock);', adapted)
            self.assertIn('"[=] %"PRIu64" mV', adapted)
            self.assertEqual(adapted.count("case STYLE_VALUE:"), 1)

    def test_changed_upstream_value_format_fails_without_modifying_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / TUNE_SOURCE
            path.parent.mkdir(parents=True)
            path.write_text("changed upstream progress function\n", encoding="utf-8")
            original = path.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "HF tuning output changed"):
                apply(root)
            self.assertEqual(path.read_bytes(), original)

    def test_reviewed_stable_without_stream_leaves_tuning_output_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / TUNE_SOURCE
            path.parent.mkdir(parents=True)
            path.write_text("pthread_mutex_t g_print_lock;\n" + ORIGINAL_VALUE_CASE,
                            encoding="utf-8")
            header = root / PM3_HEADER
            header.parent.mkdir(parents=True)
            header.write_text("int pm3_console();\n", encoding="utf-8")
            original = path.read_bytes()
            digests = (hashlib.sha256(original).hexdigest(),
                       hashlib.sha256(header.read_bytes()).hexdigest())
            with mock.patch.object(apply_tune_stream, "STABLE_UI_SHA256", digests[0]), \
                 mock.patch.object(apply_tune_stream, "STABLE_PM3_HEADER_SHA256", digests[1]):
                self.assertIsNone(apply(root))
            self.assertEqual(path.read_bytes(), original)

    def test_unknown_upstream_without_stream_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / TUNE_SOURCE
            path.parent.mkdir(parents=True)
            path.write_text("pthread_mutex_t g_print_lock;\n" + ORIGINAL_VALUE_CASE,
                            encoding="utf-8")
            header = root / PM3_HEADER
            header.parent.mkdir(parents=True)
            header.write_text("int pm3_console();\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "HF tuning output changed"):
                apply(root)


if __name__ == "__main__":
    unittest.main()
