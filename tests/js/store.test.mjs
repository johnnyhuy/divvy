import assert from "node:assert/strict";
import { test } from "node:test";

import { createStore, KEY, selectView } from "../../divvy_ui/static/js/store.js";

function memoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    map,
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
  };
}

const due = (date, time = null) => ({ date, time });
const titles = (tasks) => tasks.map((task) => task.title);

test("tasks and projects survive a reload, projects matched by name", () => {
  const storage = memoryStorage();
  const store = createStore(storage);
  store.add({ title: "A", project: "Tax" });
  store.add({ title: "B", project: "tax" });
  const reloaded = createStore(storage);
  assert.deepEqual(titles(reloaded.tasks()), ["A", "B"]);
  assert.equal(reloaded.projects().length, 1);
  assert.equal(reloaded.tasks()[0].projectId, reloaded.tasks()[1].projectId);
});

test("an empty title is rejected", () => {
  assert.throws(() => createStore(memoryStorage()).add({ title: "  " }));
});

test("edit, complete and delete can each be undone", () => {
  const store = createStore(memoryStorage());
  const { task } = store.add({ title: "A", priority: 2 });
  const edit = store.update(task.id, { title: "B" });
  edit.undo();
  assert.equal(store.get(task.id).title, "A");
  const done = store.complete(task.id);
  assert.ok(store.get(task.id).completedAt);
  done.undo();
  assert.equal(store.get(task.id).completedAt, null);
  const removed = store.remove(task.id);
  assert.equal(store.get(task.id), undefined);
  removed.undo();
  assert.equal(store.get(task.id).priority, 2);
});

test("undo only touches its own tasks", () => {
  const store = createStore(memoryStorage());
  const first = store.add({ title: "A" }).task;
  const done = store.complete(first.id);
  store.add({ title: "Later" });
  done.undo();
  assert.deepEqual(titles(store.tasks()), ["A", "Later"]);
});

test("subtasks follow their parent", () => {
  const store = createStore(memoryStorage());
  const parent = store.add({ title: "Move", project: "Home" }).task;
  store.addSubtasks(parent.id, ["Pack", "Label"]);
  assert.equal(store.tasks()[1].projectId, parent.projectId);
  const done = store.complete(parent.id);
  assert.ok(store.tasks().every((task) => task.completedAt));
  done.undo();
  store.remove(parent.id);
  assert.equal(store.tasks().length, 0);
});

test("two tabs sharing storage do not overwrite each other", () => {
  const storage = memoryStorage();
  const one = createStore(storage);
  const two = createStore(storage);
  one.add({ title: "A" });
  two.add({ title: "B" });
  one.reload(); // the app does this on the browser's storage event
  assert.deepEqual(titles(one.tasks()), ["A", "B"]);
});

test("unreadable data is backed up, not destroyed", () => {
  const storage = memoryStorage({ [KEY]: "{broken" });
  const store = createStore(storage);
  assert.equal(store.recovered, true);
  store.add({ title: "A" });
  assert.equal(storage.map.get(`${KEY}.backup`), "{broken");
});

test("without storage the list still works and says it is temporary", () => {
  const store = createStore(null);
  store.add({ title: "A" });
  assert.equal(store.persistent, false);
  assert.equal(store.tasks().length, 1);
});

test("a full disk surfaces an error and keeps the old list", () => {
  const storage = memoryStorage();
  const store = createStore(storage);
  store.add({ title: "A" });
  storage.setItem = () => {
    throw new Error("quota");
  };
  assert.throws(() => store.add({ title: "B" }), /could not be saved/);
  assert.deepEqual(titles(store.tasks()), ["A"]);
});

test("views: inbox, today with overdue, upcoming", () => {
  const store = createStore(memoryStorage());
  store.add({ title: "someday" });
  store.add({ title: "late", due: due("2026-12-01"), project: "Tax" });
  store.add({ title: "now", due: due("2026-12-30", "09:00") });
  store.add({ title: "next", due: due("2027-01-02") });
  const view = (name) => titles(selectView(store.tasks(), name, "2026-12-30"));
  assert.deepEqual(view("inbox"), ["now", "next", "someday"]);
  assert.deepEqual(view("today"), ["late", "now"]);
  assert.deepEqual(view("upcoming"), ["next"]);
  assert.deepEqual(titles(selectView(store.tasks(), "project", "2026-12-30", store.projects()[0].id)), ["late"]);
});
