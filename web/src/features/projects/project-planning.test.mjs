import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(process.env.PDOS_WEB_DEPENDENCIES ?? webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
let hooks = null;
/* eslint-disable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps -- Test-only state/effect dispatcher; SSR delegates unchanged. */
const reactShim = { ...React,
  useState(initial) {
    if (!hooks) return React.useState(initial);
    const own = hooks, index = own.index++;
    if (!(index in own.values)) own.values[index] = typeof initial === "function" ? initial() : initial;
    return [own.values[index], value => { own.values[index] = typeof value === "function" ? value(own.values[index]) : value; }];
  },
  useRef(initial) {
    if (!hooks) return React.useRef(initial);
    const index = hooks.index++;
    if (!(index in hooks.values)) hooks.values[index] = { current: initial };
    return hooks.values[index];
  },
  useCallback(callback, dependencies) { return hooks ? callback : React.useCallback(callback, dependencies); },
  useEffect(callback, dependencies) { if (!hooks) React.useEffect(callback, dependencies); else hooks.effects.push(callback); },
};
/* eslint-enable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps */
const modules = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule:true, default:new Proxy({}, {get:(_,key)=>String(key)}) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (modules.has(filename)) return modules.get(filename).exports;
  const loaded = new Module(filename); modules.set(filename, loaded);
  loaded.require = specifier => specifier === "react" ? reactShim
    : specifier === "@phosphor-icons/react" ? new Proxy({}, { get: (_, key) => key === "__esModule" ? false : () => React.createElement("svg") })
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText, filename);
  return loaded.exports;
}
const { ProjectPlanning } = load(path.join(directory, "project-planning.tsx"));
const { restorePlanningDraft, projectCreationMoved, planningStorageKey } = load(path.join(directory, "project-planning-state.ts"));
const { blankProjectDraft, buildSchedule, planSourceReads } = load(path.join(webRoot, "src/lib/project-plan-view.ts"));
const product = { id: "11111111-1111-4111-8111-111111111111", name: "合成型号", purpose: "合成用途", revision: 4 };
const principal = "22222222-2222-4222-8222-222222222222";
const storageKey = `pdos-next:project-plan:${principal}:${product.id}`;
const draft = { ...blankProjectDraft(product.purpose), name: "历史创建名称", scope: "原范围", definitionId: "old-definition", visibility: "category",
  projectId: "existing-project", startUtc: "2026-10-12T01:00", timezone: "Asia/Shanghai", calendarVersion: "retained-v3", holidays: "2026-10-15",
  tasks: [{ key: "task-1", title: "原工程任务", discipline: "engineering", depends_on: [], minimum: "30", maximum: "60", basis: "本人合成估计" },
    { key: "task-2", title: "原 NPI 任务", discipline: "npi", depends_on: ["task-1"], minimum: "", maximum: "", basis: "尚未知" }], reason: "保留的首计划说明" };
const project = { id: draft.projectId, name: "G0 项目", purpose: "项目用途", scope: "G0 范围", owner_id: principal, visibility: "category", revision: 2,
  source_status: "current", definition: { id: "definition", title: "固定定义", revision: 2 }, required_source_read_set: [{ artifact_id: "proof", expected_revision: 3 }],
  proposals: [], plan: null, tasks: [], work_packages: [] };
const pending = (operation, stage = "execute") => ({ stage, command: { command_id: "original-command", idempotency_key: "original-key", operation,
  product_id: product.id, expected_revision: 4, source_read_set: project.required_source_read_set, payload: { project_id: project.id, confirmation_token: "original-token" } } });
