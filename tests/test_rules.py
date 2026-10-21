import unittest
from datetime import timedelta

from pr_reviewer.rules import (REACTION_SUCCESS, check_before_review, count_diff_lines,
                               is_ignored, reviewable_files)
from pr_reviewer.state import State, utc_now

from .helpers import make_config


def make_pull(sha="abc1234", state="open"):
    return {"number": 10, "state": state, "head": {"sha": sha}}


def make_files(additions=10):
    return [
        {"filename": "src/a.php", "additions": additions, "deletions": 0},
        {"filename": "composer.lock", "additions": 5000, "deletions": 0},
        {"filename": "dist/app.min.js", "additions": 5000, "deletions": 0},
    ]


class IgnoreTest(unittest.TestCase):
    def test_globs_match_nested_paths(self):
        globs = ("*.lock", "dist/*", "*.png")
        self.assertTrue(is_ignored("packages/x/yarn.lock", globs))
        self.assertTrue(is_ignored("dist/js/app.js", globs))
        self.assertTrue(is_ignored("public/img/logo.png", globs))
        self.assertFalse(is_ignored("src/dist.php", globs))

    def test_ignored_files_do_not_count_towards_diff_size(self):
        files = reviewable_files(make_files(additions=7), ("*.lock", "dist/*"))
        self.assertEqual(count_diff_lines(files), 7)


class CheckBeforeReviewTest(unittest.TestCase):
    def setUp(self):
        self.config = make_config()
        self.state = State(":memory:")
        self.now = utc_now()

    def check(self, pull=None, files=None):
        return check_before_review(self.config, self.state, "org/repo", pull or make_pull(),
                                   files if files is not None else make_files(), self.now)

    def test_passes_when_nothing_blocks(self):
        self.assertIsNone(self.check())

    def test_closed_pull_is_rejected(self):
        self.assertEqual(self.check(pull=make_pull(state="closed")).code, "closed")

    def test_same_sha_is_rejected_with_success_reaction(self):
        self.state.record_review("org/repo", 10, "abc1234", 1, 0, 1.0, None)
        rejection = self.check()
        self.assertEqual(rejection.code, "already_reviewed")
        self.assertEqual(rejection.reaction, REACTION_SUCCESS)

    def test_force_ignores_sha_and_cooldown(self):
        self.state.record_review("org/repo", 10, "abc1234", 1, 0, 1.0, None)
        rejection = check_before_review(self.config, self.state, "org/repo", make_pull(),
                                        make_files(), self.now, force=True)
        self.assertIsNone(rejection)

    def test_new_sha_inside_cooldown_is_rejected(self):
        self.state.record_review("org/repo", 10, "old", 1, 0, 1.0, None)
        self.assertEqual(self.check(pull=make_pull(sha="new")).code, "cooldown")

    def test_new_sha_after_cooldown_passes(self):
        self.state.record_review("org/repo", 10, "old", 1, 0, 1.0, None)
        self.now += timedelta(minutes=31)
        self.assertIsNone(self.check(pull=make_pull(sha="new")))

    def test_daily_limit_counts_claude_runs(self):
        for pr in (1, 2):
            job_id = self.state.enqueue_job("org/repo", pr, pr)
            self.state.mark_claude_invoked(job_id)
        self.assertEqual(self.check().code, "daily_limit")

    def test_pull_without_production_code_is_skipped(self):
        files = [{"filename": "composer.lock", "additions": 3, "deletions": 0}]
        rejection = self.check(files=files)
        self.assertEqual(rejection.code, "no_production_code")
        self.assertEqual(rejection.reaction, REACTION_SUCCESS)

    def test_large_diff_is_rejected(self):
        self.assertEqual(self.check(files=make_files(additions=101)).code, "diff_too_large")


if __name__ == "__main__":
    unittest.main()
