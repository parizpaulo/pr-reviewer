from datetime import timedelta
from typing import Callable

from .state import to_iso, utc_now

RETENTION = timedelta(days=3)
REVIEW_REQUESTED = "review_requested"

Execute = Callable[..., object]


def add_review_request(execute: Execute, comment_id: int, repo: str, pr: int, actor: str,
                       url: str | None) -> None:
    execute(
        "INSERT OR IGNORE INTO notifications (kind, comment_id, repo, pr, actor, url, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (REVIEW_REQUESTED, comment_id, repo, pr, actor, url, to_iso(utc_now())),
    )


def set_title(execute: Execute, comment_id: int, title: str | None) -> None:
    if title:
        execute("UPDATE notifications SET title = ? WHERE comment_id = ?", (title, comment_id))


def purge(execute: Execute) -> None:
    execute("DELETE FROM notifications WHERE created_at < ?", (to_iso(utc_now() - RETENTION),))


def recent(query: Callable[..., list[dict]], execute: Execute) -> dict:
    purge(execute)
    items = query(
        "SELECT n.id, n.kind, n.repo, n.pr, n.actor, n.url, n.created_at, n.read_at, "
        "COALESCE(n.title, (SELECT r.title FROM reviews r WHERE r.repo = n.repo AND r.pr = n.pr "
        "ORDER BY r.finished_at DESC LIMIT 1)) AS title, "
        "(SELECT j.status FROM jobs j WHERE j.comment_id = n.comment_id ORDER BY j.id DESC LIMIT 1) AS job_status "
        "FROM notifications n ORDER BY n.id DESC"
    )
    return {"items": items, "unread": sum(1 for item in items if not item["read_at"])}


def mark_all_read(execute: Execute) -> None:
    execute("UPDATE notifications SET read_at = ? WHERE read_at IS NULL", (to_iso(utc_now()),))
