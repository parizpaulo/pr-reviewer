import * as fx from "./fx.js";
import { OUTCOMES, createInsights, formatTokens, tokenBreakdown } from "./insights.js";
import { createNotifications } from "./notifications.js";
import { createOps } from "./ops.js";
import { createRules } from "./rules.js";
import { ACCENTS, THEMES, init as initSettings, settings, update as updateSettings } from "./settings.js";

const TOKEN = document.querySelector('meta[name="pr-reviewer-token"]').content;
const PULL_LINK = /^https?:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/\d+/;
const GITHUB_URL = /^https:\/\/github\.com\//;
const MAX_BODY_CHARS = 2000;
const POLL_MS = 2000;

const STATUS_FILTERS = [
  { key: "pending", label: "Pendentes" },
  { key: "approved", label: "Aprovados" },
  { key: "discarded", label: "Descartados" },
  { key: "posted", label: "Publicados" },
];
const SEVERITY_LABELS = { BLOQUEIA: "Bloqueia", AJUSTA: "Ajusta", "PRE-EXISTENTE": "Pré-existente" };
const SOURCE_LABELS = { "greenn-review": "greenn-review", "code-review-techfin": "code-review-techfin", ambas: "as duas skills" };

function sourceLabel(source) {
  return source?.startsWith("regra:") ? `regra ${source.slice(6)}` : SOURCE_LABELS[source] || source;
}
const MODEL_LABELS = { haiku: "Haiku", sonnet: "Sonnet", opus: "Opus" };
const EFFORT_LABELS = { low: "Low", medium: "Medium", high: "High", xhigh: "X-High", max: "Max" };
const PHASES = [
  { key: "fetching", label: "Lendo o PR" },
  { key: "checkout", label: "Preparando o código" },
  { key: "running", label: "Claude revisando" },
];

const state = {
  options: null,
  model: "sonnet",
  effort: "medium",
  suggested: null,
  previewUrl: "",
  reviewId: null,
  autoId: null,
  review: null,
  statusFilter: "pending",
  severityFilter: "",
  sourceFilter: "",
  view: "findings",
  pollTimer: null,
  tickTimer: null,
  publishing: null,
  dealtReviewId: null,
  lastPhase: null,
};

const $ = (id) => document.getElementById(id);
const SVG_NS = "http://www.w3.org/2000/svg";
const ICON_PATHS = {
  check: ["M20 6 9 17l-5-5"],
  x: ["M18 6 6 18", "M6 6l12 12"],
  undo: ["M9 14 4 9l5-5", "M4 9h10.5a5.5 5.5 0 0 1 0 11H11"],
  send: ["M7 17 17 7", "M7 7h10v10"],
  plus: ["M12 5v14", "M5 12h14"],
  chevron: ["m6 9 6 6 6-6"],
  reload: ["M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8", "M21 3v5h-5"],
};

function icon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("button-icon");
  for (const d of ICON_PATHS[name]) {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

function spinner() {
  return h("span", { class: "button-spinner", "aria-hidden": "true" });
}

const SEVERITY_MASCOTS = { BLOQUEIA: "angry", AJUSTA: "pensive", "PRE-EXISTENTE": "disguised" };

function mascot(name, extraClass = "") {
  return h("img", { class: `mascot ${extraClass}`.trim(), src: `/static/icons/${name}.png`, alt: "", "aria-hidden": "true" });
}

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

async function api(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", "X-PR-Reviewer-Token": TOKEN },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `Erro ${response.status}`);
  return data;
}

let toastTimer;
function toast(message, kind = "info") {
  const node = $("toast");
  node.replaceChildren(kind === "error" ? mascot("stressed-face") : mascot("happy-face"), message);
  node.dataset.kind = kind;
  node.hidden = false;
  fx.toastIn(node);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, kind === "error" ? 6000 : 3000);
}

function money(value) {
  return value === null || value === undefined ? "—" : `US$ ${Number(value).toFixed(2)}`;
}

function duration(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const total = Math.round(seconds);
  const minutes = Math.floor(total / 60);
  return minutes ? `${minutes}m ${String(total % 60).padStart(2, "0")}s` : `${total}s`;
}

function elapsedSince(iso) {
  return (Date.now() - new Date(iso).getTime()) / 1000;
}

function shortRepo(repo) {
  return repo.split("/")[1] || repo;
}

function safeGithubUrl(url) {
  return url && GITHUB_URL.test(url) ? url : null;
}

