import assert from "node:assert/strict";
import { test } from "node:test";

import { parseQuickAdd } from "../../divvy_ui/static/js/quickadd.js";

// Wednesday 30 December 2026, 10:00 local time.
const now = new Date(2026, 11, 30, 10, 0);
const parse = (text, options) => parseQuickAdd(text, { now, ...options });

test("plain text is left alone", () => {
  const result = parse("Email the sun screen supplier about sat exams 9");
  assert.equal(result.title, "Email the sun screen supplier about sat exams 9");
  assert.equal(result.due, null);
  assert.equal(result.priority, 4);
  assert.equal(result.project, null);
});

test("date, time, priority, project and reminder", () => {
  const result = parse("Call accountant tomorrow at 3:30pm p1 #Tax !1h");
  assert.equal(result.title, "Call accountant");
  assert.deepEqual(result.due, { date: "2026-12-31", time: "15:30" });
  assert.equal(result.priority, 1);
  assert.equal(result.project, "Tax");
  assert.equal(result.reminder, 60);
});

for (const [text, date] of [
  ["x today", "2026-12-30"],
  ["x tmr", "2026-12-31"],
  ["x friday", "2027-01-01"],
  ["x next wednesday", "2027-01-06"],
  ["x next week", "2027-01-04"],
  ["x in 3 days", "2027-01-02"],
  ["x in 2 weeks", "2027-01-13"],
  ["x in 2 months", "2027-02-28"],
  ["x 15 jan", "2027-01-15"],
  ["x on Jan 15th", "2027-01-15"],
  ["x 31/12", "2026-12-31"],
  ["x 1/2", "2027-02-01"],
  ["x 2027-07-01", "2027-07-01"],
]) {
  test(`date: ${text}`, () => {
    assert.equal(parse(text).due.date, date);
    assert.equal(parse(text).title, "x");
  });
}

test("impossible dates and times stay in the title", () => {
  for (const text of ["x 31 feb", "x 2027-02-30", "x at 25:00", "x 13pm"]) {
    assert.equal(parse(text).title, text);
    assert.equal(parse(text).due, null);
  }
});

test("a time without a date means the next time that happens", () => {
  assert.deepEqual(parse("x at 5pm").due, { date: "2026-12-30", time: "17:00" });
  assert.deepEqual(parse("x 9am").due, { date: "2026-12-31", time: "09:00" });
  assert.deepEqual(parse("x noon").due, { date: "2026-12-30", time: "12:00" });
});

test("a recognised word can be kept as text", () => {
  const result = parse("Read Today p2", { ignore: new Set(["today"]) });
  assert.equal(result.title, "Read Today");
  assert.equal(result.due, null);
  assert.equal(result.priority, 2);
});

test("tokens are only read as whole words", () => {
  const result = parse("Fix C# p10 todays notes");
  assert.equal(result.title, "Fix C# p10 todays notes");
});

test("names that look like shorthand stay in the title", () => {
  assert.equal(parse("Call Tom").due, null);
});
