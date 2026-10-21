import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from pr_reviewer import digest, feedback
from pr_reviewer.state import State, to_iso, utc_now
from pr_reviewer.ui import daemon_status, insights
from pr_reviewer.ui.store import UiStore

from .helpers import make_config

DIFF = """diff --git a/src/a.php b/src/a.php
@@ -40,2 +40,3 @@ class A
-old
+new
@@ -90 +91 @@
-x
+y
"""


class OutcomeTest(unittest.TestCase):
    def row(self, **values):
        return {"up": 0, "down": 0, "resolved": 0, "code_changed": 0, **values}

    def test_outcomes(self):
        self.assertEqual(feedback.outcome(self.row(resolved=1)), "useful")
        self.assertEqual(feedback.outcome(self.row(code_changed=1)), "useful")
        self.assertEqual(feedback.outcome(self.row(up=1, down=1)), "useful")
        self.assertEqual(feedback.outcome(self.row(down=1)), "rejected")
        self.assertEqual(feedback.outcome(self.row()), "no_signal")

    def test_changed_near_uses_old_side_with_margin(self):
        self.assertTrue(feedback.changed_near(DIFF, 43))
        self.assertTrue(feedback.changed_near(DIFF, 90))
        self.assertFalse(feedback.changed_near(DIFF, 60))
        self.assertFalse(feedback.changed_near("", 10))


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = State(Path(self.tmp.name) / "state.db")
        self.config = make_config()
        feedback.record(self.state.execute, 1, "review", "auto", "org/repo", 10, "old", "src/a.php", 42,
                        "AJUSTA", "ambas", "opus")
        feedback.record(self.state.execute, 2, "issue", "ui", "org/repo", 10, "old", None, None,
                        "BLOQUEIA", "greenn-review", "sonnet")
        self.gh = mock.patch.object(feedback, "gh").start()
        self.addCleanup(mock.patch.stopall)
        self.gh.GhError = Exception
        self.gh.get_pull.return_value = {"state": "open", "head": {"sha": "new"}}
        self.gh.graphql.return_value = {"data": {"repository": {"pullRequest": {"reviewThreads": {
            "pageInfo": {"hasNextPage": False, "endCursor": None},
            "nodes": [{"isResolved": True, "comments": {"nodes": [{"databaseId": 1}]}}]}}}}}
        self.gh.api_paginated.side_effect = lambda path, params: (
            [{"content": "-1", "user": {"login": "dev1"}}, {"content": "+1", "user": {"login": "parizpaulo"}}]
            if "/issues/" in path else [])

    def rows(self):
        return {row["comment_id"]: row for row in self.state.query("SELECT * FROM posted_comments")}

    def test_collect_reads_threads_and_reactions_ignoring_own(self):
        result = feedback.collect(self.config, self.state.query, self.state.execute)
        rows = self.rows()
        self.assertEqual(result["checked"], 2)
        self.assertEqual((rows[1]["resolved"], rows[1]["final"]), (1, 0))
        self.assertEqual((rows[2]["up"], rows[2]["down"]), (0, 1))
        self.assertEqual(feedback.outcome(rows[2]), "rejected")

    def test_closed_pull_finalizes_tracking(self):
        self.gh.get_pull.return_value = {"state": "closed", "head": {"sha": "new"}}
        feedback.collect(self.config, self.state.query, self.state.execute)
        self.assertEqual({row["final"] for row in self.rows().values()}, {1})
        self.gh.get_pull.reset_mock()
        feedback.collect(self.config, self.state.query, self.state.execute)
        self.gh.get_pull.assert_not_called()

    def test_quality_report_groups_outcomes(self):
        feedback.collect(self.config, self.state.query, self.state.execute)
        today = date.today().isoformat()
        report = insights.quality(UiStore(Path(self.tmp.name) / "state.db"), today, today)
        self.assertEqual((report["totals"]["posted"], report["totals"]["useful"], report["totals"]["rejected"]),
                         (2, 1, 1))
        self.assertEqual(report["totals"]["precision"], 0.5)
        self.assertEqual({item["name"] for item in report["by_source"]}, {"automático", "interface"})


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = UiStore(Path(self.tmp.name) / "state.db")
        self.config = make_config()

    def test_previous_week_is_monday_to_sunday(self):
        self.assertEqual(digest.previous_week(date(2026, 10, 21)), (date(2026, 10, 12), date(2026, 10, 18)))
        self.assertEqual(digest.week_key(date(2026, 10, 12)), "2026-W42")

    def test_generates_once_after_monday_morning(self):
        local = datetime.now().astimezone().tzinfo
        early = datetime(2026, 10, 19, 7, 0, tzinfo=local)
        later = datetime(2026, 10, 19, 9, 0, tzinfo=local)
        with mock.patch.object(digest, "notify") as notify:
            self.assertIsNone(digest.generate_if_due(self.state, self.config, early))
            self.assertEqual(digest.generate_if_due(self.state, self.config, later), "2026-W42")
            self.assertIsNone(digest.generate_if_due(self.state, self.config, later + timedelta(days=2)))
        notify.assert_called_once()
        markdown = self.state.query("SELECT markdown FROM digests")[0]["markdown"]
        self.assertIn("Resumo da semana 12/10 a 18/10", markdown)


class DaemonStatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "state.db"
        self.state = State(path)
        self.store = UiStore(path)
        self.config = make_config()
        daemon_status._cache.clear()
        self.addCleanup(daemon_status._cache.clear)

    def snapshot(self, service="active", gh_ok=True):
        with mock.patch.object(daemon_status, "_service_state", return_value=service), \
                mock.patch.object(daemon_status, "_gh_ok", return_value=gh_ok):
            return daemon_status.snapshot(self.config, self.store)

    def test_healthy_daemon_has_no_alerts(self):
        self.state.set_status("last_poll_at", to_iso(utc_now()))
        self.assertEqual(self.snapshot()["alerts"], [])

    def test_alerts_for_stopped_service_gh_and_pause(self):
        daemon_status.set_paused(self.store, True)
        texts = " ".join(alert["text"] for alert in self.snapshot(service="inactive", gh_ok=False)["alerts"])
        self.assertIn("não está rodando", texts)
        self.assertIn("gh está sem login", texts)
        self.assertIn("pausado", texts)
        self.assertTrue(self.state.is_paused())

    def test_stale_poll_is_reported(self):
        self.state.set_status("last_poll_at", to_iso(utc_now() - timedelta(minutes=30)))
        self.assertIn("30 min", self.snapshot()["alerts"][0]["text"])


if __name__ == "__main__":
    unittest.main()
