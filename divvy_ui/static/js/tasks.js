// Inbox, Today, Upcoming and project lists.
import { $, $$, h, icon, pause } from "./dom.js";
import { toast } from "./layers.js";
import { addDays, toISO } from "./quickadd.js";
import { selectView } from "./store.js";

const fmt = (iso, options) => {
  const [year, month, day] = iso.split("-").map(Number);
  return new Date(year, month - 1, day).toLocaleDateString("en-AU", options);
};

export function dayName(iso) {
  const now = new Date();
  if (iso === toISO(now)) return "Today";
  if (iso === toISO(addDays(now, 1))) return "Tomorrow";
  if (iso === toISO(addDays(now, -1))) return "Yesterday";
  const year = iso.startsWith(String(now.getFullYear())) ? undefined : "numeric";
  return fmt(iso, { weekday: "short", day: "numeric", month: "short", year });
}

const EMPTY = {
  inbox: ["Your Inbox is clear", "Put anything here that does not belong to a project yet."],
  today: ["Nothing due today", "Add a task for today, or enjoy the space."],
  upcoming: ["Nothing scheduled ahead", "Tasks with a future date line up here by day."],
  project: ["No open tasks in this project", "Add the next thing that needs doing."],
};

function emptyState(view, add) {
  const [heading, text] = EMPTY[view];
  return h(
    "div",
    { class: "empty-state" },
    icon(view === "project" ? "project" : view === "today" ? "clear" : view),
    h("h2", {}, heading),
    h("p", {}, text),
    h("button", { type: "button", class: "button primary", onclick: add }, "Add task"),
  );
}

