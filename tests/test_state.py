import unittest
from datetime import timedelta

from pr_reviewer.state import State, utc_now


class StateTest(unittest.TestCase):
    def setUp(self):
        self.state = State(":memory:")

    def test_jobs_are_claimed_in_fifo_order(self):
        first = self.state.enqueue_job("org/repo", 1, 100)
        second = self.state.enqueue_job("org/repo", 2, 200)
        self.assertEqual(self.state.claim_next_job().id, first)
        self.assertEqual(self.state.claim_next_job().id, second)
        self.assertIsNone(self.state.claim_next_job())

    def test_pr_accepts_new_job_after_previous_finishes(self):
        job_id = self.state.enqueue_job("org/repo", 1, 100)
        self.state.claim_next_job()
        self.assertIsNone(self.state.enqueue_job("org/repo", 1, 101))
        self.state.finish_job(job_id, "done")
        self.assertIsNotNone(self.state.enqueue_job("org/repo", 1, 102))

    def test_interrupted_running_jobs_become_errors(self):
        self.state.enqueue_job("org/repo", 1, 100)
        self.state.enqueue_job("org/repo", 2, 200)
        running = self.state.claim_next_job()
        interrupted = self.state.fail_interrupted_jobs()
        self.assertEqual([job.id for job in interrupted], [running.id])
        self.assertEqual(self.state.summary()["jobs"], {"error": 1, "queued": 1})

    def test_counts_only_jobs_that_invoked_claude(self):
        invoked = self.state.enqueue_job("org/repo", 1, 100)
        self.state.enqueue_job("org/repo", 2, 200)
        self.state.mark_claude_invoked(invoked)
        self.assertEqual(self.state.count_claude_runs_since(utc_now() - timedelta(hours=1)), 1)
        self.assertEqual(self.state.count_claude_runs_since(utc_now() + timedelta(hours=1)), 0)

    def test_review_lookup_by_sha(self):
        self.state.record_review("org/repo", 1, "abc", 9, 3, 12.5, 1.2)
        self.assertTrue(self.state.has_review("org/repo", 1, "abc"))
        self.assertFalse(self.state.has_review("org/repo", 1, "def"))
        self.assertIsNotNone(self.state.last_review_at("org/repo", 1))
        self.assertIsNone(self.state.last_review_at("org/repo", 2))


if __name__ == "__main__":
    unittest.main()