function renderSegmented(containerId, options, selected, suggested, onPick) {
  const container = $(containerId);
  const indicator = container.querySelector(".segment-indicator") || h("span", { class: "segment-indicator", "aria-hidden": "true" });
  const firstRender = !container.querySelector(".segment");
  const buttons = options.map(({ value, label }) => h("button", {
    type: "button",
    role: "radio",
    class: `segment${suggested === value ? " is-suggested" : ""}`,
    "aria-checked": String(value === selected),
    title: suggested === value ? "Sugerido para este PR" : null,
    onclick: (event) => onPick(value, event),
  }, label));
  container.replaceChildren(indicator, ...buttons);
  fx.moveIndicator(container, indicator, buttons.find((button) => button.getAttribute("aria-checked") === "true"), firstRender);
}

function asOptions(values, labels) {
  return values.map((value) => ({ value, label: labels[value] || value }));
}

function renderLauncher() {
  const { options } = state;
  if (!options) return;
  renderSegmented("model-options", asOptions(options.models, MODEL_LABELS), state.model, state.suggested?.model,
    (value) => { state.model = value; renderLauncher(); });
  renderSegmented("effort-options", asOptions(options.efforts, EFFORT_LABELS), state.effort, state.suggested?.effort,
    (value) => { state.effort = value; renderLauncher(); });
  $("budget").max = options.max_budget_usd;
  const running = state.review && ["queued", "running"].includes(state.review.status);
  $("start").disabled = running;
  $("start").textContent = running ? "Review em andamento" : "Revisar PR";
}

function showFormError(message) {
  const node = $("form-error");
  node.textContent = message || "";
  node.hidden = !message;
}

function renderPreview(preview) {
  const node = $("preview");
  if (!preview) {
    node.hidden = true;
    node.replaceChildren();
    return;
  }
  const stats = [
    h("span", { class: "chip mono" }, `${shortRepo(preview.repo)}#${preview.pr}`),
    h("span", { class: "chip mono" }, preview.head_sha.slice(0, 7)),
    h("span", { class: "chip" }, `${preview.lines} linhas em ${preview.files} arquivos`),
  ];
  if (preview.state !== "open") stats.push(h("span", { class: "chip" }, preview.state === "closed" ? "Fechado" : preview.state));
  if (preview.draft) stats.push(h("span", { class: "chip" }, "Rascunho"));
  node.replaceChildren(
    h("p", { class: "preview-title" }, preview.title),
    h("p", { class: "suggested-hint" }, `por ${preview.author} na base ${preview.base_ref}`),
    h("div", { class: "preview-stats" }, stats),
    h("div", { class: "suggested-hint", title: preview.suggested.reasons.join("\n") },
      h("i"), "Sugerido por:",
      h("ul", { class: "suggested-reasons" }, preview.suggested.reasons.map((reason) => h("li", {}, shortenPaths(reason))))),
  );
  node.hidden = false;
}

function shortenPaths(text) {
  const [label, list] = text.includes(": ") ? text.split(/: (.*)/s) : ["", text];
  const names = [...new Set(list.split(", ").map((part) => part.replace(/(?:[\w.-]+\/)+([\w.-]+)/g, "$1")))];
  return label ? `${label}: ${names.join(", ")}` : names.join(", ");
}

let previewTimer;
function onUrlInput() {
  clearTimeout(previewTimer);
  const url = $("pr-url").value.trim();
  showFormError("");
  if (!PULL_LINK.test(url)) {
    state.suggested = null;
    state.previewUrl = "";
    renderPreview(null);
    renderLauncher();
    return;
  }
  previewTimer = setTimeout(() => loadPreview(url), 350);
}

async function loadPreview(url) {
  if (url === state.previewUrl) return;
  state.previewUrl = url;
  try {
    const preview = await api("POST", "/api/preview", { url });
    if ($("pr-url").value.trim() !== url) return;
    state.suggested = preview.suggested;
    state.model = preview.suggested.model;
    state.effort = preview.suggested.effort;
    $("budget").value = preview.suggested.max_budget_usd;
    renderPreview(preview);
    renderLauncher();
  } catch (error) {
    state.previewUrl = "";
    renderPreview(null);
    showFormError(error.message);
  }
}

async function onStart(event) {
  event.preventDefault();
  const url = $("pr-url").value.trim();
  if (!PULL_LINK.test(url)) {
    showFormError("Cole um link no formato https://github.com/org/repo/pull/123");
    return;
  }
  $("start").disabled = true;
  try {
    const { id } = await api("POST", "/api/reviews", {
      url, model: state.model, effort: state.effort, max_budget_usd: Number($("budget").value),
    });
    state.statusFilter = "pending";
    await openReview(id);
    loadHistory();
    ops.refresh();
  } catch (error) {
    showFormError(error.message);
    renderLauncher();
  }
}

