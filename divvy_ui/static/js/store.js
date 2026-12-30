// Personal tasks, kept in this browser's localStorage. No DOM.

export const KEY = "divvy.tasks.v1";

const empty = () => ({ tasks: [], projects: [] });
const clone = (value) => JSON.parse(JSON.stringify(value));
const newId = () =>
  `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

function cleanDue(due) {
  if (!due || !/^\d{4}-\d{2}-\d{2}$/.test(due.date)) return null;
  const time = /^([01]\d|2[0-3]):[0-5]\d$/.test(due.time || "") ? due.time : null;
  return { date: due.date, time };
}

/** reminder: null uses the default lead time, "none" is off, a number is minutes before. */
function cleanReminder(reminder) {
  if (reminder === "none") return "none";
  return Number.isInteger(reminder) && reminder >= 0 ? reminder : null;
}

function cleanTask(task) {
  return {
    id: String(task.id),
    title: String(task.title).trim().slice(0, 500),
    notes: String(task.notes || "").slice(0, 4000),
    due: cleanDue(task.due),
    priority: [1, 2, 3].includes(task.priority) ? task.priority : 4,
    projectId: task.projectId || null,
    parentId: task.parentId || null,
    reminder: cleanReminder(task.reminder),
    createdAt: task.createdAt || new Date().toISOString(),
    completedAt: task.completedAt || null,
  };
}

function parse(raw) {
  const data = JSON.parse(raw);
  if (!Array.isArray(data.tasks) || !Array.isArray(data.projects)) throw new Error("shape");
  return {
    tasks: data.tasks.filter((task) => task && task.id && task.title).map(cleanTask),
    projects: data.projects.filter((p) => p && p.id && p.name).map((p) => ({ id: p.id, name: p.name })),
  };
}

export function createStore(storage) {
  let data = empty();
  let recovered = false;
  const listeners = new Set();

  function load() {
    if (!storage) return;
    const raw = storage.getItem(KEY);
    if (raw === null) {
      data = empty();
      return;
    }
    try {
      data = parse(raw);
    } catch {
      storage.setItem(`${KEY}.backup`, raw);
      storage.setItem(KEY, JSON.stringify(empty()));
      data = empty();
      recovered = true;
    }
  }

  function notify() {
    listeners.forEach((listener) => listener());
  }

  // Re-read before writing so another tab's changes are kept.
  function commit(change) {
    load();
    const next = clone(data);
    const result = change(next);
    if (storage) {
      try {
        storage.setItem(KEY, JSON.stringify(next));
      } catch {
        throw new Error("Your change could not be saved. Browser storage may be full.");
      }
    }
    data = next;
    notify();
    return result;
  }

  function projectId(draft, name) {
    if (!name || !name.trim()) return null;
    const wanted = name.trim().slice(0, 40);
    const found = draft.projects.find((p) => p.name.toLowerCase() === wanted.toLowerCase());
    if (found) return found.id;
    const project = { id: newId(), name: wanted };
    draft.projects.push(project);
    return project.id;
  }

  const family = (draft, id) => draft.tasks.filter((t) => t.id === id || t.parentId === id);

  /** Restore exactly the tasks a change touched. */
  function undoFor(before, ids) {
    return () =>
      commit((draft) => {
        ids.forEach((id) => {
          const old = before.find((t) => t.id === id);
          const at = draft.tasks.findIndex((t) => t.id === id);
          if (!old) {
            if (at >= 0) draft.tasks.splice(at, 1);
          } else if (at >= 0) {
            draft.tasks[at] = old;
          } else {
            draft.tasks.splice(Math.min(before.indexOf(old), draft.tasks.length), 0, old);
          }
        });
      });
  }

  function change(mutate) {
    let before;
    let ids;
    const task = commit((draft) => {
      before = clone(draft.tasks);
      const result = mutate(draft);
      ids = result.ids;
      return result.task;
    });
    return { task, undo: undoFor(before, ids) };
  }

  function insert(draft, fields) {
    if (!String(fields.title || "").trim()) throw new Error("Give the task a name.");
    const task = cleanTask({
      ...fields,
      id: newId(),
      createdAt: null,
      completedAt: null,
      projectId: fields.projectId || projectId(draft, fields.project),
    });
    draft.tasks.push(task);
    return task;
  }

  function edit(id, mutate) {
    return change((draft) => {
      const task = draft.tasks.find((t) => t.id === id);
      if (!task) throw new Error("That task no longer exists.");
      return { task, ids: mutate(draft, task) };
    });
  }

  load();

  return {
    persistent: Boolean(storage),
    get recovered() {
      return recovered;
    },
    tasks: () => data.tasks,
    projects: () => data.projects,
    get: (id) => data.tasks.find((t) => t.id === id),
    reload() {
      load();
      notify();
    },
    subscribe(listener) {
      listeners.add(listener);
    },
    add: (fields) =>
      change((draft) => {
        const task = insert(draft, fields);
        return { task, ids: [task.id] };
      }),
    addSubtasks: (parentId, names) =>
      edit(parentId, (draft, parent) =>
        names
          .filter((name) => name.trim())
          .map((title) => insert(draft, { title, parentId, projectId: parent.projectId }).id),
      ),
    update: (id, fields) =>
      edit(id, (draft, task) => {
        if ("title" in fields && !fields.title.trim()) throw new Error("Give the task a name.");
        const next = { ...task, ...fields };
        if ("project" in fields) next.projectId = projectId(draft, fields.project);
        Object.assign(task, cleanTask(next));
        family(draft, id).forEach((t) => {
          t.projectId = task.projectId;
        });
        return family(draft, id).map((t) => t.id);
      }),
    complete: (id) =>
      edit(id, (draft) => {
        const open = family(draft, id).filter((t) => !t.completedAt);
        open.forEach((t) => {
          t.completedAt = new Date().toISOString();
        });
        return open.map((t) => t.id);
      }),
    reopen: (id) =>
      edit(id, (draft, task) => {
        task.completedAt = null;
        return [id];
      }),
    remove: (id) =>
      edit(id, (draft) => {
        const ids = family(draft, id).map((t) => t.id);
        draft.tasks = draft.tasks.filter((t) => !ids.includes(t.id));
        return ids;
      }),
  };
}

const sortKey = (task) =>
  `${task.due ? task.due.date : "9999"} ${task.due?.time || "99:99"} ${task.priority} ${task.createdAt}`;

/** Open tasks for a view, soonest first. today is an ISO date. */
export function selectView(tasks, view, today, projectId = null) {
  const match = {
    inbox: (t) => !t.projectId,
    today: (t) => t.due && t.due.date <= today,
    upcoming: (t) => t.due && t.due.date > today,
    project: (t) => t.projectId === projectId,
  }[view];
  return tasks
    .filter((t) => !t.completedAt && match(t))
    .sort((a, b) => sortKey(a).localeCompare(sortKey(b)));
}
