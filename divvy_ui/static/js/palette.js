// Cmd/Ctrl+K: search tasks and run actions.
import { $, h, icon } from "./dom.js";
import { closeDialog, openDialog, wireDialog } from "./layers.js";

export function createPalette({ store, actions, openTask }) {
  const dialog = $("#palette");
  const input = $("#palette-input");
  const results = $("#palette-results");
  let items = [];
  let active = 0;
  let opener;

  function find(query) {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    const matches = (text) => words.every((word) => text.toLowerCase().includes(word));
    const projects = new Map(store.projects().map((p) => [p.id, p.name]));
    const tasks = words.length
      ? store
          .tasks()
          .filter((t) => matches(`${t.title} ${t.notes} ${projects.get(t.projectId) || ""}`))
          .slice(0, 20)
          .map((task) => ({
            label: task.title,
            hint: task.completedAt ? "Completed" : projects.get(task.projectId) || "Inbox",
            icon: task.completedAt ? "check" : "clear",
            run: () => openTask(task.id, opener),
          }))
      : [];
    return [...actions().filter((action) => matches(action.label)), ...tasks];
  }

  function highlight(index) {
    active = (index + items.length) % (items.length || 1);
    [...results.children].forEach((node, i) => node.setAttribute("aria-selected", String(i === active)));
    const node = results.children[active];
    if (items.length) {
      input.setAttribute("aria-activedescendant", node.id);
      node.scrollIntoView({ block: "nearest" });
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  }

  async function choose(item) {
    await closeDialog(dialog);
    item.run(opener);
  }

  function render() {
    items = find(input.value);
    results.replaceChildren(
      ...items.map((item, i) =>
        h(
          "li",
          { id: `result-${i}`, role: "option", onclick: () => choose(item), onpointermove: () => highlight(i) },
          icon(item.icon),
          h("span", {}, item.label),
          h("small", {}, item.hint || ""),
        ),
      ),
    );
    if (!items.length) results.append(h("li", { class: "no-results", role: "presentation" }, "No matching tasks or actions"));
    highlight(0);
  }

  wireDialog(dialog);
  input.addEventListener("input", render);
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      highlight(active + (event.key === "ArrowDown" ? 1 : -1));
    } else if (event.key === "Enter" && !event.isComposing && items[active]) {
      event.preventDefault();
      choose(items[active]);
    }
  });

  return {
    open(from = document.activeElement) {
      if (dialog.open) return closeDialog(dialog);
      opener = from;
      input.value = "";
      render();
      openDialog(dialog, { opener, focus: input });
    },
  };
}
