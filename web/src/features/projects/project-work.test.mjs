import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Actual component events/hooks and actual transport library. This is neither
// a browser nor PostgreSQL/qualification evidence; storage and HTTP are substitutes.
const directory = path.dirname(fileURLToPath(import.meta.url)), root = path.resolve(directory, "../../.."), dependency = createRequire(path.join(root, "package.json"));
const ts = dependency("typescript"), React = dependency("react"), { renderToStaticMarkup } = dependency("react-dom/server");
let hooks = null;
globalThis.requestAnimationFrame = () => 0;
const same = (a, b) => !!a && !!b && a.length === b.length && a.every((v, i) => Object.is(v, b[i]));
const react = { ...React, useState(initial) { const own = hooks, index = own.index++; if (!(index in own.slots)) own.slots[index] = typeof initial === "function" ? initial() : initial; return [own.slots[index], value => { if (!own.disposed) { own.slots[index] = typeof value === "function" ? value(own.slots[index]) : value; own.dirty = true; } }]; }, useRef(initial) { const index = hooks.index++; if (!(index in hooks.slots)) hooks.slots[index] = { current: initial }; return hooks.slots[index]; }, useCallback(callback, deps) { const index = hooks.index++; if (!same(hooks.slots[index]?.deps, deps)) hooks.slots[index] = { callback, deps }; return hooks.slots[index].callback; }, useEffect(effect, deps) { const own = hooks, index = own.index++; if (!same(own.slots[index]?.deps, deps)) { const before = own.slots[index], next = { deps, cleanup: before?.cleanup }; own.slots[index] = next; own.effects.push(() => { next.cleanup?.(); next.cleanup = effect(); }); } } };
const modules = new Map();
// This harness drives ProjectWork's hooks only; the task-view popovers are leaf components
// that render with real React (closed by default), so tests drive them through their props. The independent fulfillment
// child has its own actual event suite in commitment-fulfillment.test.mjs.
function load(filename) { if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) }; if (!path.extname(filename)) filename = [".ts", ".tsx"].map(ext => filename + ext).find(existsSync); if (modules.has(filename)) return modules.get(filename).exports; const loaded = new Module(filename); modules.set(filename, loaded); loaded.require = name => name === "react" ? (filename.includes(`${path.sep}task-view${path.sep}`) ? React : react) : name === "./task-changes" ? { TaskChanges: () => null } : name === "./weekly-report" ? { WithdrawReport: () => React.createElement("button", null, "撤回") } : name === "./work-source-picker" ? { WorkSourcePicker: () => null } : name === "./npi-task-picker" ? { NpiTaskPicker: () => null } : name === "./project-commitments" ? { ProjectCommitments: () => null } : name === "./project-coordination" ? { ProjectCoordination: () => null } : name === "./commitment-fulfillment" ? { CommitmentFulfillment: () => null } : name === "./external-waits" ? { ExternalWaits: () => null } : name === "./project-risks" ? { ProjectRisks: () => null } : name === "./discussion-thread" ? { ObjectComments: () => null } : name === "@/features/exports/export-button" ? { ExportButton: () => null } : name === "@/features/my-work/getting-started" ? { OnboardingHint: () => null } : name === "@/components/ui/detail-sheet" ? { DetailSheet: props => React.createElement("section", { "data-sheet": props.title }, props.children) } : name === "@/components/ui/button" ? { Button: props => React.createElement("button", props) } : name === "@/components/ui/overflow-menu" ? { OverflowMenu: props => React.createElement("div", { "data-menu": props.label }, props.children) } : name === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") }) : name.startsWith("@/") ? load(path.join(root, "src", name.slice(2))) : name.startsWith(".") ? load(path.resolve(path.dirname(filename), name)) : dependency(name); loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText, filename); return loaded.exports; }
const { ProjectWork } = load(path.join(directory, "project-work.tsx"));
const { workSemantic, workStorageKey } = load(path.join(root, "src/lib/project-work.ts"));
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const scope = { categoryId: id(1), productId: id(2), projectId: id(3), principalId: id(4) }, source = { kind: "artifact", id: id(5), revision: 1, position: "line:1;quote_sha256:" + "a".repeat(64) }, at = "2030-10-17T12:00:00Z";
function view(state = "assigned") { return { project: { id: scope.projectId, revision: 1, name: "本轮合成项目", owner_id: scope.principalId, visibility: "category" }, product_revision: 3, as_of: at, members: [{ id: scope.principalId, name: "本人", can_write: true }, { id: id(7), name: "成果接收人", can_write: true }], tasks: [{ id: id(6), version_id: id(16), revision: 2, state, title: "合成报告任务", goal: "取得可追溯报告", outcomes: [{ key: "report", text: "实测报告", required: true }], owner_id: scope.principalId, assignee_id: scope.principalId, recipient_id: id(7), plan_task: null, sources: [source], actual_start: null, submission: null, review: null, history: [{ id: id(16), revision: 2, action: "assign", state, actor_id: scope.principalId, created_at: at, receipt_id: id(17) }] }], commitments: [], updates: [] }; }
const nodes = (tree, predicate) => !tree || typeof tree !== "object" ? [] : Array.isArray(tree) ? tree.flatMap(value => nodes(value, predicate)) : [...(predicate(tree) ? [tree] : []), ...nodes(tree.props?.children, predicate)];
const words = tree => typeof tree === "string" ? tree : Array.isArray(tree) ? tree.map(words).join("") : tree && typeof tree === "object" ? words(tree.props?.children) : "";
const tick = () => new Promise(resolve => setImmediate(resolve));
function environment(t, store = new Map(), overrides = {}) { const previous = globalThis.localStorage, storage = { fail: false, getItem: key => store.get(key) ?? null, setItem(key, value) { if (this.fail) throw new Error("local storage unavailable"); store.set(key, value); }, removeItem(key) { store.delete(key); } }; globalThis.localStorage = storage; const calls = [], api = (route, body) => new Promise((resolve, reject) => calls.push({ route, body, resolve, reject, done: false })); let props = { ...scope, api, productRevision: 3, ...overrides }, current, tree; const dispose = () => { if (current && !current.disposed) { current.slots.forEach(slot => slot?.cleanup?.()); current.disposed = true; } }; function render() { const element = ProjectWork(props); if (!current || current.key !== element.key) { dispose(); current = { key: element.key, slots: [], index: 0, effects: [], dirty: false, disposed: false }; } current.index = 0; current.effects = []; current.dirty = false; hooks = current; try { tree = element.type(element.props); } finally { hooks = null; } current.effects.forEach(effect => effect()); } render(); t.after(() => { dispose(); globalThis.localStorage = previous; }); return { store, storage, calls, tree: () => tree, html: () => renderToStaticMarkup(tree), dispose, setProps(next) { props = { ...props, ...next }; render(); }, pending(fragment) { return calls.find(call => !call.done && call.route.includes(fragment)); }, respond(call, value) { assert.ok(call); call.done = true; call.resolve(value); }, reject(call, error) { assert.ok(call); call.done = true; call.reject(error); }, async flush() { for (let n = 0; n < 9; n++) { await tick(); if (current.dirty && !current.disposed) render(); } } }; }
// The toolbar's 更多 menu renders its entries on demand; this opens it and picks one by its text.
async function more(env, label) { const menu = nodes(env.tree(), node => node.props?.triggerLabel === "更多任务操作")[0]; assert.ok(menu, "更多"); const node = nodes(menu.props.children(() => {}), value => words(value.props?.children) === label && typeof value.props?.onClick === "function")[0]; assert.ok(node, label); assert.equal(!!node.props.disabled, false, label); node.props.onClick(); await env.flush(); }
async function click(env, label) { const node = nodes(env.tree(), value => words(value.props?.children) === label && typeof value.props?.onClick === "function")[0]; assert.ok(node, label); assert.equal(!!node.props.disabled, false, label); node.props.onClick(); await env.flush(); }
async function fill(env, label, value) { const parent = nodes(env.tree(), node => node.type === "label" && words(node).startsWith(label))[0]; assert.ok(parent, label); const input = nodes(parent, node => ["input", "textarea", "select"].includes(node.type))[0]; input.props.onChange({ target: { value } }); await env.flush(); }
async function ready(env, value = view()) { env.respond(env.pending("/project-work?"), value); const planRead = env.calls.filter(call => !call.done && call.route.includes("/projects/")).at(-1); if (planRead) env.respond(planRead, { items: [{ id: scope.projectId, tasks: [] }] }); await env.flush(); }
// Acceptance commits to a date by default (P58); these cases accept with the date pending.
async function check(env, label) { const parent = nodes(env.tree(), node => node.type === "label" && words(node).startsWith(label))[0]; assert.ok(parent, label); const input = nodes(parent, node => node.type === "input")[0]; input.props.onChange({ target: { checked: true } }); await env.flush(); }
// P253 step 2: the ordinary single-step T1 action on an assigned task is 开始 (acceptance is folded into it).
async function startAccept(env) { await click(env, "开始任务"); await fill(env, "说明", "本人核对并开始真实任务"); await click(env, "确认开工"); const call = env.pending("/inputs"), c = call.body; assert.equal(c.operation, "work.task.start"); const input = { payload: workSemantic(c.operation, c.payload), required_source_read_set: c.source_read_set, review: { operation: c.operation, before: { state: "assigned" }, after: { state: "in_progress" } } }; env.respond(call, input); await env.flush(); const preview = env.pending("/commands/preview"); assert.ok(preview); env.respond(preview, { command: { ...preview.body, payload: { ...preview.body.payload, confirmation_token: "explicit-common-confirmation-substitute" } }, confirmation_token: "explicit-common-confirmation-substitute", expires_at: "2099-01-01T00:00:00Z", review: input.review }); await env.flush(); }
async function prepareCancel(env) { await click(env, "修改或取消任务"); await fill(env, "本次维护", "cancel"); await fill(env, "说明", "取消重复任务"); await click(env, "下一步"); const call = env.pending("/inputs"), c = call.body; assert.equal(c.operation, "work.task.revise"); assert.equal(c.payload.action, "cancel"); const input = { payload: workSemantic(c.operation, c.payload), required_source_read_set: c.source_read_set, review: { operation: c.operation, before: { state: "assigned" }, after: { state: "cancelled" } } }; env.respond(call, input); await env.flush(); const preview = env.pending("/commands/preview"); assert.ok(preview); env.respond(preview, { command: { ...preview.body, payload: { ...preview.body.payload, confirmation_token: "explicit-common-confirmation-substitute" } }, confirmation_token: "explicit-common-confirmation-substitute", expires_at: "2099-01-01T00:00:00Z", review: input.review }); await env.flush(); }

