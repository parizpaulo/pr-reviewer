import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from pr_reviewer import feedback
from pr_reviewer.state import BACKFILL_REQUESTER, State, to_iso, utc_now
from pr_reviewer.ui import insights
from pr_reviewer.ui.store import UiStore
from pr_reviewer.usage import extract_tokens, total_tokens

TOKENS = {"input_tokens": 10, "output_tokens": 20, "cache_read_tokens": 300, "cache_write_tokens": 70}


class ExtractTokensTest(unittest.TestCase):
    def test_sums_every_model(self):
        raw = {"modelUsage": {
            "opus": {"inputTokens": 1, "outputTokens": 2, "cacheReadInputTokens": 3, "cacheCreationInputTokens": 4},
            "haiku": {"inputTokens": 10, "outputTokens": 20, "cacheReadInputTokens": 30, "cacheCreationInputTokens": 40},
        }}
        tokens = extract_tokens(raw)
        self.assertEqual(tokens, {"input_tokens": 11, "output_tokens": 22, "cache_read_tokens": 33,
                                  "cache_write_tokens": 44})
        self.assertEqual(total_tokens(tokens), 110)

    def test_falls_back_to_usage_and_handles_missing(self):
        raw = {"usage": {"input_tokens": 5, "output_tokens": 6}}
        self.assertEqual(total_tokens(extract_tokens(raw)), 11)
        self.assertIsNone(extract_tokens({}))
        self.assertIsNone(total_tokens(None))


class InsightsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "state.db"
        self.state = State(path)
        self.store = UiStore(path)
        today = date.today().isoformat()
        self.today = today

        job = self.state.enqueue_job("org/back", 1, 11)
        self.state.mark_comment_processed(11, "org/back", 1, "dev1", "trigger")
        self.state.record_review("org/back", 1, "sha1", 9, 2, 60.0, 1.5, title="Fix", author="dev1",
                                 requester="dev1", model="opus", effort="medium", **TOKENS)
        self.state.finish_job(job, "done")
        self.state.record_review("org/back", 2, "sha2", 10, 0, 30.0, 0.5, requester="dev2", model="sonnet")
        self.state.record_review("org/front", 3, "sha3", 11, 1, 30.0, 0.7, requester="dev1")
        self.state._execute("UPDATE reviews SET finished_at = '2020-01-01T15:00:00Z' WHERE pr = 3")

        ui_id = self.store.create_review("org/back", 4, "u", "sonnet", "low", 1.0)
        self.store.add_findings(ui_id, [{"kind": "general", "body": "a"}, {"kind": "general", "body": "b"}])
        first = self.store.list_findings(ui_id)[0]["id"]
        self.store.update_finding(first, status="posted")
        self.store.update_review(ui_id, status="done", finished_at=self.state._execute(
            "SELECT finished_at FROM reviews WHERE pr = 1").fetchone()[0], cost_usd=0.2, **TOKENS)
        failed = self.store.create_review("org/back", 5, "u", "sonnet", "low", 1.0)
        self.store.update_review(failed, status="error")

    def test_recent_lists_ui_and_auto_reviews_newest_first(self):
        rows = insights.recent(self.store)
        self.assertEqual({(row["source"], row["pr"]) for row in rows},
                         {("auto", 1), ("auto", 2), ("auto", 3), ("ui", 4), ("ui", 5)})
        self.assertEqual(rows[-1]["pr"], 3)
        auto = next(row for row in rows if row["source"] == "auto" and row["pr"] == 1)
        self.assertEqual((auto["review_id"], auto["posted"], auto["status"], auto["total_tokens"]), (9, 2, "done", 400))
        self.assertEqual(len(insights.recent(self.store, limit=2)), 2)

    def test_history_merges_sources_inside_period(self):
        rows = insights.history(self.store, "me", self.today, self.today)
        self.assertEqual(sorted((row["source"], row["pr"]) for row in rows),
                         [("auto", 1), ("auto", 2), ("ui", 4)])
        ui_row = next(row for row in rows if row["source"] == "ui")
        self.assertEqual((ui_row["requester"], ui_row["comments"], ui_row["findings"], ui_row["tokens"]),
                         ("me", 1, 2, 400))
        no_tokens = next(row for row in rows if row["pr"] == 2)
        self.assertIsNone(no_tokens["tokens"])

    def test_history_filters_by_source(self):
        self.assertEqual({row["source"] for row in insights.history(self.store, "me", self.today, self.today, "ui")}, {"ui"})
        self.assertEqual(len(insights.history(self.store, "me", "2020-01-01", "2020-01-01")), 1)

    def test_usage_ranks_requesters_and_repos(self):
        report = insights.usage(self.store, "me", self.today, self.today)
        self.assertEqual(report["totals"]["reviews"], 3)
        self.assertEqual(report["totals"]["tokens"], 800)
        self.assertEqual(report["totals"]["cache_read_tokens"], 600)
        self.assertEqual(report["totals"]["cost_usd"], 2.2)
        self.assertEqual(report["repos"][0]["name"], "org/back")
        self.assertEqual({item["name"] for item in report["models"]}, {"opus", "sonnet"})
        names = [item["name"] for item in report["requesters"]]
        self.assertEqual(set(names), {"dev1", "dev2", "me"})

    def test_invalid_period_is_rejected(self):
        for start, end in (("2026-13-01", None), ("2026-10-10", "2026-10-01"), ("2024-01-01", "2026-01-01")):
            with self.assertRaises(insights.InvalidPeriod):
                insights.period_bounds(start, end)

    def test_migration_backfills_requester_from_trigger_comment(self):
        self.state._execute("UPDATE reviews SET requester = NULL")
        self.state._execute("UPDATE jobs SET head_sha = 'sha1'")
        self.state._execute(BACKFILL_REQUESTER)
        row = self.state._execute("SELECT requester FROM reviews WHERE pr = 1").fetchone()
        self.assertEqual(row[0], "dev1")

    def test_auto_review_lists_report_comments_with_github_links(self):
        reports = Path(self.tmp.name) / "reports"
        reports.mkdir()
        output = {"comments": [{"path": "a.php", "line": 5, "body": "trocar", "severity": "AJUSTA",
                                "source": "regras", "rule": "ui-3", "title": "Util"}],
                  "general": ["geral"], "report_markdown": "## ok"}
        (reports / "org-back-1-sha1-job2.json").write_text("{}")
        (reports / "org-back-1-sha1-job10.json").write_text(json.dumps(output))
        feedback.record(self.state._execute, 77, "review", "auto", "org/back", 1, "sha1", "a.php", 5)
        feedback.record(self.state._execute, 78, "review", "auto", "org/back", 1, "sha1", "b.php", 9, body="extra")
        auto_id = self.store.query("SELECT rowid FROM reviews WHERE pr = 1")[0]["rowid"]

        review = insights.auto_review(self.store, reports, auto_id)

        self.assertEqual((review["source"], review["url"], review["report_markdown"]),
                         ("auto", "https://github.com/org/back/pull/1#pullrequestreview-9", "## ok"))
        inline, general, extra = review["findings"]
        self.assertEqual((inline["source"], inline["destination"], inline["outcome"], inline["posted_url"]),
                         ("regra:ui-3", "inline", "pending", "https://github.com/org/back/pull/1#discussion_r77"))
        self.assertEqual((general["body"], general["destination"], general["posted_url"]),
                         ("geral", "general", review["url"]))
        self.assertEqual((extra["path"], extra["body"]), ("b.php", "extra"))
        self.assertIsNone(insights.auto_review(self.store, reports, 999))

    def test_auto_review_without_report_still_opens(self):
        auto_id = self.store.query("SELECT rowid FROM reviews WHERE pr = 2")[0]["rowid"]
        review = insights.auto_review(self.store, Path(self.tmp.name) / "missing", auto_id)
        self.assertEqual((review["has_report"], review["findings"]), (False, []))


class CurationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = UiStore(Path(self.tmp.name) / "state.db")
        self.today = date.today().isoformat()

    def _review(self, pr: int, findings: list[tuple[str, str]]) -> list[int]:
        review_id = self.store.create_review("greenn-company/app", pr, f"https://github.com/greenn-company/app/pull/{pr}",
                                             "haiku", "low", 1.0)
        self.store.update_review(review_id, status="done", finished_at=to_iso(utc_now()))
        self.store.add_findings(review_id, [{"kind": "inline", "body": f"{pr}-{index}", "source": source}
                                            for index, (source, _) in enumerate(findings)])
        ids = [finding["id"] for finding in self.store.list_findings(review_id)]
        for finding_id, (_, status) in zip(ids, findings):
            if status != "pending":
                self.store.update_finding(finding_id, status=status)
        return ids

    def test_curation_rate_uses_decided_findings_and_breaks_down_by_source(self):
        self._review(1, [("greenn-review", "posted"), ("greenn-review", "discarded"), ("greenn-review", "pending")])
        self._review(2, [("regra:x", "discarded"), ("regra:x", "discarded")])
        report = insights.quality(self.store, self.today, self.today)
        self.assertEqual(report["curation"], {"posted": 1, "discarded": 3, "pending": 1, "total": 5,
                                              "discard_rate": 0.75})
        by_source = {item["name"]: item for item in report["curation_by_source"]}
        self.assertEqual(by_source["greenn-review"]["discard_rate"], 0.5)
        self.assertEqual(by_source["regra:x"]["discard_rate"], 1.0)
        self.assertEqual(report["curation_by_source"][0]["name"], "greenn-review")

    def test_curation_weekly_series_groups_by_monday(self):
        self._review(1, [("greenn-review", "discarded")])
        report = insights.quality(self.store, self.today, self.today)
        monday = date.fromisoformat(self.today)
        monday -= timedelta(days=monday.weekday())
        self.assertEqual([item["name"] for item in report["curation_by_week"]], [monday.isoformat()])
        self.assertEqual(report["curation_by_week"][0]["discard_rate"], 1.0)

    def test_curation_without_decisions_has_no_rate(self):
        self._review(1, [("greenn-review", "pending")])
        report = insights.quality(self.store, self.today, self.today)
        self.assertIsNone(report["curation"]["discard_rate"])
        self.assertEqual(report["curation"]["pending"], 1)


class DevTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = UiStore(Path(self.tmp.name) / "state.db")
        self.next_id = 1
        self.now = to_iso(utc_now())

    def _post(self, dev: str | None, skill: str, verdict: str | None = None, posted_at: str | None = None) -> None:
        self.store.execute(
            "INSERT INTO posted_comments (comment_id, kind, source, repo, pr, posted_at, skill, reply_author, reply_verdict) "
            "VALUES (?, 'inline', 'ui', 'greenn-company/app', 1, ?, ?, ?, ?)",
            (self.next_id, posted_at or self.now, skill, dev, verdict),
        )
        self.next_id += 1

    def test_groups_returns_by_dev_and_type(self):
        self._post("dev1", "greenn-review", "accepted")
        self._post("dev1", "regra:x", "contested")
        self._post("dev2", "greenn-review", "accepted")
        self._post(None, "greenn-review", "accepted")
        report = insights.quality(self.store, date.today().isoformat(), date.today().isoformat())
        devs = {item["name"]: item for item in report["by_dev"]}
        self.assertEqual(list(devs), ["dev1", "dev2"])
        self.assertEqual((devs["dev1"]["posted"], devs["dev1"]["useful"], devs["dev1"]["rejected"]), (2, 1, 1))
        self.assertEqual({item["name"] for item in devs["dev1"]["types"]}, {"greenn-review", "regra:x"})
        self.assertEqual(report["unattributed"], 1)

    def test_repeat_alert_needs_three_in_window(self):
        today = date.today()
        for _ in range(3):
            self._post("dev1", "regra:x", "contested")
        self._post("dev1", "greenn-review", "accepted")
        self._post("dev2", "regra:x")
        old = to_iso(datetime.combine(today - timedelta(days=30), datetime.min.time()))
        for _ in range(3):
            self._post("dev2", "regra:x", posted_at=old)
        self.assertEqual(insights.repeats(self.store, today), [{"dev": "dev1", "skill": "regra:x", "count": 3}])

    def test_repeat_alert_appears_in_quality_report(self):
        for _ in range(3):
            self._post("dev1", "regra:x")
        report = insights.quality(self.store, date.today().isoformat(), date.today().isoformat())
        self.assertEqual(report["repeats"], [{"dev": "dev1", "skill": "regra:x", "count": 3}])


