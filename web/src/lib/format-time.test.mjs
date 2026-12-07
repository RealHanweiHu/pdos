import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url)), ts = createRequire(path.join(dir, "../../package.json"))("typescript");
const mod = new Module(path.join(dir, "format-time.ts"));
mod._compile(ts.transpileModule(readFileSync(mod.id, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, mod.id);
const { formatDay, formatMoment, localHour, weekdayText, zonedInstant, zonedLocal } = mod.exports;
const now = new Date("2026-11-29T16:00:00Z");

test("an instant reads the same wherever it is shown: the viewer's zone, short or long", () => {
  const promised = "2026-11-29T10:00:00+00:00";
  // The walkthrough's case: one panel said 02:00 (viewer) and the next 10:00 (UTC).
  assert.equal(formatMoment(promised, { timeZone: "America/Los_Angeles", now }), "11月29日 02:00");
  assert.equal(formatMoment(promised, { timeZone: "Asia/Shanghai", now }), "11月29日 18:00");
  assert.equal(formatMoment(promised, { timeZone: "Asia/Shanghai", now, form: "long" }), "2026年11月29日 18:00");
  assert.equal(formatDay(promised, { timeZone: "Asia/Shanghai", now }), "11月29日");
  // Past midnight in the viewer's zone the day moves with it.
  assert.equal(formatDay("2026-11-29T20:30:00Z", { timeZone: "Asia/Shanghai", now }), "11月30日");
});

test("a calendar date keeps its day in every zone, and another year is always written out", () => {
  for (const timeZone of ["America/Los_Angeles", "Asia/Shanghai", "UTC"]) {
    assert.equal(formatDay("2026-12-01", { timeZone, now }), "12月1日");
    assert.equal(formatMoment("2026-12-01", { timeZone, now }), "12月1日");
  }
  assert.equal(formatDay("2027-01-05", { timeZone: "Asia/Shanghai", now }), "2027年1月5日");
  assert.equal(formatMoment("2025-03-02T01:05:00Z", { timeZone: "UTC", now }), "2025年3月2日 01:05");
});

test("missing or unreadable values say so instead of showing Invalid Date; an unknown zone falls back", () => {
  for (const value of [null, undefined, "", "not a time"]) assert.equal(formatMoment(value, { now }), "未定");
  assert.equal(formatDay(null, { now, empty: "未知" }), "未知");
  assert.match(formatMoment("2026-11-29T10:00:00Z", { timeZone: "Not/AZone", now }), /^11月(29|30)日 \d{2}:\d{2}$/);
  assert.equal(localHour(new Date("2026-12-02T14:00:00Z"), "Asia/Shanghai"), 22);
  assert.equal(weekdayText(new Date("2026-12-02T14:00:00Z"), "Asia/Shanghai"), "周三");
});

test("a typed time is stored with its zone's offset, also across daylight saving, and reads back", () => {
  assert.equal(zonedInstant("2026-12-08T18:00", "Asia/Shanghai"), "2026-12-08T18:00:00+08:00");
  assert.equal(zonedInstant("2026-07-01T09:30", "America/Los_Angeles"), "2026-07-01T09:30:00-07:00");
  assert.equal(zonedInstant("2026-12-01T09:30", "America/Los_Angeles"), "2026-12-01T09:30:00-08:00");
  assert.equal(zonedInstant("2026-12-08T18:00", "UTC"), "2026-12-08T18:00:00+00:00");
  assert.equal(zonedInstant("2026-12-08", "Asia/Shanghai"), null);
  assert.equal(zonedInstant("2026-12-08T18:00", "Not/AZone"), null);
  assert.equal(zonedLocal("2026-12-08T10:00:00Z", "Asia/Shanghai"), "2026-12-08T18:00");
  assert.equal(zonedLocal("not a time", "Asia/Shanghai"), "");
});