test("read failure remains distinct from an empty task list and can be retried", async t => { const env = environment(t); await env.flush(); env.reject(env.pending("/project-work?"), new Error("合成读取失败")); await env.flush(); assert.match(env.html(), /项目任务读取失败/); assert.doesNotMatch(env.html(), /尚无人工任务/); await click(env, "刷新任务"); const empty = view(); empty.tasks = []; await ready(env, empty); assert.match(env.html(), /还没有任务/); assert.ok(env.calls.every(call => call.body === undefined)); });
test("P245 single-step acceptance executes via inputs and preview with one save, while destructive cancel still previews", async t => { const env = environment(t); await ready(env); await startAccept(env); const execute = env.calls.find(c => c.route.endsWith("/commands")); assert.ok(execute); const stored = JSON.parse(env.store.get(workStorageKey(scope))); assert.equal(stored.pending.stage, "execute"); assert.deepEqual(stored.pending.command, execute.body); env.respond(execute, { id: id(30), operation: execute.body.operation, subject_id: id(31), subject_revision: 3, subject_type: "task" }); await env.flush(); await ready(env, view("in_progress")); assert.match(env.html(), /已开始任务/); assert.equal(env.calls.filter(c => c.route.endsWith("/commands")).length, 1); await click(env, "刷新任务"); await ready(env, view("in_progress")); assert.equal(env.calls.filter(c => c.route.endsWith("/commands")).length, 1); });
test("response loss survives remount without an automatic POST and replays the exact original command", async t => { const store = new Map(), first = environment(t, store); await ready(first); await startAccept(first); const execute = first.calls.find(c => c.route.endsWith("/commands")); first.reject(execute, new Error("合成响应丢失")); await first.flush(); assert.match(first.html(), /还不确定是否保存成功/); first.dispose(); const next = environment(t, store); await ready(next); assert.ok(next.calls.every(c => c.body === undefined)); assert.match(next.html(), /还不确定是否已保存/); await click(next, "重试提交"); const replay = next.calls.find(c => c.route.endsWith("/commands")); assert.deepEqual(replay.body, execute.body); });
test("storage failure stays inside the event boundary and prevents every command POST", async t => { const env = environment(t); await ready(env); await click(env, "开始任务"); await fill(env, "说明", "本人核对"); env.storage.fail = true; const node = nodes(env.tree(), v => words(v.props?.children) === "确认开工" && typeof v.props?.onClick === "function")[0]; assert.doesNotThrow(() => node.props.onClick()); await env.flush(); assert.match(env.html(), /草稿没能保存在本机/); assert.ok(env.calls.every(c => c.body === undefined)); });
test("confirmation storage failure retains the review and never sends an unrecoverable write", async t => { const env = environment(t); await ready(env); await prepareCancel(env); env.storage.fail = true; const node = nodes(env.tree(), v => words(v.props?.children) === "确认保存" && typeof v.props?.onClick === "function")[0]; assert.doesNotThrow(() => node.props.onClick()); await env.flush(); assert.match(env.html(), /草稿没能保存在本机/); assert.match(env.html(), /确认修改或取消任务/); assert.equal(env.calls.filter(v => v.route.endsWith("/commands")).length, 0); assert.equal(JSON.parse(env.store.get(workStorageKey(scope))).pending.stage, "preview"); });
test("access denial removes local private material and hides previous task and report details", async t => { const env = environment(t); await ready(env); await click(env, "开始任务"); await fill(env, "说明", "PRIVATE_DRAFT"); await click(env, "刷新任务"); env.reject(env.pending("/project-work?"), Object.assign(new Error("权限已撤销"), { status: 403 })); await env.flush(); assert.equal(env.store.has(workStorageKey(scope)), false); assert.doesNotMatch(env.html(), /合成报告任务|PRIVATE_DRAFT/); assert.match(env.html(), /本机草稿已清除/); });
test("scope disposal during actual inputs cancels the old preview continuation", async t => { const env = environment(t); await ready(env); await click(env, "开始任务"); await fill(env, "说明", "旧项目开始"); await click(env, "确认开工"); const old = env.pending("/inputs"), c = old.body; env.setProps({ projectId: id(99) }); await env.flush(); env.respond(old, { payload: c.payload, required_source_read_set: c.source_read_set, review: {} }); await env.flush(); assert.equal(env.calls.filter(v => v.route.endsWith("/commands/preview")).length, 0); assert.doesNotMatch(env.html(), /合成报告任务/); assert.ok(env.calls.some(call => call.body === undefined && call.route.includes(`project_id=${id(99)}`))); });
test("time categories and named weekly statements retain their separate meaning", async t => { const env = environment(t); const value = view("accepted"); value.commitments = [{ id: id(40), revision: 1, task_id: id(6), promisor_id: scope.principalId, recipient_id: id(7), outcome_keys: ["report"], promised_at: null, original_timezone: "Asia/Shanghai", calendar_id: null, replaces: null, status: "current", created_at: at }]; value.updates = [{ id: id(41), revision: 1, actor_id: scope.principalId, fact_summary: "具名事实陈述", next_steps: "继续补齐资料", task_refs: [{ id: id(6), revision: 2 }], sources: [source], created_at: at, receipt_id: id(42) }]; await ready(env, value); for (const text of ["暂无可见日期", "查看项目计划", "具名事实陈述", "合成报告任务"]) assert.ok(env.html().includes(text), text); await click(env, "写周报"); assert.match(env.html(), /本期进展/); assert.ok(env.calls.every(c => c.body === undefined)); });
test("P290: the report record marks a withdrawn and an automatic report, and only a valid one can be withdrawn", async t => {
  const env = environment(t), value = view("accepted"), row = (n, extra) => ({ id: id(n), revision: 1, actor_id: scope.principalId, fact_summary: `周报${n}`, next_steps: "继续", task_refs: [], sources: [], created_at: at, receipt_id: id(n + 100), ...extra });
  value.updates = [row(41, { automatic: { slot_at: at } })];
  value.withdrawn_updates = [row(42, { withdrawn_at: at, withdrawn_by: id(7), withdrawn_reason: "数量写错" })];
  await ready(env, value);
  const html = env.html();
  for (const text of ["周报41", "按规则自动发布", "周报42", "已撤回 · 成果接收人", "数量写错"]) assert.ok(html.includes(text), text);
  assert.equal(html.split(">撤回<").length - 1, 1);
});

