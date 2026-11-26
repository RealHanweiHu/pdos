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
const { workKindNames } = load(path.join(directory, "lib/my-work-items.ts"));
const row = (id, kind, title, due = null) => ({ id, title, project: "合成项目", kind, state: "待办", due, dateKind: "", facts: [], target: { href: "/x" } });

test("every work kind lands on exactly one of 要我拍板 / 要我干活 / 等别人", () => {
  assert.deepEqual(Object.keys(boardOf).sort(), Object.keys(workKindNames).sort());
  assert.deepEqual(new Set(Object.values(boardOf)), new Set(["decide", "do", "wait"]));
  const grouped = boardRows([row("a", "task", "后", "2026-12-09"), row("b", "decide", "决定"), row("c", "task", "无期限"), row("d", "task", "先", "2026-12-01"), row("e", "external", "等外部"), row("f", "received", "答应我的")]);
  assert.deepEqual(grouped.do.map(item => item.title), ["先", "后", "无期限"]);
  assert.deepEqual(grouped.decide.map(item => item.title), ["决定"]);
  assert.deepEqual(grouped.wait.map(item => item.title), ["等外部", "答应我的"]);
});

test("the first screen shows the three boards and folds the earlier counts, week and promises", () => {
  const html = renderToStaticMarkup(React.createElement(MyWorkOverview, {
    name: "合成成员", now: new Date("2026-11-26T09:00:00"), onOpen() {}, onPick() {},
    rows: [row("r1", "decide", "定样件方案"), row("r2", "pai", "小Pai 候选"), row("r3", "task", "改底座图纸", "2026-11-20"), row("r4", "external", "等供方回图")],
    promises: [row("p1", "received", "别人答应我的报告"), row("p2", "commitment", "我答应的图纸")],
  }));
  const boards = html.indexOf("要我拍板"), more = html.indexOf("<details");
  assert.ok(boards >= 0 && html.indexOf("要我干活") > boards && html.indexOf("等别人") > boards);
  assert.ok(more > html.indexOf("等别人"), "boards come before the folded section");
  assert.match(html, /<details[^>]*><summary>更多：分类计数、本周安排、继续提案与承诺<\/summary>/);
  assert.doesNotMatch(html, /<details[^>]*open/);
  // Everything the earlier overview had is still there, inside the fold.
  for (const text of ["要我处理", "小Pai 等我", "本周", "继续提案"]) assert.ok(html.indexOf(text) > more, text);
  assert.match(html, /data-board="decide"[\s\S]*定样件方案[\s\S]*小Pai 候选/);
  assert.match(html, /data-board="do"[\s\S]*改底座图纸[\s\S]*逾期 11-20[\s\S]*我答应的图纸/);
  assert.match(html, /data-board="wait"[\s\S]*等供方回图[\s\S]*别人答应我的报告/);
});

test("while reads run an empty board says so instead of claiming nothing waits", () => {
  const html = renderToStaticMarkup(React.createElement(MyWorkOverview, { name: "合成成员", pending: true, rows: [], promises: [], onOpen() {} }));
  assert.doesNotMatch(html, /没有等你拍板的事/);
  assert.match(html, /正在读取…/);
});
