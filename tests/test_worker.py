import itertools
import json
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
        self.gh.add_reaction.side_effect = itertools.count(101)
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
        self.run_review.side_effect = ClaudeError("claude passou de 25 min", None,
                                                  "estourou o tempo de 25 min")
        self.process()
        self.assertIn("estourou o tempo de 25 min", self.gh.post_issue_comment.call_args.args[2])
        self.assertEqual(self.reactions(), ["eyes", "confused"])
        self.assertEqual(self.state.summary()["jobs"], {"error": 1})
        self.assertFalse(self.state.has_review("org/repo", 10, "abc1234567"))

    def rereview_setup(self, changed, is_ancestor=True):
        self.state.record_review("org/repo", 10, "old1234567", 1, 1, 1.0, None)
        self.state._execute("UPDATE reviews SET finished_at = '2026-01-01T00:00:00Z'")
        mock.patch.object(worker_module, "is_ancestor", return_value=is_ancestor).start()
        mock.patch.object(worker_module, "changed_files", return_value=changed).start()
        mock.patch.object(worker_module, "_numstat",
                          side_effect=lambda _repo, _start, _end, paths: {p: 5 for p in paths}).start()
        self.gh.list_review_comments.return_value = [
            {"path": "src/a.php", "line": 2, "body": "Faltou guard.", "user": {"login": "parizpaulo"}},
            {"path": "src/a.php", "line": 3, "body": "Resposta do dev.", "user": {"login": "dev1"}},
        ]
        self.gh.list_reviews.return_value = [
            {"body": "Review automático.\n- Faltou teste de regressão.", "user": {"login": "parizpaulo"}},
        ]

    def prompt_sent(self):
        return self.run_review.call_args.args[3]

    def test_rereview_focuses_on_new_commits_and_lists_previous_comments(self):
        self.rereview_setup(["src/a.php", "tests/ATest.php", "outside.php"])
        self.process()
        prompt = self.prompt_sent()
        self.assertIn("/greenn-review old1234567..abc1234567", prompt)
        self.assertIn("- src/a.php\n", prompt)
        self.assertNotIn("- outside.php", prompt)
        self.assertIn("src/a.php:2 — Faltou guard.", prompt)
        self.assertIn("- Faltou teste de regressão.", prompt)
        self.assertNotIn("Resposta do dev.", prompt)
        self.assertNotIn("{", prompt.split("```suggestion")[0])

    def test_rereview_without_production_changes_skips_claude(self):
        self.rereview_setup(["tests/ATest.php"])
        self.process()
        self.run_review.assert_not_called()
        self.assertIn("Nada novo", self.gh.post_issue_comment.call_args.args[2])
        self.assertEqual(self.reactions(), ["eyes", "rocket"])
        self.assertEqual(self.state.count_claude_runs_since(worker_module.utc_now().replace(year=2000)), 0)

    def test_rewritten_history_falls_back_to_full_review(self):
        self.rereview_setup(["src/a.php"], is_ancestor=False)
        self.process()
        prompt = self.prompt_sent()
        self.assertIn("/greenn-review 10`", prompt)
        self.assertNotIn("Já apontado", prompt)

    def tier_sent(self):
        return self.run_review.call_args.args[1]

    def test_small_pull_runs_on_cheap_tier(self):
        self.process()
        self.assertEqual(self.tier_sent().name, "small")

    def test_rereview_tier_uses_only_new_changes(self):
        self.gh.list_pull_files.return_value = [dict(FILES[0], additions=90)]
        self.rereview_setup(["src/a.php"])
        self.process()
        self.assertEqual(self.tier_sent().name, "small")

    def test_claude_cost_counts_even_on_failure(self):
        self.run_review.side_effect = ClaudeError("estourou orçamento", cost_usd=1.5)
        self.process()
        self.assertEqual(self.state.cost_since(worker_module.utc_now().replace(year=2000)), 1.5)

    def test_daily_budget_blocks_before_claude(self):
        job_id = self.state.enqueue_job("org/repo", 99, 1)
        self.state.mark_claude_invoked(job_id)
        self.state.set_job_cost(job_id, 10.0)
        self.state.finish_job(job_id, "done")
        self.process()
        self.run_review.assert_not_called()
        self.assertIn("Orçamento diário", self.gh.post_issue_comment.call_args.args[2])

    def test_internal_error_details_stay_out_of_the_pull(self):
        self.run_review.side_effect = ClaudeError("stderr com /home/x/.config e detalhes")
        self.process()
        reply = self.gh.post_issue_comment.call_args.args[2]
        self.assertNotIn("/home/x", reply)
        self.assertIn("erro interno", reply)

    def test_output_with_secret_is_never_posted(self):
        leaked = dict(OUTPUT, comments=[{"path": "src/a.php", "line": 2,
                                         "body": "token: ghp_" + "a" * 36}])
        self.run_review.return_value = ClaudeResult(leaked, 1.0, 1.0, {"permission_denials": []})
        self.process()
        self.gh.post_review.assert_not_called()
        self.assertIn("segredo", self.gh.post_issue_comment.call_args.args[2])

    def test_failed_post_reuses_paid_claude_output_on_retry(self):
        self.gh.post_review.side_effect = [GhError(["api"], 1, "HTTP 502"), 600]
        self.process(comment_id=1)
        self.process(comment_id=2)
        self.run_review.assert_called_once()
        self.assertTrue(self.state.has_review("org/repo", 10, "abc1234567"))

    def test_projected_cost_over_daily_budget_skips_claude(self):
        job_id = self.state.enqueue_job("org/repo", 99, 1)
        self.state.mark_claude_invoked(job_id)
        self.state.set_job_cost(job_id, 9.5)
        self.state.finish_job(job_id, "done")
        self.process()
        self.run_review.assert_not_called()
        self.assertIn("Orçamento diário", self.gh.post_issue_comment.call_args.args[2])

    def test_review_records_requester_model_and_tokens(self):
        usage = {"modelUsage": {"sonnet": {"inputTokens": 5, "outputTokens": 7, "cacheReadInputTokens": 100,
                                           "cacheCreationInputTokens": 20}}}
        self.run_review.return_value = ClaudeResult(OUTPUT, 0.4, 10.0, {"permission_denials": [], **usage})
        self.state.mark_comment_processed(77, "org/repo", 10, "dev1", "trigger")
        self.process()
        row = dict(self.state._execute("SELECT * FROM reviews").fetchone())
        self.assertEqual((row["requester"], row["model"], row["title"]), ("dev1", "sonnet", None))
        self.assertEqual((row["input_tokens"], row["output_tokens"], row["cache_read_tokens"],
                          row["cache_write_tokens"]), (5, 7, 100, 20))

    def test_paused_daemon_does_not_claim_jobs(self):
        self.state.set_status("paused", "1")
        self.state.enqueue_job("org/repo", 10, 77)
        self.assertFalse(Worker(self.config, self.state).run_next())
        self.run_review.assert_not_called()

    def test_posted_inline_comments_are_tracked_with_metadata(self):
        output = dict(OUTPUT, comments=[dict(OUTPUT["comments"][0], severity="AJUSTA", source="ambas")])
        self.run_review.return_value = ClaudeResult(output, 0.4, 10.0, {"permission_denials": []})
        self.gh.list_comments_of_review.return_value = [{"id": 501, "path": "src/a.php", "line": 2}]
        self.process()
        row = self.state.query("SELECT * FROM posted_comments")[0]
        self.assertEqual((row["comment_id"], row["source"], row["severity"], row["skill"], row["head_sha"]),
                         (501, "auto", "AJUSTA", "ambas", "abc1234567"))

    def test_manual_job_does_not_touch_reactions(self):
        self.process(comment_id=0)
        self.gh.add_reaction.assert_not_called()
        self.gh.post_review.assert_called_once()


