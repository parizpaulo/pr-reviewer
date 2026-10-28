import logging
import re
import threading
import time
from typing import Callable

from .. import feedback, gh, team_rules
from ..claude_runner import ClaudeError, Rereview, build_prompt, run_review
from ..config import Config, Tier
from ..diff import FileDiff, parse_pull_files
from ..review import general_body, shorten
from ..rules import is_ignored, reviewable_files
from ..security import find_secrets, neutralize_mentions
from ..selection import select_tier
from ..state import to_iso, utc_now
from ..worker import JobFailed, changed_files, checkout, is_ancestor
from .links import PullRef, diff_url, parse_pull_link
from .store import UiStore

log = logging.getLogger(__name__)

MODELS = ("haiku", "sonnet", "opus")
SHA = re.compile(r"^[0-9a-f]{7,40}$")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_BUDGET_USD = 10.0
MAX_BODY_CHARS = 2000
EDITABLE_STATUSES = {"pending", "approved", "discarded"}
SEVERITY_ORDER = {"BLOQUEIA": 0, "AJUSTA": 1, "PRE-EXISTENTE": 2}


class UiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _changes(files: list[dict], globs: tuple[str, ...]) -> dict[str, int]:
    return {item["filename"]: item.get("additions", 0) + item.get("deletions", 0)
            for item in reviewable_files(files, globs)}


def extract_findings(output: dict, diffs: dict[str, FileDiff],
                     globs: tuple[str, ...]) -> list[dict]:
    findings = []
    for comment in output.get("comments", []):
        path, line = comment["path"], comment["line"]
        if is_ignored(path, globs):
            continue
        file_diff = diffs.get(path)
        diff_valid = file_diff is not None and file_diff.has_line(line)
        start_line = comment.get("start_line")
        if not (diff_valid and start_line and start_line != line
                and file_diff.same_hunk(start_line, line)):
            start_line = None
        findings.append({
            "kind": "inline", "path": path, "line": line, "start_line": start_line,
            "severity": comment.get("severity"),
            "source": team_rules.skill_for(comment.get("rule"), comment.get("source")),
            "title": comment.get("title"), "body": comment["body"].strip(),
            "diff_valid": diff_valid,
        })
    for item in output.get("general", []):
        body = general_body(item).strip()
        if not body:
            continue
        meta = item if isinstance(item, dict) else {}
        findings.append({
            "kind": "general", "severity": meta.get("severity"),
            "source": team_rules.skill_for(meta.get("rule"), meta.get("source")),
            "title": meta.get("title"), "body": body, "diff_valid": False,
        })
    findings.sort(key=lambda item: SEVERITY_ORDER.get(item["severity"], 3))
    return findings


