from dataclasses import dataclass

from .config import Config, Tier
from .rules import is_ignored


@dataclass(frozen=True)
class TierChoice:
    tier: Tier
    lines: int
    files: int
    reasons: tuple[str, ...]


def select_tier(config: Config, repo: str, changes: dict[str, int]) -> TierChoice:
    lines = sum(changes.values())
    files = len(changes)
    index = next(i for i, tier in enumerate(config.tiers) if tier.fits(lines, files))
    reasons = [f"{lines} linhas em {files} arquivos"]

    selection = config.selection
    risky = sorted(path for path in changes if is_ignored(path, selection.risk_globs))
    if risky and selection.risk_tier:
        index = max(index, config.tier_index(selection.risk_tier))
        reasons.append(f"arquivo de risco: {', '.join(risky[:3])}")

    if repo in selection.pci_repos and selection.pci_min_tier:
        index = max(index, config.tier_index(selection.pci_min_tier))
        reasons.append("repo PCI")

    return TierChoice(config.tiers[index], lines, files, tuple(reasons))
