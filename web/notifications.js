import { ago } from "./ops.js";

const POLL_MS = 15000;
const JOB_LABELS = { queued: "Na fila", running: "Em review", done: "Revisado", skipped: "Pulado", error: "Falhou" };
const BASE_TITLE = document.title;

let audio;

function unlockAudio() {
  audio ??= new AudioContext();
  if (audio.state === "suspended") audio.resume();
}

function chime() {
  if (!audio || audio.state !== "running") return;
  const now = audio.currentTime;
  for (const [frequency, offset] of [[880, 0], [1318.5, 0.13]]) {
    const oscillator = audio.createOscillator();
    const gain = audio.createGain();
    oscillator.type = "sine";
    oscillator.frequency.value = frequency;
    gain.gain.setValueAtTime(0.0001, now + offset);
    gain.gain.exponentialRampToValueAtTime(0.2, now + offset + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + offset + 0.7);
    oscillator.connect(gain).connect(audio.destination);
    oscillator.start(now + offset);
    oscillator.stop(now + offset + 0.75);
  }
}

export function createNotifications({ api, h, toast }) {
  const dialog = document.getElementById("notifications");
  const bell = document.getElementById("open-notifications");
  const badge = document.getElementById("bell-badge");
  let data = { items: [], unread: 0 };
  let lastId = null;

  function pullLabel(item) {
    return `${item.repo.split("/")[1]}#${item.pr}`;
  }

  function renderBadge() {
    badge.hidden = !data.unread;
    badge.textContent = data.unread > 9 ? "9+" : String(data.unread);
    bell.setAttribute("aria-label", data.unread ? `Notificações, ${data.unread} novas` : "Notificações");
    document.title = data.unread ? `(${data.unread}) ${BASE_TITLE}` : BASE_TITLE;
  }

  function renderList() {
    const list = document.getElementById("notification-list");
    if (!data.items.length) {
      list.replaceChildren(h("li", { class: "notification-empty" }, "Nenhum pedido de review nos últimos 3 dias."));
      return;
    }
    list.replaceChildren(...data.items.map((item) => h("li", {},
      h("a", { class: "notification", href: item.url || `https://github.com/${item.repo}/pull/${item.pr}`, target: "_blank", rel: "noreferrer", "data-unread": String(!item.read_at) },
        h("span", { class: "notification-text" },
          h("strong", {}, item.actor || "Alguém"), " pediu review em ", h("span", { class: "mono" }, pullLabel(item))),
        item.title ? h("span", { class: "notification-title" }, item.title) : null,
        h("span", { class: "notification-meta" },
          h("span", {}, ago(item.created_at)),
          item.job_status ? h("span", { class: "notification-status", "data-status": item.job_status }, JOB_LABELS[item.job_status] || item.job_status) : null)))));
  }

  function announce(fresh) {
    chime();
    bell.classList.remove("ringing");
    void bell.offsetWidth;
    bell.classList.add("ringing");
    const first = fresh[0];
    toast(fresh.length > 1
      ? `${fresh.length} novos pedidos de review`
      : `${first.actor || "Alguém"} pediu review em ${pullLabel(first)}`);
  }

  async function refresh() {
    try {
      data = await api("GET", "/api/notifications");
    } catch (error) {
      return;
    }
    const newest = data.items.reduce((max, item) => Math.max(max, item.id), 0);
    if (lastId !== null) {
      const fresh = data.items.filter((item) => item.id > lastId && !item.read_at);
      if (fresh.length) announce(fresh);
    }
    lastId = Math.max(lastId ?? 0, newest);
    renderBadge();
    if (dialog.open) renderList();
  }

  async function open() {
    renderList();
    dialog.showModal();
    dialog.focus();
    if (!data.unread) return;
    try {
      data = await api("POST", "/api/notifications/read");
      renderBadge();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function start() {
    bell.addEventListener("click", open);
    document.getElementById("close-notifications").addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
    dialog.addEventListener("close", renderList);
    for (const type of ["pointerdown", "keydown"]) window.addEventListener(type, unlockAudio, { once: true });
    refresh();
    setInterval(refresh, POLL_MS);
  }

  return { start, refresh };
}
