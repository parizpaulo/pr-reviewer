const POLL_MS = 30000;
const ACTIVE_POLL_MS = 8000;
const SERVICE_LABELS = { active: "Rodando", inactive: "Parado", failed: "Falhou", activating: "Subindo", unknown: "Desconhecido" };
const relative = new Intl.RelativeTimeFormat("pt-BR", { numeric: "auto" });

export function ago(iso) {
  if (!iso) return "nunca";
  const seconds = Math.round((new Date(iso).getTime() - Date.now()) / 1000);
  if (Math.abs(seconds) < 60) return relative.format(seconds, "second");
  if (Math.abs(seconds) < 3600) return relative.format(Math.round(seconds / 60), "minute");
  if (Math.abs(seconds) < 86400) return relative.format(Math.round(seconds / 3600), "hour");
  return relative.format(Math.round(seconds / 86400), "day");
}

export function createOps({ api, h, toast, money, mascot, openReview, onActivityEnd }) {
  let snapshot = null;
  let timer;
  let activeCount = 0;

  function renderActivity(items) {
    const banner = document.getElementById("activity-banner");
    banner.hidden = !items.length;
    banner.replaceChildren(...items.map((item) => {
      const pull = `${item.repo.split("/")[1]}#${item.pr}`;
      const who = item.source === "auto"
        ? `review automático${item.requester ? ` pedido por ${item.requester}` : ""}`
        : "review pela interface";
      const action = item.source === "ui"
        ? h("button", { type: "button", class: "activity-link", onclick: () => openReview(item.ui_id) }, "Acompanhar")
        : h("a", { class: "activity-link", href: `https://github.com/${item.repo}/pull/${item.pr}`, target: "_blank", rel: "noreferrer" }, "Abrir PR");
      return h("p", { class: "activity-line" },
        mascot("spiral", "spinning"),
        h("span", { class: "activity-text" },
          h("span", { class: "mono" }, pull), ` em ${who}, começou ${ago(item.started_at)}`,
          item.title ? h("span", { class: "activity-title" }, item.title) : null),
        action);
    }));
  }

  function tone(data) {
    if (data.alerts.some((alert) => alert.tone === "danger")) return "danger";
    if (data.alerts.length) return "warning";
    return "ok";
  }

  function renderBanner(data) {
    const banner = document.getElementById("daemon-alerts");
    banner.hidden = !data.alerts.length;
    banner.dataset.tone = tone(data);
    banner.replaceChildren(...data.alerts.map((alert) => h("p", { class: "alert-line", "data-tone": alert.tone },
      mascot(alert.tone === "danger" ? "shocked-face" : "pensive-face"), alert.text)));
    document.getElementById("health-dot").dataset.tone = tone(data);
  }

  function stat(label, value, sub) {
    return h("div", { class: "stat" }, h("span", { class: "stat-label" }, label),
      h("span", { class: "stat-value stat-value-sm" }, value), sub ? h("span", { class: "stat-sub" }, sub) : null);
  }

  function renderPage(data) {
    const today = data.today;
    document.getElementById("daemon-stats").replaceChildren(
      stat("Serviço", data.paused ? "Pausado" : SERVICE_LABELS[data.service] || data.service,
        data.started_at ? `subiu ${ago(data.started_at)}` : null),
      stat("Último poll", ago(data.last_poll_at), `a cada ${data.poll_interval_seconds}s em ${data.repos} repos`),
      stat("Reviews hoje", `${today.runs}/${today.runs_limit}`),
      stat("Gasto hoje", money(today.cost_usd), today.budget_usd ? `de ${money(today.budget_usd)}` : null),
      stat("Login do gh", data.gh_ok ? "OK" : "Sem login"),
      stat("Sinais de qualidade", ago(data.last_feedback_at), "lidos a cada 30 min"),
    );
    const running = data.running;
    document.getElementById("daemon-running").replaceChildren(running
      ? h("p", { class: "running-line" }, mascot("spiral", "spinning"),
        h("span", {}, h("span", { class: "mono" }, `${running.repo.split("/")[1]}#${running.pr}`), ` em review, começou ${ago(running.started_at)}`))
      : h("p", { class: "ranking-empty" }, data.paused ? "Pausado. Nada roda até você retomar." : "Nenhum review rodando."));
    document.getElementById("daemon-queue").replaceChildren(...(data.queue.length
      ? data.queue.map((job) => h("li", { class: "ranking-row compact" },
        h("span", { class: "mono" }, `${job.repo.split("/")[1]}#${job.pr}`), h("span", { class: "muted" }, ago(job.created_at))))
      : [h("li", { class: "ranking-empty" }, "Fila vazia.")]));
    document.getElementById("daemon-errors").replaceChildren(...(data.recent_errors.length
      ? data.recent_errors.map((job) => h("li", { class: "ranking-row compact error-row" },
        h("span", {}, h("span", { class: "mono" }, `${job.repo.split("/")[1]}#${job.pr}`), h("span", { class: "error-reason" }, job.reason || "sem detalhe")),
        h("span", { class: "muted" }, ago(job.finished_at))))
      : [h("li", { class: "ranking-empty" }, "Nenhum erro recente.")]));
    const toggle = document.getElementById("toggle-pause");
    toggle.textContent = data.paused ? "Retomar" : "Pausar";
    toggle.classList.toggle("button-primary", data.paused);
  }

  async function refresh() {
    try {
      snapshot = await api("GET", "/api/daemon");
    } catch (error) {
      return;
    }
    renderBanner(snapshot);
    renderActivity(snapshot.activity || []);
    const count = (snapshot.activity || []).length;
    if (count < activeCount) onActivityEnd();
    activeCount = count;
    if (!document.getElementById("page-daemon").hidden) renderPage(snapshot);
  }

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      await refresh();
      schedule();
    }, activeCount ? ACTIVE_POLL_MS : POLL_MS);
  }

  async function togglePause() {
    if (!snapshot) return;
    try {
      snapshot = await api("POST", "/api/daemon/pause", { paused: !snapshot.paused });
      renderBanner(snapshot);
      renderPage(snapshot);
      toast(snapshot.paused ? "Daemon pausado" : "Daemon retomado");
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function start() {
    await refresh();
    schedule();
  }

  async function refreshNow() {
    await refresh();
    schedule();
  }

  return { start, refresh: refreshNow, togglePause, loadDaemonPage: refreshNow };
}
