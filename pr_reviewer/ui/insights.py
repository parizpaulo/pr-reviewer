from collections import defaultdict
from datetime import date, datetime, time, timedelta

from .. import feedback
from ..state import to_iso
from .store import UiStore

SOURCES = ("all", "auto", "ui")
TOKENS_SQL = ("COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0) + COALESCE(cache_read_tokens, 0) "
              "+ COALESCE(cache_write_tokens, 0)")
HAS_TOKENS_SQL = "(input_tokens IS NOT NULL OR output_tokens IS NOT NULL)"
AUTO_SQL = f"""
SELECT 'auto' AS source, NULL AS ui_id, repo, pr, title, author, requester, model, effort,
       n_comments AS comments, NULL AS findings, cost_usd, duration_s, finished_at AS at, head_sha,
       CASE WHEN {HAS_TOKENS_SQL} THEN {TOKENS_SQL} END AS tokens,
       input_tokens, output_tokens, cache_read_tokens, cache_write_tokens
FROM reviews WHERE finished_at >= ? AND finished_at < ?
"""
UI_SQL = f"""
SELECT 'ui' AS source, r.id AS ui_id, r.repo, r.pr, r.title, r.author, ? AS requester, r.model, r.effort,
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


def quality(store: UiStore, start: str | None, end: str | None) -> dict:
    since, until = period_bounds(start, end)
    rows = store.query("SELECT * FROM posted_comments WHERE posted_at >= ? AND posted_at < ?", (since, until))
    for row in rows:
        row["outcome"] = feedback.outcome(row)
    curation = store.query(
        "SELECT f.status, COUNT(*) AS total FROM ui_findings f JOIN ui_reviews r ON r.id = f.review_id "
        "WHERE r.finished_at >= ? AND r.finished_at < ? GROUP BY f.status",
        (since, until),
    )
    curation_counts = {row["status"]: row["total"] for row in curation}
    generated = sum(curation_counts.values())
    last_check = store.query("SELECT MAX(checked_at) AS last FROM posted_comments")[0]["last"]
    totals = _quality_group(rows, "kind", {"review": "todos", "issue": "todos"})
    return {
        "totals": totals[0] if totals else {"posted": 0, "useful": 0, "rejected": 0, "ignored": 0,
                                            "pending": 0, "precision": None, "action_rate": None},
        "by_skill": _quality_group(rows, "skill", {"ambas": "as duas skills"}),
        "by_severity": _quality_group(rows, "severity"),
        "by_model": _quality_group(rows, "model"),
        "by_source": _quality_group(rows, "source", {"auto": "automático", "ui": "interface"}),
        "curation": {
            "generated": generated,
            "posted": curation_counts.get("posted", 0),
            "discarded": curation_counts.get("discarded", 0),
            "discard_rate": round(curation_counts.get("discarded", 0) / generated, 3) if generated else None,
        },
        "last_checked_at": last_check,
        "comments": sorted(rows, key=lambda row: row["posted_at"], reverse=True)[:50],
    }


RECENT_AUTO_SQL = f"""
SELECT 'auto' AS source, NULL AS id, repo, pr, title, model, effort, 'done' AS status, cost_usd,
       CASE WHEN {HAS_TOKENS_SQL} THEN {TOKENS_SQL} END AS total_tokens, finished_at AS created_at,
       NULL AS findings, n_comments AS posted, review_id, requester
FROM reviews ORDER BY finished_at DESC LIMIT ?
"""


def recent(store: UiStore, limit: int = 30) -> list[dict]:
    rows = [{**row, "source": "ui", "review_id": None, "requester": None} for row in store.list_reviews(limit)]
    rows += store.query(RECENT_AUTO_SQL, (limit,))
    rows.sort(key=lambda row: row["created_at"] or "", reverse=True)
    return rows[:limit]
