import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest import mock

from pr_reviewer import worker as worker_module
from pr_reviewer.claude_runner import ClaudeError, ClaudeResult
from pr_reviewer.gh import GhError
from pr_reviewer.state import State
from pr_reviewer.worker import Worker

from .helpers import make_config

PULL = {"number": 10, "state": "open", "head": {"sha": "abc1234567"}, "base": {"ref": "staging"}}
FILES = [{"filename": "src/a.php", "status": "modified", "additions": 2, "deletions": 0,
          "patch": "@@ -1,1 +1,3 @@\n ctx\n+one\n+two"}]
OUTPUT = {"comments": [{"path": "src/a.php", "line": 2, "body": "Pode dar null."}],
          "general": [], "report_markdown": "# relatório"}


@contextmanager
def fake_checkout(*_args):
    yield Path("/tmp")


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        data_dir = Path(self.tmp.name)
        config = make_config()
        repo = replace(config.repos[0], local_path=data_dir)
        self.config = replace(config, repos=(repo,), data_dir=data_dir)
        self.state = State(":memory:")
        self.gh = mock.patch.object(worker_module, "gh", wraps=None).start()
        self.gh.GhError = GhError
        self.gh.get_pull.return_value = PULL
        self.gh.list_pull_files.return_value = FILES
        self.gh.add_reaction.side_effect = [101, 102, 103]
        self.gh.post_review.return_value = 555
        mock.patch.object(worker_module, "checkout", fake_checkout).start()
        self.run_review = mock.patch.object(worker_module, "run_review").start()
        self.run_review.return_value = ClaudeResult(OUTPUT, 1.2, 60.0, {"permission_denials": []})
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(self.tmp.cleanup)

    def process(self, comment_id=77):
        job_id = self.state.enqueue_job("org/repo", 10, comment_id)
        Worker(self.config, self.state).process(self.state.claim_job(job_id))

    def reactions(self):
        return [call.args[2] for call in self.gh.add_reaction.call_args_list]

    def test_success_posts_one_review_and_swaps_reaction(self):
        self.process()
        payload = self.gh.post_review.call_args.args[2]
        self.assertEqual(payload["comments"][0]["line"], 2)
        self.assertEqual(self.reactions(), ["eyes", "rocket"])
        self.gh.remove_reaction.assert_called_once_with("org/repo", 77, 101)
        self.assertTrue(self.state.has_review("org/repo", 10, "abc1234567"))
        self.assertTrue((self.config.data_dir / "reports" / "org-repo-10-abc1234-job1.md").exists())

    def test_same_sha_replies_without_running_claude(self):
        self.state.record_review("org/repo", 10, "abc1234567", 1, 0, 1.0, None)
        self.process()
        self.run_review.assert_not_called()
        self.assertIn("Já revisado", self.gh.post_issue_comment.call_args.args[2])
        self.assertEqual(self.reactions(), ["eyes", "rocket"])

    def test_inline_rejection_falls_back_to_body_only(self):
        self.gh.post_review.side_effect = [GhError(["api"], 1, "HTTP 422: Unprocessable"), 556]
        self.process()
        fallback = self.gh.post_review.call_args_list[1].args[2]
        self.assertNotIn("comments", fallback)
        self.assertIn("`src/a.php:2`", fallback["body"])

    def test_claude_failure_replies_and_marks_error(self):
        self.run_review.side_effect = ClaudeError("claude passou de 25 min")
        self.process()
        self.assertIn("claude passou de 25 min", self.gh.post_issue_comment.call_args.args[2])
        self.assertEqual(self.reactions(), ["eyes", "confused"])
        self.assertEqual(self.state.summary()["jobs"], {"error": 1})
        self.assertFalse(self.state.has_review("org/repo", 10, "abc1234567"))

    def test_manual_job_does_not_touch_reactions(self):
        self.process(comment_id=0)
        self.gh.add_reaction.assert_not_called()
        self.gh.post_review.assert_called_once()


if __name__ == "__main__":
    unittest.main()
