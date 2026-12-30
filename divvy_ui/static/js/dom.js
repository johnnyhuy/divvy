export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

/** Build an element. Text children are inserted as text, never as HTML. */
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (key in el && typeof value !== "string") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.filter((child) => child !== null && child !== undefined && child !== false));
  return el;
}

// Original 20px line icons, drawn with a 1.6 stroke.
const ICONS = {
  menu: "M3 6h14M3 10h14M3 14h14",
  close: "M5 5l10 10M15 5L5 15",
  plus: "M10 4v12M4 10h12",
  add: "M10 2.5a7.5 7.5 0 100 15 7.5 7.5 0 000-15zM10 6.5v7M6.5 10h7",
  search: "M9 3.5a5.5 5.5 0 100 11 5.5 5.5 0 000-11zM13 13l4 4",
  inbox: "M3 11l2.2-6.5h9.6L17 11v4.5H3zM3 11h4l1.2 2h3.6L13 11h4",
  today: "M4 4.5h12v12H4zM4 8h12M7 2.5v3M13 2.5v3M7.5 12.2l1.8 1.8 3.4-3.4",
  upcoming: "M4 4.5h12v12H4zM4 8h12M7 2.5v3M13 2.5v3M7 11h.1M10 11h.1M13 11h.1M7 14h.1M10 14h.1",
  project: "M8.2 3.5L6.8 16.5M13.2 3.5l-1.4 13M4 7.5h12.5M3.5 12.5H16",
  holdings: "M3 6.5h14v10H3zM7 6.5v-3h6v3M3 11h14",
  cgt: "M3 16.5h14M5 13.5l3.5-4 3 2.5L16 5.5M12.5 5.5H16V9",
  historical: "M10 3a7 7 0 11-6.6 4.7M3 3.5v4h4M10 6.5V10l2.5 2",
  eofy: "M5 2.5h7l3 3v12H5zM12 2.5v3h3M7.5 9.5h5M7.5 12.5h5",
  settings: "M3 6h8M15 6h2M13 4v4M3 14h2M9 14h8M7 12v4",
  keyboard: "M2.5 5.5h15v9h-15zM5.5 8.5h.1M8.5 8.5h.1M11.5 8.5h.1M14.5 8.5h.1M6.5 11.5h7",
  panel: "M3 4h14v12H3zM8 4v12",
  trash: "M4 5.5h12M8 5.5v-2h4v2M5.5 5.5l.8 11h7.4l.8-11M8.5 8.5v5M11.5 8.5v5",
  bell: "M5 14V9a5 5 0 0110 0v5l1.5 1.5h-13zM8.5 17.5h3",
  check: "M5.5 10.5l3 3 6-6.5",
  clear: "M10 3.5a6.5 6.5 0 100 13 6.5 6.5 0 000-13zM7 10l2 2 4-4",
};

export function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 20 20");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", `icon icon-${name}`);
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

export const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
export const pause = (ms) =>
  new Promise((resolve) => setTimeout(resolve, reducedMotion() ? 0 : ms));