class ReviewService:
    def __init__(self, config: Config, store: UiStore,
                 runner: Callable = run_review, spawn: Callable = None):
        self.config = config
        self.store = store
        self.runner = runner
        self.spawn = spawn or (lambda target, *args: threading.Thread(
            target=target, args=args, name="ui-review", daemon=True).start())
        self._start_lock = threading.Lock()

    def _ref(self, url: str) -> PullRef:
        try:
            ref = parse_pull_link(url or "")
        except ValueError as error:
            raise UiError(str(error)) from None
        repo_config = self.config.repo(ref.repo)
        if repo_config is None or not repo_config.local_path.is_dir():
            raise UiError(f"{ref.repo} não tem clone local configurado no config.toml")
        return ref

    def options(self) -> dict:
        return {"models": MODELS, "efforts": EFFORTS, "max_budget_usd": MAX_BUDGET_USD,
                "repos": [repo.name for repo in self.config.repos]}

    def preview(self, url: str) -> dict:
        ref = self._ref(url)
        try:
            pull = gh.get_pull(ref.repo, ref.number)
            files = gh.list_pull_files(ref.repo, ref.number)
        except gh.GhError as error:
            raise UiError(f"não consegui ler o PR: {error.stderr.strip()[:200]}", 502) from None
        changes = _changes(files, self.config.ignore_globs)
        choice = select_tier(self.config, ref.repo, changes)
        return {
            "repo": ref.repo, "pr": ref.number, "url": ref.url, "title": pull["title"],
            "author": pull["user"]["login"], "state": pull["state"], "draft": pull.get("draft", False),
            "head_sha": pull["head"]["sha"], "base_ref": pull["base"]["ref"],
            "lines": choice.lines, "files": choice.files,
            "suggested": {"model": choice.tier.model, "effort": choice.tier.effort,
                          "max_budget_usd": choice.tier.max_budget_usd,
                          "reasons": list(choice.reasons)},
        }

    def start_review(self, url: str, model: str, effort: str, max_budget_usd,
                     since_sha: str | None = None) -> int:
        if model not in MODELS:
            raise UiError(f"modelo inválido: {model}")
        if effort not in EFFORTS:
            raise UiError(f"effort inválido: {effort}")
        try:
            budget = float(max_budget_usd)
        except (TypeError, ValueError):
            raise UiError("teto em US$ inválido") from None
        if not 0 < budget <= MAX_BUDGET_USD:
            raise UiError(f"teto precisa estar entre 0 e {MAX_BUDGET_USD}")
        ref = self._ref(url)
        if since_sha is not None:
            self._check_new_commits(ref, since_sha)
        with self._start_lock:
            if self.store.has_active_review():
                raise UiError("já tem um review rodando, espera ele terminar", 409)
            review_id = self.store.create_review(ref.repo, ref.number, ref.url, model, effort, budget,
                                                 since_sha)
        self.spawn(self._run, review_id, ref)
        return review_id

    def _check_new_commits(self, ref: PullRef, since_sha: str) -> None:
        if not SHA.match(since_sha or ""):
            raise UiError("commit de referência inválido")
        try:
            head_sha = gh.get_pull(ref.repo, ref.number)["head"]["sha"]
        except gh.GhError as error:
            raise UiError(f"não consegui ler o PR: {error.stderr.strip()[:200]}", 502) from None
        if head_sha == since_sha:
            raise UiError(f"nenhum commit novo desde {since_sha[:7]}", 409)

    def _rereview(self, ref: PullRef, files: list[dict], since_sha: str, head_sha: str) -> Rereview:
        repo_path = self.config.repo(ref.repo).local_path
        if not is_ancestor(repo_path, since_sha, head_sha):
            raise UiError(f"{since_sha[:7]} não está mais no histórico do PR (rebase ou force push). "
                          "Rode o review completo.")
        pull_files = {item["filename"] for item in files}
        changed = [path for path in changed_files(repo_path, since_sha, head_sha)
                   if path in pull_files and not is_ignored(path, self.config.ignore_globs)]
        if not changed:
            raise UiError(f"nenhum arquivo de produção mudou desde {since_sha[:7]}")
        return Rereview(since_sha, changed)

    def _previous_findings(self, ref: PullRef, review_id: int) -> list[str]:
        rows = self.store.query(
            "SELECT f.path, f.line, f.body FROM ui_findings f JOIN ui_reviews r ON r.id = f.review_id "
            "WHERE r.repo = ? AND r.pr = ? AND r.id < ? ORDER BY f.id DESC", (ref.repo, ref.number, review_id))
        return [f"{row['path']}:{row['line']} — {shorten(row['body'], 200)}" if row["path"]
                else shorten(row["body"], 200) for row in rows]

    def _run(self, review_id: int, ref: PullRef) -> None:
        started = time.monotonic()
        review = self.store.get_review(review_id)
        self.store.update_review(review_id, status="running", phase="fetching")
        try:
            pull = gh.get_pull(ref.repo, ref.number)
            files = gh.list_pull_files(ref.repo, ref.number)
            head_sha, base_ref = pull["head"]["sha"], pull["base"]["ref"]
            self.store.update_review(review_id, head_sha=head_sha, base_ref=base_ref,
                                     title=pull["title"], author=pull["user"]["login"],
                                     phase="checkout")
            ignored = [item["filename"] for item in files
                       if is_ignored(item["filename"], self.config.ignore_globs)]
            tier = Tier("manual", review["model"], review["effort"], review["max_budget_usd"])
            repo_config = self.config.repo(ref.repo)
            with checkout(repo_config, self.config.data_dir, ref.number, head_sha, base_ref,
                          name_prefix="ui-") as cwd:
                self.store.update_review(review_id, phase="running")
                rereview = (self._rereview(ref, files, review["since_sha"], head_sha)
                            if review["since_sha"] else None)
                reviewed = (rereview.changed_files if rereview
                            else [item["filename"] for item in files if item["filename"] not in ignored])
                rules = team_rules.applicable(self.store.query, ref.repo, reviewed)
                prompt = build_prompt(ref.number, head_sha, base_ref, ignored, rereview,
                                      self._previous_findings(ref, review_id) if rereview else (),
                                      rules_section=team_rules.render(rules))
                result = self.runner(self.config, tier, cwd, prompt)

            findings = extract_findings(result.output, parse_pull_files(files),
                                        self.config.ignore_globs)
            self.store.add_findings(review_id, findings)
            self.store.update_review(
                review_id, status="done", phase="done", cost_usd=result.cost_usd, **(result.tokens or {}),
                duration_s=round(time.monotonic() - started, 1),
                report_markdown=result.output.get("report_markdown", ""),
                finished_at=to_iso(utc_now()),
            )
            log.info("ui: review %s de %s#%s pronto, %d findings, US$ %s", review_id, ref.repo,
                     ref.number, len(findings), result.cost_usd)
        except Exception as error:
            log.exception("ui: review %s falhou", review_id)
            cost = error.cost_usd if isinstance(error, ClaudeError) else None
            tokens = (error.tokens if isinstance(error, ClaudeError) else None) or {}
            message = error.stderr.strip()[:300] if isinstance(error, gh.GhError) else str(error)[:500]
            if not isinstance(error, (ClaudeError, JobFailed, gh.GhError, UiError)):
                message = f"erro interno: {message}"
            self.store.update_review(review_id, status="error", phase="error", error=message,
                                     cost_usd=cost, **tokens, duration_s=round(time.monotonic() - started, 1),
                                     finished_at=to_iso(utc_now()))

    def review_detail(self, review_id: int) -> dict:
        review = self.store.get_review(review_id)
        if review is None:
            raise UiError("review não encontrado", 404)
        ref = PullRef(review["repo"], review["pr"])
        findings = []
        for finding in self.store.list_findings(review_id):
            link_line = finding["line"] if finding["kind"] == "inline" else None
            finding["diff_url"] = diff_url(ref, finding["path"], link_line, finding["start_line"])
            finding["destination"] = ("inline" if finding["kind"] == "inline" and finding["diff_valid"]
                                      else "general")
            findings.append(finding)
        review["findings"] = findings
        return review

    def update_finding(self, finding_id: int, body: str | None = None,
                       status: str | None = None) -> dict:
        finding = self.store.get_finding(finding_id)
        if finding is None:
            raise UiError("finding não encontrado", 404)
        if finding["status"] not in EDITABLE_STATUSES:
            raise UiError("finding já publicado não pode mudar", 409)
        fields = {}
        if body is not None:
            body = body.strip()
            if not body:
                raise UiError("o comentário não pode ficar vazio")
            if len(body) > MAX_BODY_CHARS:
                raise UiError(f"o comentário passa de {MAX_BODY_CHARS} caracteres")
            fields["body"] = body
        if status is not None:
            if status not in EDITABLE_STATUSES:
                raise UiError(f"status inválido: {status}")
            fields["status"] = status
        self.store.update_finding(finding_id, **fields)
        return self.store.get_finding(finding_id)

    def publish(self, finding_id: int) -> dict:
        finding = self.store.get_finding(finding_id)
        if finding is None:
            raise UiError("finding não encontrado", 404)
        if finding["status"] == "posted":
            return finding
        if not self.store.claim_for_publish(finding_id):
            raise UiError("só dá para publicar finding aprovado", 409)
        try:
            review = self.store.get_review(finding["review_id"])
            kind, comment = self._post(finding, review)
        except Exception:
            self.store.update_finding(finding_id, status="approved")
            raise
        self.store.update_finding(finding_id, status="posted", posted_url=comment["html_url"],
                                  posted_at=to_iso(utc_now()))
        feedback.record(self.store.execute, comment["id"], kind, "ui", review["repo"], review["pr"],
                        review["head_sha"], finding["path"] if kind == "review" else None,
                        finding["line"] if kind == "review" else None, finding["severity"],
                        finding["source"], review["model"])
        return self.store.get_finding(finding_id)

    def _post(self, finding: dict, review: dict) -> tuple[str, dict]:
        if find_secrets([finding["body"]]):
            raise UiError("o texto parece conter um segredo, não vou publicar", 422)
        body = neutralize_mentions(finding["body"])
        repo, number = review["repo"], review["pr"]
        try:
            if finding["kind"] == "inline" and finding["diff_valid"]:
                payload = {"commit_id": review["head_sha"], "path": finding["path"],
                           "line": finding["line"], "side": "RIGHT", "body": body}
                if finding["start_line"]:
                    payload.update(start_line=finding["start_line"], start_side="RIGHT")
                try:
                    return "review", gh.post_review_comment(repo, number, payload)
                except gh.GhError as error:
                    if "HTTP 422" not in error.stderr:
                        raise
                    log.warning("ui: linha recusada pelo GitHub, publicando como comentário geral")
            location = f"`{finding['path']}:{finding['line']}` — " if finding["path"] else ""
            return "issue", gh.create_issue_comment(repo, number, f"{location}{shorten(body, MAX_BODY_CHARS)}")
        except gh.GhError as error:
            raise UiError(f"GitHub recusou: {error.stderr.strip()[:200]}", 502) from None
