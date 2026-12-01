import json
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .. import feedback, team_rules
from ..state import to_iso
from .links import PullRef, diff_url
from .store import UiStore

SOURCES = ("all", "auto", "ui")
TOKENS_SQL = ("COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0) + COALESCE(cache_read_tokens, 0) "
              "+ COALESCE(cache_write_tokens, 0)")
HAS_TOKENS_SQL = "(input_tokens IS NOT NULL OR output_tokens IS NOT NULL)"
AUTO_SQL = f"""
SELECT 'auto' AS source, NULL AS ui_id, rowid AS auto_id, repo, pr, title, author, requester, model, effort,
       n_comments AS comments, NULL AS findings, cost_usd, duration_s, finished_at AS at, head_sha,
       CASE WHEN {HAS_TOKENS_SQL} THEN {TOKENS_SQL} END AS tokens,
       input_tokens, output_tokens, cache_read_tokens, cache_write_tokens
FROM reviews WHERE finished_at >= ? AND finished_at < ?
"""
UI_SQL = f"""
SELECT 'ui' AS source, r.id AS ui_id, NULL AS auto_id, r.repo, r.pr, r.title, r.author, ? AS requester, r.model, r.effort,
       (SELECT COUNT(*) FROM ui_findings f WHERE f.review_id = r.id AND f.status = 'posted') AS comments,
       (SELECT COUNT(*) FROM ui_findings f WHERE f.review_id = r.id) AS findings,
       r.cost_usd, r.duration_s, r.finished_at AS at, r.head_sha,
       CASE WHEN {HAS_TOKENS_SQL} THEN {TOKENS_SQL} END AS tokens,
       r.input_tokens, r.output_tokens, r.cache_read_tokens, r.cache_write_tokens
FROM ui_reviews r WHERE r.status = 'done' AND r.finished_at >= ? AND r.finished_at < ?
"""


class InvalidPeriod(ValueError):
    pass


def period_bounds(start: str | None, end: str | None, today: date | None = None) -> tuple[str, str]:
    today = today or date.today()
    try:
        first = date.fromisoformat(start) if start else today - timedelta(days=6)
        last = date.fromisoformat(end) if end else today
    except ValueError:
        raise InvalidPeriod("datas precisam estar no formato AAAA-MM-DD") from None
    if first > last:
        raise InvalidPeriod("a data inicial é depois da final")
    if (last - first).days > 366:
        raise InvalidPeriod("período máximo é de um ano")
    local = datetime.now().astimezone().tzinfo
    since = datetime.combine(first, time.min, local)
    until = datetime.combine(last + timedelta(days=1), time.min, local)
    return to_iso(since), to_iso(until)


def history(store: UiStore, github_user: str, start: str | None, end: str | None,
            source: str = "all") -> list[dict]:
    if source not in SOURCES:
        raise InvalidPeriod(f"origem inválida: {source}")
    since, until = period_bounds(start, end)
    rows = []
    if source in ("all", "auto"):
        rows += store.query(AUTO_SQL, (since, until))
    if source in ("all", "ui"):
        rows += store.query(UI_SQL, (github_user, since, until))
    return sorted(rows, key=lambda row: row["at"] or "", reverse=True)


def _rank(rows: list[dict], key: str) -> list[dict]:
    groups: dict[str, dict] = defaultdict(lambda: {"reviews": 0, "auto": 0, "ui": 0, "tokens": 0,
                                                    "cost_usd": 0.0, "prs": set()})
    for row in rows:
        group = groups[row[key] or "desconhecido"]
        group["reviews"] += 1
        group[row["source"]] += 1
        group["tokens"] += row["tokens"] or 0
        group["cost_usd"] += row["cost_usd"] or 0
        group["prs"].add((row["repo"], row["pr"]))
    ranked = [{"name": name, **{k: v for k, v in group.items() if k != "prs"}, "prs": len(group["prs"])}
              for name, group in groups.items()]
    return sorted(ranked, key=lambda item: (-item["reviews"], -item["tokens"], item["name"]))


