from pr_reviewer.config import parse_config


def make_config(**overrides):
    raw = {
        "github_user": "parizpaulo",
        "trigger": "@parizpaulo review",
        "allowlist": ["Dev1", "parizpaulo"],
        "repos": [{"name": "org/repo", "local_path": "/tmp/repo"}],
        "limits": {"cooldown_minutes": 30, "daily_reviews": 2, "max_diff_lines": 100},
        "ignore": {"globs": ["*.lock", "dist/*", "*.min.js", "*.png"]},
    }
    raw.update(overrides)
    return parse_config(raw)


def make_comment(comment_id=1, body="@parizpaulo review", login="dev1", pr=10,
                 updated_at="2026-10-21T12:00:00Z", kind="pull"):
    return {
        "id": comment_id,
        "body": body,
        "user": {"login": login},
        "html_url": f"https://github.com/org/repo/{kind}/{pr}#issuecomment-{comment_id}",
        "updated_at": updated_at,
    }
