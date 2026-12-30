// Stacked modal dialogs, the mobile drawer, and toasts.
import { $, $$, h, pause } from "./dom.js";

const openers = new Map();

/** Re-find the opener after a list re-render, by its data-focus-key. */
function restoreFocus({ element, key }) {
  const target = element?.isConnected && element.offsetParent !== null
    ? element
    : key && $(`[data-focus-key="${CSS.escape(key)}"]`);
  (target || $("#main")).focus();
}

export function openDialog(dialog, { opener = document.activeElement, focus } = {}) {
  if (dialog.open) return;
  openers.set(dialog, { element: opener, key: opener?.dataset?.focusKey });
  dialog.classList.remove("closing");
  dialog.showModal();
  focus?.focus();
}

export async function closeDialog(dialog, { restore = true } = {}) {
  if (!dialog.open || dialog.classList.contains("closing")) return;
  dialog.classList.add("closing");
  await pause(140);
  dialog.close();
  dialog.classList.remove("closing");
  const opener = openers.get(dialog);
  openers.delete(dialog);
  if (restore && opener) restoreFocus(opener);
}

export const dialogOpen = () => Boolean($("dialog[open]"));

/** Close button, Escape and backdrop all go through `request`. */
export function wireDialog(dialog, request = () => closeDialog(dialog)) {
  dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    request();
  });
  dialog.addEventListener("keydown", (event) => {
    // Browsers may skip the cancel event on repeated Escape, so handle the key too.
    if (event.key === "Escape") {
      event.preventDefault();
      request();
    }
  });
  let downOnBackdrop = false;
  dialog.addEventListener("pointerdown", (event) => {
    downOnBackdrop = event.target === dialog;
  });
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog && downOnBackdrop) request();
    else if (event.target.closest("[data-close]")) request();
  });
}

const narrow = matchMedia("(max-width: 800px)");

export function setDrawer(open, { restore = true } = {}) {
  const wasOpen = document.body.classList.contains("drawer-open");
  document.body.classList.toggle("drawer-open", open);
  $("#scrim").hidden = !open;
  $("#drawer-open").setAttribute("aria-expanded", String(open));
  // While the drawer is up, the page behind it cannot be reached.
  $("#main").inert = open;
  $("#topbar").inert = open;
  if (open) $("#drawer-close").focus();
  else if (wasOpen && restore) $("#drawer-open").focus();
}

export function wireDrawer() {
  $("#drawer-open").addEventListener("click", () => setDrawer(true));
  $("#drawer-close").addEventListener("click", () => setDrawer(false));
  $("#scrim").addEventListener("click", () => setDrawer(false));
  narrow.addEventListener("change", () => setDrawer(false, { restore: false }));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && document.body.classList.contains("drawer-open")) {
      setDrawer(false);
    }
  });
}

let lastUndo = null;

export function toast(message, { undo } = {}) {
  const stack = $("#toast-stack");
  // Only one change can be undone at a time, so never leave a dead Undo button behind.
  $$(undo ? ".toast" : ".toast:not(.undoable)", stack).forEach((old) => old.remove());
  let timer;
  const node = h("div", { class: undo ? "toast undoable" : "toast" }, h("span", {}, message));
  const dismiss = async () => {
    clearTimeout(timer);
    node.classList.add("leaving");
    await pause(160);
    node.remove();
  };
  if (undo) {
    const run = () => {
      if (lastUndo !== run) return;
      lastUndo = null;
      try {
        undo();
      } catch (error) {
        toast(error.message);
      }
      dismiss();
    };
    lastUndo = run;
    node.append(h("button", { type: "button", class: "toast-undo", onclick: run }, "Undo"));
  }
  const start = () => (timer = setTimeout(dismiss, undo ? 8000 : 4000));
  node.addEventListener("pointerenter", () => clearTimeout(timer));
  node.addEventListener("pointerleave", start);
  node.addEventListener("focusin", () => clearTimeout(timer));
  node.addEventListener("focusout", start);
  start();
  stack.append(node);
}

export function undoLast() {
  lastUndo?.();
}
