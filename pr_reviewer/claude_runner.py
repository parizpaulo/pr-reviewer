import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .config import PROJECT_ROOT, Config

PROMPT_PATH = PROJECT_ROOT / "prompts" / "review.md"
SCHEMA_PATH = PROJECT_ROOT / "schema" / "review.json"

READ_ONLY_TOOLS = [
    "Read", "Glob", "Grep", "Skill",
    "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)", "Bash(git merge-base *)",
    "Bash(git rev-parse *)", "Bash(git grep *)", "Bash(git blame *)", "Bash(git status *)",
    "Bash(git ls-files *)", "Bash(git fetch *)",
    "Bash(gh pr view *)", "Bash(gh pr diff *)",
]
BLOCKED_TOOLS = ["Edit", "Write", "NotebookEdit", "Agent", "WebFetch", "WebSearch"]


class ClaudeError(RuntimeError):
    pass


@dataclass(frozen=True)
class ClaudeResult:
    output: dict
    cost_usd: float | None
    duration_s: float
    raw: dict


def build_prompt(pr: int, head_sha: str, base_ref: str, ignored_files: list[str]) -> str:
    ignored = "\n".join(f"- {path}" for path in ignored_files) or "(nenhum)"
    return (
        PROMPT_PATH.read_text()
        .replace("{pr_number}", str(pr))
        .replace("{head_sha}", head_sha)
        .replace("{base_ref}", base_ref)
        .replace("{ignored_files}", ignored)
    )


def build_command(config: Config, prompt: str) -> list[str]:
    return [
        config.claude.binary, "-p", prompt,
        "--output-format", "json",
        "--json-schema", SCHEMA_PATH.read_text(),
        "--model", config.claude.model,
        "--effort", config.claude.effort,
        "--max-budget-usd", str(config.limits.max_budget_usd),
        "--allowedTools", *READ_ONLY_TOOLS,
        "--disallowedTools", *BLOCKED_TOOLS,
        "--settings", json.dumps({"disableAllHooks": True}),
        "--strict-mcp-config",
        "--no-session-persistence",
    ]


def run_review(config: Config, cwd: Path, prompt: str) -> ClaudeResult:
    started = time.monotonic()
    try:
        completed = subprocess.run(
            build_command(config, prompt), cwd=cwd, capture_output=True, text=True,
            timeout=config.limits.claude_timeout_minutes * 60,
        )
    except subprocess.TimeoutExpired as error:
        raise ClaudeError(f"claude passou de {config.limits.claude_timeout_minutes} min") from error
    duration = time.monotonic() - started

    try:
        raw = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        detail = (completed.stderr or completed.stdout).strip()[-300:]
        raise ClaudeError(f"saída do claude não é JSON (exit {completed.returncode}): {detail}") from error

    if raw.get("is_error") or raw.get("subtype") != "success":
        raise ClaudeError(f"claude terminou com {raw.get('subtype')}: {str(raw.get('result'))[:300]}")

    output = raw.get("structured_output")
    if not isinstance(output, dict) or not isinstance(output.get("comments"), list):
        raise ClaudeError("claude não devolveu structured_output no schema")

    return ClaudeResult(output, raw.get("total_cost_usd"), duration, raw)