function g0View(kind = "task", state = null) {
  const value = view(state ?? "proposed"), linked = state !== null;
  value.tasks = linked ? value.tasks.map(task => ({ ...task, g0_open_item: { id: id(90), decision_id: id(91) }, sources: [] })) : [];
  value.g0_open_items = [{ id: id(90), decision_id: id(91), kind, title: "立项原安排事项", note: "核对原安排的目标", owner_id: scope.principalId, due_date: "2030-10-20", source: { kind: "question", id: id(94) }, task: linked ? { id: id(6), revision: 2, state } : null }];
  return value;
}
test("U14: an executor chosen while creating carries into one assignment confirmation, as its own command", async t => {
  const env = environment(t); await ready(env, g0View()); await click(env, "接续任务草稿");
  // The outcome's internal key is not shown; only its description is asked for.
  assert.equal(nodes(env.tree(), node => node.type === "input" && String(node.props["aria-label"] ?? "").endsWith("标识")).length, 0);
  assert.doesNotMatch(env.html(), /outcome-1/);
  const outcome = nodes(env.tree(), node => node.type === "input" && node.props["aria-label"] === "成果 1 说明")[0]; outcome.props.onChange({ target: { value: "结构方案评审记录" } }); await env.flush();
  const recipientField = () => nodes(env.tree(), node => node.type === "label" && words(node).startsWith("验收人")).length;
  assert.match(env.html(), /创建任务/); assert.equal(recipientField(), 0);
  await fill(env, "任务执行人", id(7)); assert.equal(recipientField(), 1); await fill(env, "说明", "接续固定立项安排"); await click(env, "创建并分派");
  const create = env.pending("/inputs"), c = create.body; assert.equal(c.operation, "work.task.create");
  // Creating stays what it was: the task carries no executor, recipient or date.
  for (const field of ["assignee_id", "recipient_id", "promised_at"]) assert.equal(field in c.payload, false);
  env.respond(create, { payload: workSemantic(c.operation, c.payload), required_source_read_set: [], review: {} }); await env.flush();
  const saved = env.calls.find(call => call.route.endsWith("/commands")); assert.ok(saved);
  env.respond(saved, { id: id(30), operation: "work.task.create", subject_id: id(6), subject_revision: 2, subject_type: "task" }); await env.flush();
  // The created task is read back, then 分派 is prepared for exactly that task and the chosen people.
  const created = g0View("task", "proposed");
  for (let round = 0; round < 3; round += 1) { for (const call of env.calls.filter(call => !call.done && call.route.includes("/project-work?"))) env.respond(call, created); for (const call of env.calls.filter(call => !call.done && call.route.includes("/projects/"))) env.respond(call, { items: [{ id: scope.projectId, tasks: [] }] }); await env.flush(); }
  const assign = env.calls.find(call => !call.done && call.route.endsWith("/inputs")); assert.ok(assign, "assign inputs");
  assert.equal(assign.body.operation, "work.task.assign");
  assert.deepEqual(assign.body.payload.task, { id: id(6), revision: 2 });
  // No 验收人 chosen: the assignee is their own recipient, so submitting will complete it (P253 step 2).
  assert.equal(assign.body.payload.assignee_id, id(7)); assert.equal(assign.body.payload.recipient_id, id(7));
  // Nothing is assigned until the person confirms the preview: no second write was sent.
  assert.equal(env.calls.filter(call => call.route.endsWith("/commands")).length, 1);
});
test("G0 continuation prefills an editable draft while outcomes require human input and T0 saves only a task", async t => {
  const env = environment(t); await ready(env, g0View()); assert.match(env.html(), /原安排期限.*2030-10-20|固定决定/); await click(env, "接续任务草稿");
  const title = nodes(env.tree(), node => node.type === "label" && words(node).startsWith("任务标题"))[0], input = nodes(title, node => node.type === "input")[0]; assert.equal(input.props.value, "立项原安排事项");
  await fill(env, "任务标题", "本人编辑后的任务标题"); await fill(env, "说明", "接续固定立项安排"); await click(env, "创建任务"); assert.equal(env.calls.filter(call => call.body !== undefined).length, 0); assert.match(env.html(), /成果定义/);
  const outcome = nodes(env.tree(), node => node.type === "input" && node.props["aria-label"] === "成果 1 说明")[0]; outcome.props.onChange({ target: { value: "本人定义可验收的成果" } }); await env.flush(); await click(env, "创建任务");
  const call = env.pending("/inputs"), c = call.body; assert.equal(c.operation, "work.task.create"); assert.equal(c.payload.title, "本人编辑后的任务标题"); assert.equal(c.payload.goal, "核对原安排的目标"); assert.deepEqual(c.payload.g0_open_item, { id: id(90), decision_id: id(91) }); assert.deepEqual(c.payload.sources, []); assert.deepEqual(c.source_read_set, []);
  for (const field of ["assignee_id", "recipient_id", "promised_at", "actual_at"]) assert.equal(field in c.payload, false);
  env.respond(call, { payload: workSemantic(c.operation, c.payload), required_source_read_set: [], review: {} }); await env.flush(); assert.equal(env.calls.filter(call => call.route.endsWith("/commands/preview")).length, 0); assert.equal(env.calls.filter(call => call.route.endsWith("/commands")).length, 1);
});
test("an existing G0 link selects the same task", async t => {
  const env = environment(t); await ready(env, g0View("task", "completed")); assert.doesNotMatch(env.html(), /接续任务草稿/); await click(env, "选中关联任务");
  assert.match(env.html(), /合成报告任务/); assert.ok(env.calls.every(call => call.body === undefined)); const form = nodes(env.tree(), node => node.type === "fieldset")[0]; assert.equal(form.props.disabled, true);
});
test("P258: a G0 risk is not shown among the task page's G0 待办", async t => {
  const env = environment(t); await ready(env, g0View("risk")); assert.doesNotMatch(env.html(), /立项原安排事项|接续任务草稿|立项评审留下的待办/);
});
test("a current G0 task assignment accepts its inherited fixed basis via inputs and preview", async t => {
  const env = environment(t); await ready(env, g0View("task", "proposed")); await click(env, "选中关联任务"); await fill(env, "任务执行人", scope.principalId); await fill(env, "说明", "分派原固定事项的同一任务"); await click(env, "确认分派");
  const call = env.pending("/inputs"), c = call.body; assert.equal(c.operation, "work.task.assign"); assert.deepEqual(c.payload.task, { id: id(6), revision: 2 }); assert.deepEqual(c.payload.sources, []); assert.equal("g0_open_item" in c.payload, false);
  env.respond(call, { payload: c.payload, required_source_read_set: [], review: {} }); await env.flush(); assert.ok(env.pending("/commands/preview")); assert.equal(env.calls.filter(call => call.route.endsWith("/commands")).length, 0);
});
test("G0 draft refresh never duplicates a newly linked task or automatically replays an unknown save", async t => {
  const store = new Map(), env = environment(t, store); await ready(env, g0View("task")); await click(env, "接续任务草稿"); await fill(env, "说明", "保留原请求");
  const outcome = nodes(env.tree(), node => node.type === "input" && node.props["aria-label"] === "成果 1 说明")[0]; outcome.props.onChange({ target: { value: "实际成果" } }); await env.flush(); await click(env, "创建任务"); const first = env.pending("/inputs"), c = first.body;
  env.respond(first, { payload: workSemantic(c.operation, c.payload), required_source_read_set: [], review: {} }); await env.flush(); const executed = env.calls.find(call => call.route.endsWith("/commands")); env.reject(executed, new Error("未知保存结果")); await env.flush(); env.dispose();
  const restored = environment(t, store); await ready(restored, g0View("task", "proposed")); assert.ok(restored.calls.every(call => call.body === undefined)); assert.doesNotMatch(restored.html(), /接续任务草稿/); await click(restored, "重试提交"); assert.deepEqual(restored.calls.find(call => call.route.endsWith("/commands")).body, executed.body);
});
test("stale G0 draft links and G0 access denial cannot become a fresh duplicate task", async t => {
  const env = environment(t); await ready(env, g0View()); await click(env, "接续任务草稿"); await fill(env, "说明", "保留的立项草稿"); await click(env, "刷新任务"); await ready(env, g0View("task", "proposed"));
  assert.doesNotMatch(env.html(), /接续任务草稿/); assert.match(env.html(), /本事项已有关联任务/); assert.equal(nodes(env.tree(), node => node.type === "fieldset")[0].props.disabled, true);
  await click(env, "刷新任务"); env.reject(env.pending("/project-work?"), Object.assign(new Error("立项当前项目失权"), { status: 403 })); await env.flush(); assert.equal(env.store.has(workStorageKey(scope)), false); assert.doesNotMatch(env.html(), /立项原安排事项|保留的立项草稿|核对原安排的目标/); assert.ok(env.calls.every(call => call.body === undefined));
});

