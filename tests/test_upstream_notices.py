"""Checks for the upstream source notice inventory and publication gate."""

from pathlib import Path
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from tools.audit_upstream_notices import SOURCE_REPO, require_clear, scan_checkout, scan_paths


SHA = "a" * 40


class UpstreamNoticeTests(unittest.TestCase):
    def test_scan_includes_tools_and_client_scripts_with_file_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paths = ["client/pyscripts/example.py", "tools/helper.py", "doc/normal.md"]
            for relative in paths:
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
            (root / paths[0]).write_text("# For non-commercial use only\nprint('ok')\n")
            (root / paths[1]).write_text("# noncommercial use only\n")
            (root / paths[2]).write_text("GPL source\n")
            report = scan_paths(root, paths, SHA)
            self.assertEqual([item["path"] for item in report["matches"]], paths[:2])
            self.assertTrue(all(len(item["file_sha256"]) == 64 for item in report["matches"]))
            with self.assertRaisesRegex(ValueError, "review is required"):
                require_clear(report, SHA)

    def test_publication_gate_requires_matching_clean_report(self):
        report = {"format": 1, "source_repo": SOURCE_REPO,
                  "source_commit": SHA, "matches": []}
        require_clear(report, SHA)
        with self.assertRaisesRegex(ValueError, "does not match"):
            require_clear(report, "b" * 40)
        with self.assertRaisesRegex(ValueError, "does not match"):
            require_clear({"format": 1, "source_repo": SOURCE_REPO,
                           "source_commit": SHA}, SHA)

    def test_rejects_path_outside_checkout(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "escapes checkout"):
                scan_paths(Path(temp), ["../elsewhere.py"], SHA)

    def test_checkout_scan_uses_the_committed_source_revision(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            git_env = {key: value for key, value in os.environ.items()
                       if not key.startswith("GIT_CONFIG_")}
            with mock.patch.dict(os.environ, git_env, clear=True):
                subprocess.run(["git", "init", "-q", str(root)], check=True)
                (root / "client").mkdir()
                (root / "client" / "script.py").write_text("# For non-commercial use only\n")
                subprocess.run(["git", "-C", str(root), "add", "client/script.py"], check=True)
                subprocess.run(["git", "-C", str(root), "-c", "user.name=Test",
                                "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture"], check=True)
                report = scan_checkout(root)
                self.assertEqual(report["source_commit"], subprocess.run(
                    ["git", "-C", str(root), "rev-parse", "HEAD"],
                    check=True, capture_output=True, text=True).stdout.strip())
                self.assertEqual([item["path"] for item in report["matches"]], ["client/script.py"])


if __name__ == "__main__":
    unittest.main()
