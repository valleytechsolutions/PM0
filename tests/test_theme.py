"""Appearance settings must not prevent the application from opening."""

import json
from pathlib import Path
import tempfile
import unittest

from pm0.theme import DEFAULT_THEME, THEMES, load_theme, save_theme


class ThemeTests(unittest.TestCase):
    def test_invalid_theme_values_fall_back_without_rewriting_settings(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "settings.json"
            for value in ([], {}, ["amber"], None, 42, True, "missing-theme"):
                with self.subTest(value=value):
                    original = json.dumps({"theme": value, "other": "preserve"})
                    path.write_text(original, encoding="utf-8")
                    self.assertEqual(load_theme(path).key, DEFAULT_THEME)
                    self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_saved_theme_preserves_other_preferences(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "settings.json"
            path.write_text('{"other": "preserve"}', encoding="utf-8")
            for theme in THEMES:
                save_theme(theme.key, path)
                self.assertEqual(load_theme(path), theme)
                self.assertEqual(json.loads(path.read_text())["other"], "preserve")


if __name__ == "__main__":
    unittest.main()