// "＋ 筛选" picks a property, then a value; the menu reports the pick through onPick.
const filterKey = { 任务阶段: "phase", 任务来源: "source", 任务状态: "state", 任务负责人: "owner" };
async function filterTask(env, label, value) { const menu=nodes(env.tree(),node=>node.type?.name==="FilterMenu")[0]; assert.ok(menu); const field=menu.props.fields.find(row=>row.key===filterKey[label]); assert.ok(field.options.some(option=>option.value===value), value); menu.props.onPick(filterKey[label], value); await env.flush(); }
test("list and board share filtered actual tasks, and linked plan tasks never appear twice", async t=>{
 const env=environment(t); const data=view("in_progress"); data.tasks[0].plan_task={id:id(80),revision:1}; data.tasks[0].npi_template={manifest_sha256:"a".repeat(64),project_type:"npd",phase_id:"dvt",task_id:"v3",phase_code:"P5",phase_name:"DVT 设计验证"}; data.tasks.push({...structuredClone(data.tasks[0]),id:id(81),title:"额外任务示例",state:"proposed",plan_task:null,npi_template:null,assignee_id:null});
 env.respond(env.pending("/project-work?"),data);env.respond(env.pending("/projects/"),{items:[{id:scope.projectId,tasks:[{id:id(80),forecast:{discipline:"npi",title:"已关联的原计划标题",depends_on:[]}},{id:id(82),forecast:{discipline:"npi",title:"尚未具名的 NPI 计划",depends_on:[]}}]}]});await env.flush();
 assert.doesNotMatch(env.html(),/class="taskTitle">已关联的原计划标题/);await filterTask(env,"任务来源","npi");assert.match(env.html(),/合成报告任务/);assert.doesNotMatch(env.html(),/尚未具名的 NPI 计划/);assert.doesNotMatch(env.html(),/额外任务示例/);await click(env,"看板");assert.match(env.html(),/aria-label="任务看板"/);assert.match(env.html(),/合成报告任务/);await filterTask(env,"任务负责人","unassigned");assert.doesNotMatch(env.html(),/合成报告任务/);assert.doesNotMatch(env.html(),/尚未具名的 NPI 计划/);await click(env,"清除");assert.match(env.html(),/额外任务示例/);assert.ok(env.calls.every(call=>call.body===undefined));
});
test("P258 / D858: a plan row reads as a task waiting to start and is assigned in one step with the plan's finish as its due date", async t => {
  const env = environment(t); const data = view("in_progress"); env.respond(env.pending("/project-work?"), data);
  env.respond(env.pending("/projects/"), { items: [{ id: scope.projectId, plan: { id: id(79), revision: 3 }, tasks: [{ id: id(82), forecast: { discipline: "npi", title: "结构评审", deliverable: "结构评审记录", depends_on: [], latest_finish: "2030-05-20T09:00:00Z", resolved_assignee_id: scope.principalId } }] }] }); await env.flush();
  assert.doesNotMatch(env.html(), /已排入计划|建立执行任务/);
  const row = nodes(env.tree(), node => node.type === "details" && words(node).includes("结构评审"))[0]; assert.ok(row); const icon = nodes(row, node => node.type?.name === "TaskStateIcon")[0]; assert.deepEqual([icon.props.state, icon.props.label], ["proposed", "待开始"]);
  await click(env, "分派任务");
  const field = label => nodes(nodes(env.tree(), node => node.type === "label" && words(node).startsWith(label))[0], node => ["input", "select"].includes(node.type))[0];
  assert.equal(field("任务标题").props.value, "结构评审"); assert.equal(field("截止日期").props.value, "2030-05-20"); assert.equal(field("任务执行人").props.value, scope.principalId);
  assert.match(env.html(), /创建后直接进入分派确认/); assert.ok(env.calls.every(call => call.body === undefined));
});
test("P258 / D858: a new task carries its own schedule — predecessors and a duration with its basis, in minutes", async t => {
  const env = environment(t); await ready(env); await click(env, "新建任务");
  await fill(env, "任务标题", "样机组装"); await fill(env, "任务目标", "完成首台样机组装");
  const outcome = nodes(env.tree(), node => node.type === "input" && node.props["aria-label"] === "成果 1 说明")[0]; outcome.props.onChange({ target: { value: "组装记录" } }); await env.flush();
  assert.match(env.html(), /排期（可选）/);
  await check(env, "合成报告任务"); await fill(env, "最短工期", "8"); await fill(env, "最长工期", "16"); await fill(env, "工期估计依据", "上一代样机同类工作用时");
  await click(env, "创建任务");
  const call = env.pending("/inputs"); assert.equal(call.body.operation, "work.task.create");
  assert.deepEqual(call.body.payload.schedule, { depends_on: [id(6)], duration_min_minutes: 480, duration_max_minutes: 960, estimate_source: "上一代样机同类工作用时" });
});
test("D812: the weekly update is drafted from recorded facts on request, and never overwrites typed text unasked", async t => {
  const env = environment(t); await ready(env); await click(env, "写周报");
  assert.match(env.html(), /按当前事实起草/); assert.match(env.html(), /不经过模型/);
  await click(env, "按当前事实起草");
  const call = env.pending("/project-work/status-draft?"); assert.ok(call);
  // The reader's own zone goes with the read, so the dates in the text match their pages.
  assert.ok(call.route.startsWith(`v1/categories/${scope.categoryId}/products/${scope.productId}/project-work/status-draft?project_id=${scope.projectId}`));
  assert.match(call.route, /&timezone=[A-Za-z_]+(%2F[A-Za-z0-9_+-]+)*$/);
  assert.equal(call.body, undefined);
  const drafted = { version: "status-draft/v1", project_id: scope.projectId, as_of: at, since: "2026-11-23T02:00:00+00:00", first: false, can_publish: true,
    fact_summary: "本期（11月23日 至 11月30日）\n已提交、等验收 1 项：合成报告任务（等 接收人 验收）。", next_steps: "待验收：合成报告任务（等 接收人 验收）。",
    // The server read an older revision and a task this page does not hold; the page references what it holds.
    task_refs: [{ id: id(6), revision: 1 }, { id: id(99), revision: 4 }], sources: [source], basis: "按已登记的任务、阶段、成本和问题由规则生成，没有经过模型；发布前请核对并补充判断。" };
  env.respond(call, drafted); await env.flush();
  const page = env.html();
  assert.match(page, /已提交、等验收 1 项：合成报告任务（等 接收人 验收）。<\/textarea>/);
  assert.match(page, /待验收：合成报告任务（等 接收人 验收）。<\/textarea>/);
  assert.match(page, /以来登记的事实起草，引用 1 项任务。按已登记的任务、阶段、成本和问题由规则生成，没有经过模型/);
  const checked = nodes(env.tree(), node => node.type === "input" && node.props?.type === "checkbox" && node.props.checked === true);
  assert.equal(checked.length, 1);
  // Text is on the form now: drafting again asks first and reads nothing until the person agrees.
  await click(env, "按当前事实起草");
  assert.match(env.html(), /已填的本期进展和下一步会被替换/); assert.equal(env.pending("/project-work/status-draft?"), undefined);
  await click(env, "不替换"); assert.doesNotMatch(env.html(), /会被替换/);
  // Nothing was sent as a command: the owner still confirms the update the ordinary way.
  assert.ok(env.calls.every(entry => entry.body === undefined));
});

