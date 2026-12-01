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
    daily_budget_usd: float | None = None
    max_diff_lines: int = 5000
    claude_timeout_minutes: int = 25


@dataclass(frozen=True)
class ClaudeConfig:
    binary: str = "claude"


@dataclass(frozen=True)
class Tier:
    name: str
    model: str
    effort: str
    max_budget_usd: float
    max_lines: int | None = None
    max_files: int | None = None

    def fits(self, lines: int, files: int) -> bool:
        return ((self.max_lines is None or lines <= self.max_lines)
                and (self.max_files is None or files <= self.max_files))


@dataclass(frozen=True)
class Selection:
    risk_globs: tuple[str, ...] = ()
    risk_tier: str | None = None
    pci_repos: frozenset[str] = frozenset()
    pci_min_tier: str | None = None


@dataclass(frozen=True)
class Config:
    github_user: str
    trigger: str
    poll_interval_seconds: int
    allowlist: frozenset[str]
    repos: tuple[RepoConfig, ...]
    tiers: tuple[Tier, ...]
    limits: Limits = field(default_factory=Limits)
    claude: ClaudeConfig = field(default_factory=ClaudeConfig)
    selection: Selection = field(default_factory=Selection)
    ignore_globs: tuple[str, ...] = ()
    data_dir: Path = PROJECT_ROOT / "data"
    relays: dict[str, str] = field(default_factory=dict)
    resolve_commands: frozenset[str] = frozenset()
    auto_approve: bool = False

    def repo(self, name: str) -> RepoConfig | None:
        return next((repo for repo in self.repos if repo.name == name), None)

    def tier_index(self, name: str) -> int:
        return next(index for index, tier in enumerate(self.tiers) if tier.name == name)


class ConfigError(ValueError):
    pass


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> Config:
    with path.open("rb") as file:
        raw = tomllib.load(file)
    return parse_config(raw)


def parse_config(raw: dict) -> Config:
    missing = [key for key in ("github_user", "trigger", "allowlist", "repos", "tiers")
               if key not in raw]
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

    tiers = tuple(Tier(**tier) for tier in raw["tiers"])
    if not tiers or tiers[-1].max_lines is not None or tiers[-1].max_files is not None:
        raise ConfigError("o último [[tiers]] não pode ter max_lines/max_files: ele pega o resto")
    selection_raw = raw.get("selection", {})
    selection = Selection(
        risk_globs=tuple(selection_raw.get("risk_globs", ())),
        risk_tier=selection_raw.get("risk_tier"),
        pci_repos=frozenset(selection_raw.get("pci_repos", ())),
        pci_min_tier=selection_raw.get("pci_min_tier"),
    )
    tier_names = {tier.name for tier in tiers}
    for name in (selection.risk_tier, selection.pci_min_tier):
        if name is not None and name not in tier_names:
            raise ConfigError(f"[selection] aponta para tier inexistente: {name}")

    relays = {command.strip().lower(): reply.strip() for command, reply in raw.get("relays", {}).items()}
    if raw["trigger"].strip().lower() in relays:
        raise ConfigError("[relays] não pode repetir o trigger do review")
    if any(not command or not reply for command, reply in relays.items()):
        raise ConfigError("[relays] com comando ou resposta vazia")
    resolve_commands = frozenset(" ".join(command.split()).lower()
                                 for command in raw.get("resolve_commands", ()))
    if "" in resolve_commands:
        raise ConfigError("resolve_commands com comando vazio")

    return Config(
        github_user=raw["github_user"],
        trigger=raw["trigger"].strip(),
        poll_interval_seconds=int(raw.get("poll_interval_seconds", 90)),
        allowlist=allowlist,
        repos=repos,
        tiers=tiers,
        limits=Limits(**raw.get("limits", {})),
        claude=ClaudeConfig(**raw.get("claude", {})),
        selection=selection,
        ignore_globs=tuple(raw.get("ignore", {}).get("globs", ())),
        data_dir=data_dir,
        relays=relays,
        resolve_commands=resolve_commands,
        auto_approve=bool(raw.get("auto_approve", False)),
    )
