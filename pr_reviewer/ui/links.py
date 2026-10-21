import hashlib
import re
from dataclasses import dataclass

PULL_LINK = re.compile(r"^https?://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)(?:[/?#].*)?$")


class InvalidPullLink(ValueError):
    pass


@dataclass(frozen=True)
class PullRef:
    repo: str
    number: int

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repo}/pull/{self.number}"


def parse_pull_link(link: str) -> PullRef:
    match = PULL_LINK.match(link.strip())
    if not match:
        raise InvalidPullLink("link precisa ser https://github.com/<org>/<repo>/pull/<número>")
    owner, name, number = match.groups()
    return PullRef(f"{owner}/{name}", int(number))


def diff_url(pull: PullRef, path: str | None, line: int | None,
             start_line: int | None = None) -> str:
    files_url = f"{pull.url}/files"
    if not path:
        return files_url
    anchor = f"diff-{hashlib.sha256(path.encode()).hexdigest()}"
    if line is None:
        return f"{files_url}#{anchor}"
    if start_line and start_line != line:
        return f"{files_url}#{anchor}R{start_line}-R{line}"
    return f"{files_url}#{anchor}R{line}"
