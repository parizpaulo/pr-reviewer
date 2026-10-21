import re

SECRET_PATTERNS = {
    "github_token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    "anthropic_key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "aws_access_key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "slack_token": re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "credential_field": re.compile(
        r"(?i)\b(?:oauth_token|access_?token|refresh_?token|client_secret|aws_secret_access_key"
        r")\b\s*[:=]\s*[\"']?[A-Za-z0-9_\-./+]{12,}"),
}
MENTION = re.compile(r"(?<![\w`])@(?=[A-Za-z0-9-])")


def find_secrets(texts: list[str]) -> list[str]:
    return sorted({name for text in texts for name, pattern in SECRET_PATTERNS.items()
                   if pattern.search(text)})


def neutralize_mentions(text: str) -> str:
    return MENTION.sub("@​", text)