function elements(tree, predicate) {
  if (!tree || typeof tree !== "object") return [];
  if (Array.isArray(tree)) return tree.flatMap(item => elements(item, predicate));
  return [...(predicate(tree) ? [tree] : []), ...elements(tree.props?.children, predicate)];
}
function session(props) {
  const element = ProjectPlanning(props), state = { index: 0, values: [], effects: [] };
  return { render() { hooks = state; state.index = 0; state.effects = []; try { return element.type(element.props); } finally { hooks = null; } },
    mount() { state.effects.forEach(effect => effect()); } };
}
const tick = () => new Promise(resolve => setImmediate(resolve));
async function withStorage(local, callback) {
  const original = globalThis.localStorage, entries = new Map([[storageKey, JSON.stringify(local)], ["unrelated-plan", "untouched"]]);
  globalThis.localStorage = { getItem: key => entries.get(key) ?? null, setItem: (key, value) => entries.set(key, value) };
  try { await callback(entries); } finally { globalThis.localStorage = original; }
}
async function mounted(local, api, callback, extraProps = {}) {
  await withStorage(local, async entries => {
    const component = session({ product, principalId: principal, api, onSaved() {}, ...extraProps });
    component.render(); component.mount(); await tick(); await callback(component, entries);
  });
}

test("direct project hydration reads only that project and migrates only its matching legacy input", async () => {
  const calls = [];
  await mounted({ draft, pending: null }, async (path, body) => {
    calls.push({ path, body }); return { items: [project], has_more: false, unavailable_count: 0 };
  }, async (component, entries) => {
    // The project, then that same project's NPI planning view (D35); nothing else.
    assert.deepEqual(calls, [
      { path: `v1/products/${product.id}/projects/${project.id}`, body: undefined },
      { path: `v1/products/${product.id}/projects/${project.id}/npi`, body: undefined },
    ]);
    assert.deepEqual(JSON.parse(entries.get(planningStorageKey(principal, product.id, project.id))), { draft, pending: null });
    assert.deepEqual(JSON.parse(entries.get(storageKey)), { draft, pending: null });
    const tree = component.render();
    assert.ok(elements(tree, e => e.type === "select" && e.props.value === project.id && e.props.disabled).length);
    assert.ok(elements(tree, e => e.type?.name === "PlanTaskEditor" && e.props.draft.tasks[0].title === "原工程任务").length);
    assert.equal(elements(tree, e => e.props?.id === `project-editor-pane-${product.id}`)[0].props.hidden, true);
  }, { projectId: project.id, categoryId: "synthetic-category" });
});

test("other project input and unknown pending save remain in their old cache, never populate the direct editor", async () => {
  const local = { draft: { ...draft, projectId: "another-project" }, pending: pending("work.plan.propose") };
  local.pending.command.payload.project_id = "another-project";
  const calls = [];
  await mounted(local, async (path, body) => { calls.push({ path, body }); return { items: [project], has_more: false, unavailable_count: 0 }; }, async (component, entries) => {
    const tree = component.render();
    assert.deepEqual(JSON.parse(entries.get(storageKey)), local);
    assert.equal(entries.has(planningStorageKey(principal, product.id, project.id)), false);
    assert.equal(elements(tree, e => e.props?.children === "重试提交").length, 0);
    assert.equal(elements(tree, e => e.type?.name === "PlanTaskEditor" && e.props.draft.tasks[0].title === "原工程任务").length, 0);
    assert.equal(calls.filter(call => call.body).length, 0);
  }, { projectId: project.id });
});

test("direct cache binding rejects a pending request to another project while preserving the original value", () => {
  const local = { draft, pending: pending("work.plan.apply") };
  local.pending.command.payload.project_id = "another-project";
  const before = structuredClone(local);
  assert.equal(restorePlanningDraft(local, product.id, project.id), null);
  assert.deepEqual(local, before);
  assert.notEqual(planningStorageKey(principal, product.id, project.id), planningStorageKey(principal, product.id, "another-project"));
});

