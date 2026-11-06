import json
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
        return {"code_changed": 0, "reply_verdict": None, "final": 0, **values}

    def test_outcomes(self):
        self.assertEqual(feedback.outcome(self.row(code_changed=1)), "useful")
        self.assertEqual(feedback.outcome(self.row(reply_verdict="accepted")), "useful")
        self.assertEqual(feedback.outcome(self.row(code_changed=1, reply_verdict="contested")), "useful")
        self.assertEqual(feedback.outcome(self.row(reply_verdict="contested")), "rejected")
        self.assertEqual(feedback.outcome(self.row(final=1)), "ignored")
        self.assertEqual(feedback.outcome(self.row(reply_verdict="neutral")), "pending")
        self.assertEqual(feedback.outcome(self.row()), "pending")

    def test_changed_near_uses_old_side_with_margin(self):
        self.assertTrue(feedback.changed_near(DIFF, 43))
        self.assertTrue(feedback.changed_near(DIFF, 90))
        self.assertFalse(feedback.changed_near(DIFF, 60))
        self.assertFalse(feedback.changed_near("", 10))

    def test_fix_in_a_file_mentioned_by_the_comment_counts(self):
        body = "Nenhum teste quebra. Vale um assert no `PixelHelperCapiPayloadTest`."
        self.assertTrue(feedback.mentioned_files_changed(["src/tests/Feature/PixelHelperCapiPayloadTest.php"], body))
        self.assertFalse(feedback.mentioned_files_changed(["src/app/Other.php"], body))
        self.assertFalse(feedback.mentioned_files_changed(["src/a.php"], "veja a.php"))
        self.assertFalse(feedback.mentioned_files_changed(["x.php"], None))

    def test_replies_skip_own_comments_and_join_thread(self):
        comments = [
            {"id": 1, "body": "Falta guard.", "user": {"login": "parizpaulo"}},
            {"id": 2, "in_reply_to_id": 1, "body": "corrigido", "user": {"login": "dev1"}, "created_at": "a"},
            {"id": 3, "in_reply_to_id": 1, "body": "valeu", "user": {"login": "parizpaulo"}, "created_at": "b"},
            {"id": 4, "in_reply_to_id": 1, "body": "subi o fix", "user": {"login": "dev1"}, "created_at": "c"},
        ]
        replies = feedback._replies(comments, "parizpaulo")
        self.assertEqual(replies[1]["text"], "corrigido\n---\nsubi o fix")
        self.assertEqual(replies[1]["body"], "Falta guard.")


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = State(Path(self.tmp.name) / "state.db")
        self.config = make_config()
        feedback.record(self.state.execute, 1, "review", "auto", "org/repo", 10, "old", "src/a.php", 42,
                        "AJUSTA", "ambas", "opus", "Falta guard.")
        feedback.record(self.state.execute, 2, "review", "ui", "org/repo", 10, "old", "src/b.php", 7,
                        "BLOQUEIA", "greenn-review", "sonnet", "Erro engolido.")
        feedback.record(self.state.execute, 3, "issue", "ui", "org/repo", 10, "old", None, None,
                        "PRE-EXISTENTE", "greenn-review", "sonnet", "Card sugerido.")
        self.gh = mock.patch.object(feedback, "gh").start()
        self.addCleanup(mock.patch.stopall)
        self.gh.GhError = Exception
        self.gh.get_pull.return_value = {"state": "open", "head": {"sha": "new"}}
        self.gh.graphql.return_value = {"data": {"repository": {"pullRequest": {"reviewThreads": {
            "pageInfo": {"hasNextPage": False, "endCursor": None},
            "nodes": [{"isResolved": True, "comments": {"nodes": [{"databaseId": 1}]}}]}}}}}
        self.gh.list_review_comments.return_value = [
            {"id": 10, "in_reply_to_id": 1, "body": "corrigido, valeu", "user": {"login": "dev1"}},
            {"id": 11, "in_reply_to_id": 2, "body": "é intencional", "user": {"login": "dev2"}},
        ]
        self.classify = mock.patch.object(feedback, "classify_replies", return_value={
            1: ("accepted", "disse que corrigiu"), 2: ("contested", "diz que é intencional")}).start()

    def rows(self):
        return {row["comment_id"]: row for row in self.state.query("SELECT * FROM posted_comments")}

    def test_collect_classifies_new_replies(self):
        result = feedback.collect(self.config, self.state.query, self.state.execute)
        rows = self.rows()
        self.assertEqual((result["checked"], result["classified"]), (3, 2))
        sent = {item["id"]: item for item in self.classify.call_args.args[1]}
        self.assertEqual(sent[1]["body"], "Falta guard.")
        self.assertEqual((rows[1]["reply_verdict"], rows[1]["resolved"]), ("accepted", 1))
        self.assertEqual(feedback.outcome(rows[2]), "rejected")
        self.assertEqual(feedback.outcome(rows[3]), "pending")

    def test_collect_stores_who_replied(self):
        feedback.collect(self.config, self.state.query, self.state.execute)
        rows = self.rows()
        self.assertEqual((rows[1]["reply_author"], rows[2]["reply_author"], rows[3]["reply_author"]),
                         ("dev1", "dev2", None))

    def test_bot_replies_have_no_author(self):
        comments = [
            {"id": 1, "body": "Falta guard.", "user": {"login": "parizpaulo"}},
            {"id": 2, "in_reply_to_id": 1, "body": "ok", "user": {"login": "coderabbitai[bot]"}},
        ]
        self.assertIsNone(feedback._replies(comments, "parizpaulo")[1]["author"])

    def test_same_reply_is_not_classified_twice(self):
        feedback.collect(self.config, self.state.query, self.state.execute)
        feedback.collect(self.config, self.state.query, self.state.execute)
        self.assertEqual(self.classify.call_args.args[1], [])

    def test_failed_classification_retries_next_time(self):
        self.classify.return_value = {}
        feedback.collect(self.config, self.state.query, self.state.execute)
        self.assertIsNone(self.rows()[1]["reply_text"])
        self.classify.return_value = {1: ("accepted", "ok")}
        feedback.collect(self.config, self.state.query, self.state.execute)
        self.assertEqual(self.rows()[1]["reply_verdict"], "accepted")

    def test_closed_pull_finalizes_and_marks_silent_comments_ignored(self):
        self.gh.get_pull.return_value = {"state": "closed", "head": {"sha": "new"}}
        feedback.collect(self.config, self.state.query, self.state.execute)
        rows = self.rows()
        self.assertEqual({row["final"] for row in rows.values()}, {1})
        self.assertEqual(feedback.outcome(rows[3]), "ignored")
        self.gh.get_pull.reset_mock()
        feedback.collect(self.config, self.state.query, self.state.execute)
        self.gh.get_pull.assert_not_called()

    def test_quality_report_groups_outcomes(self):
        self.gh.get_pull.return_value = {"state": "closed", "head": {"sha": "new"}}
        feedback.collect(self.config, self.state.query, self.state.execute)
        today = date.today().isoformat()
        report = insights.quality(UiStore(Path(self.tmp.name) / "state.db"), today, today)
        totals = report["totals"]
        self.assertEqual((totals["posted"], totals["useful"], totals["rejected"], totals["ignored"]), (3, 1, 1, 1))
        self.assertEqual(totals["precision"], 0.333)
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

    def test_activity_lists_daemon_job_and_ui_review_in_progress(self):
        self.assertEqual(self.snapshot()["activity"], [])
        job = self.state.enqueue_job("org/repo", 7, 70)
        self.state.mark_comment_processed(70, "org/repo", 7, "dev1", "trigger")
        self.state.execute("INSERT INTO notifications (kind, comment_id, repo, pr, title, created_at) "
                           "VALUES ('review_requested', 70, 'org/repo', 7, 'Fix pix', '2026-10-23T10:00:00Z')")
        self.state.set_status("running_job", json.dumps({"id": job, "repo": "org/repo", "pr": 7,
                                                         "started_at": "2026-10-23T10:00:00Z"}))
        ui_id = self.store.create_review("org/repo", 8, "u", "sonnet", "low", 1.0)
        activity = self.snapshot()["activity"]
        self.assertEqual([(item["source"], item["pr"]) for item in activity], [("auto", 7), ("ui", 8)])
        self.assertEqual((activity[0]["title"], activity[0]["requester"]), ("Fix pix", "dev1"))
        self.assertEqual(activity[1]["ui_id"], ui_id)

    def test_stale_poll_is_reported(self):
        self.state.set_status("last_poll_at", to_iso(utc_now() - timedelta(minutes=30)))
        self.assertIn("30 min", self.snapshot()["alerts"][0]["text"])


class ClassifyRepliesTest(unittest.TestCase):
    def test_denies_tools_outside_allowlist(self):
        config = make_config(data_dir=tempfile.mkdtemp())
        with mock.patch.object(feedback, "_run_isolated", return_value=(0, "{}", "")) as run:
            feedback.classify_replies(config, [{"id": 1, "reply": "ok", "body": "x"}])
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--permission-mode") + 1], "dontAsk")


if __name__ == "__main__":
    unittest.main()
