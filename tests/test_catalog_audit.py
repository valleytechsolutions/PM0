"""Offline inventory checks do not execute a client or upstream scripts."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pm0.catalog import catalog_from_text
from pm0.catalog_audit import audit_catalog, main


FULL = "-" * 87 + "\nhw version\navailable offline: yes\n\nShow client version.\n"
MARKDOWN = "|`hw version`|Y|`Show client version`\n"


class CatalogAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "bundle"
        scripts = self.root / "client/pyscripts"
        scripts.mkdir(parents=True)
        (scripts / "example.py").write_text("raise RuntimeError('must never execute')\n", encoding="utf-8")
        (scripts / "pm3_resources.py").write_text("pass\n", encoding="utf-8")
        (self.root / "client/proxmark3").write_bytes(b"not an executable")
        self.catalog = self.root / "pm0-catalog.json"
        catalog_from_text(FULL, MARKDOWN, self.root).save(self.catalog, self.root)
        self.markdown = self.base / "commands.md"
        self.fulltext = self.base / "commands.txt"
        self.markdown.write_text(MARKDOWN, encoding="utf-8")
        self.fulltext.write_text(FULL, encoding="utf-8")
        self._manifest()

    def _manifest(self):
        files = {path.relative_to(self.root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                 for path in self.root.rglob("*") if path.is_file() and path.name != "pm0-manifest.json"}
        (self.root / "pm0-manifest.json").write_text(json.dumps({
            "schema": 1, "source": {"repository": "https://github.com/RfidResearchGroup/proxmark3", "sha": "a" * 40},
            "files": files}), encoding="utf-8")

    def _change(self, transform):
        data = json.loads(self.catalog.read_text(encoding="utf-8"))
        transform(data)
        self.catalog.write_text(json.dumps(data), encoding="utf-8")
        self._manifest()

    def _codes(self, report):
        return {issue["code"] for issue in report["issues"]}

    def test_inventory_check_is_not_a_claim_of_command_or_runtime_completeness(self):
        with patch("subprocess.run", side_effect=AssertionError("must stay offline")):
            report = audit_catalog(self.root)
        self.assertEqual(report["status"], "checked")
        self.assertEqual(report["counts"]["commands"], 1)
        self.assertEqual(report["counts"]["commands_without_device"], 1)
        self.assertEqual(report["counts"]["commands_requiring_device"], 0)
        self.assertEqual(report["counts"]["scripts"], 2)
        self.assertEqual(report["counts"]["library_only_scripts"], 1)
        self.assertEqual(report["provenance"]["status"], "hashes_match")
        self.assertEqual(report["provenance"]["files_checked"], 4)
        self.assertEqual(report["current_pm0_view"]["scripts"], 2)
        self.assertEqual(report["reference"]["status"], "not_compared")
        self.assertIn("does not verify", report["limitations"][0])

    def test_full_reference_comparison_preserves_source_and_export_hashes(self):
        report = audit_catalog(self.root, markdown_path=self.markdown, fulltext_path=self.fulltext)
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["reference"]["command_count"], 1)
        self.assertEqual(report["reference"]["markdown_sha256"], hashlib.sha256(self.markdown.read_bytes()).hexdigest())
        self.assertEqual(report["provenance"]["source_sha"], "a" * 40)

    def test_reference_comparison_detects_missing_extra_and_duplicate_commands(self):
        self.markdown.write_text(MARKDOWN * 2 + "|`hw status`|N|`Status`\n", encoding="utf-8")
        self.fulltext.write_text(FULL * 2, encoding="utf-8")
        self._change(lambda data: data["entries"].append({
            "kind": "command", "path": "removed command", "summary": "Old", "help_text": "Old help"}))
        report = audit_catalog(self.root, markdown_path=self.markdown, fulltext_path=self.fulltext)
        self.assertTrue({"unindexed_command", "extra_command", "duplicate_reference_markdown",
                         "duplicate_reference_fulltext"}.issubset(self._codes(report)))
        self.assertEqual(report["status"], "issues_found")

    def test_duplicate_catalog_entries_are_not_hidden_by_dictionary_conversion(self):
        self._change(lambda data: data["entries"].extend([data["entries"][0], data["entries"][1]]))
        report = audit_catalog(self.root)
        self.assertTrue({"duplicate_command", "duplicate_script"}.issubset(self._codes(report)))
        self.assertNotEqual(report["counts"]["commands"], report["counts"]["unique_commands"])

    def test_older_cache_reports_scripts_added_to_current_view_without_rewriting_it(self):
        (self.root / "client/pyscripts/new.py").write_text("raise RuntimeError('do not run')", encoding="utf-8")
        original = self.catalog.read_bytes()
        report = audit_catalog(self.root)
        self.assertEqual(report["counts"]["scripts"], 2)
        self.assertEqual(report["current_pm0_view"]["scripts"], 3)
        self.assertEqual(report["current_pm0_view"]["added_script_paths"], ["new.py"])
        self.assertEqual(next(item for item in report["issues"] if item["code"] == "unindexed_script")["severity"], "warning")
        self.assertIn("manifest_file_mismatch", self._codes(report))
        self.assertEqual(self.catalog.read_bytes(), original)

    def test_duplicate_fulltext_is_detected_through_ansi_decoration(self):
        self.fulltext.write_text(("\x1b[0m" + FULL) * 2, encoding="utf-8")
        report = audit_catalog(self.root, markdown_path=self.markdown, fulltext_path=self.fulltext)
        self.assertIn("duplicate_reference_fulltext", self._codes(report))

    def test_changed_help_is_detected_even_when_all_paths_match(self):
        self._change(lambda data: data["entries"][0].update(help_text="Different help"))
        report = audit_catalog(self.root, markdown_path=self.markdown, fulltext_path=self.fulltext)
        self.assertIn("reference_help_differs", self._codes(report))

    def test_reference_gap_is_reported_when_cache_missing_help_metadata_is_stale(self):
        self.markdown.write_text(MARKDOWN + "|`data plot`|Y|`Plot`\n", encoding="utf-8")
        self._change(lambda data: data["entries"].append({
            "path": "data plot", "kind": "command", "summary": "Plot", "help_text": "Fallback"}))
        report = audit_catalog(self.root, markdown_path=self.markdown, fulltext_path=self.fulltext)
        self.assertIn("reference_missing_full_help", self._codes(report))
        self.assertEqual(report["counts"]["commands_without_full_help"], 1)

    def test_missing_help_and_orphan_metadata_are_reported_separately(self):
        def change(data):
            data["entries"][0]["help_text"] = ""
            data["missing_fulltext"] = ["absent command"]
        self._change(change)
        report = audit_catalog(self.root)
        self.assertTrue({"missing_full_help", "orphan_missing_help"}.issubset(self._codes(report)))
        self.assertEqual(report["counts"]["commands_without_full_help"], 1)

    def test_unindexed_missing_and_wrong_source_scripts_are_distinguished(self):
        (self.root / "client/pyscripts/new.py").write_text("pass", encoding="utf-8")
        (self.root / "client/pyscripts/example.py").unlink()
        self._change(lambda data: data["entries"][-1].update(source_file="../outside.py"))
        report = audit_catalog(self.root)
        self.assertTrue({"unindexed_script", "missing_script", "script_source_mismatch"}.issubset(self._codes(report)))

    def test_tampered_client_or_script_fails_scoped_manifest_checks(self):
        for relative in ("client/proxmark3", "client/pyscripts/example.py"):
            with self.subTest(relative=relative):
                self._manifest()
                (self.root / relative).write_bytes(b"changed")
                report = audit_catalog(self.root)
                self.assertIn("manifest_file_mismatch", self._codes(report))
                self.assertEqual(report["provenance"]["status"], "invalid")

    def test_missing_or_wrong_repository_manifest_is_explicit(self):
        manifest = self.root / "pm0-manifest.json"
        manifest.unlink()
        self.assertIn("manifest_missing", self._codes(audit_catalog(self.root)))
        self._manifest()
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["source"]["repository"] = "https://example.invalid/other"
        manifest.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("manifest_provenance", self._codes(audit_catalog(self.root)))

    def test_malformed_catalog_and_half_reference_fail_cleanly(self):
        with self.assertRaisesRegex(ValueError, "both"):
            audit_catalog(self.root, markdown_path=self.markdown)
        self.catalog.write_text('{"format":1,"entries":[{"path":5}]}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "text path"):
            audit_catalog(self.root)

    def test_invalid_offline_flag_is_not_counted_as_available(self):
        self._change(lambda data: data["entries"][0].update(available_offline=1))
        report = audit_catalog(self.root)
        self.assertIn("invalid_offline_flag", self._codes(report))
        self.assertEqual(report["counts"]["commands_without_device"], 0)

    def test_cli_strict_mode_requires_reference_comparison_and_clear_checks(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--source", str(self.root)]), 0)
            self.assertEqual(main(["--source", str(self.root), "--strict"]), 1)
            self.assertEqual(main(["--source", str(self.root), "--strict", "--markdown", str(self.markdown),
                                   "--fulltext", str(self.fulltext)]), 0)

    def test_report_cannot_overwrite_bundle_or_reference_input(self):
        original = self.catalog.read_bytes()
        for output in (self.catalog, self.root / "new-report.json", self.markdown):
            with self.subTest(output=output), redirect_stderr(io.StringIO()):
                self.assertEqual(main(["--source", str(self.root), "--markdown", str(self.markdown),
                                       "--fulltext", str(self.fulltext), "--output", str(output)]), 2)
        self.assertEqual(self.catalog.read_bytes(), original)
        destination = self.base / "report.json"
        self.assertEqual(main(["--source", str(self.root), "--output", str(destination)]), 0)
        self.assertEqual(json.loads(destination.read_text(encoding="utf-8"))["schema"], 1)


if __name__ == "__main__":
    unittest.main()
