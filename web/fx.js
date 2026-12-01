import { motionEnabled } from "./settings.js";

const Motion = window.Motion;
const SNAPPY = { type: "spring", visualDuration: 0.35, bounce: 0.35 };
const SOFT = { type: "spring", visualDuration: 0.5, bounce: 0.18 };
const MOODS = ["happy", "cowboy", "shocked", "spiral", "lying", "angry", "pensive", "disguised", "pleading", "stressed"];

function live() {
  return Boolean(Motion) && motionEnabled();
}

function run(target, keyframes, options) {
  if (!live()) return Promise.resolve();
  return Promise.resolve(Motion.animate(target, keyframes, options));
}

export function dealIn(nodes) {
  if (!live() || !nodes.length) return;
  Motion.animate(
    nodes,
    { opacity: [0, 1], y: [28, 0], rotate: [-1.2, 0], scale: [0.98, 1] },
    { ...SOFT, delay: Motion.stagger(0.06) },
  );
}

export function growIn(nodes, axis) {
  if (!live() || !nodes.length) return;
  const scale = axis === "y" ? { scaleY: [0, 1] } : { scaleX: [0, 1] };
  requestAnimationFrame(() => Motion.animate(nodes, { ...scale, opacity: [0.4, 1] }, { ...SOFT, delay: Motion.stagger(0.04) }));
}

export function bump(node) {
  run(node, { scale: [1, 1.22, 1] }, { duration: 0.42, ease: [0.34, 1.56, 0.64, 1] });
}

export function ripple(dot) {
  if (!live()) return;
  const ring = document.createElement("span");
  ring.className = "ripple";
  dot.append(ring);
  run(ring, { scale: [1, 4.5], opacity: [0.7, 0] }, { duration: 0.9, ease: "easeOut" }).then(() => ring.remove());
}

function stampFace(card, face) {
  const stamp = document.createElement("img");
  stamp.className = "stamp";
  stamp.src = `/static/icons/${face}.png`;
  stamp.alt = "";
  card.append(stamp);
  return run(stamp, { scale: [2.6, 1], rotate: [-28, -8], opacity: [0, 1] }, { ...SNAPPY, bounce: 0.5 });
}

export async function approveAway(card, target) {
  if (!live()) return;
  await stampFace(card, "happy-face");
  const from = card.getBoundingClientRect();
  const to = target.getBoundingClientRect();
  const x = to.left + to.width / 2 - (from.left + from.width / 2);
  const y = to.top + to.height / 2 - (from.top + from.height / 2);
  card.style.transformOrigin = "center";
  card.style.zIndex = "5";
  await run(card,
    { x: [0, x * 0.25, x], y: [0, y - 60, y], scale: [1, 0.55, 0.08], opacity: [1, 1, 0], rotate: [0, -4, -10] },
    { duration: 0.62, ease: [0.55, 0, 0.35, 1] });
  bump(target);
}

export async function discardAway(card) {
  if (!live()) return;
  await stampFace(card, "lying-face");
  card.style.transformOrigin = "8% 0%";
  await run(card,
    { rotate: [0, -2, 9], y: [0, -6, 120], opacity: [1, 1, 0] },
    { duration: 0.55, ease: [0.5, 0, 0.75, 0] });
}

export function fadeAway(card) {
  return run(card, { opacity: [1, 0], scale: [1, 0.97] }, { duration: 0.18 });
}

export function toastIn(node) {
  run(node, { y: [24, 0], opacity: [0, 1], scale: [0.96, 1] }, SNAPPY);
}

export function celebratePublish(mascotImg) {
  if (!live()) {
    mascotImg.src = "/static/icons/happy.png";
    return Promise.resolve();
  }
  return run(mascotImg, { scale: [1, 0.6] }, { duration: 0.12 }).then(() => {
    mascotImg.src = "/static/icons/cowboy.png";
    return run(mascotImg, { scale: [0.6, 1.25, 1], rotate: [0, 14, 0] }, { ...SNAPPY, bounce: 0.55 });
  });
}

export function moveIndicator(container, indicator, selected, instant) {
  if (!selected) {
    indicator.hidden = true;
    return;
  }
  indicator.hidden = false;
  const box = container.getBoundingClientRect();
  const rect = selected.getBoundingClientRect();
  const left = `${rect.left - box.left}px`;
  const width = `${rect.width}px`;
  if (instant || !live() || !indicator.style.width) {
    indicator.style.left = left;
    indicator.style.width = width;
    return;
  }
  Motion.animate(indicator, { left, width }, { type: "spring", visualDuration: 0.3, bounce: 0.22 });
}

export function phasePop(node) {
  run(node, { scale: [0.6, 1] }, { ...SNAPPY, bounce: 0.6 });
}

export function attachMascot(img, restingMood) {
  let frame = 0;
  let resetTimer;
  const follow = (event) => {
    if (!live() || frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      const rect = img.getBoundingClientRect();
      const dx = (event.clientX - (rect.left + rect.width / 2)) / innerWidth;
      const dy = (event.clientY - (rect.top + rect.height / 2)) / innerHeight;
      Motion.animate(img, { rotate: dx * 28, x: dx * 18, y: dy * 12 }, { type: "spring", visualDuration: 0.6, bounce: 0.3 });
    });
  };
  window.addEventListener("pointermove", follow, { passive: true });
  img.addEventListener("click", () => {
    const mood = MOODS[Math.floor(Math.random() * MOODS.length)];
    clearTimeout(resetTimer);
    img.src = `/static/icons/${mood}.png`;
    run(img, { scaleY: [1, 0.78, 1.12, 1], scaleX: [1, 1.18, 0.94, 1] }, { duration: 0.5, ease: "easeOut" });
    resetTimer = setTimeout(() => { img.src = `/static/icons/${restingMood}.png`; }, 1400);
  });
}

export function attachLogoSpin(img) {
  img.addEventListener("pointerenter", () => {
    run(img, { rotate: [0, 360] }, { type: "spring", visualDuration: 0.7, bounce: 0.3 });
  });
}
