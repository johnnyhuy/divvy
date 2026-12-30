// Global keyboard handling. Typing in a field never triggers a shortcut.
import { $, h } from "./dom.js";
import { dialogOpen, openDialog, undoLast, wireDialog } from "./layers.js";

const mac = /Mac|iPhone|iPad/.test(navigator.platform);
const MOD = mac ? "⌘" : "Ctrl";

const HELP = [
  [["Q"], "Add a task"],
  [[MOD, "K"], "Search tasks and actions"],
  [["/"], "Search"],
  [["G", "I"], "Go to Inbox"],
  [["G", "T"], "Go to Today"],
  [["G", "U"], "Go to Upcoming"],
  [["G", "H"], "Go to Holdings"],
  [["J"], "Next task (or ↓)"],
  [["K"], "Previous task (or ↑)"],
  [["Enter"], "Open the focused task"],
  [["E"], "Complete the focused task"],
  [["Delete"], "Delete the focused task"],
  [[MOD, "Z"], "Undo"],
  [[MOD, "Enter"], "Save the open task"],
  [["M"], "Collapse or show the sidebar"],
  [["?"], "Show this help"],
  [["Esc"], "Close the top layer"],
];

const typing = (target) =>
  target.closest("input, textarea, select, [contenteditable]:not([contenteditable=false])");

export function createHelp() {
  const dialog = $("#help");
  wireDialog(dialog);
  $("#help-keys").replaceChildren(
    ...HELP.map(([keys, label]) =>
      h("div", {}, h("dt", {}, ...keys.map((key) => h("kbd", {}, key))), h("dd", {}, label)),
    ),
  );
  $("#search-kbd").textContent = mac ? "⌘K" : "Ctrl K";
  return (opener) => openDialog(dialog, { opener });
}

export function wireShortcuts({ enabled, add, search, help, go, views, toggleRail }) {
  let chord = 0;
  document.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || event.isComposing) return;
    const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    const mod = event.metaKey || event.ctrlKey;

    if (mod && key === "k" && !event.altKey) {
      // The palette toggles itself; never stack it on another layer.
      if (dialogOpen() && !$("#palette").open) return;
      event.preventDefault();
      search();
      return;
    }
    if (dialogOpen() || document.body.classList.contains("drawer-open")) return;
    if (typing(event.target)) return;
    if (mod && key === "z" && !event.shiftKey) {
      event.preventDefault();
      undoLast();
      return;
    }
    if (mod || event.altKey) return;

    if (key === "ArrowDown" || key === "ArrowUp") {
      if (!$("#task-view").contains(event.target) && event.target !== $("#main") && event.target !== document.body) return;
      if ($("#task-view").hidden) return;
      event.preventDefault();
      views.move(key === "ArrowDown" ? 1 : -1);
      return;
    }
    if (key === "Delete" || (key === "Backspace" && event.target.closest(".task"))) {
      if (views.act("delete")) event.preventDefault();
      return;
    }
    if (!enabled()) return;

    if (Date.now() - chord < 1500) {
      chord = 0;
      const target = { i: "inbox", t: "today", u: "upcoming", h: "holdings" }[key];
      if (target) {
        event.preventDefault();
        go(target);
        return;
      }
    }
    const actions = {
      q: add,
      "/": search,
      "?": help,
      m: toggleRail,
      g: () => (chord = Date.now()),
      j: () => views.move(1),
      k: () => views.move(-1),
      e: () => views.act("complete"),
    };
    if (actions[key] && !event.repeat) {
      event.preventDefault();
      actions[key]();
    }
  });
}