test("PJ6: a task shows the stage it is done in, not every later stage that depends on it", async t => {
  const env = environment(t); const data = view("in_progress"); data.tasks[0].plan_task = { id: id(80), revision: 1 };
  env.respond(env.pending("/project-work?"), data);
  env.respond(env.pending("/projects/"), { items: [{ id: scope.projectId, tasks: [
    { id: id(80), forecast: { discipline: "npi", title: "EVT 样机", depends_on: [], stage_keys: ["dvt", "evt", "mp", "pvt"], primary_stage: "evt" } },
    // An older plan without primary_stage keeps the previous fallback.
    { id: id(82), forecast: { discipline: "npi", title: "尚未具名的计划任务", depends_on: [], stage_keys: ["pvt"] } },
  ] }] });
  await env.flush();
  const page = env.html();
  assert.match(page, /class="propPhase" title="evt">evt</);
  assert.match(page, /class="propPhase">pvt</);
  assert.doesNotMatch(page, /dvt、evt/);
  assert.doesNotMatch(page, />dvt</);
});
test("unknown plan metadata cannot classify a linked task as NPI and filter state remains read-only",async t=>{const env=environment(t);const data=view();data.tasks[0].plan_task={id:id(80),revision:1};env.respond(env.pending("/project-work?"),data);env.reject(env.pending("/projects/"),new Error("计划读取失败"));await env.flush();await filterTask(env,"任务来源","npi");assert.doesNotMatch(env.html(),/合成报告任务/);assert.match(env.html(),/计划任务暂不可读/);await click(env,"清除");assert.match(env.html(),/合成报告任务/);assert.ok(env.calls.every(call=>call.body===undefined))});


