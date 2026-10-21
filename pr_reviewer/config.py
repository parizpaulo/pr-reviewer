import tomllib
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.toml"


@dataclass(frozen=True)
class RepoConfig:
    name: str
    local_path: Path

    @property
    def slug(self) -> str:
        return self.name.replace("/", "-")


@dataclass(frozen=True)
class Limits:
    cooldown_minutes: int = 30
    daily_reviews: int = 10
    max_diff_lines: int = 1500
    max_budget_usd: float = 5.0
    claude_timeout_minutes: int = 25


@dataclass(frozen=True)
class ClaudeConfig:
    model: str = "opus"
    effort: str = "medium"
    binary: str = "claude"


@dataclass(frozen=True)
class Config:
    github_user: str
    trigger: str
    poll_interval_seconds: int
    allowlist: frozenset[str]
    repos: tuple[RepoConfig, ...]
    limits: Limits = field(default_factory=Limits)
    claude: ClaudeConfig = field(default_factory=ClaudeConfig)
    ignore_globs: tuple[str, ...] = ()
    data_dir: Path = PROJECT_ROOT / "data"

    def repo(self, name: str) -> RepoConfig | None:
        return next((repo for repo in self.repos if repo.name == name), None)


class ConfigError(ValueError):
    pass


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> Config:
    with path.open("rb") as file:
        raw = tomllib.load(file)
    return parse_config(raw)


def parse_config(raw: dict) -> Config:
    missing = [key for key in ("github_user", "trigger", "allowlist", "repos") if key not in raw]
    if missing:
        raise ConfigError(f"config sem as chaves: {', '.join(missing)}")

    repos = tuple(
        RepoConfig(name=repo["name"], local_path=Path(repo["local_path"]).expanduser())
        for repo in raw["repos"]
    )
    if not repos:
        raise ConfigError("config sem nenhum [[repos]]")

    allowlist = frozenset(login.lower() for login in raw["allowlist"])
    if not allowlist:
        raise ConfigError("allowlist vazia: ninguém conseguiria disparar review")

    data_dir = Path(raw["data_dir"]).expanduser() if "data_dir" in raw else PROJECT_ROOT / "data"

    return Config(
        github_user=raw["github_user"],
        trigger=raw["trigger"].strip(),
        poll_interval_seconds=int(raw.get("poll_interval_seconds", 90)),
        allowlist=allowlist,
        repos=repos,
        limits=Limits(**raw.get("limits", {})),
        claude=ClaudeConfig(**raw.get("claude", {})),
        ignore_globs=tuple(raw.get("ignore", {}).get("globs", ())),
        data_dir=data_dir,
    )
