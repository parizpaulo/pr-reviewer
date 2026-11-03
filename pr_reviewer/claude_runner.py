import json
import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .config import PROJECT_ROOT, Config, Tier
from .usage import extract_tokens

PROMPTS_DIR = PROJECT_ROOT / "prompts"
PROMPT_PATH = PROMPTS_DIR / "review.md"
SCHEMA_PATH = PROJECT_ROOT / "schema" / "review.json"
CLAUDE_ENV = {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}

READ_ONLY_TOOLS = [
    "Read", "Glob", "Grep", "Skill", "Agent",
    "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)", "Bash(git merge-base *)",
    "Bash(git rev-parse *)", "Bash(git blame *)", "Bash(git status *)", "Bash(git ls-files *)",
    "Bash(gh pr view *)", "Bash(gh pr diff *)",
]
SECRET_PATHS = [
    "~/.ssh/**", "~/.gnupg/**", "~/.aws/**", "~/.config/gh/**", "~/.config/gcloud/**",
    "~/.docker/**", "~/.kube/**", "~/.netrc", "~/.git-credentials", "~/.npmrc", "~/.pypirc",
    "~/.claude.json", "~/.claude/.credentials.json", "~/.zsh_history", "~/.bash_history",
    "**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/id_rsa*", "**/id_ed25519*",
]
UNSAFE_GIT_ARGS = [
    "--output", "--no-index", "--contents", "--open-files-in-pager", "--ext-diff", "--textconv",
    "--exec", "--upload-pack", "--receive-pack", "--config-env",
]
BLOCKED_TOOLS = [
    "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch",
    *(f"Read({path})" for path in SECRET_PATHS),
    *(f"Bash(git *{arg}*)" for arg in UNSAFE_GIT_ARGS),
    "Bash(git * -O*)", "Bash(git -c *)",
]
MAX_PREVIOUS_COMMENTS = 40
JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


class ClaudeError(RuntimeError):
    def __init__(self, message: str, cost_usd: float | None = None, public_reason: str = "erro interno",
                 tokens: dict | None = None):
        super().__init__(message)
        self.cost_usd = cost_usd
        self.public_reason = public_reason
        self.tokens = tokens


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

    @property
    def tokens(self) -> dict | None:
        return extract_tokens(self.raw)


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items) or "(nenhum)"


def build_prompt(pr: int, head_sha: str, base_ref: str, ignored_files: list[str],
                 rereview: Rereview | None = None, previous_comments: list[str] = (),
                 rules_section: str = "") -> str:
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
            "{previous_comments}", _bullets(list(previous_comments)[:MAX_PREVIOUS_COMMENTS]))
    return (
        PROMPT_PATH.read_text()
        .replace("{scope_section}", scope)
        .replace("{previous_section}", previous)
        .replace("{rules_section}", rules_section)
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
        "--permission-mode", "dontAsk",
        "--settings", json.dumps({"disableAllHooks": True}),
        "--strict-mcp-config",
        "--no-session-persistence",
    ]


def _run_isolated(command: list[str], cwd: Path, timeout_s: int) -> tuple[int, str, str]:
    process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               stdin=subprocess.DEVNULL, text=True, start_new_session=True,
                               env={**os.environ, **CLAUDE_ENV})
    try:
        stdout, stderr = process.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise
    return process.returncode, stdout, stderr


def _valid_output(value: object) -> dict | None:
    if isinstance(value, dict) and isinstance(value.get("comments"), list):
        return value
    return None


def _json_candidates(text: str) -> list[str]:
    stripped = text.strip()
    candidates = [stripped, *reversed(JSON_FENCE.findall(text))]
    start, end = stripped.find("{"), stripped.rfind("}")
    if 0 <= start < end:
        candidates.append(stripped[start:end + 1])
    return candidates


def extract_output(raw: dict) -> dict | None:
    output = _valid_output(raw.get("structured_output"))
    if output is not None or not isinstance(raw.get("result"), str):
        return output
    for candidate in _json_candidates(raw["result"]):
        try:
            output = _valid_output(json.loads(candidate))
        except json.JSONDecodeError:
            continue
        if output is not None:
            output.setdefault("general", [])
            output.setdefault("report_markdown", "")
            return output
    return None


def save_failed_output(config: Config, raw: dict) -> Path:
    folder = config.data_dir / "failures"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"claude-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.json"
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=2))
    return path


def run_review(config: Config, tier: Tier, cwd: Path, prompt: str) -> ClaudeResult:
    started = time.monotonic()
    timeout_minutes = config.limits.claude_timeout_minutes
    try:
        returncode, stdout, stderr = _run_isolated(
            build_command(config, tier, prompt), cwd, timeout_minutes * 60)
    except subprocess.TimeoutExpired as error:
        raise ClaudeError(f"claude passou de {timeout_minutes} min", None,
                          f"estourou o tempo de {timeout_minutes} min") from error
    duration = time.monotonic() - started

    try:
        raw = json.loads(stdout)
    except json.JSONDecodeError as error:
        detail = (stderr or stdout).strip()[-300:]
        raise ClaudeError(f"saída do claude não é JSON (exit {returncode}): {detail}") from error

    cost = raw.get("total_cost_usd")
    tokens = extract_tokens(raw)
    if raw.get("is_error") or raw.get("subtype") != "success":
        public = ("estourou o orçamento do review" if "budget" in str(raw.get("subtype"))
                  else "o Claude terminou com erro")
        raise ClaudeError(
            f"claude terminou com {raw.get('subtype')}: {str(raw.get('result'))[:300]}", cost, public,
            tokens)

    output = extract_output(raw)
    if output is None:
        dump = save_failed_output(config, raw)
        raise ClaudeError(
            f"claude não devolveu structured_output no schema (saída em {dump}): "
            f"{str(raw.get('result'))[:300]}", cost, tokens=tokens)

    return ClaudeResult(output, cost, duration, raw)
