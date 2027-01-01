import test from "node:test";
import assert from "node:assert/strict";
import { formatCurrency, formatDate, formatINR, formatPercent } from "../src/lib/utils.ts";

test("formatCurrency formats INR using en-IN grouping and respects custom currency on null", () => {
  assert.equal(formatINR(125000), "₹1,25,000.00");
  assert.equal(formatCurrency(null, "USD"), "$0.00");
  assert.equal(formatCurrency("bad", "EUR"), "€0.00");
});

test("formatDate parses YYYY-MM-DD as local calendar date without UTC shift", () => {
  const formatted = formatDate("2026-09-15");
  assert.match(formatted, /15/);
  assert.match(formatted, /2026/);
  assert.equal(formatDate("invalid-date"), "");
  assert.equal(formatDate(null), "");
});

test("formatPercent formats signed percentages accurately", () => {
  assert.equal(formatPercent(12.345), "+12.35%");
  assert.equal(formatPercent(-4.5), "-4.50%");
  assert.equal(formatPercent(null), "0.00%");
});