function railItem(review) {
  const isAuto = review.source === "auto";
  const sub = [`${shortRepo(review.repo)}#${review.pr}`, review.model && `${review.model}/${review.effort}`,
    review.total_tokens ? `${formatTokens(review.total_tokens)} tokens` : null].filter(Boolean).join("  ");
  const content = [
    h("span", { class: "status-dot", "data-status": review.status }),
    h("span", { class: "history-name" },
      review.title || `${shortRepo(review.repo)}#${review.pr}`,
      h("span", { class: "history-sub" }, h("span", { class: "history-source", "data-source": review.source }, isAuto ? "auto" : "interface"), sub)),
    h("span", { class: "history-cost", title: isAuto ? `${review.posted || 0} comentários no PR` : `${review.posted || 0} de ${review.findings || 0} findings publicados` },
      review.status === "error" ? "erro" : money(review.cost_usd)),
  ];
  const current = isAuto ? review.id === state.autoId : review.id === state.reviewId;
  return h("button", {
    type: "button",
    class: "history-item",
    "aria-current": String(current),
    onclick: () => (isAuto ? openAutoReview(review.id) : openReview(review.id)),
  }, ...content);
}

async function loadHistory() {
  try {
    const reviews = await api("GET", "/api/recent");
    const list = $("history");
    if (!reviews.length) {
      list.replaceChildren(h("li", { class: "history-empty" }, "Os reviews automáticos e os que você rodar aparecem aqui."));
      return;
    }
    list.replaceChildren(...reviews.map((review) => h("li", {}, railItem(review))));
  } catch (error) {
    toast(error.message, "error");
  }
}

function pullUrl(review) {
  return `https://github.com/${review.repo}/pull/${review.pr}`;
}

function toggleRerunMenu(open) {
  $("rerun-options").hidden = !open;
  $("rerun").setAttribute("aria-expanded", String(open));
  if (open) $("rerun-new").disabled ? $("rerun-full").focus() : $("rerun-new").focus();
}

async function onRerun(onlyNew) {
  const { review } = state;
  const button = $("rerun");
  toggleRerunMenu(false);
  button.disabled = true;
  try {
    const { id } = await api("POST", "/api/reviews", {
      url: pullUrl(review),
      model: review.model || state.model,
      effort: review.effort || state.effort,
      max_budget_usd: review.max_budget_usd || Number($("budget").value),
      since_sha: onlyNew ? review.head_sha : null,
    });
    state.statusFilter = "pending";
    toast(onlyNew ? `Revisando os commits novos de ${shortRepo(review.repo)}#${review.pr}`
      : `Revisando ${shortRepo(review.repo)}#${review.pr} inteiro de novo`);
    await openReview(id);
    loadHistory();
    ops.refresh();
  } catch (error) {
    toast(error.message, "error");
    button.disabled = false;
  }
}

async function openReview(id) {
  clearTimeout(state.pollTimer);
  if (state.autoId) state.statusFilter = "pending";
  state.autoId = null;
  state.reviewId = id;
  showPage("review", false);
  history.replaceState(null, "", `#review=${id}`);
  await refreshReview();
}

async function openAutoReview(id) {
  clearTimeout(state.pollTimer);
  let review;
  try {
    review = await api("GET", `/api/auto-reviews/${id}`);
  } catch (error) {
    toast(error.message, "error");
    return;
  }
  state.reviewId = null;
  state.autoId = id;
  state.review = review;
  state.wasRunning = false;
  state.statusFilter = "posted";
  showPage("review", false);
  history.replaceState(null, "", `#auto=${id}`);
  renderRun();
  renderLauncher();
  loadHistory();
}

async function refreshReview() {
  if (!state.reviewId) return;
  try {
    state.review = await api("GET", `/api/reviews/${state.reviewId}`);
  } catch (error) {
    toast(error.message, "error");
    return;
  }
  renderRun();
  renderLauncher();
  clearTimeout(state.pollTimer);
  if (["queued", "running"].includes(state.review.status)) {
    state.pollTimer = setTimeout(refreshReview, POLL_MS);
  } else if (state.wasRunning) {
    if (state.review.status === "done") fx.ripple($("run-dot"));
    loadHistory();
    toast(state.review.status === "done"
      ? `Review pronto: ${state.review.findings.length} findings para você avaliar`
      : "O review terminou com erro", state.review.status === "done" ? "info" : "error");
  }
  state.wasRunning = ["queued", "running"].includes(state.review.status);
}

