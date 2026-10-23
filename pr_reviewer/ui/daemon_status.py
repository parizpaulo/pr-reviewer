import json
import subprocess
import time

from ..config import Config
from ..rules import start_of_local_day
from ..state import from_iso, to_iso, utc_now
from .store import UiStore

SERVICE = "pr-reviewer"
CHECK_TTL_SECONDS = 60
_cache: dict[str, tuple[float, object]] = {}


def _cached(key: str, compute):
    stored = _cache.get(key)
    if stored and time.monotonic() - stored[0] < CHECK_TTL_SECONDS:
        return stored[1]
    value = compute()
    _cache[key] = (time.monotonic(), value)
    return value


def _service_state() -> str:
    try:
        result = subprocess.run(["systemctl", "--user", "is-active", SERVICE],
                                capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return result.stdout.strip() or "unknown"


def _gh_ok() -> bool:
    try:
        result = subprocess.run(["gh", "auth", "status", "--hostname", "github.com"],
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def activity(store: UiStore, running: dict | None) -> list[dict]:
    items = []
    if running:
        job = store.query(
            "SELECT c.user AS requester, (SELECT n.title FROM notifications n WHERE n.comment_id = j.comment_id) AS title "
            "FROM jobs j LEFT JOIN processed_comments c ON c.comment_id = j.comment_id WHERE j.id = ?",
            (running["id"],))
        details = job[0] if job else {}
        items.append({"source": "auto", "repo": running["repo"], "pr": running["pr"],
                      "started_at": running.get("started_at"), "title": details.get("title"),
                      "requester": details.get("requester"), "ui_id": None})
    for review in store.query("SELECT id, repo, pr, title, created_at FROM ui_reviews "
                              "WHERE status IN ('queued', 'running') ORDER BY id"):
        items.append({"source": "ui", "repo": review["repo"], "pr": review["pr"], "started_at": review["created_at"],
                      "title": review["title"], "requester": None, "ui_id": review["id"]})
    return items


def snapshot(config: Config, store: UiStore) -> dict:
    status = {row["key"]: row["value"] for row in store.query("SELECT key, value FROM daemon_status")}
    value = status.get
    now = utc_now()
    today = start_of_local_day(now)
    runs = store.query("SELECT COUNT(*) AS total, COALESCE(SUM(cost_usd), 0) AS cost FROM jobs "
                       "WHERE claude_invoked_at >= ?", (to_iso(today),))[0]
    queue = store.query("SELECT id, repo, pr, created_at FROM jobs WHERE status = 'queued' ORDER BY id")
    errors = store.query("SELECT id, repo, pr, reason, finished_at FROM jobs WHERE status = 'error' "
                         "ORDER BY id DESC LIMIT 5")
    running = json.loads(value("running_job")) if value("running_job") else None
    service = _cached("service", _service_state)
    gh_ok = _cached("gh", _gh_ok)
    last_poll = value("last_poll_at")
    poll_age = (now - from_iso(last_poll)).total_seconds() if last_poll else None
    paused = value("paused") == "1"
    budget = config.limits.daily_budget_usd

    alerts = []
    if service != "active":
        alerts.append({"tone": "danger", "text": "O daemon não está rodando. Rode systemctl --user start pr-reviewer."})
    elif poll_age is None:
        alerts.append({"tone": "warning", "text": "O daemon ainda não registrou nenhum poll desde que subiu."})
    elif poll_age > config.poll_interval_seconds * 3:
        alerts.append({"tone": "warning", "text": f"O daemon não faz poll há {round(poll_age / 60)} min. "
                       "Veja journalctl --user -u pr-reviewer."})
    if paused:
        alerts.append({"tone": "warning", "text": "Daemon pausado: comandos novos ficam na fila até você retomar."})
    if not gh_ok:
        alerts.append({"tone": "danger", "text": "O gh está sem login. Rode gh auth login."})
    if value("last_poll_error"):
        alerts.append({"tone": "danger", "text": f"Último poll com erro: {value('last_poll_error')}"})
    if budget and runs["cost"] >= budget * 0.9:
        alerts.append({"tone": "warning", "text": "Orçamento diário quase no fim: reviews novos podem ser recusados."})

    return {
        "activity": activity(store, running),
        "service": service,
        "paused": paused,
        "started_at": value("started_at"),
        "last_poll_at": last_poll,
        "poll_interval_seconds": config.poll_interval_seconds,
        "last_feedback_at": value("last_feedback_at"),
        "running": running,
        "queue": queue,
        "recent_errors": errors,
        "gh_ok": gh_ok,
        "today": {"runs": runs["total"], "runs_limit": config.limits.daily_reviews,
                  "cost_usd": round(runs["cost"], 4), "budget_usd": budget},
        "repos": len(config.repos),
        "alerts": alerts,
    }


def set_paused(store: UiStore, paused: bool) -> None:
    store.execute(
        "INSERT INTO daemon_status (key, value, updated_at) VALUES ('paused', ?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        ("1" if paused else "0", to_iso(utc_now())),
    )
