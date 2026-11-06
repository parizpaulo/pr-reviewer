import sqlite3
import threading
from pathlib import Path

from ..state import SCHEMA as STATE_SCHEMA
from ..state import to_iso, utc_now

SCHEMA = """
CREATE TABLE IF NOT EXISTS ui_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo TEXT NOT NULL,
    pr INTEGER NOT NULL,
    url TEXT NOT NULL,
    head_sha TEXT,
    base_ref TEXT,
    title TEXT,
    author TEXT,
    model TEXT NOT NULL,
    effort TEXT NOT NULL,
    max_budget_usd REAL NOT NULL,
    status TEXT NOT NULL,
    phase TEXT,
    error TEXT,
    cost_usd REAL,
    duration_s REAL,
    report_markdown TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS ui_findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id INTEGER NOT NULL REFERENCES ui_reviews (id),
    kind TEXT NOT NULL,
    path TEXT,
    line INTEGER,
    start_line INTEGER,
    severity TEXT,
    source TEXT,
    title TEXT,
    body_original TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    diff_valid INTEGER NOT NULL DEFAULT 0,
    posted_url TEXT,
    posted_at TEXT
);
CREATE INDEX IF NOT EXISTS ui_findings_review ON ui_findings (review_id, id);
"""

TOKEN_COLUMNS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
REVIEW_FIELDS = {"head_sha", "base_ref", "title", "author", "status", "phase", "error", "cost_usd",
                 "duration_s", "report_markdown", "finished_at", *TOKEN_COLUMNS}
FINDING_FIELDS = {"body", "status", "posted_url", "posted_at"}
ACTIVE_STATUSES = ("queued", "running")


class UiStore:
    def __init__(self, path: Path | str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(STATE_SCHEMA)
            self._conn.executescript(SCHEMA)
            columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(ui_reviews)")}
            for name in TOKEN_COLUMNS:
                if name not in columns:
                    self._conn.execute(f"ALTER TABLE ui_reviews ADD COLUMN {name} INTEGER")
            if "since_sha" not in columns:
                self._conn.execute("ALTER TABLE ui_reviews ADD COLUMN since_sha TEXT")
            posted_columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(posted_comments)")}
            if "reply_author" not in posted_columns:
                self._conn.execute("ALTER TABLE posted_comments ADD COLUMN reply_author TEXT")

    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(row) for row in self._execute(sql, params).fetchall()]

    def execute(self, sql: str, params: tuple = ()) -> None:
        self._execute(sql, params)

    def _update(self, table: str, allowed: set[str], row_id: int, fields: dict) -> None:
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"campos não permitidos: {', '.join(sorted(unknown))}")
        if not fields:
            return
        assignments = ", ".join(f"{name} = ?" for name in fields)
        self._execute(f"UPDATE {table} SET {assignments} WHERE id = ?", (*fields.values(), row_id))

    def create_review(self, repo: str, pr: int, url: str, model: str, effort: str,
                      max_budget_usd: float, since_sha: str | None = None) -> int:
        cursor = self._execute(
            "INSERT INTO ui_reviews (repo, pr, url, model, effort, max_budget_usd, since_sha, status, phase, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', 'queued', ?)",
            (repo, pr, url, model, effort, max_budget_usd, since_sha, to_iso(utc_now())),
        )
        return cursor.lastrowid

    def update_review(self, review_id: int, **fields) -> None:
        self._update("ui_reviews", REVIEW_FIELDS, review_id, fields)

    def get_review(self, review_id: int) -> dict | None:
        row = self._execute("SELECT * FROM ui_reviews WHERE id = ?", (review_id,)).fetchone()
        return dict(row) if row else None

    def list_reviews(self, limit: int = 30) -> list[dict]:
        rows = self._execute(
            "SELECT r.id, r.repo, r.pr, r.title, r.model, r.effort, r.status, r.cost_usd, "
            "COALESCE(r.input_tokens, 0) + COALESCE(r.output_tokens, 0) + COALESCE(r.cache_read_tokens, 0) "
            "+ COALESCE(r.cache_write_tokens, 0) AS total_tokens, "
            "r.created_at, COUNT(f.id) AS findings, "
            "SUM(CASE WHEN f.status = 'posted' THEN 1 ELSE 0 END) AS posted "
            "FROM ui_reviews r LEFT JOIN ui_findings f ON f.review_id = r.id "
            "GROUP BY r.id ORDER BY r.id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def has_active_review(self) -> bool:
        row = self._execute(
            "SELECT 1 FROM ui_reviews WHERE status IN (?, ?)", ACTIVE_STATUSES
        ).fetchone()
        return row is not None

    def fail_interrupted(self) -> int:
        cursor = self._execute(
            "UPDATE ui_reviews SET status = 'error', phase = 'error', error = 'O servidor da interface reiniciou no meio do review. Rode de novo.', "
            "finished_at = ? WHERE status IN (?, ?)",
            (to_iso(utc_now()), *ACTIVE_STATUSES),
        )
        self._execute("UPDATE ui_findings SET status = 'approved' WHERE status = 'publishing'")
        return cursor.rowcount

    def add_findings(self, review_id: int, findings: list[dict]) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT INTO ui_findings (review_id, kind, path, line, start_line, severity, source, "
                "title, body_original, body, diff_valid) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (review_id, item["kind"], item.get("path"), item.get("line"),
                     item.get("start_line"), item.get("severity"), item.get("source"),
                     item.get("title"), item["body"], item["body"], int(item.get("diff_valid", False)))
                    for item in findings
                ],
            )

    def list_findings(self, review_id: int) -> list[dict]:
        rows = self._execute(
            "SELECT * FROM ui_findings WHERE review_id = ? ORDER BY id", (review_id,)
        ).fetchall()
        return [dict(row) for row in rows]

    def get_finding(self, finding_id: int) -> dict | None:
        row = self._execute("SELECT * FROM ui_findings WHERE id = ?", (finding_id,)).fetchone()
        return dict(row) if row else None

    def update_finding(self, finding_id: int, **fields) -> None:
        self._update("ui_findings", FINDING_FIELDS, finding_id, fields)

    def claim_for_publish(self, finding_id: int) -> bool:
        cursor = self._execute(
            "UPDATE ui_findings SET status = 'publishing' WHERE id = ? AND status = 'approved'",
            (finding_id,),
        )
        return cursor.rowcount == 1