test("direct project reload retains the unknown original save and only an explicit retry replays it unchanged", async () => {
  const waiting = pending("work.plan.apply"), calls = [];
  await mounted({ draft, pending: waiting }, async (path, body) => {
    calls.push({ path, body });
    return body ? { id: "original-receipt", subject_type: "plan_revision", subject_id: "actual-plan" }
      : { items: [project], has_more: false, unavailable_count: 0 };
  }, async (component, entries) => {
    const scopedKey = planningStorageKey(principal, product.id, project.id);
    assert.equal(calls.filter(call => call.body).length, 0);
    assert.deepEqual(JSON.parse(entries.get(scopedKey)), { draft, pending: waiting });
    const retry = elements(component.render(), e => e.props?.children === "重试提交")[0];
    await retry.props.onClick(); await tick();
    assert.deepEqual(calls.filter(call => call.body), [{ path: "v1/commands", body: waiting.command }]);
    assert.deepEqual(JSON.parse(entries.get(scopedKey)), { draft, pending: null });
  }, { projectId: project.id });
});

test("direct read failure keeps input, avoids a false empty project and refreshes without issuing a command", async () => {
  let fails = true; const calls = [];
  await mounted({ draft, pending: null }, async (path, body) => {
    calls.push({ path, body });
    if (fails) throw Object.assign(new Error("合成项目暂不可读"), { status: 503 });
    return { items: [project], has_more: false, unavailable_count: 0 };
  }, async (component, entries) => {
    let tree = component.render();
    assert.ok(elements(tree, e => e.props?.role === "alert" && e.props.children === "合成项目暂不可读").length);
    assert.equal(elements(tree, e => e.type === "p" && String(e.props.children).includes("还没有项目")).length, 0);
    assert.deepEqual(JSON.parse(entries.get(storageKey)), { draft, pending: null });
    fails = false;
    // Refresh sits in the header's overflow menu; the project is fixed here, so no project card is repeated.
    elements(tree, e => e.props?.role === "menuitem" && e.props.children?.some?.(child => child === "刷新"))[0].props.onClick();
    await tick(); tree = component.render();
    assert.ok(elements(tree, e => e.type === "strong" && e.props.children === "还没有计划").length);
    assert.equal(elements(tree, e => e.type === "h4" && e.props.children === project.name).length, 0);
    assert.ok(elements(tree, e => e.type?.name === "PlanAlternatives" && e.props.project.id === project.id).length);
    assert.equal(calls.filter(call => call.body).length, 0);
  }, { projectId: project.id });
});

