import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

process.env.TZ = "UTC";
const directory = path.dirname(fileURLToPath(import.meta.url)), webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(webRoot, "package.json")), ts = dependency("typescript"), React = dependency("react"), { renderToStaticMarkup } = dependency("react-dom/server");
const modules = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (modules.has(filename)) return modules.get(filename).exports;
  const loaded = new Module(filename); modules.set(filename, loaded);
  loaded.require = name => name.startsWith("@/") ? load(path.join(webRoot, "src", name.slice(2))) : name.startsWith(".") ? load(path.resolve(path.dirname(filename), name)) : dependency(name);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText, filename);
  return loaded.exports;
}
const { QuickStatus, QuickStatusCard, projectLine, quickStatusPath } = load(path.join(directory, "quick-status.tsx"));
const me = "11111111-1111-4111-8111-111111111111";
const row = (key, title, extra = {}) => ({ id: key, key, kind: key.split(":")[0], title, project: "桌面空气净化器 A3", category: "桌面空气净化器", due: null, late: false, state: null, ...extra });
const value = { version: "personal-boards/v1", principal_id: me, as_of: "2026-11-30T02:00:00+00:00",
  counts: { decide: 2, do: 5, wait: 1, reminder: 3, late: 1 },
  kinds: { decide: 1, receive: 0, pai: 1, task: 4, verify: 1, risk: 0, commitment: 0, test: 0, external: 0, received: 0, submitted: 1 },
  boards: { decide: [row("attention:a", "批准概念成本"), row("pai:r", "净化器 A3 · 3 项待确认", { project: null })],
    do: [row("task:1", "结构 3D 设计", { due: "2026-11-28T09:00:00+00:00", late: true }), row("task:2", "滤网仓密封结构确认", { due: "2026-12-03" }), row("task:3", "进风格栅脱模角复核"), row("task:4", "跟模具厂确认 T0 首样"), row("attention:v", "验收滤网顶部取出结构")],
    wait: [row("task:9", "模具 T1 样品")] },
  truncated: [], unavailable_runs: 0, unavailable_projects: 1,
  projects: [
    { id: "p1", name: "桌面空气净化器 A2", stage: "概念", health: "有风险", health_reason: "1 项承诺逾期未确认履行", next_gate: "计划基线（G1）", forecast_finish: "2027-02-12T09:00:00Z", status_update_missing: true },
    { id: "p2", name: "桌面空气净化器 A3", stage: null, health: null, health_reason: null, next_gate: null, forecast_finish: null },
  ] };
const html = element => renderToStaticMarkup(element).replaceAll("<!-- -->", "");

test("D795: the two fixed questions are answered from the page's own read, with no model and no estimate", () => {
  const page = html(React.createElement(QuickStatusCard, { value, workHref: "/?area=work" }));
  assert.match(page, /现在的情况/);
  assert.match(page, /截至 11月30日 02:00 · 与“我的工作”同一份数据，没有经过模型/);
  assert.match(page, /<b>2<\/b>要我拍板.*<b>5<\/b>要我干活.*<b>1<\/b>等别人.*<span data-late="true"><b>1<\/b>已逾期/);
  // The first three rows of a board are named; the rest are counted, never dropped silently.
  assert.match(page, /结构 3D 设计<small>桌面空气净化器 A3<\/small><small data-late="true">已逾期 · 11月28日<\/small>/);
  assert.match(page, /滤网仓密封结构确认<small>桌面空气净化器 A3<\/small><small>12月3日<\/small>/);
  assert.doesNotMatch(page, /跟模具厂确认 T0 首样/); assert.match(page, /另有 2 项/);
  assert.match(page, /净化器 A3 · 3 项待确认<\/li>/);
  assert.match(page, /桌面空气净化器 A2<small>概念阶段 · 有风险（1 项承诺逾期未确认履行） · 下一节点 计划基线（G1） · 预计 2027年2月12日 完成 · 本周还没有进展更新<\/small>/);
  assert.match(page, /桌面空气净化器 A3<small>还没有采用阶段框架<\/small>/);
  assert.match(page, /另有 1 个项目当前读不到/);
  assert.match(page, /href="\/\?area=work">打开我的工作/);
  assert.equal(projectLine({ id: "p", name: "x", stage: "设计", health: "正常", health_reason: null, next_gate: null, forecast_finish: null }), "设计阶段 · 正常");
});

test("a cut-short read says so; nothing waiting shows zeros, not an empty card", () => {
  const empty = { ...value, counts: { decide: 0, do: 0, wait: 0, reminder: 0, late: 0 }, boards: { decide: [], do: [], wait: [] }, projects: [], unavailable_projects: 0, truncated: ["tasks"] };
  const page = html(React.createElement(QuickStatusCard, { value: empty, workHref: "/?area=work" }));
  assert.match(page, /<b>0<\/b>要我拍板/); assert.match(page, /<span><b>0<\/b>已逾期/);
  assert.match(page, /这里的数字可能少于实际，以“我的工作”为准/);
  assert.doesNotMatch(page, /我的项目/);
});

test("the card reads one fixed path and stays out of the way until the read returns", () => {
  assert.equal(quickStatusPath, "v1/personal/boards?projects=true");
  const calls = [];
  const page = html(React.createElement(QuickStatus, { api: async route => { calls.push(route); return value; }, principalId: me }));
  // Server render: effects do not run, so only the reading line shows and no request is made.
  assert.match(page, /正在读取你现在的事项/); assert.deepEqual(calls, []);
});
