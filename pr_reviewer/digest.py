import json
import logging
import shutil
import subprocess
from datetime import date, datetime, timedelta

from .config import PROJECT_ROOT, Config
from .state import to_iso, utc_now
from .ui import insights

log = logging.getLogger(__name__)

SEND_HOUR = 8
ICON = PROJECT_ROOT / "web" / "icons" / "investigating.png"
UI_URL = "http://127.0.0.1:8787/#usage"


def previous_week(today: date) -> tuple[date, date]:
    monday = today - timedelta(days=today.weekday() + 7)
    return monday, monday + timedelta(days=6)


def week_key(monday: date) -> str:
    year, week, _ = monday.isocalendar()
    return f"{year}-W{week:02d}"


def _money(value: float) -> str:
    return f"US$ {value:.2f}"


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{round(value * 100)}%"


def _delta(current: float, previous: float) -> str:
    if not previous:
        return "sem semana anterior para comparar" if not current else "primeira semana com uso"
    change = (current - previous) / previous
    arrow = "mais" if change >= 0 else "menos"
    return f"{abs(round(change * 100))}% {arrow} que a semana anterior"


def build(store, github_user: str, monday: date, sunday: date) -> tuple[str, dict]:
    start, end = monday.isoformat(), sunday.isoformat()
    usage = insights.usage(store, github_user, start, end)
    previous = insights.usage(store, github_user, (monday - timedelta(days=7)).isoformat(),
                              (sunday - timedelta(days=7)).isoformat())
    quality = insights.quality(store, start, end)
    totals, before, hits = usage["totals"], previous["totals"], quality["totals"]

    lines = [
        f"# Resumo da semana {monday.strftime('%d/%m')} a {sunday.strftime('%d/%m')}",
        "",
        f"- **{totals['reviews']} reviews** em {totals['prs']} PRs ({totals['auto']} automáticos, "
        f"{totals['ui']} pela interface), {_delta(totals['reviews'], before['reviews'])}.",
        f"- **Custo:** {_money(totals['cost_usd'])}, {_delta(totals['cost_usd'], before['cost_usd'])}.",
        f"- **Tokens:** {totals['tokens']:,}".replace(",", ".") + ".",
        f"- **Comentários publicados:** {hits['posted']}; corrigidos ou acatados {hits['useful']}, "
        f"contestados {hits['rejected']}, ignorados {hits['ignored']}, aguardando {hits['pending']}. "
        f"Taxa de acerto {_percent(hits['precision'])}.",
    ]
    curation = quality["curation"]
    if curation["total"]:
        lines.append(f"- **Curadoria na interface:** {curation['discarded']} de "
                     f"{curation['discarded'] + curation['posted']} findings decididos descartados "
                     f"({_percent(curation['discard_rate'])}); {curation['pending']} ainda pendentes.")
    for title, items in (("Quem mais pediu review", usage["requesters"]), ("Projetos mais revisados", usage["repos"])):
        if items:
            lines += ["", f"## {title}", ""]
            lines += [f"- {item['name']}: {item['reviews']} reviews, {_money(item['cost_usd'])}" for item in items[:3]]
    if quality["by_skill"]:
        lines += ["", "## Acerto por skill", ""]
        lines += [f"- {item['name']}: {item['useful']} úteis de {item['posted']} ({_percent(item['precision'])} de acerto)"
                  for item in quality["by_skill"]]
    summary = {
        "reviews": totals["reviews"], "cost_usd": totals["cost_usd"], "tokens": totals["tokens"],
        "posted": hits["posted"], "useful": hits["useful"], "precision": hits["precision"],
    }
    return "\n".join(lines) + "\n", summary


def save(state, monday: date, sunday: date, markdown: str, summary: dict) -> None:
    state.execute(
        "INSERT OR REPLACE INTO digests (week, period_start, period_end, created_at, markdown, summary) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (week_key(monday), monday.isoformat(), sunday.isoformat(), to_iso(utc_now()), markdown,
         json.dumps(summary)),
    )


def notify(monday: date, summary: dict) -> None:
    if not shutil.which("notify-send"):
        return
    text = (f"{summary['reviews']} reviews, {_money(summary['cost_usd'])}, "
            f"acerto {_percent(summary['precision'])}. Abra {UI_URL}")
    subprocess.run(["notify-send", "-a", "pr-reviewer", "-i", str(ICON),
                    f"pr-reviewer: resumo da semana de {monday.strftime('%d/%m')}", text],
                   capture_output=True, timeout=10)


def generate_if_due(state, config: Config, now: datetime | None = None, send: bool = True) -> str | None:
    now = now or datetime.now().astimezone()
    if now.weekday() == 0 and now.hour < SEND_HOUR:
        return None
    monday, sunday = previous_week(now.date())
    key = week_key(monday)
    if state.query("SELECT 1 FROM digests WHERE week = ?", (key,)):
        return None
    markdown, summary = build(state, config.github_user, monday, sunday)
    save(state, monday, sunday, markdown, summary)
    log.info("resumo semanal %s gerado", key)
    if send:
        notify(monday, summary)
    return key