function renderRun() {
  const { review } = state;
  const isAuto = review.source === "auto";
  $("empty").hidden = true;
  $("run").hidden = false;
  $("crumb").textContent = `${shortRepo(review.repo)}#${review.pr}`;
  $("run-dot").dataset.status = review.status;
  $("run-title").textContent = review.title || `${review.repo}#${review.pr}`;
  $("run-link").href = safeGithubUrl(review.url) || "#";
  $("run-link").textContent = isAuto ? "Abrir review no GitHub" : "Abrir no GitHub";
  const busy = ["queued", "running"].includes(review.status);
  const tier = `${MODEL_LABELS[review.model] || review.model} ${EFFORT_LABELS[review.effort] || review.effort}`;
  $("rerun").disabled = busy;
  $("rerun").title = busy ? "Espere este review terminar" : "";
  $("rerun-new").disabled = !review.head_sha;
  $("rerun-new-sub").textContent = review.head_sha
    ? `Depois de ${review.head_sha.slice(0, 7)}, só BLOQUEIA novo` : "Sem commit de referência";
  $("rerun-full-sub").textContent = `Último commit, ${tier}`;

  const meta = [h("span", { class: "chip mono" }, `${review.repo}#${review.pr}`)];
  if (isAuto) meta.push(h("span", { class: "chip" }, review.requester ? `automático, pedido por ${review.requester}` : "automático"));
  if (review.head_sha) meta.push(h("span", { class: "chip mono" }, review.since_sha ? `${review.since_sha.slice(0, 7)}..${review.head_sha.slice(0, 7)}` : review.head_sha.slice(0, 7)));
  if (review.since_sha) meta.push(h("span", { class: "chip" }, "só commits novos"));
  if (review.base_ref) meta.push(h("span", { class: "chip" }, `base ${review.base_ref}`));
  meta.push(h("span", { class: "chip" }, `${MODEL_LABELS[review.model] || review.model} ${EFFORT_LABELS[review.effort] || review.effort}`));
  if (review.duration_s) meta.push(h("span", { class: "chip mono" }, duration(review.duration_s)));
  if (review.cost_usd !== null) meta.push(h("span", { class: "chip mono" }, money(review.cost_usd)));
  else if (!isAuto) meta.push(h("span", { class: "chip mono" }, `teto ${money(review.max_budget_usd)}`));
  const totalTokens = ["input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"]
    .reduce((sum, key) => (review[key] === null || review[key] === undefined ? sum : (sum ?? 0) + review[key]), null);
  if (totalTokens !== null) meta.push(h("span", { class: "chip mono", title: tokenBreakdown(review) }, `${formatTokens(totalTokens)} tokens`));
  $("run-meta").replaceChildren(...meta);

  renderProgress();
  const errorNode = $("run-error");
  errorNode.hidden = review.status !== "error";
  errorNode.replaceChildren(mascot("shocked"), h("span", {}, review.error || "O review falhou sem mensagem."));

  for (const tab of document.querySelectorAll(".tab")) {
    tab.setAttribute("aria-selected", String(tab.dataset.view === state.view));
  }
  $("view-findings").hidden = state.view !== "findings";
  $("view-report").hidden = state.view !== "report";
  $("count-all").textContent = review.findings.length;
  $("findings-tab-label").textContent = isAuto ? "Comentários" : "Findings";
  $("status-filters").hidden = isAuto;
  renderFilters();
  renderFindings();
  renderReport();
}

function renderProgress() {
  const { review } = state;
  const node = $("run-progress");
  clearInterval(state.tickTimer);
  if (!["queued", "running"].includes(review.status)) {
    node.hidden = true;
    return;
  }
  const activeIndex = Math.max(0, PHASES.findIndex((phase) => phase.key === review.phase));
  const elapsed = h("span", { class: "elapsed" }, duration(elapsedSince(review.created_at)));
  const steps = PHASES.map((phase, index) => h("span", {
    class: `step${index < activeIndex ? " is-done" : ""}${index === activeIndex ? " is-active" : ""}`,
  }, phase.label));
  node.replaceChildren(mascot("spiral", "spinning"), ...steps, elapsed);
  node.hidden = false;
  if (state.lastPhase !== review.phase) fx.phasePop(steps[activeIndex]);
  state.lastPhase = review.phase;
  state.tickTimer = setInterval(() => { elapsed.textContent = duration(elapsedSince(review.created_at)); }, 1000);
}

function statusOf(finding) {
  return finding.status === "publishing" ? "approved" : finding.status;
}

function renderFilters() {
  const counts = Object.fromEntries(STATUS_FILTERS.map(({ key }) => [key, 0]));
  for (const finding of state.review.findings) counts[statusOf(finding)] += 1;
  $("status-filters").replaceChildren(...STATUS_FILTERS.map(({ key, label }) => h("button", {
    type: "button",
    role: "tab",
    class: "filter",
    "data-key": key,
    "aria-selected": String(state.statusFilter === key),
    onclick: () => { state.statusFilter = key; renderFilters(); renderFindings(true); },
  }, label, h("span", { class: "count" }, counts[key]))));
}

