import assert from "node:assert/strict";
import { test } from "node:test";

import { formatCents, parseCents } from "../../divvy_ui/static/js/money.js";

test("parses amounts into exact integer cents", () => {
  assert.equal(parseCents("1234.50"), 123450n);
  assert.equal(parseCents("-0.05"), -5n);
  assert.equal(parseCents("123456789012.34"), 12345678901234n);
  assert.equal(parseCents("7"), 700n);
});

test("rejects anything that is not a plain two-decimal amount", () => {
  for (const bad of ["", "abc", "1,000", "1.234", "1e3", "--1"]) assert.equal(parseCents(bad), null);
});

test("formats cents with grouping and sign", () => {
  assert.equal(formatCents(12345678901234n), "$123,456,789,012.34");
  assert.equal(formatCents(-5n), "-$0.05");
  assert.equal(formatCents(0n), "$0.00");
});
