import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cursors (
    repo TEXT PRIMARY KEY,
    since TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS processed_comments (
    comment_id INTEGER PRIMARY KEY,
    repo TEXT NOT NULL,
    pr INTEGER NOT NULL,
    user TEXT NOT NULL,
    decision TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo TEXT NOT NULL,
    pr INTEGER NOT NULL,
    comment_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    head_sha TEXT,
    eyes_reaction_id INTEGER,
    claude_invoked_at TEXT,
    cost_usd REAL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs (status, id);
CREATE TABLE IF NOT EXISTS daemon_status (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS digests (
    week TEXT PRIMARY KEY,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    created_at TEXT NOT NULL,
    markdown TEXT NOT NULL,
    summary TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS posted_comments (
    comment_id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    repo TEXT NOT NULL,
    pr INTEGER NOT NULL,
    path TEXT,
    line INTEGER,
    head_sha TEXT,
    severity TEXT,
    skill TEXT,
    model TEXT,
    posted_at TEXT NOT NULL,
    up INTEGER NOT NULL DEFAULT 0,
    down INTEGER NOT NULL DEFAULT 0,
    resolved INTEGER NOT NULL DEFAULT 0,
    code_changed INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT,
    final INTEGER NOT NULL DEFAULT 0,
    body TEXT,
    reply_text TEXT,
    reply_verdict TEXT,
    reply_reason TEXT,
    reply_author TEXT
);
CREATE TABLE IF NOT EXISTS review_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    severity TEXT NOT NULL,
    body TEXT NOT NULL,
    repos TEXT NOT NULL DEFAULT '',
    paths TEXT NOT NULL DEFAULT '',
    reference TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    comment_id INTEGER UNIQUE,
    repo TEXT NOT NULL,
    pr INTEGER NOT NULL,
    actor TEXT,
    title TEXT,
    url TEXT,
    created_at TEXT NOT NULL,
    read_at TEXT
);
CREATE INDEX IF NOT EXISTS posted_comments_open ON posted_comments (final, repo, pr);
CREATE TABLE IF NOT EXISTS reviews (
    repo TEXT NOT NULL,
    pr INTEGER NOT NULL,
    head_sha TEXT NOT NULL,
    review_id INTEGER,
    n_comments INTEGER NOT NULL,
    duration_s REAL NOT NULL,
    cost_usd REAL,
    finished_at TEXT NOT NULL,
    title TEXT,
    author TEXT,
    requester TEXT,
    model TEXT,
    effort TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cache_read_tokens INTEGER,
    cache_write_tokens INTEGER,
    PRIMARY KEY (repo, pr, head_sha)
);
"""

ACTIVE_STATUSES = ("queued", "running")
REVIEW_EXTRA_COLUMNS = {
    "title": "TEXT", "author": "TEXT", "requester": "TEXT", "model": "TEXT", "effort": "TEXT",
    "input_tokens": "INTEGER", "output_tokens": "INTEGER", "cache_read_tokens": "INTEGER",
    "cache_write_tokens": "INTEGER",
}
BACKFILL_REQUESTER = """
UPDATE reviews SET requester = (
    SELECT c.user FROM jobs j JOIN processed_comments c ON c.comment_id = j.comment_id
    WHERE j.repo = reviews.repo AND j.pr = reviews.pr AND j.head_sha = reviews.head_sha
    ORDER BY j.id DESC LIMIT 1
) WHERE requester IS NULL
"""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass(frozen=True)
class Job:
    id: int
    repo: str
    pr: int
    comment_id: int
    status: str
    eyes_reaction_id: int | None


class State:
    def __init__(self, path: Path | str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            job_columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(jobs)")}
            if "cost_usd" not in job_columns:
                self._conn.execute("ALTER TABLE jobs ADD COLUMN cost_usd REAL")
            review_columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(reviews)")}
            missing = [name for name in REVIEW_EXTRA_COLUMNS if name not in review_columns]
            for name in missing:
                self._conn.execute(f"ALTER TABLE reviews ADD COLUMN {name} {REVIEW_EXTRA_COLUMNS[name]}")
            if missing:
                self._conn.execute(BACKFILL_REQUESTER)
            posted_columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(posted_comments)")}
            for name in ("body", "reply_text", "reply_verdict", "reply_reason", "reply_author"):
                if name not in posted_columns:
                    self._conn.execute(f"ALTER TABLE posted_comments ADD COLUMN {name} TEXT")

    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(row) for row in self._execute(sql, params).fetchall()]

    def execute(self, sql: str, params: tuple = ()) -> None:
        self._execute(sql, params)

    def set_status(self, key: str, value: str | None) -> None:
        self._execute(
            "INSERT INTO daemon_status (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, value, to_iso(utc_now())),
        )

    def get_status(self) -> dict[str, dict]:
        rows = self._execute("SELECT key, value, updated_at FROM daemon_status").fetchall()
        return {row["key"]: {"value": row["value"], "updated_at": row["updated_at"]} for row in rows}

    def is_paused(self) -> bool:
        row = self._execute("SELECT value FROM daemon_status WHERE key = 'paused'").fetchone()
        return bool(row and row["value"] == "1")

    def get_cursor(self, repo: str) -> str | None:
        row = self._execute("SELECT since FROM cursors WHERE repo = ?", (repo,)).fetchone()
        return row["since"] if row else None

    def set_cursor(self, repo: str, since: str) -> None:
        self._execute(
            "INSERT INTO cursors (repo, since) VALUES (?, ?) "
            "ON CONFLICT (repo) DO UPDATE SET since = excluded.since",
            (repo, since),
        )

    def mark_comment_processed(self, comment_id: int, repo: str, pr: int, user: str,
                               decision: str) -> bool:
        cursor = self._execute(
            "INSERT OR IGNORE INTO processed_comments VALUES (?, ?, ?, ?, ?, ?)",
            (comment_id, repo, pr, user, decision, to_iso(utc_now())),
        )
        return cursor.rowcount == 1

    def is_comment_processed(self, comment_id: int) -> bool:
        row = self._execute(
            "SELECT 1 FROM processed_comments WHERE comment_id = ?", (comment_id,)
        ).fetchone()
        return row is not None

    def enqueue_job(self, repo: str, pr: int, comment_id: int) -> int | None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                active = self._conn.execute(
                    "SELECT 1 FROM jobs WHERE repo = ? AND pr = ? AND status IN (?, ?)",
                    (repo, pr, *ACTIVE_STATUSES),
                ).fetchone()
                if active:
                    self._conn.execute("COMMIT")
                    return None
                cursor = self._conn.execute(
                    "INSERT INTO jobs (repo, pr, comment_id, status, created_at) "
                    "VALUES (?, ?, ?, 'queued', ?)",
                    (repo, pr, comment_id, to_iso(utc_now())),
                )
                self._conn.execute("COMMIT")
                return cursor.lastrowid
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def claim_next_job(self) -> Job | None:
        with self._lock:
            row = self._conn.execute(
                "UPDATE jobs SET status = 'running', started_at = ? "
                "WHERE id = (SELECT id FROM jobs WHERE status = 'queued' ORDER BY id LIMIT 1) "
                "RETURNING id, repo, pr, comment_id, status, eyes_reaction_id",
                (to_iso(utc_now()),),
            ).fetchone()
        return Job(**dict(row)) if row else None

    def claim_job(self, job_id: int) -> Job | None:
        with self._lock:
            row = self._conn.execute(
                "UPDATE jobs SET status = 'running', started_at = ? "
                "WHERE id = ? AND status = 'queued' "
                "RETURNING id, repo, pr, comment_id, status, eyes_reaction_id",
                (to_iso(utc_now()), job_id),
            ).fetchone()
        return Job(**dict(row)) if row else None

    def set_job_reaction(self, job_id: int, reaction_id: int) -> None:
        self._execute("UPDATE jobs SET eyes_reaction_id = ? WHERE id = ?", (reaction_id, job_id))

    def set_job_head_sha(self, job_id: int, head_sha: str) -> None:
        self._execute("UPDATE jobs SET head_sha = ? WHERE id = ?", (head_sha, job_id))

    def mark_claude_invoked(self, job_id: int) -> None:
        self._execute(
            "UPDATE jobs SET claude_invoked_at = ? WHERE id = ?", (to_iso(utc_now()), job_id)
        )

    def set_job_cost(self, job_id: int, cost_usd: float | None) -> None:
        self._execute("UPDATE jobs SET cost_usd = ? WHERE id = ?", (cost_usd, job_id))

    def cost_since(self, since: datetime) -> float:
        row = self._execute(
            "SELECT COALESCE(SUM(cost_usd), 0) AS total FROM jobs WHERE claude_invoked_at >= ?",
            (to_iso(since),),
        ).fetchone()
        return row["total"]

    def finish_job(self, job_id: int, status: str, reason: str | None = None) -> None:
        self._execute(
            "UPDATE jobs SET status = ?, reason = ?, finished_at = ? WHERE id = ?",
            (status, reason, to_iso(utc_now()), job_id),
        )

    def fail_interrupted_jobs(self) -> list[Job]:
        with self._lock:
            rows = self._conn.execute(
                "UPDATE jobs SET status = 'error', reason = 'interrompido', finished_at = ? "
                "WHERE status = 'running' "
                "RETURNING id, repo, pr, comment_id, status, eyes_reaction_id",
                (to_iso(utc_now()),),
            ).fetchall()
        return [Job(**dict(row)) for row in rows]

    def has_review(self, repo: str, pr: int, head_sha: str) -> bool:
        row = self._execute(
            "SELECT 1 FROM reviews WHERE repo = ? AND pr = ? AND head_sha = ?",
            (repo, pr, head_sha),
        ).fetchone()
        return row is not None

    def last_reviewed_sha(self, repo: str, pr: int) -> str | None:
        row = self._execute(
            "SELECT head_sha FROM reviews WHERE repo = ? AND pr = ? "
            "ORDER BY finished_at DESC LIMIT 1",
            (repo, pr),
        ).fetchone()
        return row["head_sha"] if row else None

    def last_review_at(self, repo: str, pr: int) -> datetime | None:
        row = self._execute(
            "SELECT MAX(finished_at) AS last FROM reviews WHERE repo = ? AND pr = ?", (repo, pr)
        ).fetchone()
        return from_iso(row["last"]) if row["last"] else None

    def count_claude_runs_since(self, since: datetime) -> int:
        row = self._execute(
            "SELECT COUNT(*) AS total FROM jobs WHERE claude_invoked_at >= ?", (to_iso(since),)
        ).fetchone()
        return row["total"]

    def record_review(self, repo: str, pr: int, head_sha: str, review_id: int | None,
                      n_comments: int, duration_s: float, cost_usd: float | None,
                      **details) -> None:
        unknown = set(details) - set(REVIEW_EXTRA_COLUMNS)
        if unknown:
            raise ValueError(f"campos não permitidos: {', '.join(sorted(unknown))}")
        columns = {"repo": repo, "pr": pr, "head_sha": head_sha, "review_id": review_id,
                   "n_comments": n_comments, "duration_s": duration_s, "cost_usd": cost_usd,
                   "finished_at": to_iso(utc_now()), **details}
        self._execute(
            f"INSERT OR REPLACE INTO reviews ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            tuple(columns.values()),
        )

    def comment_author(self, comment_id: int) -> str | None:
        row = self._execute(
            "SELECT user FROM processed_comments WHERE comment_id = ?", (comment_id,)
        ).fetchone()
        return row["user"] if row else None

    def summary(self) -> dict:
        jobs = self._execute(
            "SELECT status, COUNT(*) AS total FROM jobs GROUP BY status"
        ).fetchall()
        reviews = self._execute(
            "SELECT repo, pr, substr(head_sha, 1, 7) AS sha, n_comments, cost_usd, finished_at "
            "FROM reviews ORDER BY finished_at DESC LIMIT 10"
        ).fetchall()
        cursors = self._execute("SELECT repo, since FROM cursors").fetchall()
        return {
            "jobs": {row["status"]: row["total"] for row in jobs},
            "recent_reviews": [dict(row) for row in reviews],
            "cursors": {row["repo"]: row["since"] for row in cursors},
        }
