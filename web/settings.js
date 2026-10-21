const STORAGE_KEY = "pr-reviewer:settings";
const HEX = /^#[0-9a-f]{6}$/i;

export const ACCENTS = [
  { value: "mono", label: "Monocromático" },
  { value: "#d9775a", label: "Mascote" },
  { value: "#0070f3", label: "Azul" },
  { value: "#10b981", label: "Verde" },
  { value: "#8b5cf6", label: "Violeta" },
  { value: "#ec4899", label: "Rosa" },
];
export const THEMES = [
  { value: "system", label: "Sistema" },
  { value: "light", label: "Claro" },
  { value: "dark", label: "Escuro" },
];
export const FONTS = [
  { value: "geist", label: "Geist", family: "\"Geist\", ui-sans-serif, system-ui, sans-serif" },
  { value: "inter", label: "Inter", family: "\"Inter\", ui-sans-serif, system-ui, sans-serif" },
  { value: "plex", label: "IBM Plex", family: "\"IBM Plex Sans\", ui-sans-serif, system-ui, sans-serif" },
  { value: "system", label: "Sistema", family: "ui-sans-serif, system-ui, sans-serif" },
];

const systemLight = window.matchMedia("(prefers-color-scheme: light)");

function read() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
  } catch {
    return {};
  }
}

export const settings = { theme: "system", accent: "mono", font: "geist", ...read() };
delete settings.motion;

function save() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
  } catch {
    return;
  }
}

export function motionEnabled() {
  return true;
}

export function resolvedTheme() {
  if (settings.theme === "light" || settings.theme === "dark") return settings.theme;
  return systemLight.matches ? "light" : "dark";
}

function contrastFor(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.4 ? "#0a0a0a" : "#ffffff";
}

function applyAccent() {
  const root = document.documentElement;
  if (HEX.test(settings.accent)) {
    root.style.setProperty("--accent-custom", settings.accent);
    root.style.setProperty("--accent-custom-contrast", contrastFor(settings.accent));
    root.dataset.accent = "custom";
  } else {
    root.style.removeProperty("--accent-custom");
    root.style.removeProperty("--accent-custom-contrast");
    delete root.dataset.accent;
  }
}

function applyFont() {
  const font = FONTS.find(({ value }) => value === settings.font) || FONTS[0];
  if (font.value === "geist") document.documentElement.style.removeProperty("--font-sans");
  else document.documentElement.style.setProperty("--font-sans", font.family);
}

function applyTheme(origin) {
  const root = document.documentElement;
  const next = resolvedTheme();
  if (root.dataset.theme === next) return;
  const swap = () => { root.dataset.theme = next; };
  if (!origin || !document.startViewTransition) {
    swap();
    return;
  }
  const radius = Math.hypot(Math.max(origin.x, innerWidth - origin.x), Math.max(origin.y, innerHeight - origin.y));
  const transition = document.startViewTransition(swap);
  transition.ready.then(() => {
    root.animate(
      { clipPath: [`circle(0px at ${origin.x}px ${origin.y}px)`, `circle(${radius}px at ${origin.x}px ${origin.y}px)`] },
      { duration: 560, easing: "cubic-bezier(0.2, 0.8, 0.2, 1)", pseudoElement: "::view-transition-new(root)" },
    );
  });
}

export function update(changes, origin) {
  Object.assign(settings, changes);
  save();
  applyAccent();
  applyFont();
  applyTheme(origin);
}

systemLight.addEventListener("change", () => applyTheme());

export function init() {
  applyAccent();
  applyFont();
  applyTheme();
}
