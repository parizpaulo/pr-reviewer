import json
import subprocess
from typing import Any


class GhError(RuntimeError):
    def __init__(self, args: list[str], returncode: int, stderr: str):
        super().__init__(f"gh {' '.join(args)} falhou ({returncode}): {stderr.strip()}")
        self.returncode = returncode
        self.stderr = stderr


def _run(args: list[str], stdin: str | None = None) -> str:
    try:
        result = subprocess.run(
            ["gh", *args], input=stdin, capture_output=True, text=True, timeout=120
        )
    except subprocess.TimeoutExpired:
        raise GhError(args, -1, "timeout de 120s") from None
    if result.returncode != 0:
        raise GhError(args, result.returncode, result.stderr)
    return result.stdout


def api(path: str, method: str = "GET", fields: dict[str, Any] | None = None,
        body: dict | None = None) -> Any:
    args = ["api", "-X", method, path]
    for key, value in (fields or {}).items():
        args += ["-f", f"{key}={value}"]
    stdin = None
    if body is not None:
        args += ["--input", "-"]
        stdin = json.dumps(body)
    output = _run(args, stdin)
    try:
        return json.loads(output) if output.strip() else None
    except json.JSONDecodeError:
        raise GhError(args, 0, "resposta não é JSON") from None


def api_paginated(path: str, fields: dict[str, Any] | None = None) -> list:
    args = ["api", "-X", "GET", path, "--paginate", "--slurp"]
    for key, value in (fields or {}).items():
        args += ["-f", f"{key}={value}"]
    try:
        pages = json.loads(_run(args))
    except json.JSONDecodeError:
        raise GhError(args, 0, "resposta não é JSON") from None
    return [item for page in pages for item in page]


def list_issue_comments(repo: str, since: str) -> list[dict]:
    return api_paginated(
        f"repos/{repo}/issues/comments",
        {"since": since, "sort": "updated", "direction": "asc", "per_page": 100},
    )


def list_repo_review_comments(repo: str, since: str) -> list[dict]:
    return api_paginated(
        f"repos/{repo}/pulls/comments",
        {"since": since, "sort": "updated", "direction": "asc", "per_page": 100},
    )


def get_pull(repo: str, number: int) -> dict:
    return api(f"repos/{repo}/pulls/{number}")


def list_pull_files(repo: str, number: int) -> list[dict]:
    return api_paginated(f"repos/{repo}/pulls/{number}/files", {"per_page": 100})


def list_review_comments(repo: str, number: int) -> list[dict]:
    return api_paginated(f"repos/{repo}/pulls/{number}/comments", {"per_page": 100})


def list_reviews(repo: str, number: int) -> list[dict]:
    return api_paginated(f"repos/{repo}/pulls/{number}/reviews", {"per_page": 100})


def graphql(query: str, variables: dict) -> dict:
    args = ["api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        flag = "-F" if isinstance(value, int) else "-f"
        args += [flag, f"{key}={value}"]
    output = _run(args)
    try:
        return json.loads(output)
    except json.JSONDecodeError:
        raise GhError(args, 0, "resposta não é JSON") from None


def list_comments_of_review(repo: str, number: int, review_id: int) -> list[dict]:
    return [comment for comment in list_review_comments(repo, number)
            if comment.get("pull_request_review_id") == review_id]


def add_reaction(repo: str, comment_id: int, content: str) -> int:
    reaction = api(
        f"repos/{repo}/issues/comments/{comment_id}/reactions", "POST", {"content": content}
    )
    return reaction["id"]


def remove_reaction(repo: str, comment_id: int, reaction_id: int) -> None:
    api(f"repos/{repo}/issues/comments/{comment_id}/reactions/{reaction_id}", "DELETE")


def create_issue_comment(repo: str, number: int, body: str) -> dict:
    return api(f"repos/{repo}/issues/{number}/comments", "POST", body={"body": body})


def post_issue_comment(repo: str, number: int, body: str) -> int:
    return create_issue_comment(repo, number, body)["id"]


def post_review_comment(repo: str, number: int, payload: dict) -> dict:
    return api(f"repos/{repo}/pulls/{number}/comments", "POST", body=payload)


def post_review(repo: str, number: int, payload: dict) -> int:
    return api(f"repos/{repo}/pulls/{number}/reviews", "POST", body=payload)["id"]


REVIEW_THREADS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { id isResolved comments(first: 1) { nodes { databaseId author { login } } } }
      }
    }
  }
}
"""
RESOLVE_THREAD_MUTATION = """
mutation($threadId: ID!) {
  resolveReviewThread(input: {threadId: $threadId}) { thread { isResolved } }
}
"""


def find_review_thread(repo: str, number: int, root_comment_id: int) -> dict | None:
    owner, name = repo.split("/", 1)
    after = None
    while True:
        variables = {"owner": owner, "name": name, "number": number}
        if after:
            variables["after"] = after
        threads = graphql(REVIEW_THREADS_QUERY, variables)["data"]["repository"]["pullRequest"]["reviewThreads"]
        for node in threads["nodes"]:
            first = (node["comments"]["nodes"] or [{}])[0]
            if first.get("databaseId") == root_comment_id:
                return {"id": node["id"], "is_resolved": node["isResolved"],
                        "root_author": (first.get("author") or {}).get("login") or ""}
        if not threads["pageInfo"]["hasNextPage"]:
            return None
        after = threads["pageInfo"]["endCursor"]


def has_open_threads_by(repo: str, number: int, login: str) -> bool:
    owner, name = repo.split("/", 1)
    login = login.lower()
    after = None
    while True:
        variables = {"owner": owner, "name": name, "number": number}
        if after:
            variables["after"] = after
        threads = graphql(REVIEW_THREADS_QUERY, variables)["data"]["repository"]["pullRequest"]["reviewThreads"]
        for node in threads["nodes"]:
            first = (node["comments"]["nodes"] or [{}])[0]
            root_author = ((first.get("author") or {}).get("login") or "").lower()
            if not node["isResolved"] and root_author == login:
                return True
        if not threads["pageInfo"]["hasNextPage"]:
            return False
        after = threads["pageInfo"]["endCursor"]


def resolve_review_thread(thread_id: str) -> None:
    graphql(RESOLVE_THREAD_MUTATION, {"threadId": thread_id})
