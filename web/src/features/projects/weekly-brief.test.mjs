import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Days are shown in the viewer's zone; pin one so the expected dates do not depend on the machine.
process.env.TZ = "UTC";
const directory = path.dirname(fileURLToPath(import.meta.url)), webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(webRoot, "package.json")), ts = dependency("typescript"), React = dependency("react"), { renderToStaticMarkup } = dependency("react-dom/server");
const modules = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (modules.has(filename)) return modules.get(filename).exports;
  const loaded = new Module(filename); modules.set(filename, loaded);
  loaded.require = name => name === "@/components/ui/button" ? { Button: props => React.createElement("button", { type: "button", onClick: props.onClick }, props.children) } : name.startsWith("@/") ? load(path.join(webRoot, "src", name.slice(2))) : name.startsWith(".") ? load(path.resolve(path.dirname(filename), name)) : dependency(name);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText, filename);
  return loaded.exports;
}
const { WeeklyBriefView } = load(path.join(directory, "weekly-brief.tsx"));
const { costText, nodeText, readWeeklyBrief, updateText, weeklyBriefDocument, weeklyBriefPath } = load(path.join(directory, "lib/weekly-brief.ts"));
const line = (id, name, extra = {}) => ({ id, name, category: "充气泵", owner: "张三", new: false, stage: "设计", stage_adopted: true, health: { state: "ok", label: "正常", reason: null }, next_node: "设计出口", baseline: "2026-12-17T09:00:00+00:00", forecast: "2026-12-17T09:00:00+00:00", delay_days: 0, cost_delta: null, currency: null, open_issues: 0, opened: 0, closed: 0, gates_passed: [], update: null, update_missing: false, ...extra });
const late = line("a2", "净化器 A2", { stage: "概念", next_node: "概念出口", forecast: "2026-12-20T09:00:00+00:00", delay_days: 3, health: { state: "risk", label: "有风险", reason: "1 项承诺已逾期且未确认履行" }, cost_delta: "2.70", currency: "CNY", open_issues: 3, opened: 2, closed: 1, update_missing: true });
const fine = line("w1", "充气泵 <W1>", { new: true, cost_delta: "-1.5", currency: "CNY", gates_passed: [{ stage: "立项规划", at: "2026-11-29T05:00:00+00:00" }], update: { first_sentence: "结构 3D 已验收", at: "2026-11-28T03:00:00+00:00", this_week: true } });
const brief = { version: "weekly-brief/v1", as_of: "2026-11-30T02:00:00+00:00", since: "2026-11-23T02:00:00+00:00", basis: "与项目驾驶舱同一份读取，按规则汇总，没有经过模型；延期指下一节点当前晚于基线。",
  text: "项目周报 · 11月23日 至 11月30日\n在办 2 个项目：有风险 1、正常 1。\n延期 1 个：净化器 A2 比基线晚 3 天。\n\n各项目\n· 净化器 A2｜概念阶段",
  headline: { projects: 2, health: [{ state: "risk", label: "有风险", count: 1 }, { state: "ok", label: "正常", count: 1 }, { state: "blocked", label: "有阻塞", count: 0 }], delayed: 1, over_cost: 1, issues_opened: 2, issues_closed: 1, issues_open: 3, gates_passed: 1, new_projects: 1, updates_published: 1, updates_missing: 1, unavailable: 0 },
  delayed: [late], over_cost: [late], at_risk: [late], issue_changes: [late], projects: [late, fine] };
const html = element => renderToStaticMarkup(element).replaceAll("<!-- -->", "");

test("D812: the page shows the cockpit's week as tiles, points and one row per project", () => {
  const page = html(React.createElement(WeeklyBriefView, { data: brief }));
  assert.match(page, /本周一页 · 11月23日 至 11月30日/);
  assert.match(page, /没有经过模型/);
  assert.match(page, /<dt>在办项目<\/dt><dd>2<\/dd><small>有风险 1 · 正常 1<\/small>/);
  assert.match(page, /<dt>延期<\/dt><dd data-alert="true">1<\/dd>/);
  assert.match(page, /<dt>成本超目标<\/dt><dd data-alert="true">1<\/dd>/);
  assert.match(page, /<dt>本周新开问题<\/dt><dd>2<\/dd><small>关闭 1<\/small>/);
  assert.match(page, /<dt>周报<\/dt><dd data-alert="true">1<\/dd><small>逾期未发 1<\/small>/);
  // The summary lines come from the server's own text; the per-project lines become the table.
  assert.match(page, /<li>延期 1 个：净化器 A2 比基线晚 3 天。<\/li>/);
  assert.doesNotMatch(page, /<li>· 净化器 A2/);
  assert.match(page, /<b>净化器 A2<\/b><small>充气泵 · 张三<\/small>.*<td class="late">概念出口 · 12月20日 · 晚 3 天<\/td><td class="late">单件高出 2\.70 CNY<\/td><td>3<small>本周 \+2 \/ −1<\/small><\/td><td class="late">周报逾期未发<\/td>/);
  assert.match(page, /充气泵 &lt;W1&gt;<\/b><small>充气泵 · 张三 · 本周新立项<\/small>.*设计<small>本周通过 立项规划<\/small>.*<td>设计出口 · 12月17日<\/td><td>单件低于目标 1\.5 CNY<\/td><td>0<\/td><td>11月28日 · 结构 3D 已验收<\/td>/);
  assert.match(page, /复制文字/); assert.match(page, /打印 \/ 存为 PDF/);
});

test("figures read the same way on the page, in the text cells and on paper", () => {
  assert.equal(costText({ cost_delta: null, currency: null }), "未估算");
  assert.equal(costText({ cost_delta: "0", currency: "CNY" }), "单件与目标持平");
  assert.equal(costText({ cost_delta: "2.70", currency: "CNY" }), "单件高出 2.70 CNY");
  // D848: different bases give no gap, only the reason; a half-stated basis is flagged.
  assert.equal(costText({ cost_delta: null, currency: "CNY", cost_note: "含税口径不同，无法比较" }), "含税口径不同，无法比较");
  assert.equal(costText({ cost_delta: "1", currency: "CNY", cost_note: "一方未注明是否含税" }), "单件高出 1 CNY（一方未注明是否含税）");
  assert.equal(nodeText(line("x", "x", { next_node: null })), "—");
  assert.equal(updateText(line("x", "x")), "还没有周报");
  const document = weeklyBriefDocument(brief);
  assert.ok(document.startsWith("<!doctype html>"));
  // A project name is text on paper too, never markup; the document carries no script.
  assert.match(document, /充气泵 &lt;W1&gt;/); assert.doesNotMatch(document, /<script|<W1>/);
  assert.match(document, /<small>延期<\/small><b>1<\/b>/);
  assert.match(document, /<li>延期 1 个：净化器 A2 比基线晚 3 天。<\/li>/);
  assert.match(document, /@page\{size:A4/);
});

test("the read carries the viewer's zone and refuses an unrecognised answer", async () => {
  assert.match(weeklyBriefPath(), /^v1\/personal\/project-cockpit\/weekly\?timezone=[A-Za-z_]+(%2F[A-Za-z0-9_+-]+)*$/);
  const calls = [];
  assert.equal(await readWeeklyBrief(async route => { calls.push(route); return brief; }), brief);
  assert.deepEqual(calls, [weeklyBriefPath()]);
  await assert.rejects(readWeeklyBrief(async () => ({ version: "weekly-brief/v0" })), /无法识别/);
  await assert.rejects(readWeeklyBrief(async () => ({ ...brief, delayed: null })), /无法识别/);
});
