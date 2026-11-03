import unittest
from pathlib import Path
from unittest import mock

from pr_reviewer import poller
from pr_reviewer.config import ConfigError, load_config
from pr_reviewer.gh import GhError
from pr_reviewer.poller import Verdict, classify_comment, next_cursor, poll_repo
from pr_reviewer.state import State

from .helpers import make_comment, make_config


class ClassifyCommentTest(unittest.TestCase):
    def setUp(self):
        self.config = make_config()

    def test_exact_command_from_allowlisted_user_triggers(self):
        result = classify_comment(make_comment(pr=42), self.config)
        self.assertEqual(result.verdict, Verdict.TRIGGER)
        self.assertEqual(result.pr, 42)

    def test_command_ignores_surrounding_whitespace_and_case(self):
        comment = make_comment(body="  @ParizPaulo Review\n", login="DEV1")
        self.assertEqual(classify_comment(comment, self.config).verdict, Verdict.TRIGGER)

    def test_mention_inside_other_text_is_not_command(self):
        comment = make_comment(body="@parizpaulo review quando puder")
        self.assertEqual(classify_comment(comment, self.config).verdict, Verdict.NOT_COMMAND)

    def test_user_outside_allowlist_is_rejected(self):
        comment = make_comment(login="stranger")
        self.assertEqual(classify_comment(comment, self.config).verdict, Verdict.NOT_ALLOWED)

    def test_issue_comment_is_not_pull_request(self):
        comment = make_comment(kind="issues")
        self.assertEqual(classify_comment(comment, self.config).verdict,
                         Verdict.NOT_PULL_REQUEST)


class NextCursorTest(unittest.TestCase):
    def test_moves_to_newest_minus_overlap(self):
        comments = [make_comment(updated_at="2026-10-21T12:00:00Z"),
                    make_comment(updated_at="2026-10-21T12:10:00Z")]
        self.assertEqual(next_cursor("2026-10-21T11:00:00Z", comments), "2026-10-21T12:08:00Z")

    def test_never_moves_backwards(self):
        comments = [make_comment(updated_at="2026-10-21T12:00:00Z")]
        self.assertEqual(next_cursor("2026-10-21T12:30:00Z", comments), "2026-10-21T12:30:00Z")

    def test_keeps_cursor_without_comments(self):
        self.assertEqual(next_cursor("2026-10-21T12:30:00Z", []), "2026-10-21T12:30:00Z")


class PollRepoTest(unittest.TestCase):
    def setUp(self):
        self.config = make_config()
        self.state = State(":memory:")

    def poll(self, comments):
        with mock.patch.object(poller.gh, "list_issue_comments", return_value=comments):
            return poll_repo("org/repo", self.config, self.state)

    def test_first_poll_only_sets_cursor(self):
        with mock.patch.object(poller.gh, "list_issue_comments") as list_comments:
            self.assertEqual(poll_repo("org/repo", self.config, self.state), [])
        list_comments.assert_not_called()
        self.assertIsNotNone(self.state.get_cursor("org/repo"))

    def test_enqueues_trigger_once_even_when_seen_again(self):
        self.state.set_cursor("org/repo", "2026-10-21T11:00:00Z")
        comment = make_comment(comment_id=7)
        self.assertEqual(len(self.poll([comment])), 1)
        self.assertEqual(self.poll([comment]), [])

    def test_second_command_on_same_pr_while_queued_is_dropped(self):
        self.state.set_cursor("org/repo", "2026-10-21T11:00:00Z")
        enqueued = self.poll([make_comment(comment_id=1), make_comment(comment_id=2)])
        self.assertEqual(len(enqueued), 1)
        self.assertTrue(self.state.is_comment_processed(2))

    def test_non_triggers_are_not_enqueued(self):
        self.state.set_cursor("org/repo", "2026-10-21T11:00:00Z")
        comments = [make_comment(comment_id=1, body="lgtm"),
                    make_comment(comment_id=2, login="stranger")]
        self.assertEqual(self.poll(comments), [])



RELAYS = {"relays": {"@parizpaulo coderabbit review": "@coderabbitai review",
                     "@parizpaulo coderabbit pause": "@coderabbitai pause"}}


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.config = make_config(**RELAYS)
        self.state = State(":memory:")
        self.state.set_cursor("org/repo", "2026-10-21T11:00:00Z")
        self.gh = mock.patch.object(poller, "gh").start()
        self.addCleanup(mock.patch.stopall)

    def poll(self, comments, dry_run=False):
        self.gh.list_issue_comments.return_value = comments
        return poll_repo("org/repo", self.config, self.state, dry_run)

    def test_relay_command_posts_reply_once_without_job(self):
        comment = make_comment(comment_id=9, body="  @ParizPaulo  CodeRabbit review ", pr=42)
        self.assertEqual(self.poll([comment]), [])
        self.poll([comment])
        self.gh.post_issue_comment.assert_called_once_with("org/repo", 42, "@coderabbitai review")
        self.assertTrue(self.state.is_comment_processed(9))
        self.assertEqual(self.state.summary()["jobs"], {})

    def test_relay_respects_allowlist_and_exact_text(self):
        self.poll([make_comment(comment_id=1, body="@parizpaulo coderabbit pause", login="stranger"),
                   make_comment(comment_id=2, body="@parizpaulo coderabbit pause por favor"),
                   make_comment(comment_id=3, body="@parizpaulo coderabbit resume")])
        self.gh.post_issue_comment.assert_not_called()

    def test_failed_post_is_retried_on_next_poll(self):
        self.gh.GhError = GhError
        self.gh.post_issue_comment.side_effect = GhError(["api"], 1, "HTTP 502")
        comment = make_comment(comment_id=5, body="@parizpaulo coderabbit pause")
        with self.assertRaises(GhError):
            self.poll([comment])
        self.assertFalse(self.state.is_comment_processed(5))

    def test_dry_run_does_not_post(self):
        self.poll([make_comment(body="@parizpaulo coderabbit review")], dry_run=True)
        self.gh.post_issue_comment.assert_not_called()

    def test_shipped_configs_relay_coderabbit_and_coderabbitai(self):
        root = Path(__file__).resolve().parent.parent
        for name in ("config.toml", "config.example.toml"):
            relays = load_config(root / name).relays
            for command in ("review", "approve", "pause"):
                self.assertEqual(relays[f"@parizpaulo coderabbit {command}"], f"@coderabbitai {command}")
                self.assertEqual(relays[f"@parizpaulo coderabbitai {command}"], f"@coderabbitai {command}")

    def test_relay_cannot_shadow_review_trigger(self):
        with self.assertRaises(ConfigError):
            make_config(relays={"@parizpaulo review": "@coderabbitai review"})


