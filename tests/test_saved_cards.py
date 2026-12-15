"""Saved-card exports preserve the distinction between an ID and a dump."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from pm0.app import App, MENU
from pm0.keys import Key
from pm0.saved_cards import export_record, export_saved_file, list_saved_files
from pm0.tag_records import TagRecord


class SavedCardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "PM0"
        self.dump_dir = self.workspace / "dumps"
        self.dump_dir.mkdir(parents=True)
        self.record = TagRecord("EM410X", "0F0368568B", "0F0368568B", 1,
                                "lf search", "2026-12-15T00:00:00+00:00",
                                "2026-12-15T00:00:00+00:00",
                                "[+] EM 410x ID 0F0368568B")

    def test_identifier_export_is_pm0_observation(self):
        target = export_record(self.record, self.workspace)
        payload = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(payload["format"], "pm0-observed-tag")
        self.assertEqual(payload["kind"], "identifier-observation")
        self.assertEqual(payload["record"]["identifier"], self.record.identifier)
        self.assertIn("not a card memory dump", payload["note"])
        self.assertEqual(target.parent, self.workspace / "exports")

    def test_exact_upstream_file_export_has_matching_digest(self):
        source = self.dump_dir / "hf-mf-card.bin"
        raw = bytes(range(256)) * 4
        source.write_bytes(raw)
        target, digest = export_saved_file(source, (self.dump_dir,), self.workspace)
        self.assertEqual(target.read_bytes(), raw)
        self.assertEqual(digest, hashlib.sha256(raw).hexdigest())
        self.assertEqual((target.parent / (target.name + ".sha256")).read_text(encoding="ascii"),
                         f"{digest}  {target.name}\n")
        self.assertEqual(source.read_bytes(), raw)

    def test_browser_filters_preferences_and_does_not_export_unknown_path(self):
        save = self.dump_dir / "hf-card.json"
        save.write_text('{"Card": {"UID": "0123"}}', encoding="utf-8")
        (self.dump_dir / "preferences.json").write_text("{}", encoding="utf-8")
        (self.dump_dir / "key.txt").write_text("private", encoding="utf-8")
        self.assertEqual(list_saved_files((self.dump_dir,)), [save])
        with self.assertRaises(ValueError):
            export_saved_file(self.root / "outside.bin", (self.dump_dir,), self.workspace)
        with self.assertRaises(ValueError):
            export_saved_file(self.dump_dir / ".." / "outside.bin", (self.dump_dir,), self.workspace)

    def test_symlinked_source_or_export_folder_is_rejected(self):
        source = self.dump_dir / "card.bin"
        source.write_bytes(b"card")
        linked = self.dump_dir / "linked.bin"
        try:
            linked.symlink_to(source)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks unavailable on this host")
        self.assertNotIn(linked, list_saved_files((self.dump_dir,)))
        with self.assertRaises(ValueError):
            export_saved_file(linked, (self.dump_dir,), self.workspace)
        (self.workspace / "exports").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            export_record(self.record, self.workspace)

    def test_app_browses_and_exports_without_device_commands(self):
        source = self.dump_dir / "hf-mf-card.bin"
        source.write_bytes(b"\x00\x01\xff")
        app = App(discover=lambda: [], client=False, workspace=self.workspace,
                  config=self.root / "connections.json", theme_file=self.root / "theme.json")
        app._saved_file_dirs = lambda: (self.dump_dir,)
        app.menu_index = MENU.index("Saved cards")
        app.handle(Key("ENTER"))
        self.assertEqual(app.screen, "saved_cards")
        self.assertEqual(app.render().size, (320, 170))
        app.handle(Key("DOWN"))
        app.handle(Key("ENTER"))
        self.assertEqual(app.screen, "saved_files")
        self.assertEqual(app.render().size, (320, 170))
        app.handle(Key("ENTER"))
        self.assertEqual(app.screen, "saved_file_detail")
        self.assertEqual(app.render().size, (320, 170))
        app.handle(Key("X", "x"))
        self.assertEqual(app.output_title, "File exported")
        self.assertEqual(len(list((self.workspace / "exports").glob("*.bin"))), 1)
        app.close()

    def test_app_exports_notebook_record_as_metadata(self):
        app = App(discover=lambda: [], client=False, workspace=self.workspace,
                  config=self.root / "connections.json", theme_file=self.root / "theme.json")
        app.tag_notebook.observe("lf search", "[+] EM 410x ID 0F0368568B\n")
        app.menu_index = MENU.index("Saved cards")
        app.handle(Key("ENTER"))
        app.handle(Key("ENTER"))
        self.assertEqual(app.screen, "tags")
        app.handle(Key("ENTER"))
        self.assertEqual(app.screen, "tag_detail")
        app.handle(Key("X", "x"))
        self.assertEqual(app.output_title, "ID exported")
        self.assertEqual(len(list((self.workspace / "exports").glob("*.json"))), 1)
        app.close()


if __name__ == "__main__":
    unittest.main()
