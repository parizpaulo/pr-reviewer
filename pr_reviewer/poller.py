import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum

from . import gh, notifications
from .config import Config
from .state import State, from_iso, to_iso, utc_now

log = logging.getLogger(__name__)

CURSOR_OVERLAP = timedelta(minutes=2)
PULL_URL = re.compile(r"/pull/(\d+)(?:#|$)")
CODERABBIT_LOGIN = "coderabbitai"


class Verdict(Enum):
    TRIGGER = "trigger"
    RELAY = "relay"
    RESOLVE = "resolve"
    NOT_PULL_REQUEST = "not_pull_request"
    NOT_COMMAND = "not_command"
    NOT_ALLOWED = "not_allowed"


@dataclass(frozen=True)
class Classification:
    verdict: Verdict
    pr: int | None = None
    reply: str | None = None


def comment_author(comment: dict) -> str:
    return (comment.get("user") or {}).get("login") or ""


def classify_comment(comment: dict, config: Config) -> Classification:
    match = PULL_URL.search(comment.get("html_url", ""))
    if not match:
        return Classification(Verdict.NOT_PULL_REQUEST)
    pr = int(match.group(1))
    body = " ".join((comment.get("body") or "").split()).lower()
    reply = config.relays.get(body)
    if body != config.trigger.lower() and reply is None:
        return Classification(Verdict.NOT_COMMAND, pr)
    if comment_author(comment).lower() not in config.allowlist:
        return Classification(Verdict.NOT_ALLOWED, pr)
    if reply is not None:
        return Classification(Verdict.RELAY, pr, reply)
    return Classification(Verdict.TRIGGER, pr)


def classify_review_comment(comment: dict, config: Config) -> Classification:
    match = PULL_URL.search(comment.get("html_url", ""))
    if not match:
        return Classification(Verdict.NOT_PULL_REQUEST)
    pr = int(match.group(1))
    body = " ".join((comment.get("body") or "").split()).lower()
    if body not in config.resolve_commands or not comment.get("in_reply_to_id"):
        return Classification(Verdict.NOT_COMMAND, pr)
    if comment_author(comment).lower() not in config.allowlist:
        return Classification(Verdict.NOT_ALLOWED, pr)
    return Classification(Verdict.RESOLVE, pr)


def is_coderabbit(login: str) -> bool:
    return login.lower().removesuffix("[bot]") == CODERABBIT_LOGIN


def resolve_thread(repo: str, comment: dict, classification: Classification, state: State,
                   dry_run: bool) -> None:
    user = comment_author(comment)
    thread = gh.find_review_thread(repo, classification.pr, comment["in_reply_to_id"])
    if thread is None or not is_coderabbit(thread["root_author"]):
        log.info("%s#%s: resolve de %s ignorado (thread não é do CodeRabbit)", repo,
                 classification.pr, user)
        if not dry_run:
            state.mark_comment_processed(comment["id"], repo, classification.pr, user, "resolve_ignored")
        return
    if dry_run:
        log.info("[dry-run] %s#%s: resolveria a thread %s a pedido de %s", repo, classification.pr,
                 thread["id"], user)
        return
    if not thread["is_resolved"]:
        gh.resolve_review_thread(thread["id"])
    state.mark_comment_processed(comment["id"], repo, classification.pr, user, "resolve")
    log.info("%s#%s: thread %s resolvida a pedido de %s (comentário %s)", repo, classification.pr,
             thread["id"], user, comment["id"])


def poll_review_comments(repo: str, comments: list[dict], config: Config, state: State,
                         dry_run: bool) -> None:
    for comment in comments:
        try:
            classification = classify_review_comment(comment, config)
        except (KeyError, TypeError, ValueError) as error:
            log.warning("%s: comentário de review %s ignorado (formato inesperado: %s)",
                        repo, comment.get("id"), error)
            continue
        if classification.verdict is Verdict.NOT_ALLOWED:
            log.info("%s#%s: resolve de %s ignorado (fora da allowlist)",
                     repo, classification.pr, comment_author(comment))
        if classification.verdict is not Verdict.RESOLVE or state.is_comment_processed(comment["id"]):
            continue
        resolve_thread(repo, comment, classification, state, dry_run)


