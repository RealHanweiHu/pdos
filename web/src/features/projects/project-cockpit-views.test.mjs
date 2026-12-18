import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url)), webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(process.env.PDOS_WEB_DEPENDENCIES ?? webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
let hooks = null;
/* eslint-disable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps -- Isolated component state harness; SSR delegates unchanged. */
const reactShim = { ...React, useMemo(factory, dependencies) { return hooks ? factory() : React.useMemo(factory, dependencies); }, useCallback(callback, dependencies) { return hooks ? callback : React.useCallback(callback, dependencies); }, useState(initial) {
  if (!hooks) return React.useState(initial);
  const own = hooks, index = own.index++;
  if (!(index in own.values)) own.values[index] = typeof initial === "function" ? initial() : initial;
  return [own.values[index], next => { own.values[index] = typeof next === "function" ? next(own.values[index]) : next; }];
}, useEffect(callback, dependencies) { if (!hooks) return React.useEffect(callback, dependencies); hooks.effects.push(callback); } };
/* eslint-enable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps */
const cache = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename); cache.set(filename, loaded);
  loaded.require = specifier => specifier === "react" ? reactShim
    : specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { fileName: filename, compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText, filename);
  return loaded.exports;
}
// D37 ⑦ / D76 / D41: overview and manager cockpit render server read models only.
const { ProjectOverviewView, OverviewFeed } = load(path.join(directory, "project-overview.tsx"));
const { ProjectManagerCockpit } = load(path.join(directory, "project-manager-cockpit.tsx"));
const lib = load(path.join(webRoot, "src/lib/project-cockpit.ts"));
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const scope = { categoryId: id(1), productId: id(2), projectId: id(3) };
function elements(tree, predicate) {
  if (!tree || typeof tree !== "object") return [];
  if (Array.isArray(tree)) return tree.flatMap(item => elements(item, predicate));
  return [...(predicate(tree) ? [tree] : []), ...elements(tree.props?.children, predicate)];
}
function driver(Component, props) {
  const state = { index: 0, values: [], effects: [] };
  return { render() { hooks = state; state.index = 0; state.effects = []; try { return Component(props); } finally { hooks = null; } }, setProps(next) { props = { ...props, ...next }; }, mount() { return state.effects.map(effect => effect()); } };
}
const tick = () => new Promise(resolve => setImmediate(resolve));
const markup = tree => renderToStaticMarkup(tree);
const person = (n, name) => ({ id: id(n), name });
const unavailable = reason => ({ available: false, reason });
function overview(changes = {}) {
  return {
    version: "project-overview/v1", as_of: "2026-11-09T08:00:00Z", rules: [{ id: "cockpit.actions", version: 1, text: "需要办理规则" }],
    project: { id: scope.projectId, revision: 1, name: "合成项目", status: "active", visibility: "category", owner: person(10, "合成负责人"), product: { id: scope.productId, name: "合成型号" } },
    stage: { available: true, reason: null, stages: [{ key: "concept", name: "概念", status: "passed" }, { key: "planning", name: "计划", status: "current" }], current: { key: "planning", name: "计划" }, completed: false },
    health: { state: "pending_approval", label: "待批准", reason: "出口条件已具备，等待阶段决定", rule: { id: "project.health.pending_approval", version: 1 }, basis: { gate_state: "READY", conditions: [], overdue_tasks: [], review_pending: true, stage_adopted: true } },
    next_node: { name: "计划出口", times: { task_key: null, baseline: null, forecast: null, commitments: [], actual: null }, slip: { state: "unknown", reason: "关联门禁里程碑没有可读预测" }, exit_conditions: [{ key: "baseline", label: "当前计划的批准基线", state: "UNKNOWN", state_label: "未知" }], exit_outcomes: { available: false, label: "阶段节点未建", reason: "阶段节点与框架出口成果尚未建立（W6 ④ D36）" } },
    actions: { available: true, partial_reasons: [], items: [
      { kind: "decide", kind_label: "待决定", type: "stage_review", title: "阶段评审待决定：计划", reason: "只由项目负责人办理", responsible: person(10, "合成负责人"), due_at: null, target: { view: "gates", panel: null }, source: { type: "stage_review", id: null, revision: null } },
      { kind: "receive", kind_label: "待接收", type: "task_assigned", title: "合成图纸交付", reason: "等待执行人承接", responsible: person(11, "合成执行人"), due_at: null, target: { view: "tasks", panel: null }, source: { type: "task", id: id(20), revision: 2 } },
    ] },
    next_build: { available: true, build: null, not_started: 0, unavailable_count: 0 },
    key_commitments: [],
    risks: { risks: [], issues: unavailable("品质问题暂不可读"), overdue_waits: [], due_soon: [], window_days: 7 },
    team: { available: true, members: [{ principal_id: id(10), name: "合成负责人", is_owner: true, roles: ["项目经理"], lead_roles: [], open_tasks: 0 }], vacant_roles: ["品质"], roles_without_lead: [], load_note: "负载按本项目中执行人未完成的任务计数；工时未知，不合计。" },
    status_update: { latest: null, cycle: unavailable("项目周报周期尚未接入（由自动化规则提供）") },
    agent_duty: { available: true, window_days: 7, items: [], total: 0, revocable: false, revocation_note: "当前这些写入不能按运行撤回。", counts_as_todo: false },
    ...changes,
  };
}