for (const stage of ["preview", "execute"]) test(`retire ${stage} project.create only, preserving every plan draft field`, () => {
  const local = { draft, pending: pending("project.create", stage) }, before = structuredClone(local);
  const restored = restorePlanningDraft(local, product.id);
  assert.equal(restored.retiredCreation, true); assert.equal(restored.pending, null); assert.deepEqual(restored.draft, draft); assert.deepEqual(local, before);
});
test("malformed retired command cannot discard a valid plan draft", () => {
  const restored = restorePlanningDraft({ draft, pending: { command: { operation: "project.create" } } }, product.id);
  assert.deepEqual(restored.draft, draft); assert.equal(restored.pending, null);
});
for (const [operation, stage] of [["work.plan.propose", "execute"], ["work.plan.apply", "preview"], ["work.plan.apply", "execute"]]) {
  test(`retain exact ${operation} ${stage} retry and source set`, () => {
    const local = { draft, pending: pending(operation, stage) };
    assert.deepEqual(restorePlanningDraft(local, product.id), { ...local, retiredCreation: false });
    assert.equal(restorePlanningDraft(local, "another-product"), null);
  });
}
test("retired cache hydration persists request removal, renders G0 guidance and performs read-only project refresh", async () => {
  const calls = [];
  await mounted({ draft, pending: pending("project.create") }, async (path, body) => { calls.push({ path, body }); return { items: [project], has_more: false, unavailable_count: 0 }; }, async (component, entries) => {
    assert.deepEqual(calls, [{ path: `v1/products/${product.id}/projects`, body: undefined }]);
    assert.deepEqual(JSON.parse(entries.get(storageKey)), { draft, pending: null }); assert.equal(entries.get("unrelated-plan"), "untouched");
    const tree = component.render();
    assert.ok(elements(tree, e => e.props?.role === "status" && e.props.children === projectCreationMoved).length);
    assert.equal(elements(tree, e => e.props?.children === "重试提交").length, 0);
    assert.equal(elements(tree, e => e.type === "input" && e.props.value === "历史创建名称").length, 0);
    assert.equal(elements(tree, e => e.type === "form").length, 1);
    assert.ok(elements(tree, e => e.type === "h4" && e.props.children === "G0 项目").length);
    assert.ok(elements(tree, e => e.type?.name === "PlanTaskEditor" && e.props.draft.tasks[0].title === "原工程任务").length);
  });
});
test("retained first-plan request retries unchanged without rebuilding or replacing its draft", async () => {
  const waiting = pending("work.plan.propose"), calls = [];
  await mounted({ draft, pending: waiting }, async (path, body) => { calls.push({ path, body }); if (body) return { id: "receipt", subject_type: "plan_proposal", subject_id: "proposal" }; return { items: [project], has_more: false, unavailable_count: 0 }; }, async (component, entries) => {
    const retry = elements(component.render(), e => e.props?.children === "重试提交")[0]; await retry.props.onClick(); await tick();
    const writes = calls.filter(call => call.body); assert.equal(writes.length, 1); assert.deepEqual(writes[0], { path: "v1/commands", body: waiting.command });
    assert.deepEqual(JSON.parse(entries.get(storageKey)), { draft, pending: null });
  });
});
test("existing G0 project can still save a first-plan proposal using pinned source reads", async () => {
  const calls = [];
  await mounted({ draft, pending: null }, async (path, body) => { calls.push({ path, body }); if (body) return { id: "receipt", subject_type: "plan_proposal", subject_id: "proposal" }; return { items: [project], has_more: false, unavailable_count: 0 }; }, async component => {
    elements(component.render(), e => e.type === "form")[0].props.onSubmit({ preventDefault() {} }); await tick();
    const writes = calls.filter(call => call.body); assert.equal(writes.length, 1); assert.equal(writes[0].body.operation, "work.plan.propose");
    assert.deepEqual(writes[0].body.source_read_set, project.required_source_read_set);
    assert.deepEqual(writes[0].body.payload, { project_id: project.id, expected_project_revision: project.revision, base_plan_id: null, resource_demands: [], schedule: buildSchedule(draft), reason: draft.reason });
  });
});
test("first-plan apply still previews then executes the exact confirmed request", async () => {
  const calls = [], schedule = buildSchedule(draft);
  const forecast = { calendar_ref: schedule.calendar, tasks: [], earliest_finish: null, latest_finish: null, warnings: [] };
  const proposal = { id: "proposal", revision: 1, reason: "合成计划", input_snapshot: schedule, forecast, project_revision: project.revision };
  await mounted({ draft, pending: null }, async (path, body) => {
    calls.push({ path, body });
    if (!body) return { items: [{ ...project, proposals: [proposal] }], has_more: false, unavailable_count: 0 };
    if (path.endsWith("preview")) return { command: { ...body, payload: { ...body.payload, confirmation_token: "plan-token" } },
      confirmation_token: "plan-token", expires_at: "2099-01-01T00:00:00Z",
      review: { operation: "work.plan.apply", name: project.name, effect: "应用首计划", forecast, input_snapshot: schedule } };
    return { id: "receipt", subject_type: "plan_revision", subject_id: "plan" };
  }, async component => {
    elements(component.render(), e => e.type?.name === "PlanAlternatives")[0].props.onApply(proposal, { focus() {} }); await tick();
    const confirmed = elements(component.render(), e => e.props?.children === "确认采用")[0];
    assert.ok(confirmed); confirmed.props.onClick(); await tick();
    const writes = calls.filter(call => call.body); assert.equal(writes.length, 2);
    assert.equal(writes[0].path, "v1/commands/preview"); assert.equal(writes[1].path, "v1/commands");
    assert.equal(writes[0].body.operation, "work.plan.apply");
    assert.deepEqual(writes[1].body, { ...writes[0].body, payload: { ...writes[0].body.payload, confirmation_token: "plan-token" } });
  });
});
test("initial rendering exposes G0 route guidance without a project creation control or network write", () => {
  const output = renderToStaticMarkup(React.createElement(ProjectPlanning, { product, principalId: principal, api: () => { throw Error("No render IO"); }, onSaved() {} }));
  assert.ok(output.includes("编辑计划")); assert.ok(output.includes("编排计划")); assert.ok(output.includes("更多计划操作"));
  assert.match(output, /id="project-editor-pane-[^"]+" hidden/);
  assert.equal(output.includes("核对范围并建立项目"), false); assert.equal(output.includes("项目名称<input"), false);
});

