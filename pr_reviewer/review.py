import re
from dataclasses import dataclass, field

from . import messages, team_rules
from .diff import FileDiff
from .rules import is_ignored
from .security import find_secrets, neutralize_mentions

MAX_TEXT_CHARS = 400
MAX_INLINE_COMMENTS = 25
SUGGESTION_BLOCK = re.compile(r"```suggestion\b.*?```", re.DOTALL)
SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


@dataclass
class ReviewPlan:
    payload: dict
    inline: int = 0
    moved_to_body: int = 0
    dropped: list[str] = field(default_factory=list)
    inline_meta: list[dict] = field(default_factory=list)

    @property
    def is_clean(self) -> bool:
        return not self.payload["comments"] and self.payload["body"] == messages.ALL_GOOD


def general_body(item: str | dict) -> str:
    return (item.get("body") if isinstance(item, dict) else item) or ""


def split_suggestion(body: str) -> tuple[str, str]:
    match = SUGGESTION_BLOCK.search(body)
    if not match:
        return body.strip(), ""
    text = (body[:match.start()] + body[match.end():]).strip()
    return text, match.group(0)


class UnsafeReview(RuntimeError):
    def __init__(self, kinds: list[str]):
        super().__init__(f"possível segredo na saída do claude: {', '.join(kinds)}")
        self.kinds = kinds


def shorten(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sentence_ends = [match.end() for match in SENTENCE_END.finditer(cut)]
    if sentence_ends:
        return cut[:sentence_ends[-1]]
    return cut.rstrip() + "…"


def build_review(output: dict, diffs: dict[str, FileDiff], head_sha: str,
                 ignore_globs: tuple[str, ...]) -> ReviewPlan:
    plan = ReviewPlan(payload={})
    general = [general_body(item).strip() for item in output.get("general", [])]
    texts = [*general, *(comment["body"] for comment in output.get("comments", []))]
    secrets = find_secrets(texts)
    if secrets:
        raise UnsafeReview(secrets)

    inline_comments = []
    body_items = [neutralize_mentions(shorten(item)) for item in general if item]

    for comment in output.get("comments", []):
        path = comment["path"]
        line = comment["line"]
        start_line = comment.get("start_line")
        text, suggestion = split_suggestion(comment["body"])
        text = neutralize_mentions(shorten(text))

        if is_ignored(path, ignore_globs):
            plan.dropped.append(f"{path}:{line} (arquivo ignorado)")
            continue

        file_diff = diffs.get(path)
        if not text and not suggestion:
            plan.dropped.append(f"{path}:{line} (corpo vazio)")
            continue

        if file_diff is None or not file_diff.has_line(line):
            if text:
                body_items.append(f"`{path}:{line}` — {text}")
                plan.moved_to_body += 1
            else:
                plan.dropped.append(f"{path}:{line} (sugestão fora do diff)")
            continue

        is_multiline = start_line is not None and start_line != line
        if is_multiline and not file_diff.same_hunk(start_line, line):
            is_multiline = False
            suggestion = ""

        body = "\n\n".join(part for part in (text, suggestion) if part)
        if not body:
            plan.dropped.append(f"{path}:{line} (sugestão inválida sem texto)")
            continue

        if len(inline_comments) >= MAX_INLINE_COMMENTS:
            if text:
                body_items.append(f"`{path}:{line}` — {text}")
                plan.moved_to_body += 1
            continue

        inline = {"path": path, "line": line, "side": "RIGHT", "body": body}
        if is_multiline:
            inline.update(start_line=start_line, start_side="RIGHT")
        inline_comments.append(inline)
        plan.inline_meta.append({"path": path, "line": line, "severity": comment.get("severity"),
                                 "skill": team_rules.skill_for(comment.get("rule"), comment.get("source"))})

    plan.inline = len(inline_comments)
    if inline_comments or body_items:
        review_body = "\n".join([messages.review_header(head_sha), *(f"- {item}" for item in body_items)])
    else:
        review_body = messages.ALL_GOOD

    plan.payload = {
        "commit_id": head_sha,
        "event": "COMMENT",
        "body": review_body,
        "comments": inline_comments,
    }
    return plan


def body_only_payload(plan: ReviewPlan) -> dict:
    payload = plan.payload
    lines = [payload["body"]]
    for comment in payload["comments"]:
        text, _ = split_suggestion(comment["body"])
        lines.append(f"- `{comment['path']}:{comment['line']}` — {text or 'ver sugestão no código'}")
    return {"commit_id": payload["commit_id"], "event": "COMMENT", "body": "\n".join(lines)}
