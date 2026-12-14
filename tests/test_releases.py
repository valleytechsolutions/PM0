"""Channel resolution always pins a concrete upstream commit."""

import unittest

from pm0 import releases


SHA_MASTER = "a" * 40
SHA_STABLE = "b" * 40
SHA_PRE = "c" * 40


class ReleaseTests(unittest.TestCase):
    def fetch(self, url):
        if url.endswith("/commits/master"):
            return {"sha": SHA_MASTER, "commit": {"committer": {"date": "2026-12-13T00:00:00Z"}}}
        if url.endswith("/releases?per_page=100"):
            return [
                {"tag_name": "v4.30-rc1", "name": "Release candidate", "prerelease": True, "draft": False},
                {"tag_name": "v4.29", "name": "Stable", "prerelease": False, "draft": False},
            ]
        if url.endswith("/commits/v4.30-rc1"):
            return {"sha": SHA_PRE}
        if url.endswith("/commits/v4.29"):
            return {"sha": SHA_STABLE}
        raise AssertionError(url)

    def test_master_default(self):
        ref = releases.resolve(fetch_json=self.fetch)
        self.assertEqual((ref.channel, ref.sha, ref.ref), ("master", SHA_MASTER, "master"))

    def test_release_tags_resolve_to_commit_not_target_commitish(self):
        self.assertEqual(releases.resolve("stable", fetch_json=self.fetch).sha, SHA_STABLE)
        self.assertEqual(releases.resolve("prerelease", fetch_json=self.fetch).sha, SHA_PRE)

    def test_no_prerelease_is_clear(self):
        def fetch(url):
            return [{"tag_name": "v4.29", "prerelease": False}] if "releases?" in url else self.fetch(url)
        with self.assertRaisesRegex(releases.ReleaseUnavailable, "No upstream prerelease"):
            releases.resolve("prerelease", fetch_json=fetch)

    def test_invalid_sha_is_rejected(self):
        with self.assertRaises(releases.ReleaseUnavailable):
            releases.resolve(fetch_json=lambda _: {"sha": "master"})

    def test_release_selection_uses_publication_time(self):
        def fetch(url):
            if "releases?" in url:
                return [
                    {"tag_name": "v4.old", "prerelease": False, "published_at": "2026-01-01T00:00:00Z"},
                    {"tag_name": "v4.new", "prerelease": False, "published_at": "2026-12-01T00:00:00Z"},
                ]
            if url.endswith("/commits/v4.new"):
                return {"sha": SHA_STABLE}
            raise AssertionError(url)
        self.assertEqual(releases.resolve("stable", fetch_json=fetch).ref, "v4.new")


if __name__ == "__main__":
    unittest.main()
