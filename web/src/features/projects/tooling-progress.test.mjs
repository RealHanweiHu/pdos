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
const { ToolingProgressView } = load(path.join(directory, "tooling-progress.tsx"));
const { stepText, readToolingProgress, toolingProgressPath } = load(path.join(directory, "lib/tooling-progress.ts"));
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const none = { at: null, basis: null, planned: null, state: null };
const now = new Date("2027-02-12T04:00:00Z");
const empty = { version: "tooling-progress/v1", as_of: now.toISOString(), project: { id: id(1), name: "合成充气泵" }, summary: { award: none, t0: none, t1: none, rework_count: null, trial_rounds: null, expected_arrival: null, arrival_overdue: false }, stages: [], milestones: [], molds: [], waits: [], other_open_waits: 0 };
const links = { tasksHref: "/?projectView=tasks", waitsHref: "/?projectView=plan", buildsHref: "/?projectView=builds" };
const html = data => renderToStaticMarkup(React.createElement(ToolingProgressView, { data, ...links })).replaceAll("<!-- -->", "");

test("每个摘要先取已发生的事实，其次计划日期，都没有就写未记录", () => {
  assert.deepEqual(stepText({ at: "2027-01-06T02:00:00Z", basis: "wait", planned: "2027-01-05T09:00:00Z", state: null }, now), { value: "1月6日", note: "向模具厂发出 · 计划 1月5日", done: true });
  assert.deepEqual(stepText({ at: "2027-02-11T03:00:00Z", basis: "trial", planned: null, state: null }, now), { value: "2月11日", note: "试模记录", done: true });
  assert.deepEqual(stepText({ at: null, basis: null, planned: "2027-02-24T09:00:00Z", state: "accepted" }, now), { value: "2月24日", note: "计划日期 · 待开始", done: false });
  assert.deepEqual(stepText({ at: null, basis: null, planned: "2027-02-24T09:00:00Z", state: null }, now), { value: "2月24日", note: "计划日期 · 尚未建任务", done: false });
  assert.deepEqual(stepText({ ...none, state: "proposed" }, now), { value: "未排期", note: "已建任务 · 待开始", done: false });
  assert.deepEqual(stepText(none, now), { value: "未记录", note: "计划和记录里都没有", done: false });
});

test("没有任何模具记录时说明三处来源，不显示 0 次修模", () => {
  const page = html(empty);
  assert.match(page, /这个项目还没有模具相关的记录/);
  assert.equal((page.match(/未记录/g) ?? []).length, 5);
  assert.doesNotMatch(page, /0 次/);
  assert.match(page, /计划里没有模具相关的任务/);
  assert.match(page, /还没有登记模具/);
  assert.match(page, /还没有向模具厂发出的等待/);
  for (const href of Object.values(links)) assert.ok(page.includes(href.replace("&", "&amp;")));
});

