import assert from "node:assert/strict";
import { test } from "node:test";

import { dueReminders } from "../../divvy_ui/static/js/reminders.js";

const settings = { lead: 10, dayTime: "09:00" };
const at = (h, m = 0, day = 30) => new Date(2026, 11, day, h, m);
const task = (extra) => ({
  id: "t1",
  title: "A",
  completedAt: null,
  reminder: null,
  due: { date: "2026-12-30", time: "15:00" },
  ...extra,
});
const run = (t, now, sent = {}) => dueReminders([t], settings, now, sent);

test("uses the default lead time for timed tasks", () => {
  assert.equal(run(task(), at(14, 49)).length, 0);
  assert.equal(run(task(), at(14, 50)).length, 1);
});

test("a task's own lead time wins, and none turns it off", () => {
  assert.equal(run(task({ reminder: 60 }), at(14, 0)).length, 1);
  assert.equal(run(task({ reminder: "none" }), at(15, 0)).length, 0);
});

test("date-only tasks remind only when asked, at the chosen time", () => {
  const due = { date: "2026-12-30", time: null };
  assert.equal(run(task({ due }), at(12)).length, 0);
  assert.equal(run(task({ due, reminder: 0 }), at(9)).length, 1);
});

test("sent reminders are not repeated, but a new due time reminds again", () => {
  const [first] = run(task(), at(14, 55));
  assert.equal(run(task(), at(14, 56), { [first.key]: 1 }).length, 0);
  const moved = task({ due: { date: "2026-12-30", time: "16:00" } });
  assert.equal(run(moved, at(15, 55), { [first.key]: 1 }).length, 1);
});

test("completed tasks and reminders older than a day stay quiet", () => {
  assert.equal(run(task({ completedAt: "x" }), at(15)).length, 0);
  assert.equal(run(task(), at(14, 49, 31)).length, 1);
  assert.equal(run(task(), at(14, 51, 31)).length, 0);
});