test("overview reads one scoped model and shows missing parts as text, never as zero or invented outcomes", async () => {
  const calls = [], opened = [];
  const component = driver(ProjectOverviewView, { api: async path => { calls.push(path); return overview(); }, scope, principalId: id(10), onOpen: (...args) => opened.push(args), onWriteUpdate() {} });
  assert.match(markup(component.render()), /正在读取项目概览/);
  component.mount(); await tick(); const tree = component.render(); const html = markup(tree);
  assert.deepEqual(calls, [`v1/categories/${scope.categoryId}/products/${scope.productId}/projects/${scope.projectId}/overview`]);
  assert.doesNotMatch(html, /空缺 \d+ 个角色/);
  for (const text of ["待批准", "阶段节点未建", "品质问题暂不可读", "还没有项目周报", "近 7 天没有改动", "合成执行人", "合成负责人（本人）"]) assert.ok(html.includes(text), text);
  assert.doesNotMatch(html, /项目周报周期尚未接入|只读，不计入待办|P0\/P1 分级未建|计算规则/);
  assert.doesNotMatch(html, /%|完成率|任务完成/);
  // 直接办理入口 locate the original record; the owner's own item says 去办理.
  const handles = elements(tree, e => e.type === "button" && e.props.className === "handle");
  assert.equal(handles.length, 2); assert.equal(handles[0].props.children[0], "去办理"); assert.equal(handles[1].props.children[0], "查看");
  handles[0].props.onClick(); handles[1].props.onClick();
  assert.deepEqual(opened, [["gates", null], ["tasks", null, id(20)]]);
});

test("D911: overview task progress shows counts and the plan-versus-done line, and a missing reading as its reason", async () => {
  const progress = { available: true, rule: "task-progress-v1", scope: { kind: "stage", key: "planning", name: "计划" }, as_of: "2026-11-09T08:00:00Z", total: 6, done: 2, planned_by_now: 4, behind: 2, without_plan_dates: 1,
    points: [{ at: "2026-10-26", planned: 0, done: 0 }, { at: "2026-11-02", planned: 2, done: 1 }, { at: "2026-11-09", planned: 4, done: 2, now: true }, { at: "2026-11-16", planned: 5, done: null }] };
  const render = async value => { const component = driver(ProjectOverviewView, { api: async () => overview({ progress: value }), scope, principalId: id(10), onOpen() {}, onWriteUpdate() {} }); component.render(); component.mount(); await tick(); return component.render(); };
  const tree = await render(progress), html = markup(tree);
  for (const text of ["任务进度", "当前阶段 · 计划", "落后计划", "另有 1 项没有计划日期"]) assert.ok(html.includes(text), text);
  const line = elements(tree, e => e.type?.name === "PlanActualLine")[0];
  assert.ok(line); assert.equal(line.props.total, 6); assert.equal(line.props.points.length, 4);
  const lineHtml = markup(line);
  assert.match(lineHtml, /完成 2 项，按计划应完成 4 项/); assert.doesNotMatch(lineHtml, /完成率/);
  assert.match(markup(await render({ available: false, reason: "任务进度暂不可读" })), /任务进度暂不可读/);
  assert.match(markup(await render({ ...progress, total: 0, done: 0, behind: 0, planned_by_now: 0, points: [] })), /还没有任务。/);
  // No planned dates at all: only the done count and the hint, not a plan comparison.
  const unplanned = markup(await render({ ...progress, behind: 0, planned_by_now: 0, without_plan_dates: 6, points: [] }));
  assert.match(unplanned, /任务还没有计划日期/); assert.doesNotMatch(unplanned, /还没到计划完成时间|不晚于计划|落后计划/);
});