def usage(store: UiStore, github_user: str, start: str | None, end: str | None) -> dict:
    rows = history(store, github_user, start, end)
    return {
        "totals": {
            "reviews": len(rows),
            "auto": sum(1 for row in rows if row["source"] == "auto"),
            "ui": sum(1 for row in rows if row["source"] == "ui"),
            "prs": len({(row["repo"], row["pr"]) for row in rows}),
            "tokens": sum(row["tokens"] or 0 for row in rows),
            "cache_read_tokens": sum(row["cache_read_tokens"] or 0 for row in rows),
            "cost_usd": round(sum(row["cost_usd"] or 0 for row in rows), 4),
            "comments": sum(row["comments"] or 0 for row in rows),
        },
        "requesters": _rank(rows, "requester"),
        "repos": _rank(rows, "repo"),
        "models": _rank(rows, "model"),
    }


def _quality_group(rows: list[dict], key: str, labels: dict | None = None) -> list[dict]:
    groups: dict[str, dict] = defaultdict(lambda: {"posted": 0, "useful": 0, "rejected": 0, "ignored": 0,
                                                    "pending": 0})
    for row in rows:
        name = row[key] or "sem informação"
        groups[(labels or {}).get(name, name)][row["outcome"]] += 1
        groups[(labels or {}).get(name, name)]["posted"] += 1
    result = []
    for name, group in groups.items():
        judged = group["useful"] + group["rejected"] + group["ignored"]
        result.append({"name": name, **group,
                       "precision": round(group["useful"] / judged, 3) if judged else None,
                       "action_rate": round(group["useful"] / group["posted"], 3) if group["posted"] else None})
    return sorted(result, key=lambda item: (-item["posted"], item["name"]))


def _curation_bucket(status: str) -> str:
    return status if status in ("posted", "discarded") else "pending"


def _curation_counts(findings: list[dict]) -> dict:
    counts = {"posted": 0, "discarded": 0, "pending": 0}
    for finding in findings:
        counts[_curation_bucket(finding["status"])] += 1
    return counts


def _curation_summary(counts: dict) -> dict:
    decided = counts["posted"] + counts["discarded"]
    return {**counts, "total": sum(counts.values()),
            "discard_rate": round(counts["discarded"] / decided, 3) if decided else None}


def _curation_groups(findings: list[dict], key_of, labels: dict | None = None) -> list[dict]:
    buckets: dict[str, list[dict]] = defaultdict(list)
    for finding in findings:
        buckets[key_of(finding)].append(finding)
    return [{"name": (labels or {}).get(name, name), **_curation_summary(_curation_counts(group))}
            for name, group in buckets.items()]


REPEAT_WINDOW_DAYS = 14
REPEAT_MIN = 3


def _by_dev(rows: list[dict]) -> list[dict]:
    devs: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if row["reply_author"]:
            devs[row["reply_author"]].append(row)
    result = []
    for dev, dev_rows in devs.items():
        types = _quality_group(dev_rows, "skill", {"ambas": "as duas skills"})
        result.append({"name": dev, "posted": len(dev_rows),
                       "useful": sum(item["useful"] for item in types),
                       "rejected": sum(item["rejected"] for item in types),
                       "ignored": sum(item["ignored"] for item in types),
                       "types": types})
    return sorted(result, key=lambda item: (-item["posted"], item["name"]))


def repeats(store: UiStore, today: date | None = None) -> list[dict]:
    today = today or date.today()
    since, until = period_bounds((today - timedelta(days=REPEAT_WINDOW_DAYS - 1)).isoformat(), today.isoformat(), today)
    rows = store.query(
        "SELECT reply_author, skill FROM posted_comments "
        "WHERE reply_author IS NOT NULL AND posted_at >= ? AND posted_at < ?",
        (since, until),
    )
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for row in rows:
        counts[(row["reply_author"], row["skill"] or "sem informação")] += 1
    alerts = [{"dev": dev, "skill": skill, "count": count}
              for (dev, skill), count in counts.items() if count >= REPEAT_MIN]
    return sorted(alerts, key=lambda item: (-item["count"], item["dev"], item["skill"]))


def _week_start(finished_at: str) -> str:
    day = date.fromisoformat(finished_at[:10])
    return (day - timedelta(days=day.weekday())).isoformat()


TREND_WEEKS = 4
TREND_MIN_HISTORY = 3
TREND_MIN_JUDGED = 3
TREND_RISE = 0.2


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _trend_stats(rows: list[dict]) -> dict:
    counts = defaultdict(int)
    for row in rows:
        counts[row["outcome"]] += 1
    judged = counts["useful"] + counts["rejected"] + counts["ignored"]
    errors = counts["rejected"] + counts["ignored"]
    return {"posted": len(rows), "errors": errors, "judged": judged,
            "error_rate": round(errors / judged, 3) if judged else None}