test("a newly added task never reuses the key of a removed historical task", async()=>{
  await mounted({draft,pending:null},async()=>({items:[project],has_more:false,unavailable_count:0}),async component=>{
    const editor=elements(component.render(),e=>e.type?.name==="PlanTaskEditor")[0];
    editor.props.onChange({...draft,tasks:[draft.tasks[0]]});
    elements(component.render(),e=>e.props?.children?.some?.(c=>c==="新增任务"))[0].props.onClick();
    const next=elements(component.render(),e=>e.type?.name==="PlanTaskEditor")[0].props.draft.tasks;
    assert.equal(next.length,2);assert.notEqual(next[1].key,draft.tasks[1].key);assert.notEqual(next[1].key,draft.tasks[0].key);
  });
});

test("new NPI duration sources enter the exact read set and conflicting versions are rejected",()=>{
  const identity="00000000-0000-4000-8000-000000000090";
  const inherited=[{artifact_id:"00000000-0000-4000-8000-000000000089",expected_revision:1}];
  const basis={tasks:{report:{sources:[{kind:"artifact",id:identity,revision:2}]}}};
  assert.deepEqual(planSourceReads(basis,inherited),[...inherited,{artifact_id:identity,expected_revision:2}]);
  assert.throws(()=>planSourceReads(basis,[{artifact_id:identity,expected_revision:1}]),/不同版本/);
  assert.throws(()=>planSourceReads({tasks:{report:{sources:[{kind:"artifact",id:identity,revision:0}]}}},[]));
});
test("the plan timeline groups tasks by stage, keeps the gate's four times as separate marks and never draws a reversed bar", () => {
  const { PlanTimeline } = load(path.join(directory, "plan/plan-timeline.tsx"));
  const task = (key, stage, start, finish) => ({ key, title: `任务 ${key}`, discipline: "engineering", depends_on: [], duration_min_minutes: 60, duration_max_minutes: 120, estimate_source: null, stage_keys: stage ? [stage] : [], earliest_start: start, earliest_finish: finish, latest_start: start, latest_finish: finish, calendar_ref: {}, unknown_reasons: [], blocked_by: [] });
  const value = { tasks: [task("a", "evt", "2030-01-02T01:00:00Z", "2030-01-09T09:00:00Z"), task("b", "dvt", "2030-01-20T01:00:00Z", "2030-01-10T09:00:00Z"), task("c", null, null, null)] };
  const governance = { stages: [{ key: "evt", name: "工程验证" }, { key: "dvt", name: "设计验证" }], next_gate_name: "G2", timeline: { task_key: "a", baseline: { latest_finish: "2030-01-08T09:00:00Z" }, forecast: { latest_finish: "2030-01-09T09:00:00Z" }, commitments: [{ promised_at: "2030-01-10T09:00:00Z", fulfilled: false }, { promised_at: null, fulfilled: false }], actual: null } };
  const lanesOf = element => elements(element, e => Array.isArray(e.props?.lanes))[0].props.lanes;
  const lanes = lanesOf(PlanTimeline({ value, governance }));
  assert.deepEqual(lanes.map(lane => lane.label), ["门禁 · G2", "工程验证", "设计验证", "未分阶段"]);
  assert.deepEqual(lanes[0].items.map(item => [item.title, item.tone]), [["基线", "neutral"], ["预测", "info"], ["承诺", "primary"]]);
  assert.equal(lanes[1].items[0].tone, "primary"); assert.equal(lanes[1].items[0].end, "2030-01-09T09:00:00Z");
  assert.equal(lanes[2].items[0].start, null); assert.equal(lanes[2].items[0].end, null);
  // A stage task forecast past the gate's open commitment turns warning and says by how much; the gate task keeps its own tone.
  const late = lanesOf(PlanTimeline({ value: { tasks: [...value.tasks, task("d", "evt", "2030-01-05T01:00:00Z", "2030-01-13T09:00:00Z")] }, governance: { ...governance, current_stage: { key: "evt", name: "工程验证" } } }));
  const lateItem = late[1].items.find(item => item.id === "d");
  assert.equal(lateItem.tone, "warning"); assert.match(lateItem.meta, /晚于门禁承诺 3 天/);
  assert.equal(late[1].items.find(item => item.id === "a").tone, "primary");
  const unestimated = lanesOf(PlanTimeline({ value: { tasks: [{ ...task("e", null, "2030-01-02T01:00:00Z", "2030-01-03T09:00:00Z"), duration_max_minutes: null }] } }))[0].items[0];
  assert.equal(unestimated.tone, "neutral"); assert.equal(unestimated.meta, "排期信息不全");
  const empty = PlanTimeline({ value: { tasks: [task("c", null, null, null)] } });
  assert.match(renderToStaticMarkup(empty), /还没有带日期的计划任务/);
});

