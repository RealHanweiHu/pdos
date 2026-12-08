import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Installed compiler only; no Next build, service or external data.
const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
const cache = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const mod = new Module(filename); cache.set(filename, mod);
  mod.require = specifier => specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  mod._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText, filename);
  return mod.exports;
}
const { MyWorkOverview, boardOf, boardRows } = load(path.join(directory, "my-work-overview.tsx"));
const { workKindNames, rowLate } = load(path.join(directory, "lib/my-work-items.ts"));
const row = (id, kind, title, due = null) => ({ id, title, project: "合成项目", kind, state: "待办", due, dateKind: "", facts: [], target: { href: "/x" } });

test("every work kind lands on exactly one of 要我决定 / 要我干活 / 等别人", () => {
  assert.deepEqual(Object.keys(boardOf).sort(), Object.keys(workKindNames).sort());
  assert.deepEqual(new Set(Object.values(boardOf)), new Set(["decide", "do", "wait"]));
  const grouped = boardRows([row("a", "task", "后", "2026-12-09"), row("b", "decide", "决定"), row("c", "task", "无期限"), row("d", "task", "先", "2026-12-01"), row("e", "external", "等外部"), row("f", "test", "开测承诺")]);
  assert.deepEqual(grouped.do.map(item => item.title), ["先", "后", "无期限", "开测承诺"]);
  assert.deepEqual(grouped.decide.map(item => item.title), ["决定"]);
  assert.deepEqual(grouped.wait.map(item => item.title), ["等外部"]);
});

test("P236: one row per responsibility — the server's list decides which rows show and on which board", () => {
  const rows = [row("task:t1", "task", "结构 3D 设计"), row("task:t2", "task", "模具 T1 样品"), row("attention:v1", "verify", "验收滤网仓"), row("attention:v2", "verify", "验收滤网仓")];
  const placed = new Map([["task:t1", { board: "do", due: "2026-12-03T09:00:00Z", late: false }], ["task:t2", { board: "wait", due: null, late: false }], ["attention:v1", { board: "do", due: null, late: false }]]);
  const grouped = boardRows(rows, { placed, unsure: new Set() });
  // The task takes the server's due day; a row the server did not list is not shown again.
  assert.deepEqual(grouped.do.map(item => [item.id, item.due]), [["task:t1", "2026-12-03"], ["attention:v1", null]]);
  // Handed-in work waits on its recipient; what is mine to review is not also "waiting on others".
  assert.deepEqual(grouped.wait.map(item => item.id), ["task:t2"]);
  assert.deepEqual(grouped.decide, []);
  // A queue the server cut short: its unnamed rows keep the page's placement, other kinds stay exact.
  const cut = boardRows([...rows, row("pai:r9", "pai", "第 31 包候选")], { placed, unsure: new Set(["pai"]) });
  assert.deepEqual(cut.decide.map(item => item.id), ["pai:r9"]); assert.deepEqual(cut.wait.map(item => item.id), ["task:t2"]);
  // Without a server list the page places every row by its own table, as before.
  assert.equal(boardRows(rows, null).do.length, 4);
});

test("D879: lateness is the server's — its verdict when it placed the row, else the same instant/date rule", () => {
  const now = new Date("2026-12-07T20:00:00+08:00");
  // Due 18:00 the same day: passed, so late — the page used to say "today" while 小Pai said late.
  assert.equal(rowLate({ ...row("a", "verify", "验收"), due: "2026-12-07", dueAt: "2026-12-07T10:00:00Z" }, now), true);
  assert.equal(rowLate({ ...row("b", "verify", "验收"), due: "2026-12-07", dueAt: "2026-12-07T15:00:00Z" }, now), false);
  // Handed in: waits on its recipient, never late.
  assert.equal(rowLate({ ...row("c", "task", "提交了"), state: "待验收", due: "2026-12-01" }, now), false);
  // A calendar date is late from the next day on.
  assert.equal(rowLate(row("d", "risk", "待办", "2026-12-06"), now), true);
  assert.equal(rowLate(row("e", "risk", "待办", "2026-12-07"), now), false);
  // The server's verdict wins, both ways.
  assert.equal(rowLate({ ...row("f", "task", "服务器说未逾期", "2026-12-01"), late: false }, now), false);
  const placed = new Map([["task:t1", { board: "do", due: "2026-12-07T10:00:00Z", late: true }]]);
  const [task] = boardRows([row("task:t1", "task", "结构设计")], { placed, unsure: new Set() }).do;
  assert.equal(task.late, true);
  assert.equal(rowLate(task, now), true);
});