def trends(store: UiStore, today: date | None = None) -> dict:
    today = today or date.today()
    weeks = [_monday(today) - timedelta(weeks=back) for back in range(TREND_WEEKS - 1, -1, -1)]
    window_start = weeks[0]
    previous_start = window_start - timedelta(weeks=TREND_WEEKS)
    rows = store.query("SELECT * FROM posted_comments")
    by_skill: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        row["outcome"] = feedback.outcome(row)
        row["day"] = date.fromisoformat(row["posted_at"][:10])
        by_skill[row["skill"] or "sem informação"].append(row)
    skills = []
    for name, group in by_skill.items():
        in_window = [row for row in group if row["day"] >= window_start]
        previous = [row for row in group if previous_start <= row["day"] < window_start]
        history = [row for row in group if row["day"] < window_start]
        window = _trend_stats(in_window)
        before = _trend_stats(previous)
        flags = []
        if len(history) >= TREND_MIN_HISTORY and not in_window:
            flags.append("sumiu")
        if (window["judged"] >= TREND_MIN_JUDGED and before["judged"] >= TREND_MIN_JUDGED
                and window["error_rate"] - before["error_rate"] >= TREND_RISE):
            flags.append("subiu")
        skills.append({
            "name": name, "flags": flags, "window": window, "previous": before,
            "weeks": [{"week": week.isoformat(),
                       **_trend_stats([row for row in in_window if _monday(row["day"]) == week])}
                      for week in weeks],
        })
    return {"weeks": [week.isoformat() for week in weeks],
            "skills": sorted(skills, key=lambda item: (-item["window"]["posted"], item["name"]))}


def _by_week(rows: list[dict], start: str | None, end: str | None) -> list[dict]:
    today = date.today()
    first = date.fromisoformat(start) if start else today - timedelta(days=6)
    last = date.fromisoformat(end) if end else today
    weeks = []
    week = _monday(first)
    while week <= last:
        weeks.append(week.isoformat())
        week += timedelta(weeks=1)
    for row in rows:
        row["week"] = _week_start(row["posted_at"])
    groups = {item["name"]: item for item in _quality_group(rows, "week")}
    empty = {"posted": 0, "useful": 0, "rejected": 0, "ignored": 0, "pending": 0,
             "precision": None, "action_rate": None}
    return [groups.get(name, {"name": name, **empty}) for name in weeks]


def quality(store: UiStore, start: str | None, end: str | None) -> dict:
    since, until = period_bounds(start, end)
    rows = store.query("SELECT * FROM posted_comments WHERE posted_at >= ? AND posted_at < ?", (since, until))
    for row in rows:
        row["outcome"] = feedback.outcome(row)
    findings = store.query(
        "SELECT f.status, f.source, r.finished_at FROM ui_findings f JOIN ui_reviews r ON r.id = f.review_id "
        "WHERE r.finished_at >= ? AND r.finished_at < ?",
        (since, until),
    )
    last_check = store.query("SELECT MAX(checked_at) AS last FROM posted_comments")[0]["last"]
    totals = _quality_group(rows, "kind", {"review": "todos", "issue": "todos"})
    return {
        "totals": totals[0] if totals else {"posted": 0, "useful": 0, "rejected": 0, "ignored": 0,
                                            "pending": 0, "precision": None, "action_rate": None},
        "by_skill": _quality_group(rows, "skill", {"ambas": "as duas skills"}),
        "by_severity": _quality_group(rows, "severity"),
        "by_model": _quality_group(rows, "model"),
        "by_source": _quality_group(rows, "source", {"auto": "automático", "ui": "interface"}),
        "by_week": _by_week(rows, start, end),
        "curation": _curation_summary(_curation_counts(findings)),
        "curation_by_source": sorted(
            _curation_groups(findings, lambda finding: finding["source"] or "sem informação", {"ambas": "as duas skills"}),
            key=lambda item: (-item["total"], item["name"]),
        ),
        "trends": trends(store),
        "by_dev": _by_dev(rows),
        "unattributed": sum(1 for row in rows if not row["reply_author"]),
        "repeats": repeats(store),
        "curation_by_week": sorted(
            _curation_groups(findings, lambda finding: _week_start(finding["finished_at"])),
            key=lambda item: item["name"],
        ),
        "last_checked_at": last_check,
        "comments": sorted(rows, key=lambda row: row["posted_at"], reverse=True)[:50],
    }


