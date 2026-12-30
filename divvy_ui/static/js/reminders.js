// Reminders while the app is open: desktop notifications if opted in, else in-app cards.
import { $, h } from "./dom.js";

export const SENT_KEY = "divvy.reminded.v1";
const DAY = 86_400_000;

/** Pure: which open tasks should remind now and have not already. */
export function dueReminders(tasks, settings, now, sent) {
  return tasks.flatMap((task) => {
    if (task.completedAt || !task.due) return [];
    const lead = task.reminder ?? (task.due.time ? settings.lead : "none");
    if (lead === "none") return [];
    const time = task.due.time || settings.dayTime;
    const [year, month, day] = task.due.date.split("-").map(Number);
    const [hour, minute] = time.split(":").map(Number);
    const at = new Date(year, month - 1, day, hour, minute).getTime() - lead * 60_000;
    const age = now.getTime() - at;
    if (age < 0 || age > DAY) return [];
    const key = `${task.id}|${task.due.date}T${time}|${lead}`;
    return sent[key] ? [] : [{ key, task }];
  });
}

export const notificationState = () =>
  "Notification" in window ? Notification.permission : "unsupported";

export function describeDue(task, now = new Date()) {
  const [year, month, day] = task.due.date.split("-").map(Number);
  const date = new Date(year, month - 1, day);
  const when =
    date.toDateString() === now.toDateString()
      ? "today"
      : date.toLocaleDateString("en-AU", { weekday: "short", day: "numeric", month: "short" });
  return task.due.time ? `Due ${when} at ${task.due.time}` : `Due ${when}`;
}

export function startReminders({ store, getSettings, storage, openTask }) {
  const stack = $("#reminder-stack");
  const memory = {};

  function readSent() {
    try {
      return { ...memory, ...JSON.parse(storage?.getItem(SENT_KEY) || "{}") };
    } catch {
      return { ...memory };
    }
  }

  function markSent(key) {
    memory[key] = Date.now();
    const sent = readSent();
    for (const [old, when] of Object.entries(sent)) {
      if (Date.now() - when > 7 * DAY) delete sent[old];
    }
    try {
      storage?.setItem(SENT_KEY, JSON.stringify(sent));
    } catch {
      // Kept in memory, so this tab still will not repeat it.
    }
  }

  function desktop(item) {
    if (!getSettings().notify || notificationState() !== "granted") return false;
    try {
      const note = new Notification(item.task.title, {
        body: describeDue(item.task),
        tag: item.key,
      });
      note.onclick = () => {
        window.focus();
        openTask(item.task.id);
        note.close();
      };
      return true;
    } catch {
      return false; // Some mobile browsers refuse page notifications.
    }
  }

  // In-app cards stay until handled, and come back after a reload until then.
  function card(item) {
    const node = h(
      "div",
      { class: "reminder-card", "data-key": item.key },
      h("strong", {}, item.task.title),
      h("span", {}, describeDue(item.task)),
    );
    const done = (open) => {
      markSent(item.key);
      node.remove();
      if (open) openTask(item.task.id);
    };
    node.append(
      h(
        "div",
        { class: "button-row" },
        h("button", { type: "button", class: "button small", onclick: () => done(true) }, "Open"),
        h("button", { type: "button", class: "button small quiet", onclick: () => done(false) }, "Dismiss"),
      ),
    );
    stack.append(node);
  }

  function check() {
    const due = dueReminders(store.tasks(), getSettings(), new Date(), readSent());
    const keys = new Set(due.map((item) => item.key));
    for (const node of [...stack.children]) {
      if (!keys.has(node.dataset.key)) node.remove();
    }
    for (const item of due) {
      if ([...stack.children].some((node) => node.dataset.key === item.key)) continue;
      if (desktop(item)) markSent(item.key);
      else card(item);
    }
  }

  // One tab at a time, so two tabs do not both raise a desktop notification.
  function tick() {
    if (navigator.locks) {
      navigator.locks.request("divvy-reminders", { ifAvailable: true }, (lock) => lock && check());
    } else {
      check();
    }
  }

  store.subscribe(tick);
  document.addEventListener("visibilitychange", tick);
  addEventListener("storage", (event) => event.key === SENT_KEY && tick());
  setInterval(tick, 15_000);
  tick();
  return tick;
}
