import * as charts from "./charts.js";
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
const { percent } = charts;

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

  const LOW_SAMPLE = 5;
  const GROUPS = [
    { value: "by_skill", label: "Skill" },
    { value: "by_severity", label: "Severidade" },
    { value: "by_source", label: "Origem" },
    { value: "by_model", label: "Modelo" },
  ];
  const CURATION_GROUPS = [
    { value: "curation_by_source", label: "Skill" },
    { value: "curation_by_week", label: "Semana" },
  ];
  const OUTCOME_LEGEND = [
    { label: "Acertos", tone: "hit" },
    { label: "Erros", tone: "miss" },
    { label: "Aguardando", tone: "wait" },
  ];
  const CURATION_LEGEND = [
    { label: "Publicados", tone: "hit" },
    { label: "Descartados", tone: "miss" },
    { label: "Pendentes", tone: "wait" },
  ];
  const qualityView = { group: "by_skill", curation: "curation_by_source", report: null };

  const groupName = (name) => SEVERITY_LABELS[name] || name;
  const judgedOf = (item) => item.useful + item.rejected + item.ignored;
  const pendingOf = (item) => item.pending ?? item.posted - judgedOf(item);

  function weekLabel(week) {
    return `${week.slice(8)}/${week.slice(5, 7)}`;
  }

  function outcomeParts(item) {
    return [
      { label: "Acertos", tone: "hit", value: item.useful },
      { label: "Erros", tone: "miss", value: item.rejected + item.ignored,
        detail: `${whole.format(item.rejected)} contestados · ${whole.format(item.ignored)} ignorados` },
      { label: "Aguardando", tone: "wait", value: pendingOf(item) },
    ];
  }

  function lowSample(judged) {
    return judged < LOW_SAMPLE
      ? h("span", { class: "viz-low", title: `Só ${judged} julgados: a taxa ainda não diz muito` }, "poucos dados")
      : null;
  }

  function foldSmall(items, sizeOf, noun, render) {
    const large = items.filter((item) => sizeOf(item) >= LOW_SAMPLE);
    const small = items.filter((item) => sizeOf(item) < LOW_SAMPLE);
    if (!large.length || !small.length) return render(items);
    return h("div", { class: "viz-fold" }, render(large),
      h("details", { class: "viz-table" },
        h("summary", {}, `Mais ${small.length} com menos de ${LOW_SAMPLE} ${noun}`),
        render(small)));
  }

  function outcomeMeters(items, empty) {
    const labeled = items.map((item) => ({ ...item, label: groupName(item.name) }));
    return foldSmall(labeled, judgedOf, "julgados", (subset) => charts.meterList(h, subset, {
      parts: outcomeParts,
      figure: (item) => percent(judgedOf(item) ? item.useful / judgedOf(item) : null),
      sub: (item) => `${whole.format(item.useful)}/${whole.format(judgedOf(item))}`,
      note: (item) => lowSample(judgedOf(item)),
      empty,
    }));
  }

  function renderHero(totals) {
    const judged = judgedOf(totals);
    document.getElementById("quality-hero").replaceChildren(
      h("div", { class: "viz-card-head" }, h("h2", { id: "quality-hero-title" }, "Taxa de acerto")),
      h("div", { class: "viz-hero" },
        h("span", { class: "viz-hero-value" }, percent(totals.precision)),
        h("span", { class: "viz-hero-sub" }, judged
          ? `${whole.format(totals.useful)} de ${whole.format(judged)} comentários julgados viraram correção ou foram acatados`
          : "Nenhum comentário julgado nesse período")),
      charts.splitBar(h, outcomeParts(totals), { tall: true, name: "Resultado dos comentários" }),
      charts.legend(h, OUTCOME_LEGEND),
      h("dl", { class: "viz-facts" },
        fact("Publicados", totals.posted),
        fact("Contestados", totals.rejected, "Dev contestou na thread"),
        fact("Ignorados", totals.ignored, "PR fechou sem correção nem resposta"),
        fact("Aguardando", totals.pending, "PR ainda aberto, sem correção nem resposta")),
    );
  }

  function fact(label, value, title) {
    return h("div", { title }, h("dt", {}, label), h("dd", {}, whole.format(value)));
  }

  function renderWeeks(weeks) {
    document.getElementById("quality-weeks").replaceChildren(
      charts.columns(h, weeks, {
        parts: outcomeParts,
        total: (week) => week.posted,
        label: (week) => weekLabel(week.name),
        empty: "Nenhum comentário publicado nesse período.",
      }),
      charts.legend(h, OUTCOME_LEGEND),
      charts.table(h, "Ver em tabela", ["Semana", "Publicados", "Acertos", "Erros", "Aguardando", "Taxa"],
        weeks.map((week) => [weekLabel(week.name), week.posted, week.useful, week.rejected + week.ignored, week.pending,
          percent(week.precision)])),
    );
  }

  function attentionItems(report) {
    const items = [];
    for (const skill of report.trends.skills) {
      if (skill.flags.includes("subiu")) {
        items.push({ tone: "miss", title: `${groupName(skill.name)}: erro subiu`,
          text: `${percent(skill.previous.error_rate)} para ${percent(skill.window.error_rate)} nas últimas 4 semanas (${skill.window.errors} de ${skill.window.judged} julgados)` });
      }
      if (skill.flags.includes("sumiu")) {
        items.push({ tone: "wait", title: `${groupName(skill.name)}: sumiu`,
          text: "tinha histórico e não gerou nenhum comentário nas últimas 4 semanas" });
      }
    }
    for (const alert of report.repeats) {
      items.push({ tone: "wait", title: `${alert.dev} recebeu ${alert.count} comentários do mesmo tipo`,
        text: `${groupName(alert.skill)}, nos últimos 14 dias` });
    }
    return items;
  }

  function renderAttention(report) {
    const items = attentionItems(report);
    document.getElementById("quality-attention").replaceChildren(
      h("div", { class: "viz-card-head" },
        h("h2", { id: "quality-attention-title" }, "Precisa de atenção"),
        h("p", {}, "Skill com erro subindo 20 pontos ou mais, skill que parou de comentar e dev que recebeu o mesmo tipo de retorno 3 vezes em 14 dias.")),
      items.length
        ? h("ul", { class: "viz-alerts" }, items.map((item) => h("li", { class: "viz-alert" },
          h("span", { class: "viz-swatch", "data-tone": item.tone }),
          h("strong", {}, item.title), h("span", {}, item.text))))
        : h("p", { class: "viz-calm" }, "Nada fora do normal."),
    );
  }

  function renderGroups() {
    const { report } = qualityView;
    renderSegmented("quality-group-by", GROUPS, qualityView.group, null, (value) => {
      qualityView.group = value;
      renderGroups();
    });
    document.getElementById("quality-groups").replaceChildren(
      outcomeMeters(report[qualityView.group], "Nenhum comentário publicado nesse período."),
      charts.legend(h, OUTCOME_LEGEND),
    );
  }

  function renderCuration() {
    const { report } = qualityView;
    const { curation } = report;
    const decided = curation.posted + curation.discarded;
    document.getElementById("quality-curation-summary").textContent = decided
      ? `${percent(curation.discard_rate)} dos achados decididos foram descartados (${whole.format(curation.discarded)} de ${whole.format(decided)}) · ${whole.format(curation.pending)} pendentes`
      : "Nenhum achado decidido na interface nesse período.";
    renderSegmented("quality-curation-by", CURATION_GROUPS, qualityView.curation, null, (value) => {
      qualityView.curation = value;
      renderCuration();
    });
    const isWeek = qualityView.curation === "curation_by_week";
    document.getElementById("quality-curation").replaceChildren(
      foldSmall(report[qualityView.curation].map((item) => ({
        ...item, label: isWeek ? `semana de ${weekLabel(item.name)}` : groupName(item.name),
      })), (item) => (isWeek ? LOW_SAMPLE : item.posted + item.discarded), "decididos", (subset) => charts.meterList(h, subset, {
        parts: (item) => [
          { label: "Publicados", tone: "hit", value: item.posted },
          { label: "Descartados", tone: "miss", value: item.discarded },
          { label: "Pendentes", tone: "wait", value: item.pending },
        ],
        figure: (item) => percent(item.discard_rate),
        sub: (item) => `${whole.format(item.discarded)}/${whole.format(item.posted + item.discarded)} descartados`,
        note: (item) => lowSample(item.posted + item.discarded),
        empty: "Nenhum achado gerado na interface nesse período.",
      })),
      charts.legend(h, CURATION_LEGEND),
    );
  }

  function renderDevs(report) {
    document.getElementById("quality-devs-note").textContent =
      `Só entra quem respondeu ao comentário. ${whole.format(report.unattributed)} comentários ficaram sem dev identificado.`;
    const container = document.getElementById("quality-devs");
    if (!report.by_dev.length) {
      container.replaceChildren(h("p", { class: "viz-empty" }, "Nenhuma resposta de dev identificada nesse período."));
      return;
    }
    container.replaceChildren(
      h("ul", { class: "viz-meters viz-devs" }, report.by_dev.map((dev) => h("li", {},
        h("details", { class: "viz-dev" },
          h("summary", {},
            h("div", { class: "viz-meter-head" },
              h("span", { class: "viz-meter-name" }, dev.name),
              h("span", { class: "viz-meter-figure" }, whole.format(dev.posted),
                h("span", { class: "viz-meter-sub" }, dev.posted === 1 ? "retorno" : "retornos"))),
            charts.splitBar(h, outcomeParts(dev), { name: dev.name })),
          outcomeMeters(dev.types, ""))))),
      charts.legend(h, OUTCOME_LEGEND),
    );
  }

  function renderComments(comments) {
    document.getElementById("quality-rows-count").textContent = `${whole.format(comments.length)} mais recentes`;
    const body = document.getElementById("quality-rows");
    if (!comments.length) {
      body.replaceChildren(h("tr", {}, h("td", { colspan: 5, class: "table-empty" }, "Nenhum comentário publicado nesse período.")));
      return;
    }
    body.replaceChildren(...comments.map((row) => {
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

  async function loadQualityPage() {
    renderPeriod("quality", loadQualityPage);
    const page = document.getElementById("page-quality");
    page.classList.add("is-loading");
    let report;
    try {
      report = await api("GET", `/api/quality?${query("quality")}`);
    } catch (error) {
      toast(error.message, "error");
      return;
    } finally {
      page.classList.remove("is-loading");
    }
    qualityView.report = report;
    document.getElementById("quality-checked").textContent = report.last_checked_at
      ? `Sinais lidos em ${dateTime.format(new Date(report.last_checked_at))}` : "Sinais ainda não lidos";
    renderHero(report.totals);
    renderWeeks(report.by_week);
    renderAttention(report);
    renderGroups();
    renderCuration();
    renderDevs(report);
    renderComments(report.comments);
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
