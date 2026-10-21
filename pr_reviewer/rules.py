from dataclasses import dataclass
from datetime import datetime, timedelta
from fnmatch import fnmatch

from . import messages
from .config import Config
from .state import State

REACTION_SUCCESS = "rocket"
REACTION_FAILURE = "confused"


@dataclass(frozen=True)
class Rejection:
    code: str
    message: str
    reaction: str = REACTION_FAILURE


def is_ignored(path: str, globs: tuple[str, ...]) -> bool:
    return any(fnmatch(path, pattern) for pattern in globs)


def reviewable_files(files: list[dict], globs: tuple[str, ...]) -> list[dict]:
    return [item for item in files if not is_ignored(item["filename"], globs)]


def count_diff_lines(files: list[dict]) -> int:
    return sum(item.get("additions", 0) + item.get("deletions", 0) for item in files)


def start_of_local_day(now: datetime) -> datetime:
    return now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)


def check_before_review(config: Config, state: State, repo: str, pull: dict,
                        files: list[dict], now: datetime, force: bool = False) -> Rejection | None:
    pr = pull["number"]
    head_sha = pull["head"]["sha"]

    if pull["state"] != "open":
        return Rejection("closed", messages.pull_closed())

    if not force and state.has_review(repo, pr, head_sha):
        return Rejection("already_reviewed", messages.already_reviewed(head_sha), REACTION_SUCCESS)

    last_review = state.last_review_at(repo, pr)
    cooldown = timedelta(minutes=config.limits.cooldown_minutes)
    if not force and last_review and now < last_review + cooldown:
        available_at = (last_review + cooldown).astimezone().strftime("%H:%M")
        return Rejection("cooldown", messages.cooldown(available_at))

    today = start_of_local_day(now)
    if state.count_claude_runs_since(today) >= config.limits.daily_reviews:
        return Rejection("daily_limit", messages.daily_limit())

    daily_budget = config.limits.daily_budget_usd
    if daily_budget is not None and state.cost_since(today) >= daily_budget:
        return Rejection("daily_budget", messages.daily_budget())

    reviewable = reviewable_files(files, config.ignore_globs)
    if not reviewable:
        return Rejection("no_production_code", messages.no_production_code(), REACTION_SUCCESS)

    diff_lines = count_diff_lines(reviewable)
    if diff_lines > config.limits.max_diff_lines:
        return Rejection("diff_too_large",
                         messages.diff_too_large(diff_lines, config.limits.max_diff_lines))

    return None
