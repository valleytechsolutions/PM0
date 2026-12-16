"""Publication links stay usable in both the source docs and GitHub Wiki."""

from pathlib import Path
import hashlib
import json
import tempfile
import unittest

from tools.prepare_wiki import prepare


class WikiTests(unittest.TestCase):
    def test_local_links_transform_and_external_links_survive(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "Home.md").write_text(
                "[Start](Getting-started.md#install) [RRG](https://example.com/a.md)\n"
                "[Here](#section) ![Image](https://example.com/icon.png)", encoding="utf-8")
            (source / "Getting-started.md").write_text("[Home](Home.md)", encoding="utf-8")
            self.assertEqual(prepare(source, root / "out"), ["Getting-started.md", "Home.md"])
            body = (root / "out/Home.md").read_text(encoding="utf-8")
            self.assertIn("[Start](Getting-started#install)", body)
            self.assertIn("https://example.com/a.md", body)
            self.assertIn("![Image](https://example.com/icon.png)", body)

    def test_broken_links_fail_before_writing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "Home.md").write_text("[Missing](Missing.md)", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing or unsupported"):
                prepare(source, root / "out")
            self.assertFalse((root / "out").exists())

    def test_source_cannot_be_overwritten_or_nested(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for destination in (root, root / "out", root.parent):
                with self.assertRaisesRegex(ValueError, "separate publication"):
                    prepare(root, destination)

    def test_supporting_source_links_point_to_reviewed_branch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "repo/docs/wiki"
            source.mkdir(parents=True)
            (source.parent / "CREDITS.md").write_text("Credits", encoding="utf-8")
            (source / "Home.md").write_text("[Credits](../CREDITS.md)", encoding="utf-8")
            prepare(source, root / "out")
            self.assertIn("/blob/feature/field-workflows/docs/CREDITS.md",
                          (root / "out/Home.md").read_text(encoding="utf-8"))

    def test_source_and_destination_symlinks_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, destination = root / "repo/docs/wiki", root / "out"
            source.mkdir(parents=True)
            destination.mkdir()
            private = root / "private.md"
            private.write_text("private", encoding="utf-8")
            try:
                (source / "Home.md").symlink_to(private)
            except OSError:
                self.skipTest("Symbolic links unavailable")
            with self.assertRaisesRegex(ValueError, "regular files"):
                prepare(source, destination)
            (source / "Home.md").unlink()
            (source / "Home.md").write_text("public", encoding="utf-8")
            (destination / "Home.md").symlink_to(private)
            with self.assertRaisesRegex(ValueError, "regular files"):
                prepare(source, destination)
            self.assertEqual(private.read_text(encoding="utf-8"), "private")

    def test_supporting_link_cannot_escape_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "repo/docs/wiki"
            source.mkdir(parents=True)
            (root / "private.md").write_text("private", encoding="utf-8")
            (source / "Home.md").write_text("[Secret](../../../private.md)", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing or unsupported"):
                prepare(source, root / "out")

    def test_repository_pages_have_valid_links(self):
        source = Path(__file__).resolve().parents[1] / "docs/wiki"
        with tempfile.TemporaryDirectory() as temporary:
            pages = prepare(source, Path(temporary) / "out")
            self.assertIn("Home.md", pages)
            self.assertIn("Credits.md", pages)

    def test_image_links_become_raw_repository_urls(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "repo/docs/wiki"
            source.mkdir(parents=True)
            images = root / "repo/screenshots"
            images.mkdir()
            (images / "example image.png").write_bytes(b"image fixture")
            (source / "Home.md").write_text("![Screen](../../screenshots/example%20image.png)", encoding="utf-8")
            prepare(source, root / "out")
            self.assertEqual((root / "out/Home.md").read_text(),
                "![Screen](https://raw.githubusercontent.com/valleytechsolutions/PM0/feature/field-workflows/screenshots/example%20image.png)")
            (images / "example image.png").unlink()
            with self.assertRaisesRegex(ValueError, "missing or unsupported"):
                prepare(source, root / "out")

    def test_literal_code_examples_are_not_published_as_links(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            body = "`[Literal](Missing.md)`\n```md\n![Example](missing.png)\n```\n[Home](Home.md)\n"
            (source / "Home.md").write_text(body, encoding="utf-8")
            prepare(source, root / "out")
            self.assertEqual((root / "out/Home.md").read_text(), body.replace("[Home](Home.md)", "[Home](Home)"))

    def test_published_preview_inventory_matches_actual_images(self):
        from PIL import Image
        directory = Path(__file__).resolve().parents[1] / "screenshots"
        metadata = json.loads((directory / "previews.json").read_text())
        self.assertEqual(set(metadata["images"]), {path.name for path in directory.glob("*.png")})
        for name, record in metadata["images"].items():
            path = directory / name
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), record["sha256"])
            with Image.open(path) as screenshot:
                self.assertEqual(list(screenshot.size), metadata["size"])
            self.assertTrue(record["description"])


if __name__ == "__main__":
    unittest.main()
