import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest import mock

from pr_reviewer.claude_runner import ClaudeError, ClaudeResult
from pr_reviewer.gh import GhError
from pr_reviewer.ui import service as service_module
from pr_reviewer.ui.service import ReviewService, UiError, extract_findings
from pr_reviewer.diff import parse_pull_files
from pr_reviewer.ui.store import UiStore

from .helpers import make_config

URL = "https://github.com/org/repo/pull/10"
PULL = {"number": 10, "state": "open", "title": "Fix", "user": {"login": "dev1"},
        "head": {"sha": "abc1234567"}, "base": {"ref": "staging"}}
FILES = [{"filename": "src/a.php", "status": "modified", "additions": 2, "deletions": 0,
          "patch": "@@ -1,1 +1,3 @@\n ctx\n+one\n+two"},
         {"filename": "tests/ATest.php", "status": "added", "additions": 5, "deletions": 0,
          "patch": "@@ -0,0 +1,1 @@\n+x"}]
OUTPUT = {
    "comments": [
        {"path": "src/a.php", "line": 2, "body": "Pode dar null.", "severity": "AJUSTA",
         "source": "ambas", "title": "Null possível"},
        {"path": "src/a.php", "line": 3, "start_line": 2, "body": "Bloqueia isso.",
         "severity": "BLOQUEIA"},
        {"path": "src/a.php", "line": 99, "body": "Fora do diff."},
        {"path": "tests/ATest.php", "line": 1, "body": "Teste ignorado."},
    ],
    "general": [{"body": "Faltou teste de regressão.", "severity": "AJUSTA"}, "Texto solto."],
    "report_markdown": "# relatório",
}


@contextmanager
def fake_checkout(*_args, **_kwargs):
    yield Path("/tmp")


class ExtractFindingsTest(unittest.TestCase):
    def test_classifies_and_orders_findings(self):
        findings = extract_findings(OUTPUT, parse_pull_files(FILES), ("tests/*",))
        self.assertEqual(findings[0]["severity"], "BLOQUEIA")
        self.assertEqual(findings[0]["start_line"], 2)
        by_body = {item["body"]: item for item in findings}
        self.assertTrue(by_body["Pode dar null."]["diff_valid"])
        self.assertFalse(by_body["Fora do diff."]["diff_valid"])
        self.assertNotIn("Teste ignorado.", by_body)
        self.assertEqual(by_body["Texto solto."]["kind"], "general")
        self.assertEqual(len(findings), 5)


class ReviewServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        data_dir = Path(self.tmp.name)
        config = make_config(ignore={"globs": ["tests/*"]})
        self.config = replace(config, repos=(replace(config.repos[0], local_path=data_dir),),
                              data_dir=data_dir)
        self.store = UiStore(":memory:")
        self.gh = mock.patch.object(service_module, "gh").start()
        self.gh.GhError = GhError
        self.gh.get_pull.return_value = PULL
        self.gh.list_pull_files.return_value = FILES
        self.gh.post_review_comment.return_value = {"id": 901, "html_url": "https://gh/inline"}
        self.gh.create_issue_comment.return_value = {"id": 902, "html_url": "https://gh/general"}
        mock.patch.object(service_module, "checkout", fake_checkout).start()
        self.addCleanup(mock.patch.stopall)
        self.runner = mock.Mock(return_value=ClaudeResult(OUTPUT, 0.8, 30.0, {}))
        self.spawned = []
        self.service = ReviewService(self.config, self.store, runner=self.runner,
                                     spawn=lambda target, *args: self.spawned.append((target, args)))

    def run_review(self, **overrides):
        params = {"url": URL, "model": "sonnet", "effort": "medium", "max_budget_usd": 2}
        params.update(overrides)
        review_id = self.service.start_review(**params)
        target, args = self.spawned.pop()
        target(*args)
        return self.service.review_detail(review_id)

    def finding(self, review, body):
        return next(item for item in review["findings"] if item["body"] == body)

    def test_review_never_posts_anything_by_itself(self):
        review = self.run_review()
        self.assertEqual(review["status"], "done")
        self.assertEqual(len(review["findings"]), 5)
        self.gh.post_review_comment.assert_not_called()
        self.gh.create_issue_comment.assert_not_called()
        self.gh.post_review.assert_not_called()
        self.gh.post_issue_comment.assert_not_called()
        self.gh.add_reaction.assert_not_called()

    def test_runs_with_chosen_model_and_effort(self):
        self.run_review(model="opus", effort="high", max_budget_usd=3)
        tier = self.runner.call_args.args[1]
        self.assertEqual((tier.model, tier.effort, tier.max_budget_usd), ("opus", "high", 3.0))

    def test_invalid_inputs_are_rejected(self):
        for overrides in ({"model": "gpt"}, {"effort": "turbo"}, {"max_budget_usd": 50},
                          {"max_budget_usd": "x"}, {"url": "https://github.com/x/y/pull/1"}):
            with self.assertRaises(UiError):
                self.service.start_review(**{"url": URL, "model": "sonnet", "effort": "medium",
                                             "max_budget_usd": 2, **overrides})

    def test_only_one_review_runs_at_a_time(self):
        self.service.start_review(URL, "sonnet", "medium", 2)
        with self.assertRaises(UiError) as context:
            self.service.start_review(URL, "sonnet", "medium", 2)
        self.assertEqual(context.exception.status, 409)

    def test_rereview_covers_only_files_changed_since_the_commit(self):
        previous = self.store.create_review("org/repo", 10, URL, "sonnet", "low", 1.0)
        self.store.add_findings(previous, [{"kind": "inline", "path": "src/a.php", "line": 2, "body": "Já apontado."}])
        self.store.update_review(previous, status="done")
        with mock.patch.object(service_module, "is_ancestor", return_value=True), \
                mock.patch.object(service_module, "changed_files", return_value=["src/a.php", "tests/ATest.php", "x.php"]):
            review = self.run_review(since_sha="01d5ba1")
        prompt = self.runner.call_args.args[3]
        self.assertEqual((review["status"], review["since_sha"]), ("done", "01d5ba1"))
        self.assertIn("re-review", prompt)
        self.assertIn("desde o último review:\n- src/a.php\n\n", prompt)
        self.assertIn("src/a.php:2 — Já apontado.", prompt)

    def test_rereview_refuses_when_there_is_nothing_new(self):
        with self.assertRaises(UiError) as context:
            self.service.start_review(URL, "sonnet", "medium", 2, since_sha="abc1234567")
        self.assertEqual(context.exception.status, 409)
        with self.assertRaises(UiError):
            self.service.start_review(URL, "sonnet", "medium", 2, since_sha="not a sha")

    def test_rereview_after_force_push_fails_with_clear_message(self):
        with mock.patch.object(service_module, "is_ancestor", return_value=False):
            review = self.run_review(since_sha="01d5ba1")
        self.assertEqual(review["status"], "error")
        self.assertIn("force push", review["error"])
        self.runner.assert_not_called()

    def test_tokens_are_stored_with_the_review(self):
        raw = {"modelUsage": {"opus": {"inputTokens": 1, "outputTokens": 2, "cacheReadInputTokens": 3,
                                       "cacheCreationInputTokens": 4}}}
        self.runner.return_value = ClaudeResult(OUTPUT, 0.8, 30.0, raw)
        review = self.run_review()
        self.assertEqual((review["input_tokens"], review["output_tokens"], review["cache_read_tokens"],
                          review["cache_write_tokens"]), (1, 2, 3, 4))
        self.assertEqual(self.store.list_reviews()[0]["total_tokens"], 10)

    def test_claude_failure_is_recorded_with_cost(self):
        self.runner.side_effect = ClaudeError("estourou", 1.1)
        review = self.run_review()
        self.assertEqual((review["status"], review["cost_usd"]), ("error", 1.1))

    def test_publish_requires_approval(self):
        review = self.run_review()
        finding = self.finding(review, "Pode dar null.")
        with self.assertRaises(UiError):
            self.service.publish(finding["id"])
        self.gh.post_review_comment.assert_not_called()

    def test_publish_inline_with_edited_body_once(self):
        review = self.run_review()
        finding = self.finding(review, "Pode dar null.")
        self.service.update_finding(finding["id"], body="Valida null aqui, @dev1.", status="approved")
        posted = self.service.publish(finding["id"])
        payload = self.gh.post_review_comment.call_args.args[2]
        self.assertEqual((payload["path"], payload["line"], payload["commit_id"]),
                         ("src/a.php", 2, "abc1234567"))
        self.assertEqual(payload["body"], "Valida null aqui, @​dev1.")
        self.assertEqual(posted["status"], "posted")
        self.assertEqual(posted["posted_url"], "https://gh/inline")
        self.service.publish(finding["id"])
        self.gh.post_review_comment.assert_called_once()
        tracked = self.store.query("SELECT * FROM posted_comments")[0]
        self.assertEqual((tracked["comment_id"], tracked["kind"], tracked["source"], tracked["severity"]),
                         (901, "review", "ui", "AJUSTA"))

    def test_finding_outside_diff_goes_as_general_comment(self):
        review = self.run_review()
        finding = self.finding(review, "Fora do diff.")
        self.assertEqual(finding["destination"], "general")
        self.service.update_finding(finding["id"], status="approved")
        self.service.publish(finding["id"])
        self.gh.post_review_comment.assert_not_called()
        self.assertIn("`src/a.php:99` — Fora do diff.", self.gh.create_issue_comment.call_args.args[2])

    def test_failed_publish_returns_to_approved(self):
        self.gh.post_review_comment.side_effect = GhError(["api"], 1, "HTTP 500")
        review = self.run_review()
        finding = self.finding(review, "Pode dar null.")
        self.service.update_finding(finding["id"], status="approved")
        with self.assertRaises(UiError):
            self.service.publish(finding["id"])
        self.assertEqual(self.store.get_finding(finding["id"])["status"], "approved")

    def test_secret_in_edited_body_is_never_published(self):
        review = self.run_review()
        finding = self.finding(review, "Pode dar null.")
        self.service.update_finding(finding["id"], body="ghp_" + "a" * 36, status="approved")
        with self.assertRaises(UiError):
            self.service.publish(finding["id"])
        self.gh.post_review_comment.assert_not_called()

    def test_posted_finding_is_frozen(self):
        review = self.run_review()
        finding = self.finding(review, "Texto solto.")
        self.service.update_finding(finding["id"], status="approved")
        self.service.publish(finding["id"])
        with self.assertRaises(UiError):
            self.service.update_finding(finding["id"], body="outro")


if __name__ == "__main__":
    unittest.main()