function visibleFindings() {
  return state.review.findings.filter((finding) =>
    statusOf(finding) === state.statusFilter
    && (!state.severityFilter || finding.severity === state.severityFilter)
    && (!state.sourceFilter || finding.source === state.sourceFilter
      || (state.sourceFilter === "regra:" && finding.source?.startsWith("regra:"))));
}

function allTriaged() {
  const { review } = state;
  return state.statusFilter === "pending" && review.status === "done" && review.findings.length
    && !review.findings.some((finding) => finding.status === "pending")
    && !state.severityFilter && !state.sourceFilter;
}

function emptyMessage() {
  const { review } = state;
  if (review.source === "auto" && !review.has_report) return "O relatório deste review não ficou salvo. Abra o review no GitHub para ver os comentários.";
  if (review.source === "auto" && !review.findings.length) return "Nenhum comentário. O review não encontrou nada para apontar neste PR.";
  if (["queued", "running"].includes(review.status)) return "Os findings aparecem aqui quando o review terminar.";
  if (review.status === "error") return "Sem findings: o review não terminou.";
  if (!review.findings.length) return "Nenhum finding. As duas skills não encontraram nada para apontar neste PR.";
  if (allTriaged()) return "Tudo triado. Nenhum finding esperando decisão.";
  const labels = { pending: "pendente", approved: "aprovado", discarded: "descartado", posted: "publicado" };
  return `Nenhum finding ${labels[state.statusFilter]} com esses filtros.`;
}

function renderFindings(deal = false) {
  const list = $("findings");
  const findings = visibleFindings();
  const firstLook = state.review.status === "done" && state.dealtReviewId !== state.review.id && state.review.findings.length;
  if (firstLook) state.dealtReviewId = state.review.id;
  if (!findings.length) {
    const cleanRun = state.review.status === "done" && (!state.review.findings.length || allTriaged());
    list.replaceChildren(h("li", { class: "findings-empty" }, cleanRun ? mascot("happy") : null, emptyMessage()));
    return;
  }
  const cards = findings.map(renderFinding);
  list.replaceChildren(...cards);
  if (deal || firstLook) fx.dealIn(cards);
}

function suggestionOf(body) {
  const match = body.match(/```suggestion\n?([\s\S]*?)```/);
  return match ? match[1].replace(/\n$/, "") : null;
}