test("the compact task drawer carries confirmation and preserves the draft when closed", async t => {
  const env = environment(t); env.setProps({ view: "tasks" }); await ready(env);
  const row = nodes(env.tree(), node => node.props?.["aria-label"]?.startsWith("查看任务：合成报告任务"))[0]; assert.ok(row); row.props.onClick(); await env.flush();
  assert.match(env.html(), /data-sheet="任务详情"/);
  await prepareCancel(env);
  const sheet = nodes(env.tree(), node => node.props?.title === "修改或取消任务" && node.props?.onClose)[0]; assert.ok(sheet);
  assert.match(env.html(), /确认修改或取消任务/); assert.equal(env.calls.filter(call => call.route.endsWith("\/commands")).length, 0);
  sheet.props.onClose(); await env.flush();
  assert.doesNotMatch(env.html(), /data-sheet="修改或取消任务"/);
  assert.match(env.html(), /还没有确认/);
  assert.match(env.html(), /修改或取消任务「合成报告任务」还没有办完，填写的内容已保留。先继续确认或返回编辑，才能办理别的任务。/);
  // Opening a task again brings the unfinished confirmation into that sheet, named, and only once:
  // it used to stay on the page behind the sheet while the sheet's own buttons were greyed out.
  nodes(env.tree(), node => node.props?.["aria-label"]?.startsWith("查看任务：合成报告任务"))[0].props.onClick(); await env.flush();
  const page = env.html(), at = page.indexOf('data-sheet="任务详情"');
  assert.ok(at >= 0 && page.indexOf("还没有办完，") > at);
  assert.equal(page.split("还没有办完，").length - 1, 1);
  nodes(env.tree(), node => node.props?.title === "任务详情" && node.props?.onClose)[0].props.onClose(); await env.flush();
  await more(env, "继续编辑"); assert.match(env.html(), /data-sheet="修改或取消任务"/);
  await click(env, "确认保存"); assert.equal(env.calls.filter(call => call.route.endsWith("\/commands")).length, 1);
});

test("status update drawer reports read failures inside the dialog and closing notifies its parent", async t => {
  let closed = 0;
  const env = environment(t, new Map(), { view: "updates", onCloseEditor: () => { closed += 1; } }); await env.flush();
  env.reject(env.pending("/project-work?"), new Error("合成读取失败")); await env.flush();
  const sheet = nodes(env.tree(), node => node.props?.onClose && node.props?.title)[0]; assert.ok(sheet);
  assert.match(words(sheet), /合成读取失败/); assert.doesNotMatch(words(sheet), /正在读取当前任务资料/);
  await click(env, "重新读取当前任务"); await ready(env); sheet.props.onClose(); await env.flush();
  assert.equal(closed, 1); assert.ok(env.calls.every(call => call.body === undefined));
});

test("P253 step 2: accepting is folded into starting, so an assigned task offers 开始 and no acceptance", async t => {
  const env = environment(t); await ready(env);
  const labels = nodes(env.tree(), node => typeof node.props?.onClick === "function").map(node => words(node.props.children));
  assert.ok(labels.includes("开始") && labels.includes("开始任务"), labels.join("|"));
  for (const gone of ["接受任务", "一键承接", "确认承接"]) assert.equal(labels.includes(gone), false, gone);
  assert.match(env.html(), /待开始/); assert.doesNotMatch(env.html(), /待接受|已开始/);
});

test("merge selection declares exact unaccepted sources and keeps both required outputs", async t => {
  const env = environment(t), data = view("proposed");
  const secondSource = {...source, id:id(90)};
  data.tasks.push({...structuredClone(data.tasks[0]), id:id(91), title:"待合并的检验任务",
    sources:[secondSource], outcomes:[{key:"inspection",text:"检验报告",required:true}]});
  await ready(env,data);
  await click(env,"修改或取消任务");
  await fill(env,"本次维护","merge");
  await check(env,"待合并的检验任务");
  await fill(env,"说明","本人确认合并两项成果并保留来源");
  await click(env,"下一步");
  const call=env.pending("/inputs");
  assert.equal(call.body.operation,"work.task.revise");
  assert.equal(call.body.payload.action,"merge");
  assert.deepEqual(call.body.payload.merge_from,[{id:id(91),revision:2}]);
  assert.deepEqual(call.body.payload.outcomes.map(row=>row.key),["report","inspection"]);
  assert.deepEqual(call.body.payload.sources,[source,secondSource]);
  assert.equal(env.calls.filter(call=>call.route.endsWith("/commands")).length,0);
});

test("tasks toolbar exposes Ask Pai intake button when onAskPai is supplied (P144)", async t => {
  let asked = 0;
  const env = environment(t, new Map(), { view: "tasks", onAskPai: () => { asked += 1; } });
  await ready(env);
  await click(env, "让小Pai拆解");
  assert.equal(asked, 1);
});
test("the task calendar places a task on the date its row shows and opens the same detail", async t => {
  const env = environment(t, new Map(), { view: "tasks" }), value = view("in_progress");
  // P253 step 3: a once-promised date arrives from the server as the task's due date.
  value.tasks[0].due_at = "2030-10-20T04:00:00Z"; value.tasks[0].due_from = "commitment";
  value.tasks.push({ ...value.tasks[0], id: id(31), version_id: id(34), title: "没有日期的任务", state: "assigned", due_at: undefined, due_from: undefined });
  await ready(env, value);
  await click(env, "日历");
  const calendar = nodes(env.tree(), node => node.type?.name === "MonthCalendar")[0]; assert.ok(calendar);
  const [dated, undated] = calendar.props.events;
  assert.equal(dated.date, "2030-10-20T04:00:00Z"); assert.equal(dated.tone, "primary"); assert.match(dated.meta, /进行中 · 截止/);
  // Not started and not late is not a warning; the calendar and the timeline read state the same way.
  assert.equal(undated.date, null); assert.equal(undated.tone, "neutral");
  dated.onOpen(); await env.flush();
  assert.ok(nodes(env.tree(), node => node.props?.title === "任务详情").length);
});