RECENT_AUTO_SQL = f"""
SELECT 'auto' AS source, rowid AS id, repo, pr, title, model, effort, 'done' AS status, cost_usd,
       CASE WHEN {HAS_TOKENS_SQL} THEN {TOKENS_SQL} END AS total_tokens, finished_at AS created_at,
       NULL AS findings, n_comments AS posted, review_id, requester
FROM reviews ORDER BY finished_at DESC LIMIT ?
"""


def recent(store: UiStore, limit: int = 30) -> list[dict]:
    rows = [{**row, "source": "ui", "review_id": None, "requester": None} for row in store.list_reviews(limit)]
    rows += store.query(RECENT_AUTO_SQL, (limit,))
    rows.sort(key=lambda row: row["created_at"] or "", reverse=True)
    return rows[:limit]


JOB_REPORT = re.compile(r"-job(\d+)$")
COMMENT_ANCHORS = {"review": "discussion_r", "issue": "issuecomment-"}


def _report_output(reports_dir: Path, review: dict) -> dict:
    prefix = f"{review['repo'].replace('/', '-')}-{review['pr']}-{review['head_sha'][:7]}"
    by_job = [(int(match.group(1)), path) for path in reports_dir.glob(f"{prefix}-job*.json")
              if (match := JOB_REPORT.search(path.stem))]
    candidates = [path for _, path in sorted(by_job, reverse=True)] + [reports_dir / f"{prefix}.json"]
    for path in candidates:
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            continue
    return {}


def _comment_url(ref: PullRef, row: dict) -> str:
    return f"{ref.url}#{COMMENT_ANCHORS.get(row['kind'], 'issuecomment-')}{row['comment_id']}"


def _take_posted(posted: list[dict], path: str | None, line: int | None) -> dict | None:
    match = next((row for row in posted if path and row["path"] == path and row["line"] == line), None)
    if match:
        posted.remove(match)
    return match


def _auto_finding(ref: PullRef, review_url: str, item: dict, kind: str, posted: dict | None) -> dict:
    path, line, start_line = item.get("path"), item.get("line"), item.get("start_line")
    return {
        "kind": kind,
        "path": path,
        "line": line,
        "start_line": start_line,
        "severity": item.get("severity"),
        "source": team_rules.skill_for(item.get("rule"), item.get("source")),
        "title": item.get("title"),
        "body": item.get("body") or "",
        "status": "posted",
        "destination": "inline" if posted else "general",
        "posted_url": _comment_url(ref, posted) if posted else review_url,
        "diff_url": diff_url(ref, path, line if kind == "inline" else None, start_line),
        "outcome": feedback.outcome(posted) if posted else None,
        "reply_text": posted.get("reply_text") if posted else None,
    }


def auto_review(store: UiStore, reports_dir: Path, auto_id: int) -> dict | None:
    rows = store.query("SELECT *, rowid AS auto_id FROM reviews WHERE rowid = ?", (auto_id,))
    if not rows:
        return None
    review = rows[0]
    ref = PullRef(review["repo"], review["pr"])
    review_url = f"{ref.url}#pullrequestreview-{review['review_id']}" if review["review_id"] else ref.url
    output = _report_output(reports_dir, review)
    posted = store.query("SELECT * FROM posted_comments WHERE repo = ? AND pr = ? AND head_sha = ? "
                         "AND source = 'auto' ORDER BY comment_id", (review["repo"], review["pr"], review["head_sha"]))
    findings = []
    for item in output.get("comments", []):
        findings.append(_auto_finding(ref, review_url, item, "inline",
                                      _take_posted(posted, item.get("path"), item.get("line"))))
    for item in output.get("general", []):
        findings.append(_auto_finding(ref, review_url, {"body": item} if isinstance(item, str) else item,
                                      "general", None))
    for row in posted:
        findings.append(_auto_finding(ref, review_url, {"path": row["path"], "line": row["line"],
                                                        "severity": row["severity"], "source": row["skill"],
                                                        "body": row["body"]}, "inline", row))
    for index, finding in enumerate(findings, start=1):
        finding["id"] = f"auto-{auto_id}-{index}"
    return {**review, "id": f"auto-{auto_id}", "source": "auto", "status": "done", "url": review_url,
            "report_markdown": output.get("report_markdown", ""), "has_report": bool(output),
            "findings": findings}