function renderFinding(finding) {
  const isAuto = state.review.source === "auto";
  const outcome = OUTCOMES[finding.outcome];
  const editable = ["pending", "approved", "discarded"].includes(finding.status);
  const location = finding.path ? `${finding.path}${finding.line ? `:${finding.start_line ? `${finding.start_line}-` : ""}${finding.line}` : ""}` : null;
  const textarea = h("textarea", {
    rows: 3,
    maxlength: MAX_BODY_CHARS,
    readonly: !editable,
    "aria-label": "Texto do comentário",
  });
  textarea.value = finding.body;
  const charCount = h("span", { class: "char-count" }, `${finding.body.length}/${MAX_BODY_CHARS}`);
  const saveState = h("span", { class: "save-state" });
  const suggestion = suggestionOf(finding.body);
  const suggestionNode = h("pre", { class: "suggestion-preview", hidden: !suggestion }, suggestion || "");

  textarea.addEventListener("input", () => {
    charCount.textContent = `${textarea.value.length}/${MAX_BODY_CHARS}`;
    saveState.textContent = textarea.value.trim() === finding.body ? "" : "Alteração não salva";
    const next = suggestionOf(textarea.value);
    suggestionNode.hidden = !next;
    suggestionNode.textContent = next || "";
  });
  textarea.addEventListener("blur", () => saveBody(finding, textarea, saveState));

  const actions = [];
  if (finding.status === "pending") {
    actions.push(
      h("button", { type: "button", class: "button button-small button-ghost button-danger", onclick: () => setStatus(finding, "discarded", textarea, card) }, icon("x"), "Descartar"),
      h("button", { type: "button", class: "button button-small button-approve", onclick: () => setStatus(finding, "approved", textarea, card) }, icon("check"), "Aprovar"),
    );
  } else if (finding.status === "approved" || finding.status === "publishing") {
    actions.push(
      h("button", { type: "button", class: "button button-small button-ghost", onclick: () => setStatus(finding, "pending", textarea, card) }, icon("undo"), "Voltar para pendente"),
      h("button", {
        type: "button",
        class: "button button-small button-primary",
        disabled: finding.status === "publishing",
        onclick: () => openPublish(finding, textarea),
      }, finding.status === "publishing" ? spinner() : icon("send"), finding.status === "publishing" ? "Publicando" : "Publicar no PR"),
    );
  } else if (finding.status === "discarded") {
    actions.push(h("button", { type: "button", class: "button button-small button-ghost", onclick: () => setStatus(finding, "pending", textarea, card) }, icon("undo"), "Reabrir"));
  }

  const postedUrl = safeGithubUrl(finding.posted_url);
  const diffUrl = safeGithubUrl(finding.diff_url);
  const card = h("li", { class: "finding", "data-status": finding.status },
    h("div", { class: "finding-head" },
      h("span", { class: "severity", "data-severity": finding.severity || "" },
        SEVERITY_MASCOTS[finding.severity] ? mascot(`${SEVERITY_MASCOTS[finding.severity]}-face`) : null,
        SEVERITY_LABELS[finding.severity] || "Sem severidade"),
      h("span", { class: "finding-title" }, finding.title || (finding.kind === "general" ? "Apontamento geral" : "Finding")),
      finding.source ? h("span", { class: "finding-source" }, sourceLabel(finding.source)) : null),
    h("div", { class: "finding-location" },
      location ? h("span", { class: "location-path mono" }, location) : null,
      diffUrl ? h("a", { class: "diff-link", href: diffUrl, target: "_blank", rel: "noreferrer" }, finding.path ? "Ver no diff ↗" : "Ver arquivos do PR ↗") : null,
      finding.destination === "general" ? h("span", { class: "destination-note" }, isAuto ? "Foi no corpo do review" : "Vai como comentário geral do PR") : null),
    h("div", { class: "finding-editor" }, isAuto ? h("p", { class: "finding-body" }, finding.body.replace(/```suggestion[\s\S]*?```/, "").trim()) : textarea, suggestionNode),
    finding.reply_text ? h("blockquote", { class: "finding-reply" }, h("span", { class: "finding-reply-label" }, "Resposta do dev"), finding.reply_text) : null,
    h("div", { class: "finding-foot" },
      postedUrl
        ? h("a", { class: "posted-link", href: postedUrl, target: "_blank", rel: "noreferrer" },
          isAuto ? (finding.destination === "inline" ? "Ver comentário no PR ↗" : "Ver review no PR ↗") : "Publicado no PR ↗")
        : charCount,
      outcome ? h("span", { class: "outcome-badge", "data-tone": outcome.tone }, outcome.label) : null,
      saveState,
      actions));
  return card;
}

async function saveBody(finding, textarea, saveState) {
  const body = textarea.value.trim();
  if (!["pending", "approved", "discarded"].includes(finding.status) || body === finding.body) return true;
  if (!body) {
    saveState.textContent = "O comentário não pode ficar vazio";
    return false;
  }
  try {
    const updated = await api("PATCH", `/api/findings/${finding.id}`, { body });
    Object.assign(finding, updated);
    saveState.textContent = "Salvo";
    return true;
  } catch (error) {
    saveState.textContent = error.message;
    return false;
  }
}

function filterPill(key) {
  return document.querySelector(`#status-filters [data-key="${key}"]`);
}

async function setStatus(finding, status, textarea, card) {
  if (!(await saveBody(finding, textarea, { set textContent(_) {} }))) {
    toast("Corrija o texto antes de mudar a situação", "error");
    return;
  }
  let updated;
  try {
    updated = await api("PATCH", `/api/findings/${finding.id}`, { status });
  } catch (error) {
    toast(error.message, "error");
    return;
  }
  for (const button of card.querySelectorAll("button")) button.disabled = true;
  if (status === "approved") await fx.approveAway(card, filterPill("approved"));
  else if (status === "discarded") await fx.discardAway(card);
  else await fx.fadeAway(card);
  Object.assign(finding, updated);
  renderFilters();
  renderFindings();
  const destination = filterPill(status);
  if (destination && status !== state.statusFilter) fx.bump(destination);
}

async function openPublish(finding, textarea) {
  if (!(await saveBody(finding, textarea, { set textContent(_) {} }))) {
    toast("Corrija o texto antes de publicar", "error");
    return;
  }
  state.publishing = finding;
  const destination = $("modal-destination");
  if (finding.destination === "inline") {
    destination.replaceChildren("Comentário na linha ", h("span", { class: "mono" }, `${finding.path}:${finding.line}`), ` de ${state.review.repo}#${state.review.pr}`);
  } else {
    destination.replaceChildren("Comentário geral em ", h("span", { class: "mono" }, `${state.review.repo}#${state.review.pr}`),
      finding.path ? ", citando a linha" : "");
  }
  const location = finding.destination === "general" && finding.path ? `\`${finding.path}:${finding.line}\` — ` : "";
  $("modal-preview").textContent = `${location}${finding.body}`;
  $("modal-confirm").disabled = false;
  $("modal-confirm").replaceChildren(icon("send"), "Publicar comentário");
  document.querySelector(".modal-mascot").src = "/static/icons/pleading.png";
  $("publish-modal").showModal();
}

