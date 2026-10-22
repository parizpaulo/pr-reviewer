import unittest
from datetime import timedelta
from unittest import mock

from pr_reviewer import notifications, poller
from pr_reviewer.poller import poll_repo
from pr_reviewer.state import State, to_iso, utc_now

from .helpers import make_comment, make_config


class NotificationsTest(unittest.TestCase):
    def setUp(self):
        self.state = State(":memory:")

    def recent(self):
        return notifications.recent(self.state.query, self.state.execute)

    def test_review_request_from_poll_becomes_unread_notification(self):
        self.state.set_cursor("org/repo", "2026-10-21T11:00:00Z")
        comment = make_comment(comment_id=7, login="dev1", pr=42)
        with mock.patch.object(poller.gh, "list_issue_comments", return_value=[comment]):
            poll_repo("org/repo", make_config(), self.state)
            poll_repo("org/repo", make_config(), self.state)
        data = self.recent()
        self.assertEqual(data["unread"], 1)
        item = data["items"][0]
        self.assertEqual((item["repo"], item["pr"], item["actor"], item["job_status"]),
                         ("org/repo", 42, "dev1", "queued"))
        self.assertEqual(item["url"], comment["html_url"])

    def test_title_is_filled_when_worker_reads_the_pull(self):
        notifications.add_review_request(self.state.execute, 1, "org/repo", 5, "dev1", None)
        notifications.set_title(self.state.execute, 1, "Corrige pixel")
        self.assertEqual(self.recent()["items"][0]["title"], "Corrige pixel")

    def test_mark_all_read_clears_unread(self):
        notifications.add_review_request(self.state.execute, 1, "org/repo", 5, "dev1", None)
        notifications.add_review_request(self.state.execute, 2, "org/repo", 6, "dev2", None)
        notifications.mark_all_read(self.state.execute)
        data = self.recent()
        self.assertEqual((data["unread"], len(data["items"])), (0, 2))

    def test_notifications_older_than_three_days_are_removed(self):
        notifications.add_review_request(self.state.execute, 1, "org/repo", 5, "dev1", None)
        notifications.add_review_request(self.state.execute, 2, "org/repo", 6, "dev2", None)
        old = to_iso(utc_now() - timedelta(days=3, minutes=1))
        self.state.execute("UPDATE notifications SET created_at = ? WHERE comment_id = 1", (old,))
        items = self.recent()["items"]
        self.assertEqual([item["pr"] for item in items], [6])
        self.assertEqual(self.state.query("SELECT COUNT(*) AS total FROM notifications")[0]["total"], 1)


if __name__ == "__main__":
    unittest.main()