test("the first screen shows the three boards and folds the earlier counts, week and promises", () => {
  const html = renderToStaticMarkup(React.createElement(MyWorkOverview, {
    name: "合成成员", now: new Date("2026-11-26T09:00:00"), onOpen() {}, onPick() {},
    rows: [row("r1", "decide", "定样件方案"), row("r2", "pai", "小Pai 候选"), row("r3", "task", "改底座图纸", "2026-11-20"), row("r4", "external", "等供方回图")],
    promises: [row("p2", "test", "我答应的开测")],
  }));
  const boards = html.indexOf("要我决定"), more = html.indexOf("<details");
  assert.ok(boards >= 0 && html.indexOf("要我干活") > boards && html.indexOf("等别人") > boards);
  assert.ok(more > html.indexOf("等别人"), "boards come before the folded section");
  assert.match(html, /<details[^>]*><summary>更多：分类计数、本周安排、继续立项书与承诺<\/summary>/);
  assert.doesNotMatch(html, /<details[^>]*open/);
  // Everything the earlier overview had is still there, inside the fold.
  for (const text of ["要我决定", "要我接收", "要我验证", "我的任务", "等外部回复", "本周", "继续立项书"]) assert.ok(html.indexOf(text, more) > more, text);
  // U8: the fold uses the list page's group names, not a second set of its own.
  assert.doesNotMatch(html, /要我处理|小Pai 等我/);
  assert.match(html, /data-board="decide"[\s\S]*定样件方案[\s\S]*小Pai 候选/);
  assert.match(html, /data-board="do"[\s\S]*改底座图纸[\s\S]*逾期 11月20日[\s\S]*我答应的开测/);
  assert.match(html, /data-board="wait"[\s\S]*等供方回图/);
  assert.doesNotMatch(html, /答应我</);
});

test("while reads run an empty board says so instead of claiming nothing waits", () => {
  const html = renderToStaticMarkup(React.createElement(MyWorkOverview, { name: "合成成员", pending: true, rows: [], promises: [], onOpen() {} }));
  assert.doesNotMatch(html, /需要你确认或决定的事/);
  assert.match(html, /正在读取…/);
});

test("D796: headline numbers come from the server's counts and no number shows before they arrive", () => {
  const rows = [row("p1", "pai", "第一包候选")], props = { name: "合成", rows, promises: [], onOpen() {}, now: new Date("2026-11-29T09:00:00") };
  const count = (html, title) => html.match(new RegExp(`<h2>${title}</h2><span class="boardCount"[^>]*>([^<]*)<`))[1];
  // One row has arrived but the count is not known yet: a dash, not "1".
  const reading = renderToStaticMarkup(React.createElement(MyWorkOverview, { ...props, pending: true, totals: null }));
  assert.equal(count(reading, "要我决定"), "—");
  assert.match(reading, /正在读取…/);
  assert.doesNotMatch(reading, /数字可能还会变/);
  const kinds = { decide: 0, receive: 0, pai: 30, task: 0, verify: 1, risk: 0, commitment: 0, test: 0, external: 0, received: 1 };
  const ready = renderToStaticMarkup(React.createElement(MyWorkOverview, { ...props, pending: true, totals: { counts: { decide: 30, do: 1, wait: 1, reminder: 31, late: 1 }, kinds } }));
  assert.equal(count(ready, "要我决定"), "30");
  assert.equal(count(ready, "要我干活"), "1");
  assert.match(ready, /还有 29 项/);
  assert.doesNotMatch(ready, /正在读取，/);
  // Without a server read (the read failed) the page counts the rows it has, as before.
  assert.equal(count(renderToStaticMarkup(React.createElement(MyWorkOverview, props)), "要我决定"), "1");
});
