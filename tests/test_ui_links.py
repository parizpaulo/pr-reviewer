import hashlib
import unittest

from pr_reviewer.ui.links import InvalidPullLink, PullRef, diff_url, parse_pull_link


class ParsePullLinkTest(unittest.TestCase):
    def test_accepts_pull_urls_with_suffixes(self):
        for link in ("https://github.com/org/repo/pull/12",
                     "https://github.com/org/repo/pull/12/files",
                     "  https://github.com/org/repo.js/pull/12#discussion_r1  "):
            ref = parse_pull_link(link)
            self.assertEqual(ref.number, 12)
        self.assertEqual(parse_pull_link("https://github.com/org/repo.js/pull/3").repo, "org/repo.js")

    def test_rejects_anything_else(self):
        for link in ("", "https://github.com/org/repo/issues/12", "https://evil.com/org/repo/pull/1",
                     "github.com/org/repo/pull/1", "https://github.com/org/repo/pull/abc"):
            with self.assertRaises(InvalidPullLink):
                parse_pull_link(link)


class DiffUrlTest(unittest.TestCase):
    def setUp(self):
        self.ref = PullRef("org/repo", 7)
        self.anchor = "diff-" + hashlib.sha256(b"src/a.php").hexdigest()

    def test_single_line(self):
        self.assertEqual(diff_url(self.ref, "src/a.php", 42),
                         f"https://github.com/org/repo/pull/7/files#{self.anchor}R42")

    def test_range(self):
        self.assertTrue(diff_url(self.ref, "src/a.php", 42, 40).endswith(f"{self.anchor}R40-R42"))

    def test_without_path_points_to_files_tab(self):
        self.assertEqual(diff_url(self.ref, None, None), "https://github.com/org/repo/pull/7/files")


if __name__ == "__main__":
    unittest.main()
