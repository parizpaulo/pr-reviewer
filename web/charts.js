import * as fx from "./fx.js";

const whole = new Intl.NumberFormat("pt-BR");
const LABEL_MIN_SHARE = 0.12;

export const percent = (value) => (value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`);

let tooltip;

function tooltipNode() {
  if (!tooltip) {
    tooltip = document.createElement("div");
    tooltip.className = "viz-tooltip";
    tooltip.setAttribute("role", "tooltip");
    tooltip.hidden = true;
    document.body.append(tooltip);
  }
  return tooltip;
}

function showTooltip(h, anchor, lines) {
  const node = tooltipNode();
  node.replaceChildren(...lines.map(({ value, label, tone }) => h("div", { class: "viz-tooltip-row" },
    tone ? h("span", { class: "viz-key", "data-tone": tone }) : null,
    h("strong", {}, value),
    label ? h("span", {}, label) : null)));
  node.hidden = false;
  const box = anchor.getBoundingClientRect();
  const width = node.offsetWidth;
  const left = Math.min(Math.max(8, box.left + box.width / 2 - width / 2), innerWidth - width - 8);
  const top = box.top - node.offsetHeight - 8;
  node.style.left = `${left}px`;
  node.style.top = `${top < 8 ? box.bottom + 8 : top}px`;
}

function styled(node, properties) {
  for (const [name, value] of Object.entries(properties)) node.style.setProperty(name, value);
  return node;
}

function hideTooltip() {
  if (tooltip) tooltip.hidden = true;
}

function withTooltip(h, node, lines) {
  node.setAttribute("tabindex", "0");
  node.setAttribute("aria-label", lines.map(({ value, label }) => [value, label].filter(Boolean).join(" ")).join(", "));
  const show = () => showTooltip(h, node, lines);
  node.addEventListener("pointerenter", show);
  node.addEventListener("focus", show);
  node.addEventListener("pointerleave", hideTooltip);
  node.addEventListener("blur", hideTooltip);
  return node;
}

export function legend(h, parts) {
  return h("ul", { class: "viz-legend" }, parts.map((part) => h("li", {},
    h("span", { class: "viz-swatch", "data-tone": part.tone }), part.label)));
}

export function splitBar(h, parts, { tall = false, name = "" } = {}) {
  const total = parts.reduce((sum, part) => sum + part.value, 0);
  const bar = h("div", { class: `viz-split${tall ? " is-tall" : ""}`, role: "img",
    "aria-label": `${name} ${parts.map((part) => `${part.label}: ${whole.format(part.value)}`).join(", ")}`.trim() });
  if (!total) {
    bar.append(h("span", { class: "viz-split-empty" }));
    return bar;
  }
  for (const part of parts.filter((item) => item.value > 0)) {
    const share = part.value / total;
    const segment = styled(h("span", { class: "viz-segment", "data-tone": part.tone },
      tall && share >= LABEL_MIN_SHARE ? whole.format(part.value) : null), { "flex-grow": part.value });
    withTooltip(h, segment, [{ value: whole.format(part.value), label: `${part.label} · ${percent(share)}`, tone: part.tone },
      ...(part.detail ? [{ value: "", label: part.detail }] : [])]);
    bar.append(segment);
  }
  fx.growIn([bar], "x");
  return bar;
}

export function meterList(h, items, { parts, figure, sub, note, empty }) {
  if (!items.length) return h("p", { class: "viz-empty" }, empty);
  return h("ul", { class: "viz-meters" }, items.map((item) => h("li", { class: "viz-meter" },
    h("div", { class: "viz-meter-head" },
      h("span", { class: "viz-meter-name" }, item.label, note?.(item)),
      h("span", { class: "viz-meter-figure" }, figure(item), h("span", { class: "viz-meter-sub" }, sub(item)))),
    splitBar(h, parts(item), { name: item.label }))));
}

export function columns(h, items, { parts, label, total, empty }) {
  const max = Math.max(0, ...items.map(total));
  if (!max) return h("p", { class: "viz-empty" }, empty);
  const bars = items.map((item) => {
    const value = total(item);
    const stack = styled(h("div", { class: "viz-stack" },
      parts(item).filter((part) => part.value > 0).map((part) => styled(h("span", {
        class: "viz-segment", "data-tone": part.tone,
      }), { "flex-grow": part.value }))), { height: `${(value / max) * 100}%` });
    const column = h("div", { class: "viz-column" },
      h("span", { class: "viz-column-value" }, value ? whole.format(value) : ""),
      h("div", { class: "viz-column-plot" }, stack),
      h("span", { class: "viz-column-label" }, label(item)));
    return withTooltip(h, column, [{ value: label(item), label: `${whole.format(value)} no total` },
      ...parts(item).map((part) => ({ value: whole.format(part.value), label: part.label, tone: part.tone }))]);
  });
  const chart = styled(h("div", { class: "viz-columns" }, bars), { "--columns": items.length });
  fx.growIn([...chart.querySelectorAll(".viz-stack")], "y");
  return chart;
}

export function table(h, caption, head, rows) {
  return h("details", { class: "viz-table" },
    h("summary", {}, caption),
    h("table", { class: "mini-table" },
      h("thead", {}, h("tr", {}, head.map((cell, index) => h("th", { class: index ? "num" : null }, cell)))),
      h("tbody", {}, rows.map((row) => h("tr", {}, row.map((cell, index) => h("td", { class: index ? "num" : null }, cell)))))));
}