test("overview rejects a model for another project and keeps a retry instead of an empty page", async () => {
  let wrong = true;
  const component = driver(ProjectOverviewView, { api: async () => wrong ? overview({ project: { ...overview().project, id: id(99) } }) : overview(), scope, principalId: id(10), onOpen() {}, onWriteUpdate() {} });
  component.render(); component.mount(); await tick(); let tree = component.render();
  assert.match(markup(tree), /无法核对/); assert.doesNotMatch(markup(tree), /需要办理/);
  wrong = false; elements(tree, e => e.type === "button" && e.props.children === "重新读取")[0].props.onClick();
  component.render(); component.mount(); await tick(); tree = component.render();
  assert.match(markup(tree), /需要办理/);
});

function row(n, health, changes = {}) {
  return { project: { id: id(n), name: `合成项目 ${n}`, status: "active", visibility: "category", owner: person(10, "合成负责人"), category: { id: id(1), name: "合成品类" }, product: { id: id(2), name: "合成型号" }, set: null },
    stage: { adopted: true, stages: [{ name: "概念", status: "passed" }, { name: "计划", status: "current" }], current: "计划", completed: false },
    health: { state: health, label: { blocked: "有阻塞", unknown: "待核对", risk: "有风险", pending_approval: "待批准", normal: "正常" }[health], reason: "规则原因", rule: { id: `project.health.${health}`, version: 1 } },
    next_node: { name: "计划出口", times: { baseline: "2026-12-01", forecast: "2026-12-10", commitments: [], actual: null }, slip: { state: "late", reason: "预测晚于基线", against: ["基线"] } },
    exit_conditions: [{ key: "g0", label: "立项决定与定义来源", state: "READY", state_label: "满足" }], exit_outcomes: { available: false, label: "阶段节点未建" },
    latest_update: { first_sentence: "样机已装配。", actor: person(10, "合成负责人"), created_at: "2026-11-08T00:00:00Z" }, risk_count: 2, review_pending: false, my_decision: false, ...changes };
}
const tiers = [["blocked", "有阻塞"], ["unknown", "待核对"], ["risk", "有风险"], ["pending_approval", "待批准"], ["normal", "正常"]];
test("the weekly view uses the viewer's Monday and the cockpit snapshot time", () => {
  const project = row(3, "normal");
  const asOf = new Date(2026, 10, 11, 14).toISOString();
  project.project.created_at = new Date(2026, 10, 9).toISOString();
  project.latest_update.created_at = asOf;
  assert.deepEqual(lib.weeklyProjectChanges([project], asOf).map(change => change.label),
    ["最新项目周报", "立项"]);
  project.project.created_at = new Date(2026, 10, 8, 23, 59).toISOString();
  project.latest_update.created_at = new Date(2026, 10, 11, 14, 1).toISOString();
  assert.deepEqual(lib.weeklyProjectChanges([project], asOf), []);
});
function cockpit(rows) {
  return { version: "project-cockpit/v1", as_of: "2026-11-09T08:00:00Z", rules: [{ id: "cockpit.exit_conditions", version: 1, text: "出口条件规则" }],
    summary: { active: rows.length, health: tiers.map(([state, label]) => ({ state, label, count: rows.filter(r => r.health.state === state).length })), slipped_nodes: 1, my_stage_decisions: 1,
      resource_conflicts: unavailable("资源冲突读集尚未接入"), status_updates_missing: unavailable("周期未接入"), agent_exceptions: unavailable("例外未接入") },
    items: rows, unavailable_count: 0 };
}

