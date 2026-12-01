import json
import logging
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from . import feedback, gh, messages, notifications, team_rules
from .claude_runner import ClaudeError, ClaudeResult, Rereview, build_prompt, run_review
from .config import Config, RepoConfig
from .diff import parse_pull_files
from .review import UnsafeReview, body_only_payload, build_review, shorten
from .rules import (REACTION_FAILURE, REACTION_SUCCESS, Rejection, check_before_review,
                    is_ignored, reviewable_files, start_of_local_day)
from .selection import select_tier
from .state import Job, State, to_iso, utc_now

log = logging.getLogger(__name__)

MANUAL_COMMENT_ID = 0


class JobFailed(RuntimeError):
    def __init__(self, message: str, public_reason: str = "erro interno"):
        super().__init__(message)
        self.public_reason = public_reason


class Worker:
    def __init__(self, config: Config, state: State, dry_run: bool = False, force: bool = False):
        self.config = config
        self.state = state
        self.dry_run = dry_run
        self.force = force
        self.runs_log = config.data_dir / "runs.jsonl"

    def run_next(self) -> bool:
        if self.state.is_paused():
            return False
        job = self.state.claim_next_job()
        if job is None:
            return False
        self.state.set_status("running_job", json.dumps({"id": job.id, "repo": job.repo, "pr": job.pr,
                                                         "started_at": to_iso(utc_now())}))
        try:
            self.process(job)
        finally:
            self.state.set_status("running_job", None)
        return True

    def process(self, job: Job) -> None:
        started = time.monotonic()
        record = {"job": job.id, "repo": job.repo, "pr": job.pr, "dry_run": self.dry_run}
        eyes_id = self._react(job, "eyes")
        if eyes_id:
            self.state.set_job_reaction(job.id, eyes_id)

        try:
            outcome = self._review(job, record)
        except Exception as error:
            reason = public_reason(error)
            log.exception("%s#%s: job %s falhou", job.repo, job.pr, job.id)
            self._reply(job, messages.failed(reason))
            self._finish_reaction(job, eyes_id, REACTION_FAILURE)
            self.state.finish_job(job.id, "error", str(error)[:500])
            record.update(status="error", error=str(error)[:500])
        else:
            if isinstance(outcome, Rejection):
                self._reply(job, outcome.message)
                self._finish_reaction(job, eyes_id, outcome.reaction)
                self.state.finish_job(job.id, "skipped", outcome.code)
                record.update(status="skipped", reason=outcome.code)
            else:
                self._finish_reaction(job, eyes_id, REACTION_SUCCESS)
                self.state.finish_job(job.id, "done")
                record.update(status="done")
        finally:
            record.update(finished_at=to_iso(utc_now()), duration_s=round(time.monotonic() - started, 1))
            self._append_run(record)

    def _review(self, job: Job, record: dict) -> Rejection | None:
        repo_config = self.config.repo(job.repo)
        if repo_config is None or not repo_config.local_path.is_dir():
            raise JobFailed(messages.repo_not_configured(job.repo),
                            messages.repo_not_configured(job.repo))

        pull = gh.get_pull(job.repo, job.pr)
        notifications.set_title(self.state.execute, job.comment_id, pull.get("title"))
        files = gh.list_pull_files(job.repo, job.pr)
        head_sha = pull["head"]["sha"]
        record["sha"] = head_sha
        self.state.set_job_head_sha(job.id, head_sha)

        rejection = check_before_review(self.config, self.state, job.repo, pull, files, utc_now(),
                                        force=self.force)
        if rejection:
            log.info("%s#%s: review pulado (%s)", job.repo, job.pr, rejection.code)
            return rejection

        ignored = [item["filename"] for item in files
                   if is_ignored(item["filename"], self.config.ignore_globs)]
        previous_sha = None if self.force else self.state.last_reviewed_sha(job.repo, job.pr)

        with checkout(repo_config, self.config.data_dir, job.pr, head_sha, pull["base"]["ref"]) as cwd:
            rereview = self._rereview(repo_config, files, previous_sha, head_sha)
            if rereview and not rereview.changed_files:
                log.info("%s#%s: nada novo desde %s", job.repo, job.pr, previous_sha[:7])
                return Rejection("nothing_new", messages.nothing_new(previous_sha), REACTION_SUCCESS)
            changes = (_numstat(repo_config.local_path, previous_sha, head_sha, rereview.changed_files)
                       if rereview else
                       {item["filename"]: item.get("additions", 0) + item.get("deletions", 0)
                        for item in reviewable_files(files, self.config.ignore_globs)})
            choice = select_tier(self.config, job.repo, changes)
            record.update(tier=choice.tier.name, model=choice.tier.model, effort=choice.tier.effort,
                          tier_reasons=list(choice.reasons))
            budget_rejection = self._check_projected_budget(choice.tier.max_budget_usd)
            if budget_rejection:
                return budget_rejection
            record["rereview_from"] = rereview.previous_sha if rereview else None
            cache_path = self._cache_path(repo_config, job.pr, head_sha, previous_sha if rereview else None)
            cached = None if self.force else _read_cache(cache_path)
            if cached is not None:
                log.info("%s#%s: reusando saída do claude já paga para %s", job.repo, job.pr, head_sha[:7])
                result = cached
                record["cached"] = True
            else:
                result = self._run_claude(job, record, repo_config, cwd, pull, head_sha, ignored,
                                          rereview, choice, cache_path, list(changes))

        report_path = self._save_report(repo_config, job, head_sha, result.output)

        plan = build_review(result.output, parse_pull_files(files), head_sha, self.config.ignore_globs)
        record.update(
            cost_usd=result.cost_usd, claude_s=round(result.duration_s, 1),
            inline=plan.inline, moved_to_body=plan.moved_to_body, dropped=plan.dropped,
            permission_denials=len(result.raw.get("permission_denials") or []),
            tokens=result.tokens,
            report=str(report_path),
        )

        review_id, inline_posted = self._post_review(job, pull, plan)
        record["review_id"] = review_id
        if review_id and inline_posted and plan.inline_meta:
            self._track_comments(job, review_id, head_sha, plan, record.get("model"))
        if not self.dry_run:
            tokens = None if record.get("cached") else result.tokens
            self.state.record_review(
                job.repo, job.pr, head_sha, review_id, plan.inline + plan.moved_to_body,
                result.duration_s, result.cost_usd,
                title=pull.get("title"), author=(pull.get("user") or {}).get("login"),
                requester=self.state.comment_author(job.comment_id),
                model=record.get("model"), effort=record.get("effort"), **(tokens or {}))
        return None

    def _run_claude(self, job: Job, record: dict, repo_config: RepoConfig, cwd: Path, pull: dict,
                    head_sha: str, ignored: list[str], rereview: Rereview | None, choice,
                    cache_path: Path, reviewed_files: list[str]) -> ClaudeResult:
        previous_comments = self._previous_comments(job) if rereview else []
        rules = team_rules.applicable(self.state.query, job.repo, reviewed_files)
        record["rules"] = [rule.id for rule in rules]
        prompt = build_prompt(job.pr, head_sha, pull["base"]["ref"], ignored, rereview,
                              previous_comments, team_rules.render(rules))
        self.state.mark_claude_invoked(job.id)
        log.info("%s#%s: rodando claude em %s (%s, tier %s: %s/%s, %s)", job.repo, job.pr,
                 head_sha[:7],
                 f"re-review desde {rereview.previous_sha[:7]}" if rereview else "review completo",
                 choice.tier.name, choice.tier.model, choice.tier.effort, "; ".join(choice.reasons))
        try:
            result = run_review(self.config, choice.tier, cwd, prompt)
        except ClaudeError as error:
            self.state.set_job_cost(job.id, error.cost_usd)
            record["cost_usd"] = error.cost_usd
            raise
        self.state.set_job_cost(job.id, result.cost_usd)
        _write_cache(cache_path, result)
        return result

    def _check_projected_budget(self, tier_budget: float) -> Rejection | None:
        daily_budget = self.config.limits.daily_budget_usd
        if daily_budget is None:
            return None
        spent = self.state.cost_since(start_of_local_day(utc_now()))
        if spent + tier_budget > daily_budget:
            log.info("orçamento: gasto hoje US$ %.2f + teto do tier US$ %.2f > US$ %.2f",
                     spent, tier_budget, daily_budget)
            return Rejection("daily_budget", messages.daily_budget())
        return None

    def _cache_path(self, repo_config: RepoConfig, pr: int, head_sha: str,
                    previous_sha: str | None) -> Path:
        scope = f"since-{previous_sha[:7]}" if previous_sha else "full"
        return self.config.data_dir / "cache" / f"{repo_config.slug}-{pr}-{head_sha}-{scope}.json"

    def _rereview(self, repo_config: RepoConfig, files: list[dict], previous_sha: str | None,
                  head_sha: str) -> Rereview | None:
        if previous_sha is None:
            return None
        if not is_ancestor(repo_config.local_path, previous_sha, head_sha):
            log.info("%s: %s não é ancestral de %s (rebase/force push), review completo",
                     repo_config.name, previous_sha[:7], head_sha[:7])
            return None
        pull_files = {item["filename"] for item in files}
        changed = [
            path for path in changed_files(repo_config.local_path, previous_sha, head_sha)
            if path in pull_files and not is_ignored(path, self.config.ignore_globs)
        ]
        return Rereview(previous_sha, changed)

    def _previous_comments(self, job: Job) -> list[str]:
        user = self.config.github_user.lower()
        try:
            comments = gh.list_review_comments(job.repo, job.pr)
            reviews = gh.list_reviews(job.repo, job.pr)
        except gh.GhError as error:
            log.warning("%s#%s: falha ao ler comentários anteriores: %s", job.repo, job.pr, error)
            return []
        items = [
            f"{comment['path']}:{comment.get('line') or comment.get('original_line')} — "
            f"{shorten(comment['body'], 200)}"
            for comment in comments
            if comment["user"]["login"].lower() == user and not comment.get("in_reply_to_id")
        ]
        for review in reviews:
            if review["user"]["login"].lower() != user:
                continue
            items += [shorten(line[2:], 200) for line in (review.get("body") or "").splitlines()
                      if line.startswith("- ")]
        return items

    def _track_comments(self, job: Job, review_id: int, head_sha: str, plan, model: str | None) -> None:
        try:
            posted = gh.list_comments_of_review(job.repo, job.pr, review_id)
        except gh.GhError as error:
            log.warning("%s#%s: não consegui ler os comentários do review: %s", job.repo, job.pr, error)
            return
        pending = list(plan.inline_meta)
        for comment in posted:
            line = comment.get("line") or comment.get("original_line")
            meta = next((item for item in pending
                         if item["path"] == comment.get("path") and item["line"] == line), None)
            if meta:
                pending.remove(meta)
            feedback.record(self.state.execute, comment["id"], "review", "auto", job.repo, job.pr, head_sha,
                            comment.get("path"), line, (meta or {}).get("severity"),
                            (meta or {}).get("skill"), model)

    def _review_event(self, job: Job, pull: dict, plan) -> str:
        reason = self._approve_blocker(job, pull, plan)
        if reason:
            log.info("%s#%s: sem approve (%s)", job.repo, job.pr, reason)
            return "COMMENT"
        return "APPROVE"

    def _approve_blocker(self, job: Job, pull: dict, plan) -> str | None:
        if not self.config.auto_approve:
            return "auto_approve desligado"
        if not plan.is_clean:
            return "review com achados"
        own_login = self.config.github_user.lower()
        if ((pull.get("user") or {}).get("login") or "").lower() == own_login:
            return "PR da própria conta"
        try:
            if gh.has_open_threads_by(job.repo, job.pr, own_login):
                return "thread aberta do daemon"
        except gh.GhError as error:
            return f"falha ao consultar threads: {error.stderr.strip()[:200]}"
        return None

    def _post_review(self, job: Job, pull: dict, plan) -> tuple[int | None, bool]:
        plan.payload["event"] = self._review_event(job, pull, plan)
        if self.dry_run:
            path = self.config.data_dir / "dry-run" / f"{job.repo.replace('/', '-')}-{job.pr}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(plan.payload, ensure_ascii=False, indent=2))
            log.info("[dry-run] payload salvo em %s", path)
            return None, False
        try:
            return gh.post_review(job.repo, job.pr, plan.payload), True
        except gh.GhError as error:
            if "HTTP 422" not in error.stderr:
                raise
            log.warning("%s#%s: review inline recusado (422), postando só no corpo", job.repo, job.pr)
            return gh.post_review(job.repo, job.pr, body_only_payload(plan)), False

    def _save_report(self, repo_config: RepoConfig, job: Job, head_sha: str, output: dict) -> Path:
        path = self.config.data_dir / "reports" / f"{repo_config.slug}-{job.pr}-{head_sha[:7]}-job{job.id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(output.get("report_markdown", ""))
        path.with_suffix(".json").write_text(json.dumps(output, ensure_ascii=False, indent=2))
        return path

    def _has_comment(self, job: Job) -> bool:
        return not self.dry_run and job.comment_id != MANUAL_COMMENT_ID

    def _react(self, job: Job, content: str) -> int | None:
        if not self._has_comment(job):
            return None
        try:
            return gh.add_reaction(job.repo, job.comment_id, content)
        except gh.GhError as error:
            log.warning("%s#%s: falha ao reagir %s: %s", job.repo, job.pr, content, error)
            return None

    def _finish_reaction(self, job: Job, eyes_id: int | None, content: str) -> None:
        if not self._has_comment(job):
            return
        if eyes_id:
            try:
                gh.remove_reaction(job.repo, job.comment_id, eyes_id)
            except gh.GhError as error:
                log.warning("%s#%s: falha ao remover 👀: %s", job.repo, job.pr, error)
        self._react(job, content)

    def _reply(self, job: Job, body: str) -> None:
        if self.dry_run:
            log.info("[dry-run] %s#%s: responderia: %s", job.repo, job.pr, body)
            return
        try:
            gh.post_issue_comment(job.repo, job.pr, body)
        except gh.GhError as error:
            log.warning("%s#%s: falha ao comentar: %s", job.repo, job.pr, error)

    def _append_run(self, record: dict) -> None:
        self.runs_log.parent.mkdir(parents=True, exist_ok=True)
        with self.runs_log.open("a") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
        log.info("run: %s", json.dumps(record, ensure_ascii=False))

    def notify_interrupted(self, jobs: list[Job]) -> None:
        for job in jobs:
            log.warning("%s#%s: job %s interrompido no restart anterior", job.repo, job.pr, job.id)
            self._reply(job, messages.interrupted())
            self._finish_reaction(job, job.eyes_reaction_id, REACTION_FAILURE)


