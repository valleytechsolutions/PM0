import os
import json
from pathlib import Path
import sys
import tempfile
import unittest

from pm0.catalog import (Catalog, CommandEntry, build_catalog, catalog_from_text,
                         load_catalog, load_reconciled_catalog, parse_fulltext,
                         parse_markdown)


FULL = (
    "-" * 87 + "\n"
    "hf search\navailable offline: no\n\nSearch for tags.\n\nusage:\nhf search\n\n"
    + "-" * 87 + "\n"
    "data plot\navailable offline: yes\n\nShow graph.\n\nusage:\ndata plot\n\n"
)
MARKDOWN = (
    "|command|offline|description\n"
    "|`hf search`|N|`Search for tags`\n"
    "|`data plot`|Y|`Show graph`\n"
    "|`pm5 bwm info`|N|`BWM status`\n"
)


class CatalogTests(unittest.TestCase):
    def test_search_finds_options_in_full_help_after_path_matches(self):
        catalog = Catalog((
            CommandEntry("hf uid", "Read UID", "usage: hf uid --uid <hex>"),
            CommandEntry("hf search", "Search for tags", "usage: hf search --timeout <ms>"),
            CommandEntry("hf timeout", "Set timeout", "usage: hf timeout"),
        ))
        self.assertEqual([item.path for item in catalog.search("timeout")],
                         ["hf timeout", "hf search"])
        self.assertEqual([item.path for item in catalog.search("--uid")], ["hf uid"])

    def test_combines_full_help_and_markdown_without_losing_new_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "client/luascripts/hf_example.lua"
            script.parent.mkdir(parents=True)
            script.write_text("return true", encoding="utf-8")
            cmd = root / "client/cmdscripts/hf_example.cmd"
            cmd.parent.mkdir(parents=True)
            cmd.write_text("hf search", encoding="utf-8")
            python = root / "client/pyscripts/hf_example.py"
            python.parent.mkdir(parents=True)
            python.write_text("print('hello')", encoding="utf-8")
            helper = root / "client/pyscripts/_helper.py"
            helper.write_text("pass", encoding="utf-8")
            nested = root / "client/pyscripts/amiibo/__init__.py"
            nested.parent.mkdir(parents=True)
            nested.write_text("pass", encoding="utf-8")
            catalog = catalog_from_text(FULL, MARKDOWN, root)
            self.assertEqual(parse_markdown(MARKDOWN)["hf search"][0], False)
            self.assertIn("hf search", parse_fulltext(FULL))
            self.assertEqual(catalog.get("pm5 bwm info").summary, "BWM status")
            self.assertIn("pm5 bwm info", catalog.missing_fulltext)
            self.assertEqual(catalog.get("hf_example.lua").command_line, "script run hf_example.lua")
            self.assertEqual(catalog.get("hf_example.cmd").command_line, "script run hf_example.cmd")
            self.assertEqual(catalog.get("hf_example.py").command_line, "script run hf_example.py")
            self.assertEqual(catalog.get("_helper.py").command_line, "script run _helper.py")
            self.assertEqual(catalog.get("amiibo/__init__.py").command_line,
                             "script run amiibo/__init__.py")
            self.assertEqual(catalog.get("amiibo/__init__.py").script_execution, "library_only")
            self.assertIn("no direct run action", catalog.get("amiibo/__init__.py").help_text)
            self.assertNotIn("Run: script run", catalog.get("amiibo/__init__.py").help_text)
            self.assertEqual(catalog.get("_helper.py").script_execution, "indexed_unverified")
            self.assertIsNone(catalog.get("hf search").script_execution)
            self.assertEqual(catalog.search("graph")[0].path, "data plot")

            artifact = root / "pm0-catalog.json"
            catalog.save(artifact, root)
            loaded = load_catalog(artifact, root)
            self.assertEqual(loaded.entries, catalog.entries)

    def test_known_import_only_modules_remain_indexed_but_not_runnable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scripts = root / "client/pyscripts"
            scripts.mkdir(parents=True)
            names = ("_pm0_graphics.py", "pm3.py", "pm3_resources.py",
                     "amiibo/__init__.py", "amiibo/cli.py", "amiibo/crypto.py",
                     "amiibo/keys.py", "amiibo/ntag.py")
            for name in names:
                path = scripts / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("pass\n", encoding="utf-8")
            future_script = scripts / "amiibo/new_entry.py"
            future_script.write_text("print('runnable')\n", encoding="utf-8")
            catalog = catalog_from_text(FULL, MARKDOWN, root)
            self.assertEqual({entry.path for entry in catalog.entries
                              if entry.script_execution == "library_only"}, set(names))
            self.assertEqual(catalog.get("amiibo/new_entry.py").script_execution,
                             "indexed_unverified")
            artifact = root / "catalog.json"
            catalog.save(artifact, root)
            saved = json.loads(artifact.read_text(encoding="utf-8"))
            self.assertEqual({entry["path"] for entry in saved["entries"]
                              if entry["script_execution"] == "library_only"}, set(names))
            self.assertEqual(load_catalog(artifact, root), catalog)

    def test_rejects_empty_catalog(self):
        with self.assertRaises(ValueError):
            catalog_from_text("", "", Path("/unused"))

    def test_fulltext_help_stops_before_next_category_heading(self):
        fulltext = ("-" * 87 + "\nscript run\navailable offline: yes\n\n"
                    "usage:\n    script run <filename>\n\n"
                    + "=" * 87 + "\ntrace\n\n { Trace manipulation... }\n"
                    + "-" * 87 + "\ntrace list\navailable offline: yes\n\n"
                    "usage:\n    trace list\n")
        entries = parse_fulltext(fulltext)
        self.assertEqual(set(entries), {"script run", "trace list"})
        self.assertNotIn("Trace manipulation", entries["script run"][1])
        self.assertTrue(entries["script run"][1].endswith("script run <filename>"))

    def test_reconciles_older_cached_catalog_without_rewriting_it(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scripts = root / "client/pyscripts"
            scripts.mkdir(parents=True)
            old = scripts / "known.py"
            old.write_text("pass", encoding="utf-8")
            old_helper = scripts / "pm3_resources.py"
            old_helper.write_text("pass", encoding="utf-8")
            (scripts / "_helper.py").write_text("pass", encoding="utf-8")
            nested = scripts / "amiibo/__init__.py"
            nested.parent.mkdir()
            nested.write_text("pass", encoding="utf-8")
            heading = "\n" + "=" * 87 + "\nnext category\n"
            cached = Catalog((CommandEntry("script run", "Run script", "usage: script run" + heading),
                              CommandEntry("known.py", "Known", "Cached help", "script", None, old),
                              CommandEntry("pm3_resources.py", "Helper", "Old cached help", "script", None,
                                           old_helper)))
            path = root / "pm0-catalog.json"
            cached.save(path, root)
            # The installed c2b bundle predates library-only metadata. Its
            # cached JSON must remain immutable while the app corrects its view.
            legacy = json.loads(path.read_text(encoding="utf-8"))
            next(item for item in legacy["entries"]
                 if item["path"] == "pm3_resources.py")["script_execution"] = "indexed_unverified"
            path.write_text(json.dumps(legacy), encoding="utf-8")
            original = path.read_bytes()
            result = load_reconciled_catalog(path, root)
            self.assertEqual([item.path for item in result.entries],
                             ["script run", "_helper.py", "amiibo/__init__.py", "known.py",
                              "pm3_resources.py"])
            self.assertEqual(result.get("script run").help_text, "usage: script run")
            self.assertEqual(result.get("known.py").help_text, "Cached help")
            self.assertIn("library/helper", result.get("_helper.py").help_text)
            self.assertEqual(result.get("pm3_resources.py").script_execution, "library_only")
            self.assertIn("no direct run action", result.get("pm3_resources.py").help_text)
            self.assertNotIn("Run: script run", result.get("pm3_resources.py").help_text)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(load_reconciled_catalog(path, root), result)

            old.unlink()
            with self.assertRaisesRegex(ValueError, "missing catalog script"):
                load_reconciled_catalog(path, root)

    def test_python_dependency_audit_distinguishes_import_contexts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scripts = root / "client/pyscripts"
            scripts.mkdir(parents=True)
            (scripts / "helper.py").write_text("from cryptography.hazmat.primitives import hashes\n", encoding="utf-8")
            (scripts / "audit_example.py").write_text(
                "import sys\nimport helper\nfrom bitarray import bitarray\nfrom amiibo import AmiiboDump\n"
                "try:\n    from colors import color\nexcept ModuleNotFoundError:\n    color = None\n"
                "def optional_graph():\n    import matplotlib.pyplot\n",
                encoding="utf-8",
            )
            catalog = catalog_from_text(FULL, MARKDOWN, root)
            entry = catalog.get("audit_example.py")
            self.assertIsNotNone(entry)
            imports = {item.module: item for item in entry.script_imports}
            self.assertEqual(set(imports), {"amiibo", "bitarray", "colors", "cryptography", "matplotlib"})
            self.assertEqual(imports["amiibo"].bundled_source, "PyAmiibo 0.2")
            self.assertEqual(imports["bitarray"].usage, "startup")
            self.assertEqual(imports["colors"].usage, "guarded")
            self.assertEqual(imports["cryptography"].usage, "transitive")
            self.assertEqual(imports["matplotlib"].usage, "deferred")
            self.assertEqual(imports["cryptography"].debian_package, "python3-cryptography")
            self.assertIn("indexed, not individually verified", entry.help_text)
            artifact = root / "catalog.json"
            catalog.save(artifact, root)
            saved = json.loads(artifact.read_text(encoding="utf-8"))
            record = next(item for item in saved["entries"] if item["path"] == "audit_example.py")
            self.assertEqual(record["script_execution"], "indexed_unverified")
            self.assertEqual(len(record["script_imports"]), 5)
            self.assertEqual(load_catalog(artifact, root).get("audit_example.py"), entry)

    def test_catalog_file_cannot_escape_source_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bad = root / "bad.json"
            bad.write_text('{"format":1,"entries":[{"path":"x","summary":"x","help_text":"x","kind":"script","source_file":"../secret"}]}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_catalog(bad, root)

    @unittest.skipUnless(os.name == "posix", "Executable fixture requires POSIX")
    def test_build_catalog_resolves_relative_client_before_changing_cwd(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            root = Path(temp)
            client = root / "client" / "proxmark3"
            client.parent.mkdir(parents=True)
            client.write_text(
                "#!" + sys.executable + "\nimport sys\n"
                + f"sys.stdout.write({FULL!r} if sys.argv[1] == '--fulltext' else {MARKDOWN!r})\n",
                encoding="utf-8",
            )
            client.chmod(0o755)
            relative_root = root.relative_to(Path.cwd())
            catalog = build_catalog(relative_root / "client" / "proxmark3", relative_root)
            self.assertIsNotNone(catalog.get("pm5 bwm info"))


if __name__ == "__main__":
    unittest.main()