test("cockpit is one line of text counts and health-grouped rows compared by exit conditions", async () => {
  const rows = [row(3, "blocked"), row(4, "pending_approval", { my_decision: true, review_pending: true, project: { ...row(4, "normal").project, set: { id: id(30), name: "合成项目集" } } }), row(5, "normal", { next_node: { ...row(5, "normal").next_node, slip: { state: "on_track", reason: "预测不晚于基线与承诺" } } })];
  const opened = [];
  const component = driver(ProjectManagerCockpit, { api: async () => cockpit(rows), principalId: id(10), onOpenProject: (...args) => opened.push(args) });
  component.render(); component.mount(); await tick(); let tree = component.render(); let html = markup(tree);
  for (const text of ["在办", "延期节点", "待我决定的阶段评审", "资源冲突", "未接入", "出口条件", "立项决定与定义来源 · 满足", "出口成果：阶段节点未建", "样机已装配。", "风险"]) assert.ok(html.includes(text), text);
  // No percentage metrics in what people read (layout styles such as the timeline's left:% are not metrics).
  assert.doesNotMatch(html.replace(/ style="[^"]*"/g, ""), /%|任务数|完成率/);
  // Grouped in the server's tier order; the unconnected metrics are never shown as 0.
  assert.deepEqual(elements(tree, e => e.type === "section" && e.props["aria-label"]?.endsWith("项目")).map(e => e.props["aria-label"]), ["有阻塞项目", "待批准项目", "正常项目"]);
  assert.equal(elements(tree, e => e.props?.className === "unavailable").length, 3);
  // Counts filter the rows; nothing in the cockpit writes.
  elements(tree, e => e.type === "button" && e.props["aria-pressed"] !== undefined && String(e.props.children).includes("待我决定"))[0].props.onClick(); tree = component.render();
  const shown = elements(tree, e => e.type?.name === "Row"); assert.equal(shown.length, 1);
  elements(shown[0].type(shown[0].props), e => e.type === "button" && e.props.className === "name")[0].props.onClick();
  assert.deepEqual(opened, [[id(1), id(4)]]);
  html = markup(tree); assert.match(html, /待我决定/);
});

test("整体状态 charts follow the shown projects; 已滑期 filters; the timeline keeps three separate times and skips unknown ones", async () => {
  const onTrack = { ...row(5, "normal").next_node, times: { baseline: "2026-12-01", forecast: null, actual: null }, slip: { state: "on_track", reason: "预测不晚于基线" } };
  const rows = [row(3, "blocked"), row(4, "risk", { risk_count: 0 }), row(5, "normal", { next_node: onTrack, risk_count: 0, stage: { adopted: false, stages: [], current: null, completed: false } })];
  const component = driver(ProjectManagerCockpit, { api: async () => cockpit(rows), principalId: id(10), onOpenProject() {} });
  component.render(); component.mount(); await tick(); let tree = component.render(); let html = markup(tree);
  for (const text of ["整体状态", "健康度", "阶段分布", "下一节点", "风险分布", "节点时间线", "未采用阶段模板"]) assert.ok(html.includes(text), text);
  // Health donut legend counts the shown projects per tier; risk bars list only projects with risks.
  const legend = name => elements(tree, e => e.type === "button" && e.props["aria-pressed"] !== undefined && String(e.props.children).includes(name));
  assert.match(markup(legend("有阻塞")[0]), /<b>1<\/b>/);
  const risks = elements(tree, e => e.type?.name === "BarList" && e.props.label === "各项目开放风险数")[0].props.items; assert.deepEqual(risks.map(item => [item.label, item.value]), [["合成项目 3", 2]]);
  // Timeline: separate marks; the unknown forecast and actual of project 5 are not drawn.
  const lane5 = elements(tree, e => e.type?.name === "Swimlanes" && e.props.label === "各项目下一节点时间")[0].props.lanes.find(lane => lane.label === "合成项目 5");
  assert.deepEqual(lane5.items.map(item => item.title), ["基线"]);
  // Clicking 已滑期 narrows rows and every chart to the slipped projects only.
  elements(tree, e => e.type === "button" && e.props.title?.startsWith("延期节点"))[0].props.onClick(); tree = component.render(); html = markup(tree);
  assert.equal(elements(tree, e => e.type?.name === "Row").length, 2); assert.doesNotMatch(html, /合成项目 5/);
  assert.match(markup(legend("正常")[0]), /<b>0<\/b>/);
});
test("cockpit filters by set, category and owner, and saved views stay per viewer", () => {
  const rows = [row(3, "risk", { project: { ...row(3, "risk").project, set: { id: id(30), name: "集" } } }), row(4, "normal", { project: { ...row(4, "normal").project, owner: person(11, "他人"), category: { id: id(9), name: "另一品类" } } })];
  assert.deepEqual(lib.filterRows(rows, { ...lib.emptyView, set: id(30) }).map(r => r.project.id), [id(3)]);
  assert.deepEqual(lib.filterRows(rows, { ...lib.emptyView, set: lib.UNSET }).map(r => r.project.id), [id(4)]);
  assert.deepEqual(lib.filterRows(rows, { ...lib.emptyView, category: id(9) }).map(r => r.project.id), [id(4)]);
  assert.deepEqual(lib.filterRows(rows, { ...lib.emptyView, owner: id(10) }).map(r => r.project.id), [id(3)]);
  assert.deepEqual(lib.filterRows(rows, { ...lib.emptyView, focus: "health:risk" }).map(r => r.project.id), [id(3)]);
  const store = new Map(), storage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
  const views = lib.saveView([], " 我的风险项目 ", { ...lib.emptyView, focus: "health:risk" });
  assert.equal(lib.writeSavedViews(storage, id(10), views), true);
  assert.deepEqual(lib.readSavedViews(storage, id(10)).map(v => v.name), ["我的风险项目"]);
  assert.deepEqual(lib.readSavedViews(storage, id(11)), []);
  store.set(lib.savedViewsKey(id(10)), "{bad json"); assert.deepEqual(lib.readSavedViews(storage, id(10)), []);
  assert.equal(lib.writeSavedViews({ setItem() { throw new Error("blocked"); } }, id(10), views), false);
  assert.deepEqual(lib.readSavedViews(null, id(10)), []);
});
test("B4: cockpit filters by the customer on the approved 立项书, and older saved views read as all customers", () => {
  const rows = [row(3, "risk", { customers: ["小米", "云鲸"] }), row(4, "normal", { customers: ["云鲸"] }), row(5, "normal")];
  assert.deepEqual(lib.filterOptions(rows).customers, ["小米", "云鲸"].sort((a, b) => a.localeCompare(b, "zh-CN")));
  assert.deepEqual(lib.filterRows(rows, { ...lib.emptyView, customer: "云鲸" }).map(r => r.project.id), [id(3), id(4)]);
  assert.deepEqual(lib.filterRows(rows, { ...lib.emptyView, customer: "小米" }).map(r => r.project.id), [id(3)]);
  const store = new Map([[lib.savedViewsKey(id(10)), JSON.stringify([{ name: "旧视图", view: { set: "", category: "", owner: "", focus: "" } }])]]);
  const [old] = lib.readSavedViews({ getItem: key => store.get(key) ?? null }, id(10));
  assert.equal(old.view.customer, "");
  assert.equal(lib.filterRows(rows, old.view).length, 3);
});

test("cockpit hides prior rows synchronously on identity change and refuses malformed rows", async () => {
  const pending = [];
  const component = driver(ProjectManagerCockpit, { api: () => new Promise(resolve => pending.push(resolve)), principalId: id(10), onOpenProject() {} });
  component.render(); component.mount(); pending[0](cockpit([row(3, "normal")])); await tick();
  assert.match(markup(component.render()), /合成项目 3/);
  component.setProps({ principalId: id(11) }); assert.doesNotMatch(markup(component.render()), /合成项目 3/);
  assert.throws(() => lib.parseCockpit(cockpit([row(3, "normal"), row(3, "normal")])), /无法核对/);
  assert.throws(() => lib.parseCockpit({ ...cockpit([]), version: "other" }), /无法核对/);
  assert.equal(lib.slipText({ state: "late", reason: "预测晚于基线" }), "延期 · 预测晚于基线");
  // D848: summary numbers count projects under the current filters, as a click would show.
  const mini = (id, category, extra) => ({ project: { id, set: null, category: { id: category }, owner: { id: "o" } }, next_node: { slip: { state: "on_track" } }, health: { state: "normal" }, ...extra });
  const rows = [mini("a", "c1", { resource_conflict: true, agent_exceptions: 4 }), mini("b", "c2", { resource_conflict: true, status_update_missing: true }), mini("c", "c2", {})];
  assert.deepEqual(lib.summaryCounts(rows, { ...lib.emptyView, category: "c2" }), { active: 2, my_decisions: 0, missing_updates: 1, resource_conflicts: 1, agent_exceptions: 0 });
  assert.deepEqual(lib.summaryCounts(rows, { ...lib.emptyView, focus: "missing_updates" }), { active: 3, my_decisions: 0, missing_updates: 1, resource_conflicts: 2, agent_exceptions: 1 });
  // D848: the server label carries the same day count as 较基线延期.
  assert.equal(lib.slipText({ state: "late", reason: "预测晚于基线", days: 3, label: "延期 3 天" }), "延期 3 天 · 预测晚于基线");
  assert.equal(lib.slipText({ state: "done", reason: "节点已有具名阶段决定", days: 2, label: "已完成，比基线晚 2 天" }), "已完成，比基线晚 2 天");
  assert.equal(lib.dateText(null), "未知"); assert.equal(lib.dateText("2026-11-09"), "11月09日");
});

test("overview and manager cockpit render fixed framework outcomes and separate review indicators", async () => {
  const outputs = { available: true, framework: { id: id(70), revision: 3 }, items: [
    { key: "pump_report", label: "泵性能报告", role: "test_engineering", state: "UNKNOWN", state_label: "未知", detail: "尚缺当前验收依据", ref: null },
  ], review_metrics: [{ key: "evt_yield", name: "EVT 覆盖项合格率", minimum_percent: 95, state: "unmet", percent: 90, rule_version: "fixed_test_coverage_pass_percent@1" }] };
  const model = overview(); model.next_node.exit_outcomes = outputs;
  const first = driver(ProjectOverviewView, { api: async () => model, scope, principalId: id(10), onOpen() {}, onWriteUpdate() {} });
  first.render(); first.mount(); await tick();
  const html = markup(first.render());
  for (const text of ["泵性能报告", "未知", "EVT 覆盖项合格率", "未满足", "90.0%", "查看成果依据与评审"]) assert.ok(html.includes(text), text);
  assert.doesNotMatch(html, /fixed_test_coverage_pass_percent@1|固定框架 v3/);
  assert.doesNotMatch(html, /阶段节点未建/);
  const manager = driver(ProjectManagerCockpit, { api: async () => cockpit([row(3, "unknown", { exit_outcomes: outputs })]), principalId: id(10), onOpenProject() {} });
  manager.render(); manager.mount(); await tick();
  const rendered = markup(manager.render());
  assert.match(rendered, /泵性能报告/); assert.match(rendered, /90.0%/);
  assert.doesNotMatch(rendered, /阶段节点未建/);
});

test("overview keeps the three node times apart, counts exit conditions on the current stage, and shows one feed at a time", async () => {
  const model = overview();
  model.next_node.times = { task_key: null, baseline: "2026-12-01", forecast: { earliest: "2026-12-05", latest: "2026-12-09" }, actual: null };
  model.next_node.exit_conditions = Array.from({ length: 7 }, (_, n) => ({ key: `c${n}`, label: `合成条件 ${n}`, state: n < 2 ? "READY" : n === 2 ? "BLOCKED" : "UNKNOWN", state_label: n < 2 ? "满足" : n === 2 ? "阻塞" : "未知" }));
  const feed = (id, text) => React.createElement(OverviewFeed, { key: id, id, label: { activity: "动态", discussions: "讨论", notes: "备忘" }[id] }, React.createElement("p", null, text));
  const opened = [];
  const component = driver(ProjectOverviewView, { api: async () => model, scope, principalId: id(10), onOpen: (...args) => opened.push(args), onWriteUpdate() {}, notifications: React.createElement("span", null, "合成通知设置"), initialFeed: "discussions", children: [feed("activity", "合成动态内容"), feed("discussions", "合成讨论内容"), feed("notes", "合成备忘内容")] });
  component.render(); component.mount(); await tick(); let tree = component.render(); let html = markup(tree);
  // Three separate cells (D853: no promise row); unknown stays text.
  const cells = elements(tree, e => e.type === "dt").map(e => e.props.children);
  assert.deepEqual(cells, ["基线", "预测", "实际"]);
  for (const text of ["12月01日", "12月05日 — 12月09日", "出口条件 2/7", "全部 7 项", "合成通知设置"]) assert.ok(html.includes(text), text);
  assert.equal((html.match(/<dd>未知<\/dd>/g) ?? []).length, 1);
  // The stage flow opens 阶段与门禁.
  elements(tree, e => e.type === "button" && e.props["aria-current"] === "step")[0].props.onClick();
  assert.deepEqual(opened, [["gates"]]);
  // A followed thread link opens 讨论 first; other feeds mount only when chosen, then stay mounted but hidden.
  assert.match(html, /合成讨论内容/); assert.doesNotMatch(html, /合成动态内容|合成备忘内容/);
  elements(tree, e => e.type === "button" && e.props.children === "动态")[0].props.onClick(); tree = component.render(); html = markup(tree);
  assert.match(html, /合成动态内容/); assert.match(html, /<div class="feedPanel" hidden="">[^]*?合成讨论内容/); assert.doesNotMatch(html, /合成备忘内容/);
  assert.equal(elements(tree, e => e.type === "button" && e.props["aria-pressed"] === true)[0].props.children, "动态");
});

test("live status_updates_missing and resource_conflicts filter cockpit rows and show in overview without percentages", async () => {
  const model = overview({
    status_update: {
      latest: null,
      cycle: { available: true, configured: true, cadence: { status: "missing", missing: true, missing_since: "2026-11-07T09:00:00Z", current_deadline_at: null, next_slot_at: "2026-11-13T09:00:00Z" } },
    },
  });
  const ov = driver(ProjectOverviewView, { api: async () => model, scope, principalId: id(10), onOpen() {}, onWriteUpdate() {} });
  ov.render(); ov.mount(); await tick();
  const ovHtml = markup(ov.render());
  assert.match(ovHtml, /项目周报缺失/);
  assert.doesNotMatch(ovHtml, /%|完成率|任务完成/);

  const rows = [
    row(3, "risk", { status_update_missing: true, resource_conflict: false }),
    row(4, "normal", { status_update_missing: false, resource_conflict: true }),
  ];
  const live = {
    ...cockpit(rows),
    summary: {
      ...cockpit(rows).summary,
      resource_conflicts: { available: true, count: 2, project_count: 1 },
      status_updates_missing: { available: true, count: 1, configured_count: 2 },
    },
  };
  const mgr = driver(ProjectManagerCockpit, { api: async () => live, principalId: id(10), onOpenProject() {} });
  mgr.render(); mgr.mount(); await tick();
  let tree = mgr.render();
  assert.equal(elements(tree, e => e.props?.className === "unavailable").length, 1); // agent_exceptions unavailable in this fixture
  elements(tree, e => e.type === "button" && String(e.props.children).includes("项目周报缺失"))[0].props.onClick();
  tree = mgr.render();
  assert.equal(elements(tree, e => e.type?.name === "Row").length, 1);
  assert.match(markup(tree), /合成项目 3/);
  assert.doesNotMatch(markup(tree).replace(/ style="[^"]*"/g, ""), /%|任务数|完成率/);
});

test("live agent_exceptions (D401) filters cockpit rows and lists rule items in the overview", async () => {
  const model = overview({
    agent_exceptions: { available: true, count: 1, source: "规则例外", counts_as_todo: false, items: [
      { key: "commitment_due:x", rule: "commitment_due", rule_label: "承诺到期提醒", phase: "overdue", source_id: id(70), title: "泵测报告", at: "2026-11-20T09:00:00Z", rule_owner_id: id(10) },
    ] },
  });
  const ov = driver(ProjectOverviewView, { api: async () => model, scope, principalId: id(10), onOpen() {}, onWriteUpdate() {} });
  ov.render(); ov.mount(); await tick();
  const ovHtml = markup(ov.render());
  assert.match(ovHtml, /1 项按规则提醒/);
  assert.match(ovHtml, /承诺到期提醒/);
  assert.match(ovHtml, /已逾期/);

  const rows = [row(5, "risk", { agent_exceptions: 2 }), row(6, "normal", { agent_exceptions: 0 })];
  const live = { ...cockpit(rows), summary: { ...cockpit(rows).summary,
    resource_conflicts: { available: true, count: 0 }, status_updates_missing: { available: true, count: 0 },
    agent_exceptions: { available: true, count: 2, project_count: 1, source: "规则例外" } } };
  const mgr = driver(ProjectManagerCockpit, { api: async () => live, principalId: id(10), onOpenProject() {} });
  mgr.render(); mgr.mount(); await tick();
  let tree = mgr.render();
  assert.equal(elements(tree, e => e.props?.className === "unavailable").length, 0);
  elements(tree, e => e.type === "button" && String(e.props.children).includes("小Pai 例外"))[0].props.onClick();
  tree = mgr.render();
  assert.equal(elements(tree, e => e.type?.name === "Row").length, 1);
  assert.match(markup(tree), /合成项目 5/);
  assert.match(markup(tree), /小Pai 例外 2/);
});

test("empty cockpit renders one sentence instead of empty charts and filter chrome", async () => {
  const mgr = driver(ProjectManagerCockpit, { api: async () => cockpit([]), principalId: id(10), onOpenProject() {} });
  mgr.render(); mgr.mount(); await tick();
  const html = markup(mgr.render());
  assert.match(html, /还没有进行中的项目/);
  assert.doesNotMatch(html, /整体状态|健康度分布|本周新立项与最新进展/);
});

test("D405: saved views are kept in the person's preferences, saved with one retry on a conflict", async () => {
  const view = { ...lib.emptyView, focus: "health:risk" };
  assert.equal(lib.cockpitViewsFrom({ preferences: {} }), null);
  assert.deepEqual(lib.cockpitViewsFrom({ preferences: { cockpit_views: [{ name: "旧", view: { set: "", category: "", owner: "", focus: "" } }] } })[0].view.customer, "");
  let revision = 3, conflicts = 1;
  const calls = [];
  const api = async (path, body) => {
    calls.push(body ? `POST ${body.expected_revision}` : "GET");
    if (!body) return { revision, preferences: { role: "quality", cockpit_views: [] } };
    if (conflicts-- > 0) { revision += 1; throw Object.assign(new Error("conflict"), { status: 409 }); }
    assert.equal(body.preferences.role, "quality");
    return { revision: revision + 1, preferences: body.preferences };
  };
  const saved = await lib.saveCockpitViews(api, [{ name: "我的风险", view }]);
  assert.deepEqual(saved.map(item => item.name), ["我的风险"]);
  assert.deepEqual(calls, ["GET", "POST 3", "GET", "POST 4"]);
  conflicts = 5;
  await assert.rejects(lib.saveCockpitViews(api, []), /conflict/);
});

test("P290: an automatic report says so, and only its owner gets the switch and the withdrawal", async () => {
  const status_update = { latest: { id: id(70), actor: person(10, "合成负责人"), fact_summary: "本期完成泵测", next_steps: "安排复测", created_at: "2026-11-07T09:00:00Z", receipt_id: id(71), automatic: { slot_at: "2026-11-07T09:00:00Z" } },
    cycle: { available: true, configured: true, cadence: { mode: "publish", status: "on_track", missing: false, missing_since: null, current_deadline_at: null, next_slot_at: "2026-11-13T18:10:00Z", original_timezone: "Asia/Shanghai" } } };
  const read = async principalId => { const view = driver(ProjectOverviewView, { api: async () => overview({ status_update }), scope, principalId, onOpen() {}, onWriteUpdate() {} }); view.render(); view.mount(); await tick(); return markup(view.render()); };
  const owner = await read(id(10)), member = await read(id(11));
  for (const html of [owner, member]) { assert.match(html, /按规则自动发布/); assert.match(html, /下次自动发周报：11月14日 02:10（北京时间）/); }
  assert.match(owner, /自动发周报设置/); assert.match(owner, />撤回</);
  assert.doesNotMatch(member, /自动发周报设置|>撤回</);
});