def _git(repo_path: Path, *args: str) -> None:
    result = subprocess.run(["git", "-C", str(repo_path), *args],
                            capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise JobFailed(f"git {args[0]} falhou: {result.stderr.strip()[-200:]}")


def public_reason(error: Exception) -> str:
    if isinstance(error, ClaudeError):
        return error.public_reason
    if isinstance(error, UnsafeReview):
        return "a saída parecia conter um segredo e foi bloqueada"
    if isinstance(error, JobFailed):
        return error.public_reason
    return "erro interno"


def _read_cache(path: Path) -> ClaudeResult | None:
    try:
        data = json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    return ClaudeResult(data["output"], 0.0, 0.0, {"permission_denials": []})


def _write_cache(path: Path, result: ClaudeResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"output": result.output, "cost_usd": result.cost_usd},
                               ensure_ascii=False))


def is_ancestor(repo_path: Path, ancestor: str, descendant: str) -> bool:
    result = subprocess.run(
        ["git", "-C", str(repo_path), "merge-base", "--is-ancestor", ancestor, descendant],
        capture_output=True, text=True, timeout=60,
    )
    return result.returncode == 0


def _numstat(repo_path: Path, start: str, end: str, paths: list[str]) -> dict[str, int]:
    result = subprocess.run(
        ["git", "-C", str(repo_path), "diff", "--numstat", "--no-renames", start, end, "--", *paths],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        raise JobFailed(f"git diff falhou: {result.stderr.strip()[-200:]}")
    changes = {}
    for line in result.stdout.splitlines():
        added, deleted, path = line.split("\t", 2)
        changes[path] = (int(added) if added.isdigit() else 0) + (int(deleted) if deleted.isdigit() else 0)
    return changes


def changed_files(repo_path: Path, start: str, end: str) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(repo_path), "diff", "--name-only", "--no-renames", start, end],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        raise JobFailed(f"git diff falhou: {result.stderr.strip()[-200:]}")
    return result.stdout.split()


@contextmanager
def checkout(repo_config: RepoConfig, data_dir: Path, pr: int, head_sha: str, base_ref: str,
             name_prefix: str = ""):
    worktree = data_dir / "worktrees" / f"{name_prefix}{repo_config.slug}-{pr}-{head_sha[:7]}"
    repo_path = repo_config.local_path
    _git(repo_path, "fetch", "-q", "origin", f"pull/{pr}/head", base_ref)
    try:
        _git(repo_path, "fetch", "-q", "origin", "production")
    except JobFailed:
        log.info("%s sem branch production no remoto", repo_config.name)
    if worktree.exists():
        _git(repo_path, "worktree", "remove", "--force", str(worktree))
    _git(repo_path, "worktree", "add", "-q", "--detach", str(worktree), head_sha)
    try:
        yield worktree
    finally:
        try:
            _git(repo_path, "worktree", "remove", "--force", str(worktree))
        except JobFailed as error:
            log.warning("falha ao remover worktree %s: %s", worktree, error)