class WeeklyTest(unittest.TestCase):
    setUp = DevTest.setUp
    _post = DevTest._post

    def test_by_week_fills_every_week_of_the_period(self):
        today = date.today()
        self._post("dev1", "greenn-review", "accepted")
        self._post(None, "greenn-review", "contested")
        start = today - timedelta(days=20)
        report = insights.quality(self.store, start.isoformat(), today.isoformat())
        weeks = [item["name"] for item in report["by_week"]]
        monday = start - timedelta(days=start.weekday())
        self.assertEqual(weeks[0], monday.isoformat())
        self.assertEqual(weeks, sorted(set(weeks)))
        self.assertGreaterEqual(len(weeks), 3)
        current = report["by_week"][-1]
        self.assertEqual((current["posted"], current["useful"], current["rejected"]), (2, 1, 1))
        self.assertEqual(report["by_week"][0]["posted"], 0)
        self.assertIsNone(report["by_week"][0]["precision"])


class TrendTest(unittest.TestCase):
    TODAY = date(2026, 11, 6)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = UiStore(Path(self.tmp.name) / "state.db")
        self.next_id = 1

    def _post(self, day: str, skill: str, verdict: str | None = None, final: int = 0) -> None:
        self.store.execute(
            "INSERT INTO posted_comments (comment_id, kind, source, repo, pr, posted_at, skill, reply_verdict, final) "
            "VALUES (?, 'inline', 'ui', 'greenn-company/app', 1, ?, ?, ?, ?)",
            (self.next_id, f"{day}T12:00:00Z", skill, verdict, final),
        )
        self.next_id += 1

    def test_sumiu_and_subiu_flags(self):
        for _ in range(3):
            self._post("2026-09-20", "sumiu-skill")
        for _ in range(3):
            self._post("2026-09-20", "subiu-skill", "accepted")
        for _ in range(3):
            self._post("2026-10-20", "subiu-skill", "contested")
        for _ in range(2):
            self._post("2026-10-20", "estavel", "accepted")
        self._post("2026-10-21", "estavel", "accepted")
        report = insights.trends(self.store, self.TODAY)
        flags = {item["name"]: item["flags"] for item in report["skills"]}
        self.assertEqual(flags, {"subiu-skill": ["subiu"], "sumiu-skill": ["sumiu"], "estavel": []})

    def test_weeks_window_and_error_rate(self):
        self._post("2026-10-20", "subiu-skill", "contested")
        self._post("2026-10-21", "subiu-skill", "accepted")
        self._post("2026-11-03", "subiu-skill", final=1)
        report = insights.trends(self.store, self.TODAY)
        self.assertEqual(report["weeks"], ["2026-10-12", "2026-10-19", "2026-10-26", "2026-11-02"])
        item = report["skills"][0]
        self.assertEqual([week["posted"] for week in item["weeks"]], [0, 2, 0, 1])
        self.assertEqual(item["window"], {"posted": 3, "errors": 2, "judged": 3, "error_rate": 0.667})
        self.assertEqual(item["flags"], [])


if __name__ == "__main__":
    unittest.main()