test("the adopted plan opens on the timeline, flags late and unestimated tasks and keeps the gate's four times in separate cells", () => {
  const { PlanBoard } = load(path.join(directory, "plan/plan-board.tsx"));
  const task = (key, finish, extra = {}) => ({ key, title: `任务 ${key}`, discipline: "engineering", depends_on: [], duration_min_minutes: 60, duration_max_minutes: 120, estimate_source: null, stage_keys: ["evt"], earliest_start: "2030-01-02T01:00:00Z", earliest_finish: finish, latest_start: "2030-01-02T01:00:00Z", latest_finish: finish, calendar_ref: {}, unknown_reasons: [], blocked_by: [], ...extra });
  const value = { calendar_ref: { timezone: "Asia/Shanghai" }, warnings: [], tasks: [task("a", "2030-01-09T09:00:00Z"), task("b", "2030-01-20T09:00:00Z"), task("c", "2030-01-05T09:00:00Z", { duration_max_minutes: null })] };
  const governance = { stages: [{ key: "evt", name: "工程验证" }], current_stage: { key: "evt", name: "工程验证" }, next_gate_name: "G2", timeline: { task_key: "a", baseline: null, forecast: { latest_finish: "2030-01-09T09:00:00Z" }, commitments: [{ promised_at: "2030-01-10T09:00:00Z", fulfilled: false }], actual: null } };
  const html = renderToStaticMarkup(React.createElement(PlanBoard, { value, governance }));
  assert.match(html, /aria-pressed="true"[^>]*>时间线</); assert.match(html, /aria-label="计划时间线"/);
  assert.match(html, /1 项晚于门禁/); assert.match(html, /排期信息不全 1 项/);
  const cells = [...html.matchAll(/<span>(基线|预测|承诺|实际)<\/span><p>([^<]*)/g)].map(match => [match[1], match[2]]);
  assert.deepEqual(cells, [["基线", "未知"], ["预测", "2030/1/9"], ["承诺", "2030/1/10"], ["实际", "未知"]]);
  const none = renderToStaticMarkup(React.createElement(PlanBoard, { value, governance: { ...governance, timeline: { ...governance.timeline, commitments: [] } } }));
  assert.match(none, /<span>承诺<\/span><p>暂无/); assert.doesNotMatch(none, /晚于门禁/);
});

