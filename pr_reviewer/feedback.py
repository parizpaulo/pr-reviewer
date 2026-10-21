import logging
import re
import subprocess
from datetime import timedelta
from pathlib import Path
from typing import Callable

from . import gh
from .config import Config
from .state import from_iso, to_iso, utc_now

log = logging.getLogger(__name__)


TRACK_DAYS = 21
NEARBY_LINES = 3
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@")
THREADS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { isResolved comments(first: 1) { nodes { databaseId } } }
      }
    }
  }
}
"""

Execute = Callable[..., object]


def outcome(row: dict) -> str:
    if row["down"] and not row["up"]:
        return "rejected"
    if row["resolved"] or row["up"] or row["code_changed"]:
        return "useful"
    return "no_signal"


def record(execute: Execute, comment_id: int, kind: str, source: str, repo: str, pr: int,
           head_sha: str | None, path: str | None = None, line: int | None = None,
           severity: str | None = None, skill: str | None = None, model: str | None = None) -> None:
    execute(
        "INSERT OR IGNORE INTO posted_comments (comment_id, kind, source, repo, pr, path, line, head_sha, "
        "severity, skill, model, posted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (comment_id, kind, source, repo, pr, path, line, head_sha, severity, skill, model, to_iso(utc_now())),
    )


def changed_near(diff_text: str, line: int) -> bool:
    low, high = line - NEARBY_LINES, line + NEARBY_LINES
    for raw in diff_text.splitlines():
        match = HUNK.match(raw)
        if not match:
            continue
        start = int(match.group(1))
        count = int(match.group(2)) if match.group(2) is not None else 1
        end = start + max(count, 1) - 1
        if start <= high and end >= low:
            return True
    return False


def _code_changed(repo_path: Path, old_sha: str, new_sha: str, path: str, line: int) -> bool | None:
    if old_sha == new_sha:
        return False
    result = subprocess.run(
        ["git", "-C", str(repo_path), "diff", "-U0", old_sha, new_sha, "--", path],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        return None
    return changed_near(result.stdout, line)


def _thread_resolution(repo: str, pr: int) -> dict[int, bool]:
    owner, name = repo.split("/", 1)
    resolved: dict[int, bool] = {}
    after = None
    while True:
        variables = {"owner": owner, "name": name, "number": pr}
        if after:
            variables["after"] = after
        data = gh.graphql(THREADS_QUERY, variables)
        threads = data["data"]["repository"]["pullRequest"]["reviewThreads"]
        for node in threads["nodes"]:
            for comment in node["comments"]["nodes"]:
                resolved[comment["databaseId"]] = node["isResolved"]
        if not threads["pageInfo"]["hasNextPage"]:
            return resolved
        after = threads["pageInfo"]["endCursor"]


def _reactions(repo: str, row: dict, github_user: str) -> tuple[int, int]:
    kind = "pulls" if row["kind"] == "review" else "issues"
    reactions = gh.api_paginated(f"repos/{repo}/{kind}/comments/{row['comment_id']}/reactions", {"per_page": 100})
    others = [item for item in reactions if (item.get("user") or {}).get("login", "").lower() != github_user.lower()]
    return (sum(1 for item in others if item["content"] == "+1"),
            sum(1 for item in others if item["content"] == "-1"))


def collect(config: Config, query: Callable[..., list[dict]], execute: Execute) -> dict:
    rows = query("SELECT * FROM posted_comments WHERE final = 0 ORDER BY repo, pr")
    by_pull: dict[tuple[str, int], list[dict]] = {}
    for row in rows:
        by_pull.setdefault((row["repo"], row["pr"]), []).append(row)

    checked = errors = 0
    now = utc_now()
    for (repo, pr), comments in by_pull.items():
        try:
            pull = gh.get_pull(repo, pr)
            resolution = _thread_resolution(repo, pr) if any(c["kind"] == "review" for c in comments) else {}
        except (gh.GhError, KeyError, TypeError) as error:
            log.warning("feedback: falha lendo %s#%s: %s", repo, pr, error)
            errors += 1
            continue
        head_sha = pull["head"]["sha"]
        repo_config = config.repo(repo)
        if repo_config and repo_config.local_path.is_dir():
            subprocess.run(["git", "-C", str(repo_config.local_path), "fetch", "-q", "origin", f"pull/{pr}/head"],
                           capture_output=True, timeout=300)
        closed = pull["state"] != "open"
        for row in comments:
            try:
                up, down = _reactions(repo, row, config.github_user)
            except gh.GhError as error:
                log.warning("feedback: falha nas reações de %s: %s", row["comment_id"], error)
                errors += 1
                continue
            changed = row["code_changed"]
            if row["kind"] == "review" and row["path"] and row["line"] and row["head_sha"] and repo_config \
                    and repo_config.local_path.is_dir():
                result = _code_changed(repo_config.local_path, row["head_sha"], head_sha, row["path"], row["line"])
                changed = int(result) if result is not None else changed
            old_enough = now - from_iso(row["posted_at"]) > timedelta(days=TRACK_DAYS)
            execute(
                "UPDATE posted_comments SET up = ?, down = ?, resolved = ?, code_changed = ?, checked_at = ?, "
                "final = ? WHERE comment_id = ?",
                (up, down, int(resolution.get(row["comment_id"], bool(row["resolved"]))), changed,
                 to_iso(now), int(closed or old_enough), row["comment_id"]),
            )
            checked += 1
    log.info("feedback: %d comentários verificados, %d erros", checked, errors)
    return {"checked": checked, "errors": errors, "pulls": len(by_pull)}