export function createTaskViews({ store, openEditor }) {
  const root = $("#task-view");
  let route = { view: "today", projectId: null };
  let showDone = false;

  const addDefaults = () => ({
    date: route.view === "today" ? toISO(new Date()) : "",
    project: store.projects().find((p) => p.id === route.projectId)?.name || "",
  });
  const add = (event) => openEditor({ ...addDefaults(), opener: event?.currentTarget });

  async function complete(task, row) {
    if (row.classList.contains("completing")) return;
    row.classList.add("completing");
    await pause(320);
    try {
      const change = store.complete(task.id);
      toast("Task completed", { undo: change.undo });
    } catch (error) {
      row.classList.remove("completing");
      toast(error.message);
    }
  }

  function remove(task) {
    const change = store.remove(task.id);
    toast("Task deleted", { undo: change.undo });
  }

  function row(task) {
    const done = Boolean(task.completedAt);
    const today = toISO(new Date());
    const project = store.projects().find((p) => p.id === task.projectId);
    const parent = task.parentId && store.get(task.parentId);
    const meta = [];
    if (task.due) {
      const overdue = !done && task.due.date < today;
      const hideDay = route.view === "upcoming" || (route.view === "today" && task.due.date === today);
      const text = [hideDay ? "" : dayName(task.due.date), task.due.time || ""].filter(Boolean).join(" ");
      if (text) meta.push(h("span", { class: overdue ? "due overdue" : "due" }, icon("today"), overdue ? `Overdue ${text}` : text));
    }
    if (typeof task.reminder === "number") meta.push(h("span", {}, icon("bell"), "Reminder"));
    const children = store.tasks().filter((t) => t.parentId === task.id);
    if (children.length) {
      const finished = children.filter((t) => t.completedAt).length;
      meta.push(h("span", {}, `${finished}/${children.length} subtasks`));
    }
    if (parent) meta.push(h("span", {}, `Part of ${parent.title}`));
    if (project && route.view !== "project") meta.push(h("span", { class: "project" }, icon("project"), project.name));

    const node = h(
      "li",
      { class: `task${done ? " done" : ""}${task.parentId ? " sub" : ""}`, "data-id": task.id },
      h(
        "button",
        {
          type: "button",
          class: `check p${task.priority}`,
          "aria-label": `${done ? "Reopen" : "Complete"}: ${task.title}`,
          onclick: () => (done ? store.reopen(task.id) : complete(task, node)),
        },
        icon("check"),
      ),
      h(
        "button",
        {
          type: "button",
          class: "task-body",
          "data-focus-key": `task:${task.id}`,
          onclick: (event) => openEditor({ id: task.id, opener: event.currentTarget }),
        },
        h("span", { class: "task-title" }, task.title),
        meta.length || task.priority < 4
          ? h("span", { class: "task-meta" }, task.priority < 4 && h("span", { class: `flag p${task.priority}` }, `P${task.priority}`), ...meta)
          : null,
      ),
      h(
        "button",
        { type: "button", class: "icon-button row-delete", "aria-label": `Delete: ${task.title}`, onclick: () => remove(task) },
        icon("trash"),
      ),
    );
    return node;
  }

  // Subtasks sit under their parent when both are in the list.
  function nest(tasks) {
    const ids = new Set(tasks.map((t) => t.id));
    return tasks
      .filter((t) => !ids.has(t.parentId))
      .flatMap((parent) => [parent, ...tasks.filter((t) => t.parentId === parent.id)]);
  }

  const list = (tasks, label) =>
    h("ul", { class: "task-list", "aria-label": label }, ...nest(tasks).map(row));

  function group(heading, tasks) {
    return h("section", { class: "task-group" }, h("h2", {}, heading), list(tasks, heading));
  }

  function body(open) {
    const today = toISO(new Date());
    if (route.view === "today") {
      const late = open.filter((t) => t.due.date < today);
      const now = open.filter((t) => t.due.date === today);
      return late.length
        ? [group("Overdue", late), now.length ? group("Today", now) : null]
        : [list(now, "Today")];
    }
    if (route.view === "upcoming") {
      const days = [...new Set(open.map((t) => t.due.date))];
      return days.map((day) => {
        const name = dayName(day);
        const heading = name === "Tomorrow" ? `Tomorrow, ${fmt(day, { weekday: "short", day: "numeric", month: "short" })}` : name;
        return group(heading, open.filter((t) => t.due.date === day));
      });
    }
    return [list(open, "Tasks")];
  }

  function doneFor(tasks) {
    const today = toISO(new Date());
    const match = {
      inbox: (t) => !t.projectId,
      today: (t) => t.completedAt && toISO(new Date(t.completedAt)) === today,
      upcoming: () => false,
      project: (t) => t.projectId === route.projectId,
    }[route.view];
    return tasks.filter((t) => t.completedAt && match(t)).sort((a, b) => b.completedAt.localeCompare(a.completedAt));
  }

  function render() {
    const focused = document.activeElement;
    const inList = root.contains(focused);
    const key = inList ? focused.closest(".task")?.dataset.id : null;
    const index = inList ? $$(".task", root).indexOf(focused.closest(".task")) : -1;

    const tasks = store.tasks();
    const open = selectView(tasks, route.view, toISO(new Date()), route.projectId);
    const done = doneFor(tasks);
    root.replaceChildren(
      ...(open.length
        ? [...body(open).filter(Boolean), h("button", { type: "button", class: "add-inline", "data-focus-key": "add-inline", onclick: add }, icon("plus"), "Add task")]
        : [emptyState(route.view, add)]),
    );
    if (done.length) {
      root.append(
        h(
          "button",
          {
            type: "button",
            class: "done-toggle",
            "aria-expanded": String(showDone),
            "data-focus-key": "done-toggle",
            onclick: () => {
              showDone = !showDone;
              render();
              $(".done-toggle", root)?.focus();
            },
          },
          `${showDone ? "Hide" : "Show"} completed (${done.length})`,
        ),
      );
      if (showDone) root.append(list(done, "Completed"));
    }

    if (inList) {
      const rows = $$(".task", root);
      const same = key && rows.find((node) => node.dataset.id === key);
      const next = same || rows[Math.min(index, rows.length - 1)];
      (next ? $(".task-body", next) : $("button", root))?.focus();
    }
  }

  return {
    add,
    addDefaults,
    render,
    show(next) {
      if (next.view !== route.view || next.projectId !== route.projectId) showDone = false;
      route = next;
      root.replaceChildren();
      render();
    },
    move(step) {
      const bodies = $$(".task-body", root);
      if (!bodies.length) return;
      const at = bodies.indexOf(document.activeElement.closest(".task")?.querySelector(".task-body"));
      const next = at < 0 ? (step > 0 ? 0 : bodies.length - 1) : Math.max(0, Math.min(bodies.length - 1, at + step));
      bodies[next].focus();
    },
    act(action) {
      const node = document.activeElement.closest(".task");
      if (!node || !root.contains(node)) return false;
      const task = store.get(node.dataset.id);
      if (action === "delete") remove(task);
      else if (task.completedAt) store.reopen(task.id);
      else complete(task, node);
      return true;
    },
  };
}