test("节点、模具轮次与在途等待各自写明执行人、问题对策和对方承诺", () => {
  const page = html({ ...empty,
    summary: { award: { at: "2027-01-06T02:00:00Z", basis: "wait", planned: null, state: null }, t0: { at: "2027-02-01T03:00:00Z", basis: "trial", planned: "2027-01-30T09:00:00Z", state: "completed" }, t1: { at: null, basis: null, planned: "2027-02-20T09:00:00Z", state: "assigned" }, rework_count: 1, trial_rounds: 2, expected_arrival: "2027-02-10T00:00:00Z", arrival_overdue: true },
    stages: [{ key: "tooling", name: "开模", node: "T0 首样评审", status: "passed", passed_at: "2027-02-03T03:00:00Z" }, { key: "tool_trial", name: "试模", node: "T1 签样评审", status: "current", passed_at: null }],
    milestones: [
      { id: id(10), key: "inf_tool_trial_t1", title: "模具 T1 样品", stage: "tool_trial", stage_name: "试模", step: "t1", outcome_keys: ["mold_t1_samples"], planned_start: null, planned_finish: "2027-02-20T09:00:00Z", task: { id: id(11), state: "assigned", assignee: { id: id(12), name: "合成工程师" }, promised_at: null, submitted_at: null, accepted_at: null } },
      { id: id(13), key: "inf_tool_release", title: "开模 3D 与图纸放行", stage: "tooling", stage_name: "开模", step: "award", outcome_keys: ["tooling_release"], planned_start: null, planned_finish: "2027-01-05T09:00:00Z", task: null },
      { id: null, key: null, title: "跟模具厂要 T0 首样", stage: null, step: "t0", outcome_keys: [], planned_start: null, planned_finish: null, task: { id: id(14), state: "completed", assignee: null, promised_at: "2027-01-30T09:00:00Z", submitted_at: "2027-02-01T02:00:00Z", accepted_at: "2027-02-01T05:00:00Z" } },
    ],
    molds: [{ id: id(20), revision: 2, part: "SYN-HOUSING", version: "A1", supplier_ref: "SUP-TOOL-001", cavities: 2, rework_count: 1, version_changes: 1, rounds: [
      { id: id(21), round: "T0", step: "t0", purpose: "外观与关键尺寸", issues: ["浇口披锋"], corrective_actions: ["修浇口后再试"], tooling_version: "A0", build: { id: id(30), name: "合成试模轮次" }, recorded_at: "2027-02-01T03:00:00Z", recorded_by: { id: id(12), name: "合成工程师" }, result: "rejected" },
      { id: id(22), round: "T1", step: "t1", purpose: "修模后复验", issues: [], corrective_actions: [], tooling_version: "A1", build: { id: id(30), name: "合成试模轮次" }, recorded_at: "2027-02-11T03:00:00Z", recorded_by: null, result: "unknown" },
    ] }],
    waits: [
      { id: id(40), state: "open", title: "T1 样品到样", target: "合成模具厂 王工", blocking: true, matched_by: "text", responsible: { id: id(12), name: "合成工程师" }, initiated_at: "2027-01-06T02:00:00Z", promised_at: "2027-02-10T00:00:00Z", promise_due: true, replied_at: null, reply_status: null, next_check_at: "2027-02-13T01:00:00Z", closed_at: null },
      { id: id(41), state: "closed", title: "模具厂 DFM 回签", target: "合成模具厂", blocking: false, matched_by: "milestone", responsible: null, initiated_at: null, promised_at: null, promise_due: false, replied_at: null, reply_status: null, next_check_at: null, closed_at: "2027-01-04T01:00:00Z" },
    ],
    other_open_waits: 2,
  });
  assert.match(page, /修模次数<\/dt><dd>1 次<\/dd><small>已试模 2 轮，每多一轮记一次修模/);
  assert.match(page, /预计到样日<\/dt><dd data-late="true">2月\d+日<\/dd><small>对方承诺的日期已过/);
  assert.match(page, /开模 · 已通过（T0 首样评审 2月3日 通过）/);
  assert.match(page, /试模 · 进行中（T1 签样评审）/);
  assert.match(page, /模具节点 · 3/);
  assert.match(page, /模具 T1 样品<small>试模<\/small>.*合成工程师<\/td><td>待开始/);
  assert.match(page, /开模 3D 与图纸放行<small>开模<\/small>.*尚未建任务/);
  assert.match(page, /跟模具厂要 T0 首样<small>手建任务<\/small><\/td><td>未排期<small>截止 1月30日<\/small><\/td><td>未分派<\/td><td>已完成<\/td><td>2月1日 验收/);
  assert.match(page, /SYN-HOUSING · 模具版本 A1/);
  assert.match(page, /供方编号 SUP-TOOL-001 · 2 穴 · 已试模 2 轮 · 修模 1 次 · 模具版本改过 1 次/);
  assert.match(page, /<strong>T0<\/strong>.*模具版本 A0 · 合成试模轮次 · 未接受/);
  assert.match(page, /发现的问题<\/dt><dd>浇口披锋<\/dd>.*对策<\/dt><dd>修浇口后再试/);
  assert.match(page, /<strong>T1<\/strong>.*未分派 登记 · 模具版本 A1 · 合成试模轮次 · 未处置/);
  // One open wait is counted; the closed one stays listed with how it was grouped.
  assert.match(page, /模具厂在途 · 1</);
  assert.match(page, /T1 样品到样<small>合成模具厂 王工 · 阻塞项目进展 · 标题或对象里写明了模具/);
  assert.match(page, /已过期/);
  assert.match(page, /模具厂 DFM 回签<small>合成模具厂 · 已关闭 1月4日 · 关联了模具节点/);
  assert.match(page, /另有 2 条与模具无关的外部等待没有列在这里/);
  assert.doesNotMatch(page, /这个项目还没有模具相关的记录/);
});

test("读取只走项目路径，并拒绝无法识别的返回", async () => {
  const route = toolingProgressPath(id(2), id(3)), calls = [];
  assert.equal(route, `v1/products/${id(2)}/projects/${id(3)}/tooling-progress`);
  assert.equal(await readToolingProgress(async value => { calls.push(value); return empty; }, route), empty);
  assert.deepEqual(calls, [route]);
  await assert.rejects(readToolingProgress(async () => ({ version: "tooling-progress/v0" }), route), /无法识别/);
});

test("新建等待时可点选本品类用过的等待对象，已填的那个不重复列出", () => {
  const { externalWaitTargets } = load(path.join(directory, "lib/external-waits.ts"));
  const view = { target_suggestions: ["合成模具厂 王工", "合成模具厂 王工", " ", 7, "SUP-TOOL-001"] };
  assert.deepEqual(externalWaitTargets(view), ["合成模具厂 王工", "SUP-TOOL-001"]);
  assert.deepEqual(externalWaitTargets(view, "合成模具厂 王工 "), ["SUP-TOOL-001"]);
  // An older server answer has no suggestions; the field stays plain free text.
  assert.deepEqual(externalWaitTargets({}), []);
});

test("试模和客户承认从项目主视图办理", () => {
  const { professionalViews } = load(path.join(directory, "../../lib/project-workspace-navigation.ts"));
  assert.ok(professionalViews.builds.panels.some(([key]) => key === "tool-trials"));
  assert.ok(professionalViews.builds.panels.some(([key]) => key === "customer-acceptances"));
  assert.ok(professionalViews.review.panels.some(([key]) => key === "customer-acceptances"));
  assert.match(html(empty), />登记试模</);
});