RESOLVE = {"resolve_commands": ["@parizpaulo coderabbit resolve"]}


def make_review_comment(comment_id=50, body="@parizpaulo coderabbit resolve", login="dev1", pr=42,
                        in_reply_to_id=40, updated_at="2026-10-21T12:00:00Z"):
    return {
        "id": comment_id,
        "body": body,
        "user": {"login": login},
        "html_url": f"https://github.com/org/repo/pull/{pr}#discussion_r{comment_id}",
        "in_reply_to_id": in_reply_to_id,
        "updated_at": updated_at,
    }


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.config = make_config(**RESOLVE)
        self.state = State(":memory:")
        self.state.set_cursor("org/repo", "2026-10-21T11:00:00Z")
        self.gh = mock.patch.object(poller, "gh").start()
        self.addCleanup(mock.patch.stopall)
        self.gh.list_issue_comments.return_value = []
        self.gh.find_review_thread.return_value = {
            "id": "PRRT_1", "is_resolved": False, "root_author": "coderabbitai"}

    def poll(self, review_comments, dry_run=False):
        self.gh.list_repo_review_comments.return_value = review_comments
        return poll_repo("org/repo", self.config, self.state, dry_run)

    def test_resolves_coderabbit_thread_once(self):
        comment = make_review_comment(body="  @ParizPaulo  CodeRabbit resolve ")
        self.assertEqual(self.poll([comment]), [])
        self.poll([comment])
        self.gh.find_review_thread.assert_called_once_with("org/repo", 42, 40)
        self.gh.resolve_review_thread.assert_called_once_with("PRRT_1")
        self.assertTrue(self.state.is_comment_processed(50))
        self.assertEqual(self.state.summary()["jobs"], {})

    def test_ignores_thread_not_started_by_coderabbit(self):
        self.gh.find_review_thread.return_value = {
            "id": "PRRT_1", "is_resolved": False, "root_author": "dev2"}
        self.poll([make_review_comment()])
        self.gh.resolve_review_thread.assert_not_called()
        self.assertTrue(self.state.is_comment_processed(50))

    def test_already_resolved_thread_is_not_resolved_again(self):
        self.gh.find_review_thread.return_value = {
            "id": "PRRT_1", "is_resolved": True, "root_author": "coderabbitai[bot]"}
        self.poll([make_review_comment()])
        self.gh.resolve_review_thread.assert_not_called()
        self.assertTrue(self.state.is_comment_processed(50))

    def test_requires_allowlist_exact_text_and_reply(self):
        self.poll([make_review_comment(comment_id=1, login="stranger"),
                   make_review_comment(comment_id=2, body="@parizpaulo coderabbit resolve isso"),
                   make_review_comment(comment_id=3, in_reply_to_id=None),
                   make_review_comment(comment_id=4, body="@parizpaulo review")])
        self.gh.find_review_thread.assert_not_called()
        self.gh.resolve_review_thread.assert_not_called()
        self.assertEqual(self.state.summary()["jobs"], {})

    def test_failed_resolve_is_retried_on_next_poll(self):
        self.gh.resolve_review_thread.side_effect = GhError(["api"], 1, "HTTP 502")
        with self.assertRaises(GhError):
            self.poll([make_review_comment()])
        self.assertFalse(self.state.is_comment_processed(50))

    def test_dry_run_does_not_resolve(self):
        self.poll([make_review_comment()], dry_run=True)
        self.gh.resolve_review_thread.assert_not_called()
        self.assertFalse(self.state.is_comment_processed(50))

    def test_review_comments_move_cursor(self):
        self.poll([make_review_comment(updated_at="2026-10-21T12:10:00Z")])
        self.assertEqual(self.state.get_cursor("org/repo"), "2026-10-21T12:08:00Z")

    def test_skips_review_comments_without_resolve_commands(self):
        self.config = make_config()
        self.poll([make_review_comment()])
        self.gh.list_repo_review_comments.assert_not_called()

    def test_shipped_configs_have_resolve_commands(self):
        root = Path(__file__).resolve().parent.parent
        for name in ("config.toml", "config.example.toml"):
            commands = load_config(root / name).resolve_commands
            self.assertIn("@parizpaulo coderabbit resolve", commands)
            self.assertIn("@parizpaulo coderabbitai resolve", commands)


if __name__ == "__main__":
    unittest.main()
