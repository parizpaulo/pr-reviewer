import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .config import PROJECT_ROOT, Config, Tier

PROMPTS_DIR = PROJECT_ROOT / "prompts"
PROMPT_PATH = PROMPTS_DIR / "review.md"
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
    def __init__(self, message: str, cost_usd: float | None = None):
        super().__init__(message)
        self.cost_usd = cost_usd


@dataclass(frozen=True)
class Rereview:
    previous_sha: str
    changed_files: list[str]


@dataclass(frozen=True)
class ClaudeResult:
    output: dict
    cost_usd: float | None
    duration_s: float
    raw: dict


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items) or "(nenhum)"


def build_prompt(pr: int, head_sha: str, base_ref: str, ignored_files: list[str],
                 rereview: Rereview | None = None, previous_comments: list[str] = ()) -> str:
    if rereview:
        scope = (
            (PROMPTS_DIR / "scope_rereview.md").read_text()
            .replace("{previous_sha}", rereview.previous_sha)
            .replace("{changed_files}", _bullets(rereview.changed_files))
        )
    else:
        scope = (PROMPTS_DIR / "scope_full.md").read_text()
    previous = ""
    if previous_comments:
        previous = (PROMPTS_DIR / "previous_comments.md").read_text().replace(
            "{previous_comments}", _bullets(list(previous_comments)))
    return (
        PROMPT_PATH.read_text()
        .replace("{scope_section}", scope)
        .replace("{previous_section}", previous)
        .replace("{ignored_files}", _bullets(ignored_files))
        .replace("{pr_number}", str(pr))
        .replace("{head_sha}", head_sha)
        .replace("{base_ref}", base_ref)
    )


def build_command(config: Config, tier: Tier, prompt: str) -> list[str]:
    return [
        config.claude.binary, "-p", prompt,
        "--output-format", "json",
        "--json-schema", SCHEMA_PATH.read_text(),
        "--model", tier.model,
        "--effort", tier.effort,
        "--max-budget-usd", str(tier.max_budget_usd),
        "--allowedTools", *READ_ONLY_TOOLS,
        "--disallowedTools", *BLOCKED_TOOLS,
        "--settings", json.dumps({"disableAllHooks": True}),
        "--strict-mcp-config",
        "--no-session-persistence",
    ]


def run_review(config: Config, tier: Tier, cwd: Path, prompt: str) -> ClaudeResult:
    started = time.monotonic()
    try:
        completed = subprocess.run(
            build_command(config, tier, prompt), cwd=cwd, capture_output=True, text=True,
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

    cost = raw.get("total_cost_usd")
    if raw.get("is_error") or raw.get("subtype") != "success":
        raise ClaudeError(
            f"claude terminou com {raw.get('subtype')}: {str(raw.get('result'))[:300]}", cost)

    output = raw.get("structured_output")
    if not isinstance(output, dict) or not isinstance(output.get("comments"), list):
        raise ClaudeError("claude não devolveu structured_output no schema", cost)

    return ClaudeResult(output, cost, duration, raw)