async function confirmPublish() {
  const finding = state.publishing;
  if (!finding) return;
  $("modal-confirm").disabled = true;
  $("modal-confirm").replaceChildren(spinner(), "Publicando");
  try {
    const updated = await api("POST", `/api/findings/${finding.id}/publish`);
    Object.assign(finding, updated);
    $("modal-confirm").replaceChildren(icon("check"), "Publicado");
    await fx.celebratePublish(document.querySelector(".modal-mascot"));
    await new Promise((resolve) => setTimeout(resolve, 450));
    $("publish-modal").close();
    toast("Comentário publicado no PR");
    renderFilters();
    renderFindings();
    loadHistory();
  } catch (error) {
    $("modal-confirm").disabled = false;
    $("modal-confirm").replaceChildren(icon("send"), "Publicar comentário");
    toast(error.message, "error");
  } finally {
    state.publishing = null;
  }
}

function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
}

function inlineMarkdown(text) {
  return escapeHtml(text)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
}

function renderMarkdown(markdown) {
  const parts = [];
  let list = null;
  let code = null;
  const closeList = () => { if (list) { parts.push(`<ul>${list.join("")}</ul>`); list = null; } };
  for (const line of markdown.split("\n")) {
    if (line.startsWith("```")) {
      if (code) { parts.push(`<pre>${escapeHtml(code.join("\n"))}</pre>`); code = null; }
      else { closeList(); code = []; }
      continue;
    }
    if (code) { code.push(line); continue; }
    const heading = line.match(/^(#{1,3})\s+(.*)$/);
    const item = line.match(/^\s*[-*]\s+(.*)$/);
    if (heading) { closeList(); parts.push(`<h${heading[1].length}>${inlineMarkdown(heading[2])}</h${heading[1].length}>`); }
    else if (item) { (list ||= []).push(`<li>${inlineMarkdown(item[1])}</li>`); }
    else if (line.trim()) { closeList(); parts.push(`<p>${inlineMarkdown(line)}</p>`); }
    else closeList();
  }
  if (code) parts.push(`<pre>${escapeHtml(code.join("\n"))}</pre>`);
  closeList();
  return parts.join("");
}

function renderReport() {
  const node = $("view-report");
  const markdown = state.review.report_markdown;
  if (!markdown) {
    node.replaceChildren(h("p", { class: "findings-empty" },
      state.review.status === "done" ? "O review não gerou relatório." : "O relatório aparece quando o review terminar."));
    return;
  }
  node.innerHTML = renderMarkdown(markdown);
}

function themeThumb(value) {
  return h("span", { class: "theme-thumb", "data-preview": value, "aria-hidden": "true" },
    h("span", { class: "thumb-bar" }), h("span", { class: "thumb-line" }), h("span", { class: "thumb-line short" }),
    h("span", { class: "thumb-pill" }));
}

function renderSettings() {
  $("theme-options").replaceChildren(...THEMES.map(({ value, label }) => h("button", {
    type: "button",
    role: "radio",
    class: "theme-card",
    "aria-checked": String(settings.theme === value),
    onclick: (event) => {
      const rect = event.currentTarget.getBoundingClientRect();
      updateSettings({ theme: value }, { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 });
      renderSettings();
    },
  }, themeThumb(value), h("span", { class: "theme-label" }, label))));

  const preset = ACCENTS.find(({ value }) => value === settings.accent);
  const pick = (value) => { updateSettings({ accent: value }); renderSettings(); renderLauncher(); };
  const swatches = ACCENTS.map(({ value, label }) => {
    const swatch = h("button", {
      type: "button",
      role: "radio",
      class: "swatch",
      "data-value": value,
      "aria-checked": String(settings.accent === value),
      "aria-label": label,
      title: label,
      onclick: () => pick(value),
    }, icon("check"));
    if (value !== "mono") swatch.style.setProperty("--swatch", value);
    return swatch;
  });
  const customInput = h("input", {
    type: "color",
    id: "accent-custom",
    class: "color-anchor",
    tabindex: "-1",
    "aria-hidden": "true",
    value: preset || settings.accent === "mono" ? "#d9775a" : settings.accent,
  });
  customInput.addEventListener("input", () => pick(customInput.value));
  const custom = h("button", {
    type: "button",
    class: "swatch swatch-custom",
    title: "Escolher outra cor",
    "aria-label": "Escolher outra cor",
    "aria-checked": String(!preset),
    onclick: () => customInput.showPicker ? customInput.showPicker() : customInput.click(),
  }, icon(preset ? "plus" : "check"));
  if (!preset) custom.style.setProperty("--swatch", settings.accent);
  $("accent-options").replaceChildren(...swatches, custom, customInput);
  $("accent-name").textContent = preset ? preset.label : `Personalizada ${settings.accent}`;
}

function openSettings() {
  $("settings").showModal();
  $("settings").focus();
  renderSettings();
}

const PAGES = ["review", "history", "usage", "quality", "rules", "daemon"];
let insights;
let rules;
let ops;

function showPage(page, updateHash = true) {
  for (const name of PAGES) $(`page-${name}`).hidden = name !== page;
  for (const link of document.querySelectorAll(".topnav-link")) {
    if (link.dataset.page === page) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  $("crumb").hidden = page !== "review";
  document.querySelector(".crumb-sep").hidden = page !== "review";
  if (page === "review") $("crumb").textContent = state.review ? `${shortRepo(state.review.repo)}#${state.review.pr}` : "Novo review";
  const reviewHash = state.reviewId ? `#review=${state.reviewId}` : state.autoId ? `#auto=${state.autoId}` : "#";
  if (updateHash) history.replaceState(null, "", page === "review" ? reviewHash : `#${page}`);
  if (page === "history") insights.loadHistoryPage();
  if (page === "usage") insights.loadUsagePage();
  if (page === "quality") insights.loadQualityPage();
  if (page === "rules") rules.loadRulesPage();
  if (page === "daemon") ops.loadDaemonPage();
}

function routeFromHash() {
  const review = location.hash.match(/review=(\d+)/);
  if (review) return openReview(Number(review[1]));
  const auto = location.hash.match(/auto=(\d+)/);
  if (auto) return openAutoReview(Number(auto[1]));
  const page = location.hash.replace("#", "");
  showPage(PAGES.includes(page) ? page : "review", false);
}

async function init() {
  insights = createInsights({ api, h, renderSegmented, toast, openReview, openAutoReview, money, renderMarkdown });
  ops = createOps({ api, h, toast, money, mascot, openReview, onActivityEnd: loadHistory });
  ops.start();
  rules = createRules({ api, h, toast, renderSegmented });
  rules.start();
  createNotifications({ api, h, toast }).start();
  window.addEventListener("hashchange", routeFromHash);
  $("toggle-pause").addEventListener("click", () => ops.togglePause());
  $("refresh-quality").addEventListener("click", (event) => insights.refreshQuality(event.currentTarget));
  $("generate-digest").addEventListener("click", (event) => insights.generateDigest(event.currentTarget));
  for (const link of document.querySelectorAll(".topnav-link")) {
    link.addEventListener("click", () => showPage(link.dataset.page));
  }
  initSettings();
  $("open-settings").addEventListener("click", openSettings);
  $("close-settings").addEventListener("click", () => $("settings").close());
  $("settings").addEventListener("click", (event) => { if (event.target === $("settings")) $("settings").close(); });
  fx.attachMascot(document.querySelector(".empty-mark"), "investigating");
  fx.attachLogoSpin(document.querySelector(".brand-mark"));
  $("launcher").addEventListener("submit", onStart);
  $("rerun").prepend(icon("reload"));
  $("rerun").append(icon("chevron"));
  $("rerun").addEventListener("click", () => toggleRerunMenu($("rerun-options").hidden));
  $("rerun-new").addEventListener("click", () => onRerun(true));
  $("rerun-full").addEventListener("click", () => onRerun(false));
  document.addEventListener("pointerdown", (event) => { if (!event.target.closest(".menu")) toggleRerunMenu(false); });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("rerun-options").hidden) { toggleRerunMenu(false); $("rerun").focus(); }
  });
  $("pr-url").addEventListener("input", onUrlInput);
  $("severity-filter").addEventListener("change", (event) => { state.severityFilter = event.target.value; renderFindings(); });
  $("source-filter").addEventListener("change", (event) => { state.sourceFilter = event.target.value; renderFindings(); });
  for (const tab of document.querySelectorAll(".tab")) {
    tab.addEventListener("click", () => { state.view = tab.dataset.view; renderRun(); });
  }
  $("modal-cancel").addEventListener("click", () => $("publish-modal").close());
  $("modal-confirm").addEventListener("click", confirmPublish);
  $("publish-modal").addEventListener("close", () => { state.publishing = null; });

  try {
    state.options = await api("GET", "/api/options");
  } catch (error) {
    showFormError(`Não consegui falar com o servidor: ${error.message}`);
    return;
  }
  renderLauncher();
  await loadHistory();
  routeFromHash();
}

init();
