(() => {
  let settings = {};
  try {
    settings = JSON.parse(localStorage.getItem("pr-reviewer:settings") || "{}");
  } catch {
    settings = {};
  }
  const root = document.documentElement;
  const prefersLight = window.matchMedia("(prefers-color-scheme: light)").matches;
  const theme = settings.theme === "light" || settings.theme === "dark" ? settings.theme : prefersLight ? "light" : "dark";
  root.dataset.theme = theme;
  const fonts = {
    inter: "\"Inter\", ui-sans-serif, system-ui, sans-serif",
    plex: "\"IBM Plex Sans\", ui-sans-serif, system-ui, sans-serif",
    system: "ui-sans-serif, system-ui, sans-serif",
  };
  if (fonts[settings.font]) root.style.setProperty("--font-sans", fonts[settings.font]);
  if (settings.accent && /^#[0-9a-f]{6}$/i.test(settings.accent)) {
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(settings.accent.slice(i, i + 2), 16) / 255)
      .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
    const luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    root.style.setProperty("--accent-custom", settings.accent);
    root.style.setProperty("--accent-custom-contrast", luminance > 0.4 ? "#0a0a0a" : "#ffffff");
    root.dataset.accent = "custom";
  }
})();