test("1-click category standard NPI plan adoption works deterministically even when AI generation failed", async () => {
  const calls = [];
  const standardPlan = {
    activation_mode: "stage_gated",
    path: "light",
    start_utc: "2026-11-23T01:00:00+00:00",
    tasks: [
      { key: "prd_freeze", title: "PRD 与规格冻结", discipline: "npi", depends_on: [], duration_min_minutes: 960, duration_max_minutes: 1920, estimate_source: "framework_blueprint" },
      { key: "proto_verify", title: "样机验证评审", discipline: "engineering", depends_on: ["prd_freeze"], duration_min_minutes: 1440, duration_max_minutes: 2880, estimate_source: "framework_blueprint" },
    ],
    npi: {
      framework_id: "33333333-3333-4333-8333-333333333333",
      framework_revision: 2,
      tasks: {
        prd_freeze: { role: "product_manager", stage: "planning", deliverable: "规格书", outcome_keys: ["specification_freeze"], sources: [{ kind: "framework_outcome", id: "33333333-3333-4333-8333-333333333333", revision: 2, key: "specification_freeze" }] },
        proto_verify: { role: "test_engineering", stage: "prototype_validation", deliverable: "样机报告", outcome_keys: ["performance_report"], sources: [{ kind: "framework_outcome", id: "33333333-3333-4333-8333-333333333333", revision: 2, key: "performance_report" }] },
      },
      milestones: { planning: "prd_freeze", prototype_validation: "proto_verify" },
    },
  };
  const npiView = {
    project_id: project.id,
    project_revision: project.revision,
    framework: { id: "33333333-3333-4333-8333-333333333333", revision: 2, project_type: "new_product" },
    new_framework: null,
    activation_mode: "stage_gated",
    path: "light",
    differences: [],
    standard_plan: standardPlan,
    execution_recipients: [{ id: principal, name: "项目负责人" }],
    generation: { run_id: "failed-run", state: "failed", reason: "模型上下文超限", retry_available: true, candidate: null, failures: [] },
  };
  const forecast = {
    calendar_ref: { key: "manual", version: "retained-v3", timezone: "Asia/Shanghai" },
    tasks: [],
    earliest_finish: "2026-11-28T09:00:00Z",
    latest_finish: "2026-12-03T09:00:00Z",
    warnings: [],
  };
  await mounted({ draft: { ...draft, npiBasis: undefined }, pending: null }, async (reqPath, body) => {
    calls.push({ path: reqPath, body });
    if (reqPath.endsWith("/npi")) return npiView;
    if (!body) return { items: [project], has_more: false, unavailable_count: 0 };
    if (reqPath.endsWith("preview")) {
      return {
        command: { ...body, payload: { ...body.payload, confirmation_token: "std-token" } },
        confirmation_token: "std-token",
        expires_at: "2099-01-01T00:00:00Z",
        review: { operation: "work.plan.apply", name: project.name, effect: "按阶段门禁逐级解锁", forecast, input_snapshot: body.payload.draft.schedule, activate_work: true },
      };
    }
    return { id: "std-receipt", subject_type: "plan_revision", subject_id: "std-plan" };
  }, async component => {
    const tree = component.render();
    // Header edit button is no longer deadlocked even when draft.npiBasis was initially undefined
    const headerEdit = elements(tree, e => e.props?.["aria-controls"] === `project-editor-pane-${product.id}`)[0];
    assert.equal(headerEdit.props.disabled, false);

    // 1-click deterministic standard plan adoption
    const adoptBtn = elements(tree, e => e.props?.children === "采用品类标准计划")[0];
    assert.ok(adoptBtn);
    adoptBtn.props.onClick({ currentTarget: { focus() {} } });
    await tick();

    const confirmBtn = elements(component.render(), e => e.props?.children === "确认采用")[0];
    assert.ok(confirmBtn);
    confirmBtn.props.onClick();
    await tick();

    const writes = calls.filter(c => c.body);
    assert.equal(writes.length, 2);
    assert.equal(writes[0].path, "v1/commands/preview");
    assert.equal(writes[0].body.operation, "work.plan.apply");
    assert.equal(writes[0].body.payload.draft.activate_work, true);
    assert.equal(writes[0].body.payload.draft.schedule.tasks.length, 2);
    assert.deepEqual(writes[0].body.payload.draft.npi, standardPlan.npi);
    assert.equal(writes[1].path, "v1/commands");
  }, { projectId: project.id });
});

