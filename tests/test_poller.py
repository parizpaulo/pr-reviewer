import unittest
from unittest import mock

from pr_reviewer import poller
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


if __name__ == "__main__":
    unittest.main()