test("the task timeline groups by stage, discipline or assignee and marks not-started and critical tasks", async t => {
  const env = environment(t, new Map(), { view: "tasks" }), value = view("in_progress");
  value.tasks[0].time_basis = { planned_start: "2030-10-01T00:00:00Z", planned_finish: "2030-10-10T00:00:00Z", baseline_finish: null, forecast_finish: "2030-10-12T00:00:00Z", forecast_at: null, forecast_id: null, calendar: null, critical: true };
  value.tasks[0].schedule = { discipline: "结构" };
  value.tasks.push({ ...structuredClone(value.tasks[0]), id: id(41), version_id: id(42), title: "尚未开始的任务", state: "assigned", schedule: { discipline: "电子" }, time_basis: { ...value.tasks[0].time_basis, critical: false } });
  await ready(env, value);
  await click(env, "时间线");
  const lanes = () => nodes(env.tree(), node => node.type?.name === "Swimlanes")[0].props;
  assert.deepEqual(lanes().lanes.map(lane => lane.label), ["未分阶段"]);
  assert.ok(lanes().legend.some(entry => entry.critical));
  await click(env, "按专业");
  assert.deepEqual(lanes().lanes.map(lane => lane.label), ["电子", "结构"]);
  const [electronics, structure] = lanes().lanes;
  assert.equal(structure.items[0].critical, true); assert.equal(structure.items[0].pending, false); assert.equal(structure.items[0].tone, "primary");
  assert.equal(electronics.items[0].pending, true); assert.equal(electronics.items[0].tone, "neutral");
  await click(env, "按负责人");
  assert.equal(lanes().laneHeading, "负责人");
});

// Task view toolbar: filter chips, display options and saved views (browser-local preferences only).
function twoTasks() { const data = view("in_progress"); data.tasks.push({ ...structuredClone(data.tasks[0]), id: id(81), title: "额外任务示例", state: "proposed", assignee_id: null }); return data; }
const component = (env, name) => nodes(env.tree(), node => node.type?.name === name);
const viewsKeyFor = () => `pdos:task-views:v1:${scope.principalId}:${scope.categoryId}:${scope.projectId}`;

test("tasks group by NPI framework stage in framework order; a finished stage starts folded", async t => {
  const env = environment(t, new Map(), { view: "tasks" }); const data = twoTasks();
  const template = (phase, code, name) => ({ manifest_sha256: "a".repeat(64), project_type: "npd", phase_id: phase, task_id: `${phase}-task`, phase_code: code, phase_name: name });
  data.tasks[0].npi_template = template("design", "P3", "设计");
  data.tasks[1].npi_template = template("concept", "P1", "概念"); data.tasks[1].state = "completed";
  data.tasks.push({ ...structuredClone(data.tasks[0]), id: id(82), title: "框架外任务", npi_template: null, state: "proposed", assignee_id: null });
  await ready(env, data); const html = env.html();
  // Framework order (P1 before P3), extra work last.
  assert.ok(html.indexOf(">概念") < html.indexOf(">设计") && html.indexOf(">设计") < html.indexOf(">额外任务"));
  // 概念 is all done, so it starts folded and its task is hidden; 设计 stays open.
  assert.match(html, /aria-expanded="false"[^>]*>(?:<svg[^>]*><\/svg>)?概念/); assert.doesNotMatch(html, /额外任务示例/); assert.match(html, /合成报告任务/);
  assert.match(html, /1\/1/);
  const concept = nodes(env.tree(), node => node.props?.["aria-expanded"] === false)[0]; concept.props.onClick(); await env.flush();
  assert.match(env.html(), /额外任务示例/);
});
test("a filter chip narrows rows exactly like the old select and removing it restores them", async t => {
  const env = environment(t, new Map(), { view: "tasks" }); await ready(env, twoTasks());
  assert.match(env.html(), /合成报告任务/); assert.match(env.html(), /额外任务示例/); assert.equal(component(env, "FilterChip").length, 0);
  await filterTask(env, "任务状态", "in_progress");
  assert.match(env.html(), /合成报告任务/); assert.doesNotMatch(env.html(), /额外任务示例/);
  const [chip] = component(env, "FilterChip"); assert.equal(chip.props.field.key, "state"); assert.match(env.html(), /状态<\/span><span[^>]*>进行中/);
  await filterTask(env, "任务负责人", "unassigned"); assert.doesNotMatch(env.html(), /合成报告任务|额外任务示例/); assert.match(env.html(), /暂无匹配任务/); assert.equal(component(env, "FilterChip").length, 2);
  chip.props.onPick("state", ""); await env.flush(); assert.equal(component(env, "FilterChip").length, 1); assert.match(env.html(), /额外任务示例/); assert.doesNotMatch(env.html(), /合成报告任务/);
  await click(env, "清除"); assert.equal(component(env, "FilterChip").length, 0); assert.match(env.html(), /合成报告任务/); assert.match(env.html(), /额外任务示例/);
  assert.ok(env.calls.every(call => call.body === undefined));
});

test("grouping the list renders a head with a count per group, in state order", async t => {
  const env = environment(t, new Map(), { view: "tasks" }); await ready(env, twoTasks());
  // The default is the NPI framework stage; tasks outside the framework sit under 额外任务.
  assert.match(env.html(), /额外任务/); assert.match(env.html(), /aria-expanded="true"/);
  component(env, "DisplayMenu")[0].props.onChange({ groupBy: "state", sortBy: "default", hidden: [] }); await env.flush();
  // Grouped by state, in workflow order, each head carrying the state's glyph.
  const html = env.html(), heads = [...html.matchAll(/class="workspace-group-head">(?:<svg.*?<\/svg>)?([^<]+)<span>(\d+)<\/span>/g)].map(match => [match[1], match[2]]);
  assert.deepEqual(heads, [["待开始", "1"], ["进行中", "1"]]); assert.match(html, /class="workspace-group-head"><svg[^>]*data-state="assigned"[^>]*aria-label="待开始"/);
  const [display] = component(env, "DisplayMenu"); assert.equal(display.props.groupable, true);
  display.props.onChange({ groupBy: "none", sortBy: "default", hidden: [] }); await env.flush(); assert.doesNotMatch(env.html(), /workspace-group-head/);
  display.props.onChange({ groupBy: "state", sortBy: "default", hidden: [] }); await env.flush();
  assert.ok(html.indexOf("额外任务示例") < html.indexOf("合成报告任务"));
  component(env, "DisplayMenu")[0].props.onChange({ groupBy: "owner", sortBy: "title", hidden: ["source"] }); await env.flush();
  assert.deepEqual([...env.html().matchAll(/class="workspace-group-head">(?:<svg.*?<\/svg>)?([^<]+)<span>(\d+)<\/span>/g)].map(match => match[1]), ["本人", "未指定负责人"]);
  assert.match(env.html(), /class="taskList hide-source"/);
  await click(env, "看板"); assert.doesNotMatch(env.html(), /workspace-group-head/); assert.equal(component(env, "DisplayMenu")[0].props.groupable, false);
});

