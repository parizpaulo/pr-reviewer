import fnmatch
import logging
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from . import feedback
from .config import PROJECT_ROOT
from .state import to_iso, utc_now

log = logging.getLogger(__name__)

RULES_DIR = PROJECT_ROOT / "review-rules"
TEMPLATE_PATH = PROJECT_ROOT / "prompts" / "team_rules.md"
SEVERITIES = ("BLOQUEIA", "AJUSTA")
SKILL_PREFIX = "regra:"
MAX_TITLE_CHARS = 120
MAX_BODY_CHARS = 2000
MAX_REFERENCE_CHARS = 300
MAX_PATHS = 10
FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)
RULE_ID = re.compile(r"^[a-z0-9-]+$")

Query = Callable[..., list[dict]]


class InvalidRule(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    severity: str
    body: str
    repos: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    reference: str | None = None
    origin: str = "arquivo"
    active: bool = True

    def applies_to(self, repo: str, files: list[str]) -> bool:
        if not self.active:
            return False
        if self.repos and not any(repo in (name, f"greenn-company/{name}") or repo.split("/")[-1] == name
                                  for name in self.repos):
            return False
        return not self.paths or any(fnmatch.fnmatch(path, glob) for path in files for glob in self.paths)

    def as_dict(self) -> dict:
        return {**asdict(self), "repos": list(self.repos), "paths": list(self.paths)}


def _split(value: str | None) -> tuple[str, ...]:
    return tuple(item.strip() for item in (value or "").split(",") if item.strip())


def parse_file(path: Path) -> Rule:
    match = FRONT_MATTER.match(path.read_text())
    if not match:
        raise InvalidRule(f"{path.name}: falta o cabeçalho entre ---")
    meta = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    rule = Rule(
        id=path.stem, title=meta.get("title", ""), severity=meta.get("severity", "").upper(),
        body=match.group(2).strip(), repos=_split(meta.get("repos")), paths=_split(meta.get("paths")),
        reference=meta.get("reference") or None, origin="arquivo",
        active=meta.get("active", "true").lower() != "false",
    )
    validate(rule)
    return rule


def validate(rule: Rule, known_repos: tuple[str, ...] | None = None) -> None:
    if not RULE_ID.match(rule.id):
        raise InvalidRule(f"id inválido: {rule.id}")
    if not 3 <= len(rule.title) <= MAX_TITLE_CHARS:
        raise InvalidRule(f"o título precisa ter entre 3 e {MAX_TITLE_CHARS} caracteres")
    if rule.severity not in SEVERITIES:
        raise InvalidRule(f"severidade precisa ser {' ou '.join(SEVERITIES)}")
    if not 10 <= len(rule.body) <= MAX_BODY_CHARS:
        raise InvalidRule(f"o texto da regra precisa ter entre 10 e {MAX_BODY_CHARS} caracteres")
    if len(rule.paths) > MAX_PATHS or any(len(path) > 200 for path in rule.paths):
        raise InvalidRule(f"use no máximo {MAX_PATHS} caminhos curtos")
    if rule.reference and len(rule.reference) > MAX_REFERENCE_CHARS:
        raise InvalidRule("a referência está longa demais")
    if known_repos is not None:
        short = {name.split("/")[-1] for name in known_repos}
        unknown = [repo for repo in rule.repos if repo.split("/")[-1] not in short]
        if unknown:
            raise InvalidRule(f"repo não configurado: {', '.join(unknown)}")


def load_file_rules(directory: Path = RULES_DIR) -> list[Rule]:
    rules = []
    for path in sorted(directory.glob("*.md")):
        try:
            rules.append(parse_file(path))
        except (InvalidRule, OSError) as error:
            log.warning("regra ignorada: %s", error)
    return rules


def _from_row(row: dict) -> Rule:
    return Rule(id=f"ui-{row['id']}", title=row["title"], severity=row["severity"], body=row["body"],
                repos=_split(row["repos"]), paths=_split(row["paths"]), reference=row["reference"],
                origin="interface", active=bool(row["active"]))


def load_db_rules(query: Query) -> list[Rule]:
    return [_from_row(row) for row in query("SELECT * FROM review_rules ORDER BY id")]


def all_rules(query: Query, directory: Path = RULES_DIR) -> list[Rule]:
    return load_file_rules(directory) + load_db_rules(query)


def applicable(query: Query, repo: str, files: list[str], directory: Path = RULES_DIR) -> list[Rule]:
    try:
        rules = all_rules(query, directory)
    except Exception:
        log.exception("não consegui carregar as regras do time, seguindo sem elas")
        return []
    return [rule for rule in rules if rule.applies_to(repo, files)]


def render(rules: list[Rule]) -> str:
    if not rules:
        return ""
    blocks = []
    for rule in rules:
        lines = [f"### [{rule.id}] {rule.title} ({rule.severity})"]
        if rule.paths:
            lines.append(f"Vale para: {', '.join(rule.paths)}")
        if rule.reference:
            lines.append(f"Referência: {rule.reference}")
        lines += ["", rule.body]
        blocks.append("\n".join(lines))
    return TEMPLATE_PATH.read_text().replace("{rules}", "\n\n".join(blocks))


def skill_for(rule_id: str | None, source: str | None) -> str | None:
    return f"{SKILL_PREFIX}{rule_id}" if rule_id else source


def _fields(data: dict, known_repos: tuple[str, ...]) -> dict:
    fields = {
        "title": str(data.get("title") or "").strip(),
        "severity": str(data.get("severity") or "").upper(),
        "body": str(data.get("body") or "").strip(),
        "repos": ",".join(_split(",".join(data.get("repos") or []))),
        "paths": ",".join(_split(",".join(data.get("paths") or []))),
        "reference": str(data.get("reference") or "").strip() or None,
        "active": int(data.get("active", True) is not False),
    }
    validate(Rule(id="ui-0", title=fields["title"], severity=fields["severity"], body=fields["body"],
                  repos=_split(fields["repos"]), paths=_split(fields["paths"]), reference=fields["reference"]),
             known_repos)
    return fields


def create(query: Query, data: dict, known_repos: tuple[str, ...]) -> Rule:
    fields = _fields(data, known_repos)
    now = to_iso(utc_now())
    row = query(
        "INSERT INTO review_rules (title, severity, body, repos, paths, reference, active, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *",
        (*fields.values(), now, now),
    )[0]
    return _from_row(row)


def _db_id(rule_id: str) -> int:
    if not re.fullmatch(r"ui-\d+", rule_id):
        raise InvalidRule("só dá para mudar regras criadas pela interface")
    return int(rule_id[3:])


def update(query: Query, rule_id: str, data: dict, known_repos: tuple[str, ...]) -> Rule:
    rows = query("SELECT * FROM review_rules WHERE id = ?", (_db_id(rule_id),))
    if not rows:
        raise LookupError(rule_id)
    current = _from_row(rows[0]).as_dict()
    merged = {key: data[key] if key in data else current[key] for key in
              ("title", "severity", "body", "repos", "paths", "reference", "active")}
    fields = _fields(merged, known_repos)
    row = query(
        "UPDATE review_rules SET title = ?, severity = ?, body = ?, repos = ?, paths = ?, reference = ?, "
        "active = ?, updated_at = ? WHERE id = ? RETURNING *",
        (*fields.values(), to_iso(utc_now()), _db_id(rule_id)),
    )[0]
    return _from_row(row)


def delete(query: Query, rule_id: str) -> None:
    if not query("DELETE FROM review_rules WHERE id = ? RETURNING id", (_db_id(rule_id),)):
        raise LookupError(rule_id)


def stats(query: Query) -> dict[str, dict]:
    rows = query("SELECT * FROM posted_comments WHERE skill LIKE ?", (f"{SKILL_PREFIX}%",))
    result: dict[str, dict] = {}
    for row in rows:
        entry = result.setdefault(row["skill"][len(SKILL_PREFIX):],
                                  {"posted": 0, "useful": 0, "rejected": 0, "ignored": 0})
        entry["posted"] += 1
        outcome = feedback.outcome(row)
        if outcome in entry:
            entry[outcome] += 1
    for entry in result.values():
        judged = entry["useful"] + entry["rejected"] + entry["ignored"]
        entry["precision"] = round(entry["useful"] / judged, 3) if judged else None
    return result