test("D683 critical-path slippage attribution isolates root-cause node and respects float absorption in What-If sandbox", () => {
  const { simulateWhatIf } = load(path.join(webRoot, "src/lib/project-forecast.ts"));
  const result = {
    status: "complete",
    float_status: "calculated",
    critical_path: ["mold_t1", "dvt_rel"],
    project_finish: { earliest: "2026-12-10T09:00:00Z", latest: "2026-12-15T09:00:00Z" },
    planned_finish: "2026-12-10T09:00:00Z",
    as_of: "2026-11-23T00:00:00Z",
    as_of_day: "2026-11-23",
    calendar: { key: "factory", version: "v1", timezone: "Asia/Shanghai", label: "工厂日历" },
    tasks: [
      { key: "mold_t1", task_id: "t1", origin: "actual_and_remaining", status: "range", start: { earliest: null, latest: null }, finish: { earliest: null, latest: null }, float_minutes: 0, working_float_minutes: 0, critical: true, issues: [], depends_on: [], planned_finish: null, planned_latest_finish: null, shift_minutes: 2400 },
      { key: "dvt_rel", task_id: "t2", origin: "estimate", status: "range", start: { earliest: null, latest: null }, finish: { earliest: null, latest: null }, float_minutes: 0, working_float_minutes: 0, critical: true, issues: [], depends_on: ["mold_t1"], planned_finish: null, planned_latest_finish: null, shift_minutes: 2400 },
      { key: "pkg_drop", task_id: "t3", origin: "estimate", status: "range", start: { earliest: null, latest: null }, finish: { earliest: null, latest: null }, float_minutes: 1440, working_float_minutes: 1440, critical: false, issues: [], depends_on: [], planned_finish: null, planned_latest_finish: null, shift_minutes: 0 },
    ],
    commitments: [],
    issues: [],
    effect: "",
    plan: { id: "p1", revision: 1 },
  };
  const baseSim = simulateWhatIf(result, {});
  // mold_t1 introduced +2400 min (+5 workdays); dvt_rel merely inherited it (introducedMinutes === 0)
  assert.equal(baseSim.drivers[0].key, "mold_t1");
  assert.equal(baseSim.drivers[0].introducedMinutes, 2400);
  const dvtDriver = baseSim.drivers.find(d => d.key === "dvt_rel");
  assert.equal(dvtDriver.introducedMinutes, 0);

  // Delaying non-critical pkg_drop by +2 workdays (960m < 1440m float) causes 0 project finish delay!
  assert.equal(simulateWhatIf(result, { pkg_drop: 2 }).projectedDeltaMinutes, 0);
  // Compressing critical mold_t1 by -4 workdays (-1920m) is capped at -1440m (-3 workdays) because pkg_drop becomes critical!
  assert.equal(simulateWhatIf(result, { mold_t1: -4 }).projectedDeltaMinutes, -1440);
});