test("a saved view restores its filters and display, also after reopening the page", async t => {
  const store = new Map(), env = environment(t, store, { view: "tasks" }); await ready(env, twoTasks());
  await filterTask(env, "任务状态", "assigned"); component(env, "DisplayMenu")[0].props.onChange({ groupBy: "none", sortBy: "default", hidden: [] }); await env.flush();
  const [save] = component(env, "SaveViewMenu"); assert.equal(save.props.suggestion, "待开始"); save.props.onSave("待分派任务"); await env.flush();
  const stored = JSON.parse(store.get(viewsKeyFor())); assert.equal(stored.length, 1); assert.deepEqual(stored[0].filters, { phase: "", source: "", state: "assigned", owner: "" }); assert.equal(stored[0].display.groupBy, "none");
  assert.equal(component(env, "SaveViewMenu").length, 0, "nothing left to save once the view matches");
  await click(env, "全部任务"); assert.match(env.html(), /合成报告任务/); assert.equal(component(env, "FilterChip").length, 0); assert.match(env.html(), /workspace-group-head/);
  await click(env, "待分派任务"); assert.doesNotMatch(env.html(), /合成报告任务/); assert.match(env.html(), /额外任务示例/); assert.doesNotMatch(env.html(), /workspace-group-head/);
  component(env, "ViewMenu")[0].props.onRename("待分派"); await env.flush(); assert.equal(JSON.parse(store.get(viewsKeyFor()))[0].name, "待分派");
  env.dispose();
  const again = environment(t, store, { view: "tasks" }); await ready(again, twoTasks());
  assert.match(again.html(), /合成报告任务/); await click(again, "待分派"); assert.doesNotMatch(again.html(), /合成报告任务/); assert.equal(component(again, "FilterChip")[0].props.field.key, "state");
  component(again, "ViewMenu")[0].props.onDelete(); await again.flush(); assert.equal(store.has(viewsKeyFor()), false); assert.match(again.html(), /合成报告任务/);
});

test("saved views survive unavailable storage for the visit and never break the page", async t => {
  const env = environment(t, new Map(), { view: "tasks" }), read = env.storage.getItem;
  env.storage.getItem = key => { if (key.startsWith("pdos:task-views")) throw new Error("storage blocked"); return read(key); };
  await ready(env, twoTasks()); assert.match(env.html(), /全部任务/); assert.match(env.html(), /额外任务示例/);
  await filterTask(env, "任务来源", "extra"); env.storage.fail = true;
  assert.doesNotThrow(() => component(env, "SaveViewMenu")[0].props.onSave("额外")); await env.flush();
  assert.match(env.html(), /未存到本机/); await click(env, "全部任务"); await click(env, "额外"); assert.equal(component(env, "FilterChip")[0].props.field.key, "source");
  assert.ok(env.calls.every(call => call.body === undefined));
  env.dispose(); const next = environment(t, new Map([[viewsKeyFor(), "{not json"]]), { view: "tasks" }); await ready(next, twoTasks()); assert.match(next.html(), /全部任务/); assert.match(next.html(), /额外任务示例/);
});

test("the task detail steps through the list as shown and feeds its records to the comment thread", async t => {
  const env = environment(t, new Map(), { view: "tasks" }); await ready(env, twoTasks());
  component(env, "DisplayMenu")[0].props.onChange({ groupBy: "state", sortBy: "default", hidden: [] }); await env.flush();
  // Grouped by state: 待分派 (额外任务示例) comes before 进行中 (合成报告任务).
  const first = nodes(env.tree(), node => node.props?.["aria-label"]?.startsWith("查看任务：额外任务示例"))[0]; first.props.onClick(); await env.flush();
  assert.match(env.html(), /data-sheet="任务详情"/); assert.match(env.html(), /1 \/ 2/);
  const thread = component(env, "ObjectComments")[0]; assert.equal(thread.props.subjectId, id(81)); assert.ok(thread.props.events.some(event => event.id.startsWith("history:")));
  assert.match(env.html(), /<dt>截止<\/dt><dd><span[^>]*>未设/);
  assert.match(env.html(), /projectView=tasks&amp;panel=plan/);
  nodes(env.tree(), node => node.props?.["aria-label"] === "下一项")[0].props.onClick(); await env.flush();
  assert.equal(component(env, "ObjectComments")[0].props.subjectId, id(6)); assert.match(env.html(), /2 \/ 2/); assert.equal(nodes(env.tree(), node => node.props?.["aria-label"] === "下一项")[0].props.disabled, true);
  assert.ok(env.calls.every(call => call.body === undefined));
});

test("secondary project records open from 更多 in their own sheet instead of sitting under the list", async t => {
  const env = environment(t, new Map(), { view: "tasks" }); await ready(env, twoTasks());
  assert.doesNotMatch(env.html(), /<summary>风险跟进|<summary>周报记录|已开始任务的改派与合并/);
  // P258: G0 risks are followed up in the project issue list, not from the task page.
  assert.equal(nodes(env.tree(), node => node.props?.role === "menuitem" && words(node) === "风险跟进").length, 0);
  await more(env, "改派与合并"); assert.equal(component(env, "TaskChanges").length, 1);
  // P253 step 3: internal promise reviews are retired; the menu no longer offers them.
  assert.equal(component(env, "CommitmentFulfillment").length, 0);
  await more(env, "周报记录"); assert.match(env.html(), /还没有周报/);
  assert.ok(env.calls.every(call => call.body === undefined));
});

test("1-click inline 现在开工 executes inputs -> preview -> command in a single click and 委托小Pai准备 passes structured task prompt", async t => {
  let delegatedPrompt = "";
  const env = environment(t, new Map(), { onAskPai: prompt => { delegatedPrompt = prompt ?? ""; } });
  await ready(env, view("accepted"));

  // Delegate task preparation to Pai in 1 click
  await click(env, "委托小Pai准备");
  assert.match(delegatedPrompt, /合成报告任务/);
  assert.match(delegatedPrompt, /实测报告/);

  // 1-click inline start without opening multi-field form modal
  await click(env, "开始");
  const inputCall = env.pending("/inputs");
  assert.ok(inputCall);
  assert.equal(inputCall.body.operation, "work.task.start");
  env.respond(inputCall, {
    payload: workSemantic(inputCall.body.operation, inputCall.body.payload),
    required_source_read_set: inputCall.body.source_read_set,
    review: { operation: "work.task.start" },
  });
  await env.flush();

  const previewCall = env.pending("/commands/preview");
  assert.ok(previewCall);
  env.respond(previewCall, {
    command: { ...previewCall.body, payload: { ...previewCall.body.payload, confirmation_token: "fast-track-start-token-0001" } },
    confirmation_token: "fast-track-start-token-0001",
    expires_at: "2099-01-01T00:00:00Z",
    review: { operation: "work.task.start" },
  });
  await env.flush();

  // Auto-confirmed straight into /commands without an extra modal click!
  const execCall = env.calls.find(c => !c.done && c.route.endsWith("/commands"));
  assert.ok(execCall);
  assert.equal(execCall.body.operation, "work.task.start");
  env.respond(execCall, { id: id(55), operation: "work.task.start", subject_id: id(6), subject_revision: 3, subject_type: "task" });
  await env.flush();
  await ready(env, view("in_progress"));
  assert.match(env.html(), /已开始任务/);
});