def relay(repo: str, comment: dict, classification: Classification, state: State, dry_run: bool) -> None:
    user = comment_author(comment)
    if dry_run:
        log.info("[dry-run] %s#%s: comentaria %r a pedido de %s", repo, classification.pr,
                 classification.reply, user)
        return
    gh.post_issue_comment(repo, classification.pr, classification.reply)
    state.mark_comment_processed(comment["id"], repo, classification.pr, user, "relay")
    log.info("%s#%s: comentou %r a pedido de %s (comentário %s)", repo, classification.pr,
             classification.reply, user, comment["id"])


def next_cursor(current: str, comments: list[dict]) -> str:
    stamps = [comment["updated_at"] for comment in comments if comment.get("updated_at")]
    if not stamps:
        return current
    newest = max(from_iso(stamp) for stamp in stamps)
    return max(current, to_iso(newest - CURSOR_OVERLAP))


def poll_repo(repo: str, config: Config, state: State, dry_run: bool = False) -> list[int]:
    since = state.get_cursor(repo)
    if since is None:
        if not dry_run:
            state.set_cursor(repo, to_iso(utc_now()))
        log.info("%s: primeiro poll, cursor iniciado agora (histórico ignorado)", repo)
        return []

    comments = gh.list_issue_comments(repo, since)
    enqueued = []
    for comment in comments:
        try:
            classification = classify_comment(comment, config)
        except (KeyError, TypeError, ValueError) as error:
            log.warning("%s: comentário %s ignorado (formato inesperado: %s)",
                        repo, comment.get("id"), error)
            continue
        if classification.verdict not in (Verdict.TRIGGER, Verdict.RELAY):
            if classification.verdict is Verdict.NOT_ALLOWED:
                log.info("%s#%s: comando de %s ignorado (fora da allowlist)",
                         repo, classification.pr, comment_author(comment))
            continue
        if state.is_comment_processed(comment["id"]):
            continue
        if classification.verdict is Verdict.RELAY:
            relay(repo, comment, classification, state, dry_run)
            continue

        user = comment_author(comment)
        if dry_run:
            log.info("[dry-run] %s#%s: enfileiraria comentário %s de %s",
                     repo, classification.pr, comment["id"], user)
            continue

        state.mark_comment_processed(comment["id"], repo, classification.pr, user, "trigger")
        job_id = state.enqueue_job(repo, classification.pr, comment["id"])
        if job_id is None:
            log.info("%s#%s: já existe review na fila/rodando, comentário %s descartado",
                     repo, classification.pr, comment["id"])
            continue
        notifications.add_review_request(state.execute, comment["id"], repo, classification.pr, user,
                                         comment.get("html_url"))
        log.info("%s#%s: job %s enfileirado (comentário %s de %s)",
                 repo, classification.pr, job_id, comment["id"], user)
        enqueued.append(job_id)

    review_comments = gh.list_repo_review_comments(repo, since) if config.resolve_commands else []
    poll_review_comments(repo, review_comments, config, state, dry_run)

    if not dry_run:
        state.set_cursor(repo, next_cursor(since, comments + review_comments))
    return enqueued


def poll_once(config: Config, state: State, dry_run: bool = False) -> list[int]:
    enqueued = []
    errors = []
    for repo in config.repos:
        try:
            enqueued += poll_repo(repo.name, config, state, dry_run)
        except gh.GhError as error:
            log.error("%s: falha no poll: %s", repo.name, error)
            errors.append(f"{repo.name}: {error.stderr.strip()[:160]}")
    if not dry_run:
        state.set_status("last_poll_at", to_iso(utc_now()))
        state.set_status("last_poll_error", "\n".join(errors) or None)
    return enqueued
