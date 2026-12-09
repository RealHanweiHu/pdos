import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
const dir = path.dirname(fileURLToPath(import.meta.url)), web = path.resolve(dir, "../../../.."), dep = createRequire(path.join(web, "package.json")), ts = dep("typescript");
const cache = new Map();
function load(filename) {
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename); cache.set(filename, loaded);
  loaded.require = name => name === "react" ? dep("react") : name.startsWith("@/") ? load([".ts", ".tsx"].map(ext => path.join(web, "src", name.slice(2)) + ext).find(file => { try { readFileSync(file); return true; } catch { return false; } })) : dep(name);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, filename);
  return loaded.exports;
}
const { bareEntry, countText, defaultHomeArea, readPendingCount, shellPreferences } = load(path.join(dir, "shell-preferences.ts"));
const me = "11111111-1111-4111-8111-111111111111";

test("default home applies only to a bare entry and unknown values fall back to 我的工作", () => {
  const inbox = shellPreferences({ revision: 2, preferences: { default_home: "inbox", pending_reminders: false } });
  assert.deepEqual(inbox, { default_home: "inbox", pending_reminders: false });
  assert.equal(defaultHomeArea("", inbox), "inbox");
  const managerHome = shellPreferences({ preferences: { default_home: "cockpit" } });
  assert.equal(defaultHomeArea("", managerHome), "cockpit");
  assert.equal(defaultHomeArea("?area=work", managerHome), null);
  for (const search of ["?area=work", "?category=c", "?project=p", "?bench=products"]) assert.equal(defaultHomeArea(search, inbox), null, search);
  assert.equal(defaultHomeArea("", shellPreferences({ preferences: { default_home: "settings", pending_reminders: "yes" } })), null);
  assert.deepEqual(shellPreferences(null), { default_home: "work", pending_reminders: true });
  assert.equal(countText(120), "99+");
  // D341: only a bare entry waits for the saved home; any named page shows at once.
  assert.equal(bareEntry(""), true);
  for (const search of ["?area=work", "?category=c", "?project=p", "?bench=products"]) assert.equal(bareEntry(search), false, search);
});

test("pending count is the server's reminder number, read once with GET and shared, and refuses another person's or a partial read", async () => {
  const calls = [];
  const boards = (principal = me, counts = { decide: 5, do: 3, wait: 1, reminder: 9, late: 2 }) => ({ version: "personal-boards/v1", principal_id: principal, as_of: "2026-11-29T00:00:00Z", counts,
    kinds: { decide: 2, receive: 1, pai: 2, task: 2, verify: 4, risk: 0, commitment: 1, test: 0, external: 1, received: 0 }, truncated: [], unavailable_runs: 0, boards: { decide: [], do: [], wait: [] } });
  const api = async (route, body) => { calls.push([route, body]); return boards(); };
  assert.equal(await readPendingCount(api, me), 9);
  // D796: a page change asks again within the minute and reuses the read instead of re-reading.
  assert.equal(await readPendingCount(api, me), 9);
  assert.deepEqual(calls, [["v1/personal/boards", undefined]]);
  await assert.rejects(readPendingCount(async () => boards("22222222-2222-4222-8222-222222222222"), me));
  await assert.rejects(readPendingCount(async () => boards(me, { decide: 5, do: 3, wait: 1 }), me));
  // A failed read is not kept: the same caller's next read asks the server again.
  let attempts = 0;
  const flaky = async () => { attempts += 1; if (attempts === 1) throw new Error("offline"); return boards(); };
  await assert.rejects(readPendingCount(flaky, me));
  assert.equal(await readPendingCount(flaky, me), 9);
});

test("outside 我的工作 the badge waits for the page to settle; on 我的工作 or with a recent read it does not", async () => {
  const { boardsPage } = load(path.join(dir, "shell-preferences.ts"));
  assert.equal(boardsPage(""), true);
  assert.equal(boardsPage("?area=work"), true);
  for (const search of ["?area=projects", "?area=cockpit&project=p", "?area=knowledge"]) assert.equal(boardsPage(search), false, search);
  const person = "33333333-3333-4333-8333-333333333333";
  const page = { version: "personal-boards/v1", principal_id: person, as_of: "2026-12-06T00:00:00Z", counts: { decide: 1, do: 0, wait: 0, reminder: 4, late: 0 },
    kinds: { decide: 1, receive: 0, pai: 3, task: 0, verify: 0, risk: 0, commitment: 0, test: 0, external: 0, received: 0 }, truncated: [], unavailable_runs: 0 };
  const order = [];
  const api = async route => { order.push(route); return page; };
  let settled = 0;
  const settle = async () => { settled += 1; order.push("settled"); };
  assert.equal(await readPendingCount(api, person, { search: "?area=projects", settle }), 4);
  // D902: outside 我的工作 the badge reads only its count, not the whole boards.
  assert.deepEqual(order, ["settled", "v1/personal/boards?only=reminder"]);
  // A read already held (in flight or within the minute) is shared at once.
  assert.equal(await readPendingCount(api, person, { search: "?area=projects", settle }), 4);
  assert.equal(settled, 1);
  const other = "44444444-4444-4444-8444-444444444444", workCalls = [];
  const work = async () => { workCalls.push("read"); return { ...page, principal_id: other }; };
  assert.equal(await readPendingCount(work, other, { search: "?area=work", settle: async () => { throw new Error("must not wait"); } }), 4);
  assert.deepEqual(workCalls, ["read"]);
  // With the whole boards read recently (我的工作 was open), another page reuses it.
  assert.equal(await readPendingCount(work, other, { search: "?area=projects", settle }), 4);
  assert.deepEqual(workCalls, ["read"]);
});

test("the count-only read refuses another person's, a partial or a negative count", async () => {
  const third = "55555555-5555-4555-8555-555555555555", settle = async () => {};
  const reply = (body) => async () => ({ version: "personal-boards/v1", principal_id: third, truncated: [], ...body });
  await assert.rejects(readPendingCount(reply({ principal_id: me, counts: { reminder: 2 } }), third, { search: "?area=projects", settle }));
  await assert.rejects(readPendingCount(reply({ counts: {} }), third, { search: "?area=knowledge", settle }));
  await assert.rejects(readPendingCount(reply({ counts: { reminder: -1 } }), third, { search: "?area=inbox", settle }));
  assert.equal(await readPendingCount(reply({ counts: { reminder: 7 }, truncated: ["pai"] }), third, { search: "?area=inbox", settle }), 7);
});
