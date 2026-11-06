import * as fx from "./fx.js";

const PRESETS = [
  { value: "today", label: "Hoje", days: 1 },
  { value: "7", label: "7 dias", days: 7 },
  { value: "30", label: "30 dias", days: 30 },
  { value: "90", label: "90 dias", days: 90 },
  { value: "custom", label: "Período" },
];
const SOURCES = [
  { value: "all", label: "Todos" },
  { value: "auto", label: "Automático" },
  { value: "ui", label: "Interface" },
];
const GITHUB_URL = /^https:\/\/github\.com\//;
const compact = new Intl.NumberFormat("pt-BR", { notation: "compact", maximumFractionDigits: 1 });
const whole = new Intl.NumberFormat("pt-BR");
const dateTime = new Intl.DateTimeFormat("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

export function formatTokens(value) {
  return value === null || value === undefined ? "—" : compact.format(value);
}

const TOKENS_EXPLAINED = "Soma de todas as chamadas do review. A cada passo o contexto inteiro é reenviado, então a maior parte é releitura do cache, que custa cerca de 10% da entrada normal.";

export function tokenBreakdown(row) {
  if (row.input_tokens === null || row.input_tokens === undefined) return "Tokens não registrados para este review";
  const fresh = (row.input_tokens || 0) + (row.output_tokens || 0) + (row.cache_write_tokens || 0);
  return [
    `Novos: ${whole.format(fresh)}`,
    `Relidos do cache: ${whole.format(row.cache_read_tokens || 0)}`,
    "",
    `Entrada: ${whole.format(row.input_tokens || 0)}`,
    `Saída: ${whole.format(row.output_tokens || 0)}`,
    `Cache lido: ${whole.format(row.cache_read_tokens || 0)}`,
    `Cache gravado: ${whole.format(row.cache_write_tokens || 0)}`,
  ].join("\n");
}

function isoDay(date) {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
}

function presetRange(preset) {
  const option = PRESETS.find((item) => item.value === preset);
  const end = new Date();
  const start = new Date();
  start.setDate(end.getDate() - (option.days - 1));
  return { from: isoDay(start), to: isoDay(end) };
}

const SEVERITY_LABELS = { BLOQUEIA: "Bloqueia", AJUSTA: "Ajusta", "PRE-EXISTENTE": "Pré-existente" };
export const OUTCOMES = {
  useful: { label: "Acerto", tone: "useful" },
  rejected: { label: "Contestado", tone: "rejected" },
  ignored: { label: "Ignorado", tone: "ignored" },
  pending: { label: "Aguardando", tone: "none" },
};
const VERDICTS = { accepted: "dev acatou", contested: "dev contestou", neutral: "dev respondeu" };
const percent = (value) => (value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`);

export function createInsights({ api, h, renderSegmented, toast, openReview, openAutoReview, money, renderMarkdown }) {
  const pages = {
    history: { preset: "7", from: null, to: null, source: "all" },
    usage: { preset: "30", from: null, to: null },
    quality: { preset: "30", from: null, to: null },
  };

  function range(page) {
    const config = pages[page];
    if (config.preset !== "custom") return presetRange(config.preset);
    return { from: config.from, to: config.to };
  }

  function renderPeriod(page, onChange) {
    const config = pages[page];
    const container = document.getElementById(`${page}-period`);
    const segmented = container.querySelector(".segmented") || h("div", { class: "segmented segmented-inline", role: "radiogroup", "aria-label": "Período" });
    const dates = container.querySelector(".period-dates") || h("div", { class: "period-dates" });
    if (!segmented.id) segmented.id = `${page}-presets`;
    if (!container.contains(segmented)) container.replaceChildren(segmented, dates);
    renderSegmented(segmented.id, PRESETS, config.preset, null, (value) => {
      config.preset = value;
      if (value === "custom" && !config.from) Object.assign(config, presetRange("30"));
      renderPeriod(page, onChange);
      onChange();
    });
    dates.hidden = config.preset !== "custom";
    if (!dates.hidden) {
      const today = isoDay(new Date());
      const from = h("input", { type: "date", class: "date-input", value: config.from, max: today, "aria-label": "De" });
      const to = h("input", { type: "date", class: "date-input", value: config.to, max: today, "aria-label": "Até" });
      const apply = () => {
        config.from = from.value;
        config.to = to.value;
        if (config.from && config.to) onChange();
      };
      from.addEventListener("change", apply);
      to.addEventListener("change", apply);
      dates.replaceChildren(from, h("span", { class: "period-sep" }, "até"), to);
    }
  }

  function stat(label, value, title, sub) {
    return h("div", { class: "stat", title }, h("span", { class: "stat-label" }, label), h("span", { class: "stat-value" }, value),
      sub ? h("span", { class: "stat-sub" }, sub) : null);
  }

  function tokenStat(total, cached) {
    if (!total) return stat("Tokens processados", "—", "Nenhum review do período tem tokens registrados");
    return stat("Tokens processados", formatTokens(total), `${whole.format(total)} tokens. ${TOKENS_EXPLAINED}`,
      `${formatTokens(total - cached)} novos, ${formatTokens(cached)} relidos do cache`);
  }

  function query(page, extra = {}) {
    const params = new URLSearchParams({ ...range(page), ...extra });
    return params.toString();
  }

  async function loadHistoryPage() {
    const config = pages.history;
    renderPeriod("history", loadHistoryPage);
    renderSegmented("history-source", SOURCES, config.source, null, (value) => { config.source = value; loadHistoryPage(); });
    let rows;
    try {
      rows = await api("GET", `/api/history?${query("history", { source: config.source })}`);
    } catch (error) {
      toast(error.message, "error");
      return;
    }
    const tokens = rows.some((row) => row.tokens !== null) ? rows.reduce((sum, row) => sum + (row.tokens || 0), 0) : null;
    const cost = rows.reduce((sum, row) => sum + (row.cost_usd || 0), 0);
    document.getElementById("history-stats").replaceChildren(
      stat("Reviews", whole.format(rows.length)),
      stat("PRs", whole.format(new Set(rows.map((row) => `${row.repo}#${row.pr}`)).size)),
      tokenStat(tokens, rows.reduce((sum, row) => sum + (row.cache_read_tokens || 0), 0)),
      stat("Custo", money(cost)),
    );
    const body = document.getElementById("history-rows");
    if (!rows.length) {
      body.replaceChildren(h("tr", {}, h("td", { colspan: 8, class: "table-empty" }, "Nenhum review nesse período. Troque o período ou a origem.")));
      return;
    }
    body.replaceChildren(...rows.map((row) => {
      const prUrl = `https://github.com/${row.repo}/pull/${row.pr}`;
      const prCell = h("td", { class: "pr-td" }, h("div", { class: "pr-cell" },
        h("a", { class: "pr-link", href: GITHUB_URL.test(prUrl) ? prUrl : "#", target: "_blank", rel: "noreferrer" },
          h("span", { class: "mono" }, `${row.repo.split("/")[1]}#${row.pr}`)),
        h("span", { class: "pr-title", title: row.title || null }, row.title || "")));
      const sourceBadge = h("span", { class: "source-badge", "data-source": row.source }, row.source === "auto" ? "Automático" : "Interface");
      const tr = h("tr", {},
        h("td", { class: "mono when" }, row.at ? dateTime.format(new Date(row.at)) : "—"),
        prCell,
        h("td", {}, sourceBadge),
        h("td", {}, row.requester || "—"),
        h("td", { class: "muted" }, row.model ? `${row.model}${row.effort ? ` / ${row.effort}` : ""}` : "—"),
        h("td", { class: "num", title: row.source === "ui" ? `${row.comments} de ${row.findings} findings publicados` : null },
          row.source === "ui" ? `${row.comments}/${row.findings}` : String(row.comments ?? "—")),
        h("td", { class: "num", title: tokenBreakdown(row) }, formatTokens(row.tokens)),
        h("td", { class: "num" }, money(row.cost_usd)));
      const open = row.source === "ui" ? row.ui_id && (() => openReview(row.ui_id)) : row.auto_id && (() => openAutoReview(row.auto_id));
      if (open) {
        tr.classList.add("is-clickable");
        tr.title = row.source === "ui" ? "Abrir os findings deste review" : "Ver os comentários deste review";
        tr.addEventListener("click", (event) => { if (!event.target.closest("a")) open(); });
      }
      return tr;
    }));
  }

  function rankingList(id, items, detail, extra = () => null) {
    const list = document.getElementById(id);
    if (!items.length) {
      list.replaceChildren(h("li", { class: "ranking-empty" }, "Ninguém nesse período."));
      return;
    }
    const max = Math.max(...items.map((item) => item.reviews));
    const rows = items.slice(0, 10).map((item, index) => {
      const bar = h("span", { class: "ranking-bar" });
      bar.style.width = `${Math.max(4, (item.reviews / max) * 100)}%`;
      return h("li", { class: "ranking-row", title: detail(item) },
        h("span", { class: "ranking-pos mono" }, String(index + 1)),
        h("span", { class: "ranking-body" },
          h("span", { class: "ranking-name" }, item.name),
          h("span", { class: "ranking-track" }, bar),
          h("span", { class: "ranking-sub" },
            item.auto ? h("span", { class: "chip" }, `${item.auto} automático`) : null,
            item.ui ? h("span", { class: "chip" }, `${item.ui} interface`) : null,
            item.tokens ? h("span", { class: "chip mono" }, `${formatTokens(item.tokens)} tokens`) : null,
            extra(item))),
        h("span", { class: "ranking-count mono" }, whole.format(item.reviews)));
    });
    list.replaceChildren(...rows);
    fx.dealIn(rows);
  }

  async function loadUsagePage() {
    renderPeriod("usage", loadUsagePage);
    let report;
    try {
      report = await api("GET", `/api/usage?${query("usage")}`);
    } catch (error) {
      toast(error.message, "error");
      return;
    }
    const { totals } = report;
    document.getElementById("usage-stats").replaceChildren(
      stat("Reviews", whole.format(totals.reviews), `${totals.auto} automáticos, ${totals.ui} pela interface`),
      stat("PRs", whole.format(totals.prs)),
      stat("Devs pedindo", whole.format(report.requesters.length)),
      stat("Projetos", whole.format(report.repos.length)),
      tokenStat(totals.tokens, totals.cache_read_tokens),
      stat("Custo", money(totals.cost_usd)),
    );
    const detail = (item) => `${item.reviews} reviews em ${item.prs} PRs, ${whole.format(item.tokens)} tokens, ${money(item.cost_usd)}`;
    rankingList("rank-requesters", report.requesters, detail);
    rankingList("rank-repos", report.repos.map((item) => ({ ...item, name: item.name.split("/")[1] || item.name })), detail);
    loadDigests();
    rankingList("rank-models", report.models, detail,
      (item) => h("span", { class: "chip mono", title: "Custo médio por review" }, `${money(item.cost_usd / item.reviews)} por review`));
  }

  function qualityTable(title, items) {
    return h("section", { class: "ranking" },
      h("h2", {}, title),
      items.length
        ? h("table", { class: "mini-table" },
          h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", { class: "num" }, "Total"),
            h("th", { class: "num" }, "Acertos"), h("th", { class: "num" }, "Contest."), h("th", { class: "num" }, "Ignor."), h("th", { class: "num" }, "Taxa"))),
          h("tbody", {}, items.map((item) => h("tr", {},
            h("td", {}, SEVERITY_LABELS[item.name] || item.name),
            h("td", { class: "num" }, item.posted),
            h("td", { class: "num" }, item.useful),
            h("td", { class: "num" }, item.rejected),
            h("td", { class: "num" }, item.ignored),
            h("td", { class: "num", title: `${item.pending} aguardando` }, percent(item.precision))))))
        : h("p", { class: "ranking-empty" }, "Nenhum comentário publicado nesse período."));
  }

  function curationTable(title, items) {
    return h("section", { class: "ranking" },
      h("h2", {}, title),
      items.length
        ? h("table", { class: "mini-table" },
          h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", { class: "num" }, "Publicados"),
            h("th", { class: "num" }, "Descartados"), h("th", { class: "num" }, "Pendentes"), h("th", { class: "num" }, "Descarte"))),
          h("tbody", {}, items.map((item) => h("tr", {},
            h("td", {}, SEVERITY_LABELS[item.name] || item.name),
            h("td", { class: "num" }, item.posted),
            h("td", { class: "num" }, item.discarded),
            h("td", { class: "num" }, item.pending),
            h("td", { class: "num" }, percent(item.discard_rate))))))
        : h("p", { class: "ranking-empty" }, "Nenhum finding gerado nesse período."));
  }

  const TREND_FLAGS = { subiu: { label: "subiu", tone: "rejected" }, sumiu: { label: "sumiu", tone: "ignored" } };

  function weekLabel(week) {
    return `${week.slice(8)}/${week.slice(5, 7)}`;
  }

  function trendTable(trends) {
    if (!trends.skills.length) {
      return h("p", { class: "ranking-empty" }, "Nenhum comentário publicado nas últimas semanas.");
    }
    return h("table", { class: "mini-table trend-table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Skill"),
        ...trends.weeks.map((week) => h("th", { class: "num" }, `sem. ${weekLabel(week)}`)),
        h("th", { class: "num" }, "Janela"), h("th", {}, "Sinal"))),
      h("tbody", {}, trends.skills.map((item) => h("tr", {},
        h("td", {}, SEVERITY_LABELS[item.name] || item.name),
        ...item.weeks.map((week) => h("td", { class: "num", title: week.judged ? `${week.errors} de ${week.judged} julgados · ${week.posted} publicados` : `${week.posted} publicados, sem julgamento` },
          percent(week.error_rate))),
        h("td", { class: "num", title: `${item.window.errors} erros de ${item.window.judged} julgados` },
          `${item.window.errors}/${item.window.judged}`),
        h("td", {}, item.flags.map((flag) => h("span", { class: "outcome-badge", "data-tone": TREND_FLAGS[flag].tone }, TREND_FLAGS[flag].label)))))));
  }

  function repeatTable(alerts) {
    if (!alerts.length) {
      return h("p", { class: "ranking-empty" }, "Nenhum dev recebeu o mesmo tipo de retorno 3 vezes ou mais nos últimos 14 dias.");
    }
    return h("table", { class: "mini-table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Dev"), h("th", {}, "Tipo"), h("th", { class: "num" }, "Ocorrências"))),
      h("tbody", {}, alerts.map((alert) => h("tr", {},
        h("td", {}, alert.dev),
        h("td", {}, SEVERITY_LABELS[alert.skill] || alert.skill),
        h("td", { class: "num" }, h("span", { class: "outcome-badge", "data-tone": "rejected" }, alert.count))))));
  }

  function devTable(devs) {
    if (!devs.length) {
      return h("p", { class: "ranking-empty" }, "Nenhuma resposta de dev identificada nesse período.");
    }
    const row = (item, className) => h("tr", { class: className },
      h("td", {}, item.name),
      h("td", { class: "num" }, item.posted),
      h("td", { class: "num" }, item.useful),
      h("td", { class: "num" }, item.rejected),
      h("td", { class: "num" }, item.ignored));
    return h("table", { class: "mini-table dev-table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Dev / tipo"), h("th", { class: "num" }, "Total"),
        h("th", { class: "num" }, "Acertos"), h("th", { class: "num" }, "Contest."), h("th", { class: "num" }, "Ignor."))),
      h("tbody", {}, devs.flatMap((dev) => [
        row(dev, "dev-row"),
        ...dev.types.map((type) => row({ ...type, name: SEVERITY_LABELS[type.name] || type.name }, "dev-type")),
      ])));
  }

  async function loadQualityPage() {
    renderPeriod("quality", loadQualityPage);
    let report;
    try {
      report = await api("GET", `/api/quality?${query("quality")}`);
    } catch (error) {
      toast(error.message, "error");
      return;
    }
    const { totals } = report;
    document.getElementById("quality-checked").textContent = report.last_checked_at
      ? `Sinais lidos em ${dateTime.format(new Date(report.last_checked_at))}` : "Sinais ainda não lidos";
    document.getElementById("quality-stats").replaceChildren(
      stat("Taxa de acerto", percent(totals.precision), "Acertos divididos por acertos, contestados e ignorados"),
      stat("Publicados", whole.format(totals.posted)),
      stat("Corrigidos ou acatados", whole.format(totals.useful)),
      stat("Contestados", whole.format(totals.rejected)),
      stat("Ignorados", whole.format(totals.ignored), "PR fechou sem correção nem resposta"),
      stat("Aguardando", whole.format(totals.pending), "PR ainda aberto, sem correção nem resposta"),
    );
    const { curation } = report;
    document.getElementById("quality-curation").replaceChildren(
      stat("Descarte na curadoria", percent(curation.discard_rate), "Descartados divididos por descartados e publicados; pendentes ficam de fora",
        `${whole.format(curation.discarded)} de ${whole.format(curation.posted + curation.discarded)} decididos · ${whole.format(curation.pending)} pendentes`),
    );
    document.getElementById("quality-groups").replaceChildren(
      qualityTable("Por skill", report.by_skill),
      qualityTable("Por severidade", report.by_severity),
      qualityTable("Por modelo", report.by_model),
      qualityTable("Por origem", report.by_source),
      curationTable("Curadoria por skill", report.curation_by_source),
      curationTable("Curadoria por semana", report.curation_by_week),
    );
    document.getElementById("quality-trends").replaceChildren(
      h("section", { class: "ranking" },
        h("h2", {}, "Erros nas últimas 4 semanas"),
        h("p", { class: "muted-note" }, "Erro = contestado ou ignorado, sobre os comentários julgados. Sinal: sumiu (tinha histórico, zero comentários na janela) ou subiu (taxa subiu 20 pontos ou mais contra as 4 semanas anteriores)."),
        trendTable(report.trends)),
    );
    document.getElementById("quality-devs").replaceChildren(
      h("section", { class: "ranking" },
        h("h2", {}, "Alertas de repetição"),
        h("p", { class: "muted-note" }, "Mesmo dev, mesmo tipo de retorno, 3 vezes ou mais em 14 dias. Só entra quem respondeu ao comentário."),
        repeatTable(report.repeats)),
      h("section", { class: "ranking" },
        h("h2", {}, "Retornos por dev"),
        h("p", { class: "muted-note" }, `${whole.format(report.unattributed)} comentários sem dev identificado (ninguém respondeu).`),
        devTable(report.by_dev)),
    );
    const body = document.getElementById("quality-rows");
    if (!report.comments.length) {
      body.replaceChildren(h("tr", {}, h("td", { colspan: 5, class: "table-empty" }, "Nenhum comentário publicado nesse período.")));
      return;
    }
    body.replaceChildren(...report.comments.map((row) => {
      const outcome = OUTCOMES[row.outcome];
      const signals = [
        row.code_changed ? "código corrigido perto da linha" : null,
        row.reply_verdict ? `${VERDICTS[row.reply_verdict]}: ${row.reply_reason || ""}`.trim() : null,
        row.resolved && !row.code_changed ? "thread resolvida sem mudar o trecho" : null,
      ].filter(Boolean);
      const prUrl = `https://github.com/${row.repo}/pull/${row.pr}`;
      return h("tr", {},
        h("td", {}, h("a", { class: "pr-link mono", href: prUrl, target: "_blank", rel: "noreferrer" }, `${row.repo.split("/")[1]}#${row.pr}`)),
        h("td", { class: "mono muted" }, row.path ? `${row.path.split("/").pop()}:${row.line ?? "—"}` : "comentário geral"),
        h("td", {}, SEVERITY_LABELS[row.severity] || "—"),
        h("td", {}, h("span", { class: "outcome-badge", "data-tone": outcome.tone }, outcome.label)),
        h("td", { class: "muted signals", title: row.reply_text || null }, signals.join("; ") || "—"));
    }));
  }

  async function refreshQuality(button) {
    button.disabled = true;
    button.textContent = "Lendo sinais do GitHub";
    try {
      const result = await api("POST", "/api/quality/refresh");
      toast(`${result.checked} comentários verificados`);
      await loadQualityPage();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      button.disabled = false;
      button.textContent = "Atualizar sinais agora";
    }
  }

  async function showDigest(week) {
    try {
      const item = await api("GET", `/api/digests/${week}`);
      document.getElementById("digest-view").innerHTML = renderMarkdown(item.markdown);
      for (const entry of document.querySelectorAll(".digest-item")) {
        entry.setAttribute("aria-current", String(entry.dataset.week === week));
      }
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function loadDigests() {
    let items;
    try {
      items = await api("GET", "/api/digests");
    } catch (error) {
      toast(error.message, "error");
      return;
    }
    const list = document.getElementById("digest-list");
    if (!items.length) {
      list.replaceChildren(h("li", { class: "ranking-empty" }, "O primeiro resumo sai na próxima segunda. Para ver agora, gere o da semana passada."));
      document.getElementById("digest-view").replaceChildren();
      return;
    }
    list.replaceChildren(...items.map((item) => {
      const summary = JSON.parse(item.summary);
      const start = new Date(`${item.period_start}T12:00:00`);
      const end = new Date(`${item.period_end}T12:00:00`);
      const day = new Intl.DateTimeFormat("pt-BR", { day: "2-digit", month: "2-digit" });
      return h("li", {}, h("button", {
        type: "button",
        class: "digest-item",
        "data-week": item.week,
        onclick: () => showDigest(item.week),
      }, h("span", {}, `${day.format(start)} a ${day.format(end)}`),
      h("span", { class: "history-sub" }, `${summary.reviews} reviews  ${money(summary.cost_usd)}  acerto ${percent(summary.precision)}`)));
    }));
    showDigest(items[0].week);
  }

  async function generateDigest(button) {
    button.disabled = true;
    try {
      const { week } = await api("POST", "/api/digests/generate");
      await loadDigests();
      showDigest(week);
    } catch (error) {
      toast(error.message, "error");
    } finally {
      button.disabled = false;
    }
  }

  return { loadHistoryPage, loadUsagePage, loadQualityPage, refreshQuality, loadDigests, generateDigest };
}