CLEAN_OUTPUT = {"comments": [], "general": [], "report_markdown": "# r"}


class AutoApproveTest(unittest.TestCase):
    process = WorkerTest.process

    def setUp(self):
        WorkerTest.setUp(self)
        self.config = replace(self.config, auto_approve=True)
        self.gh.get_pull.return_value = dict(PULL, user={"login": "dev1"})
        self.gh.has_open_threads_by.return_value = False
        self.run_review.return_value = ClaudeResult(CLEAN_OUTPUT, 0.4, 10.0, {"permission_denials": []})

    def posted(self):
        return self.gh.post_review.call_args.args[2]

    def test_clean_review_approves_when_enabled(self):
        self.process()
        self.assertEqual(self.posted()["event"], "APPROVE")
        self.assertEqual(self.posted()["body"], worker_module.messages.ALL_GOOD)

    def test_clean_review_comments_when_disabled(self):
        self.config = replace(self.config, auto_approve=False)
        self.process()
        self.assertEqual(self.posted()["event"], "COMMENT")
        self.gh.has_open_threads_by.assert_not_called()

    def test_review_with_findings_never_approves(self):
        self.run_review.return_value = ClaudeResult(OUTPUT, 0.4, 10.0, {"permission_denials": []})
        self.process()
        self.assertEqual(self.posted()["event"], "COMMENT")

    def test_open_thread_blocks_approve(self):
        self.gh.has_open_threads_by.return_value = True
        self.process()
        self.assertEqual(self.posted()["event"], "COMMENT")
        self.gh.has_open_threads_by.assert_called_once_with("org/repo", 10, "parizpaulo")

    def test_own_pull_is_not_approved(self):
        self.gh.get_pull.return_value = dict(PULL, user={"login": "ParizPaulo"})
        self.process()
        self.assertEqual(self.posted()["event"], "COMMENT")

    def test_thread_lookup_failure_falls_back_to_comment(self):
        self.gh.has_open_threads_by.side_effect = GhError(["api"], 1, "HTTP 502")
        self.process()
        self.assertEqual(self.posted()["event"], "COMMENT")
        self.gh.post_review.assert_called_once()

    def test_pull_without_user_still_checks_threads(self):
        self.gh.get_pull.return_value = PULL
        self.process()
        self.assertEqual(self.posted()["event"], "APPROVE")
        self.gh.has_open_threads_by.assert_called_once()

    def test_dry_run_writes_approve_event(self):
        job_id = self.state.enqueue_job("org/repo", 10, 77)
        Worker(self.config, self.state, dry_run=True).process(self.state.claim_job(job_id))
        written = (self.config.data_dir / "dry-run" / "org-repo-10.json").read_text()
        self.assertEqual(json.loads(written)["event"], "APPROVE")
        self.gh.post_review.assert_not_called()


if __name__ == "__main__":
    unittest.main()
