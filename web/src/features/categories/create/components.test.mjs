import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
// D747: the panel stores the conversation it has open in sessionStorage, which Node 25
// provides per process; each test starts with nothing stored.
test.beforeEach(() => { try { globalThis.sessionStorage?.clear(); } catch { /* No storage. */ } });

const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../../..");
const dependency = createRequire(path.join(process.env.PDOS_WEB_DEPENDENCIES ?? webRoot, "package.json"));
const ts = dependency("typescript");
const React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
let hooks = null;
/* eslint-disable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps -- In-memory event dispatcher; SSR forwards hooks unchanged. */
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
  useEffect(effect, dependencies) { if (!hooks) React.useEffect(effect, dependencies); else hooks.effects.push(effect); },
  useCallback(callback, dependencies) { return hooks ? callback : React.useCallback(callback, dependencies); },
};
/* eslint-enable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps */
const modules = new Map();
function load(filename) {
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (modules.has(filename)) return modules.get(filename).exports;
  const loaded = new Module(filename); modules.set(filename, loaded);
  loaded.require = specifier => specifier === "react" ? reactShim
    : specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : specifier.endsWith(".module.css") ? { __esModule: true, default: new Proxy({}, { get: (_target, key) => String(key) }) }
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { fileName: filename, compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText, filename);
  return loaded.exports;
}
const { CategoryCreateForm } = load(path.join(directory, "category-create-form.tsx"));
const { SessionHistory } = load(path.join(directory, "../../xiaopai/session-history.tsx"));
const { PaiScope } = load(path.join(directory, "../../xiaopai/pai-conversation.tsx"));
const { RunContinuation } = load(path.join(directory, "../../xiaopai/run-continuation.tsx"));
const { PersonalXiaopai } = load(path.join(directory, "personal-xiaopai.tsx"));
const { SkillPicker } = load(path.join(directory, "../../xiaopai/skill-picker.tsx"));
const { QuestionCard, QuestionCardHeading, panelVisible } = load(path.join(directory, "clarification.tsx"));
const { adoptedCategory, asCandidate, selectedInput, RequestRejected, personalApi } = load(path.join(directory, "contracts.ts"));
const candidate = { type: "category_candidate", cancel_epoch: 0, candidate_digest: "a".repeat(64),
  input: { key: "test-pump", name: "合成气泵", purpose: "公开便携充气用途", groups: {
    knowledge: [{ kind: "competitor", content: { name: "合成竞品" }, source_refs: [{ type: "snapshot", id: "snapshot-id", version: 1 }] }],
    parameters: [{ key: "pressure", name: "压力", value_type: "number" }],
    snapshot_refs: [{ call_id: "read-id", content_hash: "b".repeat(64) }],
  } }, source: { model_call_id: "model-id", skill: { key: "category-create", digest: "source-digest" } }, snapshots: [{ snapshot_id: "snapshot-id", read_call_id: "read-id" }] };
function elements(tree, predicate) {
  if (!tree || typeof tree !== "object") return [];
  if (Array.isArray(tree)) return tree.flatMap(item => elements(item, predicate));
  if (["PaiResponse", "PaiDocumentCard", "PaiComposer"].includes(tree.type?.name)) return elements(tree.type(tree.props), predicate);
  return [...(predicate(tree) ? [tree] : []), ...elements(tree.props?.children, predicate)];
}
function session(Component, props) {
  if (Component === PersonalXiaopai) props = { principalId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", ...props };
  const levels = []; let lastState, cleanups = [];
  return { render() {
    let call = Component, input = props, depth = 0;
    try { for (;;) {
      const key = input.__key ?? "root";
      if (!levels[depth] || levels[depth].key !== key) levels[depth] = { values: [], index: 0, effects: [], key };
      const state = levels[depth]; hooks = state; state.index = 0; state.effects = []; lastState = state;
      const tree = call(input);
      if (!tree || typeof tree.type !== "function" || !/PersonalIdentity|ScopedPersonalXiaopai/.test(tree.type.name)) return tree;
      call = tree.type; input = { ...tree.props, __key: tree.key }; depth++;
    } } finally { hooks = null; }
  }, mountEffects() { cleanups = levels.flatMap(state => state.effects.map(effect => effect())); },
    lastEffect() { return lastState.effects.at(-1)(); }, unmount() { cleanups.forEach(cleanup => cleanup?.()); } };
}
function button(tree, label) { return elements(tree, element => (element.props?.children === label || element.props?.["aria-label"]?.startsWith(`${label}：`)) && element.props?.onClick)[0]; }
globalThis.requestAnimationFrame = callback => { callback(); return 0; };
const tick = () => new Promise(resolve => setImmediate(resolve));
async function click(component, label) { const found = button(component.render(), label); assert.ok(found, label); found.props.onClick(); await tick(); }
function check(component, index, checked = true) { elements(component.render(), element => element.type === "input" && element.props.type === "checkbox")[index].props.onChange({ target: { checked } }); }
function preview(dto) { return { payload: dto, confirmation_token: "server-token", expires_at: "2099-01-01T00:00:00+00:00", origin: dto.prepared_by_run_id ? "ai_draft" : "human", writer_id: "writer", groups: Object.fromEntries(Object.entries(dto.groups).map(([key, value]) => [key, { selected_count: value.length, available_count: value.length }])) }; }

test("rendering makes no model or write requests and preserves sealed source reading", () => {
  let calls = 0; const api = () => { calls++; throw Error("render must not call API"); };
  const output = renderToStaticMarkup(React.createElement(CategoryCreateForm, { candidate, runId: "run-id", api, onCreated() {} }));
  for (const text of [candidate.input.name, candidate.input.purpose, candidate.candidate_digest, "model-id", "source-digest", "read-id"]) assert.ok(output.includes(text), text);
  // 3 whole groups, de-identification, and the owner's 小Pai grant (P125), which is never prefilled.
  assert.equal((output.match(/type="checkbox"/g) ?? []).length, 5);
  assert.equal(elements(session(CategoryCreateForm, { candidate, runId: "run-id", api, onCreated() {} }).render(), e => e.type === "input" && e.props.type === "checkbox")[4].props.checked, false);
  assert.equal(output.includes("<textarea"), true);
  assert.equal(calls, 0);
  assert.ok(renderToStaticMarkup(React.createElement(PersonalXiaopai, { api, onCreated() {} })).includes("执行需要已配置的模型和运行授权"));
  assert.equal(calls, 0);
});
test("草案按业务字段展示规格与竞品，引用可以打开且零值仍可见", () => {
  const { DraftMaterials } = load(path.join(directory, "draft-materials.tsx"));
  const groups = {
    ...candidate.input.groups,
    knowledge: [{ kind: "competitor", content: { brand: "示例品牌", model: "型号甲", observation: "车载插座供电", comparison: "停车补气时需靠近车辆",
      features: [{ value: 0, unit: "dB", nature: "claimed" }] },
      source_refs: [{ type: "snapshot", id: "snapshot-id", quote: "产品原文" }] }],
    parameters: [{ name: "供电方式", value_type: "enum", enum_values: ["外接电源", "内置电池"], direction: "neutral" }],
  };
  const value = { ...candidate, input: { ...candidate.input, groups } };
  const tree = DraftMaterials({ candidate: value, sources: [{ snapshot_id: "snapshot-id", title: "型号规格页", url: "https://maker.example/specs" }], disabled: false });
  const pane = tab => renderToStaticMarkup(elements(tree, el => el.props?.value === tab && el.props?.children?.type)[0].props.children);
  const specifications = pane("parameters");
  for (const word of ["供电方式", "外接电源、内置电池", "按用途选择"]) assert.ok(specifications.includes(word), word);
  const competition = pane("research");
  for (const word of ["示例品牌 · 型号甲", "车载插座供电", "停车补气时需靠近车辆", "0 dB", "产品原文", 'href="https://maker.example/specs"']) assert.ok(competition.includes(word), word);
  assert.doesNotMatch(specifications + competition, /<pre|snapshot_id|value_type/);
});
test("guided candidate supplies the key and accepts name and purpose edits before confirmation", async () => {
  const calls = [], created = [];
  const component = session(CategoryCreateForm, { candidate, runId: "guided-run", api: async (path, dto) => { calls.push({ path, dto: structuredClone(dto) }); return path.endsWith("preview") ? preview(dto) : { subject_id: "new-category" }; }, onCreated: value => created.push(value) });
  const fields = elements(component.render(), e => (e.type === "input" && !e.props.type) || e.type === "textarea");
  ["人工品类", "人工用途"].forEach((value, index) => fields[index].props.onChange({ target: { value } }));
  assert.equal(fields.length, 2);
  check(component, 3);
  await click(component, "预览并创建");
  assert.equal(calls.length, 1); assert.equal(calls[0].path, "v1/categories/preview");
  assert.equal(calls[0].dto.key, candidate.input.key); assert.equal(calls[0].dto.deidentified_confirmed, true);
  assert.deepEqual(calls[0].dto.groups, candidate.input.groups);
  assert.equal("confirmed" in calls[0].dto, false); assert.equal("confirmation_token" in calls[0].dto, false);
  assert.equal("allow_xiaopai" in calls[0].dto, false);
  await click(component, "确认创建品类");
  assert.equal(calls[1].path, "v1/categories"); assert.equal(calls[1].dto.confirmation_token, "server-token");
  assert.equal(calls[0].dto.idempotency_key, calls[1].dto.idempotency_key);
  // P254: the recommended process template is tried right after; this person may not manage it.
  assert.equal(calls[2].path, "v1/categories/new-category/npi-frameworks/new_product/settings");
  assert.deepEqual(created, [{ id: "new-category", name: "人工品类", purpose: "人工用途", templateNotice: "研发流程模板需要租户管理员确认，已提醒管理员。" }]);
});
test("only the owner's own tick sends the 小Pai grant with the request (P125)", async () => {
  const calls = [];
  const component = session(CategoryCreateForm, { candidate, runId: "guided-run", api: async (path, dto) => { calls.push({ path, dto: structuredClone(dto) }); return path.endsWith("preview") ? { ...preview(dto), allow_xiaopai: dto.allow_xiaopai === true } : { subject_id: "new-category" }; }, onCreated() {} });
  const fields = elements(component.render(), e => (e.type === "input" && !e.props.type) || e.type === "textarea");
  ["人工品类", "人工用途"].forEach((value, index) => fields[index].props.onChange({ target: { value } }));
  check(component, 3); check(component, 4);
  await click(component, "预览并创建");
  assert.equal(calls[0].dto.allow_xiaopai, true);
  assert.ok(elements(component.render(), e => e.type === "p" && String(e.props.children).includes("随创建一并授予")).length);
  await click(component, "确认创建品类");
  assert.equal(calls[1].dto.allow_xiaopai, true);
});
test("whole-group adoption preserves sealed content, original run and digest across failed create retry", async () => {
  const calls = []; let attempts = 0;
  const component = session(CategoryCreateForm, { candidate, runId: "original-run", onCreated() {}, api: async (path, dto) => {
    calls.push({ path, dto: structuredClone(dto) });
    if (path.endsWith("preview")) return preview(dto);
    if (++attempts === 1) throw Error("lost response");
    return { subject_id: "created" };
  } });
  check(component, 1, false); check(component, 3);
  await click(component, "预览并创建");
  const dto = calls[0].dto;
  assert.equal(dto.prepared_by_run_id, "original-run"); assert.equal(dto.candidate_digest, candidate.candidate_digest);
  assert.deepEqual(dto.groups.knowledge, candidate.input.groups.knowledge); assert.deepEqual(dto.groups.parameters, []);
  await click(component, "确认创建品类");
  assert.equal(button(component.render(), "返回修改"), undefined);
  await click(component, "再试一次");
  assert.deepEqual(calls[1], calls[2]); assert.equal(calls.filter(call => call.path.endsWith("preview")).length, 1);
});
test("snapshot-dependent knowledge cannot survive omission of research group", () => {
  assert.throws(() => selectedInput(candidate, { knowledge: true, parameters: true, snapshot_refs: false }), /同时取消初始知识/);
  assert.deepEqual(selectedInput(candidate, { knowledge: false, parameters: true, snapshot_refs: false }).groups,
    { knowledge: [], parameters: candidate.input.groups.parameters, snapshot_refs: [] });
  for (const item of [
    { kind: "voice", source_refs: [], content: { representative_refs: [{ type: "snapshot", id: "snapshot" }] } },
    { kind: "competitor", source_refs: [], content: { prices: [{ source_ref: { type: "snapshot", id: "snapshot" } }] } },
  ]) assert.throws(() => selectedInput({ ...candidate, input: { ...candidate.input, groups: { ...candidate.input.groups, knowledge: [item] } } },
    { knowledge: true, parameters: true, snapshot_refs: false }), /同时取消初始知识/);
});
test("revoked run cannot preview and malformed events cannot become candidates", async () => {
  let writes = 0;
  const component = session(CategoryCreateForm, { candidate, runId: "run", disabled: true, api: async () => { writes++; }, onCreated() {} });
  check(component, 3); await click(component, "预览并创建"); assert.equal(writes, 0);
  assert.equal(asCandidate({ ...candidate, candidate_digest: "client invented" }), null);
  assert.equal(asCandidate({ ...candidate, input: { ...candidate.input, groups: {} } }), null);
  assert.deepEqual(asCandidate(candidate), candidate);
});
test("definite expired confirmation allows explicit new preview; uncertain outcomes retain original request", async () => {
  const calls = [];
  const component = session(CategoryCreateForm, { candidate, runId: "run", onCreated() {}, api: async (path, dto) => {
    calls.push({ path, dto: structuredClone(dto) });
    if (path.endsWith("preview")) return preview(dto); throw new RequestRejected("确认已过期");
  } });
  check(component, 1, false); check(component, 3); await click(component, "预览并创建"); await click(component, "确认创建品类");
  await click(component, "返回修改"); assert.ok(button(component.render(), "预览并创建"));
  assert.equal(calls.length, 2); // No automatic preview or candidate regeneration.
  await click(component, "预览并创建");
  assert.deepEqual(calls[0].dto.groups, calls[2].dto.groups); assert.deepEqual(calls[2].dto.groups.parameters, []);
  assert.equal(calls[2].dto.candidate_digest, candidate.candidate_digest);
  assert.notEqual(calls[0].dto.idempotency_key, calls[2].dto.idempotency_key);
});

const sessionId = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const runId = "11111111-1111-4111-8111-111111111111";
const adoption = { type: "category_adopted", proof_version: 1, run_id: runId, candidate_digest: candidate.candidate_digest,
  category_id: "22222222-2222-4222-8222-222222222222", receipt_id: "33333333-3333-4333-8333-333333333333",
  candidate_event_id: "44444444-4444-4444-8444-444444444444", input_ref: "55555555-5555-4555-8555-555555555555", cancel_epoch: 0 };
async function openHistory(component, goal = "已有个人任务", id = runId) {
  if (goal === "新的运行") id = "99999999-9999-4999-8999-999999999999";
  elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(id, sessionId); await tick();
}
test("refresh and reopen read actual adoption receipt and open the saved category editor beside the conversation", async () => {
  const opened = [], calls = [];
  const api = async (path, body) => {
    calls.push({ path, body }); assert.equal(body, undefined);
    if (path.includes("?page_size=50")) return { items: [{ run_id: runId, goal: "已有个人任务", status: "waiting_input" }], next_cursor: null };
    if (path.includes("/events")) return { items: [
      { sequence: 1, event: { type: "needs_input", questions: [{ id: "old-question", question: "旧问题", why: "旧原因", options: [], allow_free_text: true }] } },
      { sequence: 2, event: candidate }, { sequence: 3, event: adoption }], next_cursor: 3 };
    return { session_id: sessionId, run_id: runId, status: "waiting_input", cancel_epoch: 0, reverted: false };
  };
  for (let reopen = 0; reopen < 2; reopen++) {
    const component = session(PersonalXiaopai, { api, onCreated: value => opened.push(value) });
    await openHistory(component);
    assert.equal(elements(component.render(), e => e.type === CategoryCreateForm).length, 0);
    assert.equal(elements(component.render(), e => e.type === "legend" && e.props.children === "旧问题").length, 0);
    assert.ok(elements(component.render(), e => Array.isArray(e.props?.children) && e.props.children.includes(adoption.receipt_id)).length);
    await click(component, "刷新实际结果");
    assert.equal(elements(component.render(), e => e.type === CategoryCreateForm).length, 0);
    await click(component, "返回编辑");
    assert.ok(elements(component.render(), e => e.type?.name === "CategoryMetadataEditor" && e.props.categoryId === adoption.category_id && e.props.embedded).length);
    assert.ok(elements(component.render(), e => e.props?.["aria-label"] === "小Pai 对话线程").length);
  }
  assert.equal(opened.length, 0); assert.ok(calls.every(call => call.path.startsWith("v1/personal/agent-runs")));
});
test("an adoption from another run cannot suppress the current run candidate", async () => {
  const otherRun = "99999999-9999-4999-8999-999999999999";
  assert.equal(adoptedCategory(adoption, otherRun), null);
  const component = session(PersonalXiaopai, { onCreated() {}, api: async path => {
    if (path.includes("?page_size=50")) return { items: [{ run_id: otherRun, goal: "已有个人任务", status: "completed" }], next_cursor: null };
    if (path.includes("/events")) return { items: [{ sequence: 1, event: candidate }, { sequence: 2, event: adoption }], next_cursor: 2 };
    return { session_id: sessionId, run_id: otherRun, status: "completed", cancel_epoch: 0, reverted: false };
  } });
  await openHistory(component, "已有个人任务", otherRun);
  await click(component, "查看与编辑");
  const form = elements(component.render(), e => e.type === CategoryCreateForm)[0];
  assert.equal(form.props.runId, otherRun); assert.equal(button(component.render(), "进入已创建品类"), undefined);
});
test("committed creation awaiting signal delivery renders success and cannot submit again", async () => {
  const created = [];
  const component = session(CategoryCreateForm, { candidate, runId, onCreated: value => created.push(value), api: async (path, dto) => path.endsWith("preview")
    ? preview(dto) : { subject_id: adoption.category_id, id: adoption.receipt_id, continuation_state: "awaiting_delivery" } });
  check(component, 3); await click(component, "预览并创建"); await click(component, "确认创建品类");
  assert.equal(created[0].id, adoption.category_id); assert.equal(created[0].continuationState, "awaiting_delivery");
  assert.equal(button(component.render(), "再试一次"), undefined);
  assert.ok(elements(component.render(), e => e.props?.role === "status")[0].props.children.includes("品类已创建，小Pai 的后续通知稍后送达。"));
});
test("switching away while creation is pending cannot navigate using the old run response", async () => {
  let complete; const created = [];
  const component = session(CategoryCreateForm, { candidate, runId, onCreated: value => created.push(value), api: async (path, dto) => path.endsWith("preview")
    ? preview(dto) : new Promise(resolve => { complete = resolve; }) });
  component.render(); component.mountEffects();
  check(component, 3); await click(component, "预览并创建"); await click(component, "确认创建品类");
  component.unmount(); complete({ subject_id: adoption.category_id, id: adoption.receipt_id }); await tick();
  assert.equal(created.length, 0);
});
test("personalApi preserves real HTTP status for permission cleanup", async t => {
  const before = globalThis.fetch; t.after(() => { globalThis.fetch = before; });
  for (const status of [401, 403]) {
    globalThis.fetch = async () => ({ ok: false, status, json: async () => ({ message: "synthetic denied" }) });
    await assert.rejects(personalApi("v1/synthetic"), error => { assert.equal(error.status, status); return true; });
  }
});

test("personal parent binds continuation identity and permission cleanup", async () => {
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    if (body) return { run_id: "run", session_id: sessionId };
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    return { run_id: "run", session_id: sessionId, status: "completed", cancel_epoch: 0, reverted: false };
  } });
  await startPersonal(component);
  const continuation = elements(component.render(), e => e.type === RunContinuation)[0];
  assert.ok(continuation); assert.equal(continuation.props.principalId, "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa");
  assert.equal(typeof continuation.props.onUnavailable, "function");
});

test("skill utility buttons are explicit non-submit controls", () => {
  const html = renderToStaticMarkup(React.createElement(SkillPicker, { api: async () => { throw Error("not called"); }, value: [], onChange() {}, disabled: false }));
  assert.match(html, /type="button"[^>]*>清除选择/); assert.match(html, /type="button"[^>]*>刷新技能/);
});

test("personal start retries the identical request and never fans out another model call", async () => {
  const calls = []; let count = 0;
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    calls.push({ path, body: structuredClone(body) });
    if (body && ++count === 1) throw Error("network failed");
    if (body) return { session_id: sessionId, run_id: "run" };
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    if (path.includes("?page_size=50")) return { items: [], next_cursor: null };
    return { session_id: sessionId, run_id: "run", status: "completed", cancel_epoch: 0, reverted: false };
  } });
  elements(component.render(), e => e.type === "textarea")[0].props.onChange({ target: { value: "合成新品类研究" } });
  elements(component.render(), e => e.type === "form")[0].props.onSubmit({ preventDefault() {} }); await tick();
  await click(component, "重试同一请求");
  assert.deepEqual(calls[0], calls[1]); assert.equal(calls.filter(call => call.body).length, 2);
  assert.ok(calls.every(call => call.path.startsWith("v1/personal/agent-runs")));
  assert.equal("category_id" in calls[0].body, false);
  assert.equal(button(component.render(), "重试同一请求"), undefined);
});
test("successful personal start followed by read failure cannot resend start", async () => {
  let writes = 0;
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (_path, body) => { if (body) { writes++; return { session_id: sessionId, run_id: "run" }; } throw Error("read failed"); } });
  elements(component.render(), e => e.type === "textarea")[0].props.onChange({ target: { value: "合成新品类研究" } });
  elements(component.render(), e => e.type === "form")[0].props.onSubmit({ preventDefault() {} }); await tick();
  assert.equal(writes, 1); assert.equal(button(component.render(), "重试同一请求"), undefined);
});

test("personal skill choice is pinned to the original pending start and clears after acceptance", async () => {
  const calls = [];
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    if (body) {
      calls.push(structuredClone(body));
      if (calls.length === 1) throw Error("synthetic lost response");
      return { run_id: "run", session_id: sessionId };
    }
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    return { run_id: "run", session_id: sessionId, status: "completed", cancel_epoch: 0 };
  } });
  const picker = () => elements(component.render(), e => e.type === SkillPicker)[0];
  assert.equal(picker().props.resource, "v1/personal/agent-skills");
  const choice = { key: "gap_check", version: "fixed@1", digest: "a".repeat(64) };
  picker().props.onChange([choice]);
  await startPersonal(component);
  assert.deepEqual(calls[0].requested_skills, [choice]);
  assert.equal(picker().props.disabled, true);
  await click(component, "重试同一请求");
  assert.deepEqual(calls[1], calls[0]);
  assert.equal(picker(), undefined, "A continuing conversation uses only its continuation composer");
  elements(component.render(), e => typeof e.props?.onNewConversation === "function")[0].props.onNewConversation();
  assert.deepEqual(picker().props.value, []);
});

const questions = [
  { id: "market", question: "目标市场？", why: "用于核对法规", options: [{ value: "eu", label: "欧盟" }, { value: "us", label: "美国" }],
    recommended: { value: "eu", reason: "已知用途集中在欧洲" }, depends_on: [], allow_free_text: true },
  { id: "scope", question: "研究范围？", why: "先明确范围", options: [], recommended: null, depends_on: ["market"], allow_free_text: true },
];
const visiblePanel = () => ({ isConnected: true, ownerDocument: { visibilityState: "visible", defaultView: { innerHeight: 800, innerWidth: 1200 } },
  closest: () => null, checkVisibility: () => true, getBoundingClientRect: () => ({ width: 600, height: 400, top: 0, left: 0, right: 600, bottom: 400 }) });
const dialogue = component => elements(component.render(), e => e.type === QuestionCard)[0];
async function startPersonal(component) {
  elements(component.render(), e => e.type === "textarea")[0].props.onChange({ target: { value: "新品类研究" } });
  elements(component.render(), e => e.type === "form")[0].props.onSubmit({ preventDefault() {} }); await tick();
}
function capturePoll(component) {
  const original = globalThis.setInterval;
  let poll;
  globalThis.setInterval = callback => { poll = callback; return -1; };
  try { component.render(); component.lastEffect(); } finally { globalThis.setInterval = original; }
  assert.ok(poll); return async () => { poll(); await tick(); };
}
test("clarification exposes actual recommendation reasons and dependencies without selecting an answer", () => {
  const html = renderToStaticMarkup(React.createElement(QuestionCard, { questions, answers: {}, open: true, disabled: false, onAnswer() {}, onSubmit() {}, onClose() {} }));
  for (const text of ["推荐理由", "欧盟", "已知用途集中在欧洲", "目标市场？", "用于核对法规", "直接输入你的答复", "1 / 2"]) assert.ok(html.includes(text), text);
  assert.doesNotMatch(html, /aria-modal|type="radio"|提交答复/);
  assert.match(html, /role="dialog"/);
});

test("category guide sends a clicked option immediately without a second submit", () => {
  const sent = [];
  const dialog = session(QuestionCard, { questions: [questions[0]], answers: {}, open: true,
    onAnswer() {}, onSubmit: values => sent.push(values) });
  const tree = dialog.render();
  const option = questions[0].options[0];
  const choice = elements(tree, e => e.key === option.value)[0];
  assert.equal(elements(tree, e => e.type === "form").length, 0);
  assert.equal(elements(tree, e => e.props?.["aria-label"] === "直接输入答复").length, 1);
  choice.props.onClick();
  assert.deepEqual(sent, [{ [questions[0].id]: option.value }]);
});

test("category guide collects a question batch and sends others only on deliberate Enter", async () => {
  const answers = {}, sent = [];
  const dialog = session(QuestionCard, { questions, answers, open: true,
    onAnswer: (key, value) => { answers[key] = value; }, onSubmit: values => sent.push(values) });
  const option = questions[0].options[0];
  elements(dialog.render(), e => e.key === option.value)[0].props.onClick();
  assert.deepEqual(sent, []);
  assert.ok(elements(dialog.render(), e => e.type === "p" && String(e.props.children).includes("目标市场？")).length);
  const input = () => elements(dialog.render(), e => e.type === "input")[0];
  const enter = nativeEvent => input().props.onKeyDown({ key: "Enter", nativeEvent, preventDefault() {} });
  enter({});
  input().props.onChange({ target: { value: " 自用 " } });
  enter({ isComposing: true }); enter({ keyCode: 229 });
  assert.deepEqual(sent, []);
  enter({});
  assert.deepEqual(sent, [{ [questions[0].id]: option.value, [questions[1].id]: "自用" }]);
});
test("panel visibility excludes background, detached, hidden and offscreen panels", () => {
  assert.equal(panelVisible(null), false); const panel = visiblePanel(); assert.equal(panelVisible(panel), true);
  panel.ownerDocument.visibilityState = "hidden"; assert.equal(panelVisible(panel), false);
  panel.ownerDocument.visibilityState = "visible"; panel.isConnected = false; assert.equal(panelVisible(panel), false);
  panel.isConnected = true; panel.checkVisibility = () => false; assert.equal(panelVisible(panel), false);
  panel.checkVisibility = () => true; panel.getBoundingClientRect = () => ({ width: 600, height: 400, top: 1000, bottom: 1400, left: 0, right: 600 });
  assert.equal(panelVisible(panel), false);
});
test("a new visible question opens once and drafts survive closing and polling", async () => {
  let status = "running", events = [];
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    if (body) return { session_id: sessionId, run_id: runId };
    if (path.includes("?page_size=50")) return { items: [], next_cursor: null };
    if (path.includes("/events")) return { items: events, next_cursor: events.at(-1)?.sequence ?? 0 };
    return { session_id: sessionId, run_id: runId, status, cancel_epoch: 0, reverted: false };
  } });
  const panel = visiblePanel(); component.render().props.ref.current = panel;
  await startPersonal(component); const poll = capturePoll(component);
  status = "waiting_input"; events = [{ sequence: 10, event: { type: "needs_input", questions } }]; await poll();
  assert.equal(dialogue(component).props.open, true); assert.deepEqual(dialogue(component).props.answers, {});
  dialogue(component).props.onAnswer("market", "us"); dialogue(component).props.onClose(); await poll();
  assert.equal(dialogue(component).props.open, false); assert.equal(dialogue(component).props.answers.market, "us");
  events = [{ sequence: 11, event: { type: "needs_input", questions } }]; await poll();
  assert.equal(dialogue(component).props.open, true); assert.deepEqual(dialogue(component).props.answers, {});
  panel.ownerDocument.visibilityState = "hidden"; events = [{ sequence: 12, event: { type: "needs_input", questions } }]; await poll();
  assert.equal(dialogue(component).props.open, false);
  panel.ownerDocument.visibilityState = "visible"; await poll(); assert.equal(dialogue(component).props.open, false);
  events.push({ sequence: 13, event: candidate }); await poll(); assert.equal(dialogue(component), undefined);
});
test("history and manual refresh keep old questions available to reopen", async () => {
  let sequence = 20;
  const component = session(PersonalXiaopai, { onCreated() {}, api: async path => {
    if (path.includes("?page_size=50")) return { items: [{ run_id: runId, goal: "已有个人任务", status: "waiting_input" }], next_cursor: null };
    if (path.includes("/events")) return { items: [{ sequence, event: { type: "needs_input", questions } }], next_cursor: sequence };
    return { session_id: sessionId, run_id: runId, status: "waiting_input", cancel_epoch: 0, reverted: false };
  } });
  component.render().props.ref.current = visiblePanel(); await openHistory(component);
  assert.equal(dialogue(component).props.open, false); assert.deepEqual(dialogue(component).props.answers, {});
  sequence++; await click(component, "刷新实际结果"); assert.equal(dialogue(component).props.open, false);
});
test("reopened card answers use the actual original run and preserve a failed answer request for retry", async () => {
  const requests = []; let failed = false;
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    if (body) {
      requests.push({ path, body: structuredClone(body) });
      if (path.endsWith("/answers") && !failed) { failed = true; throw Error("answer response lost"); }
      return { session_id: sessionId, run_id: runId };
    }
    if (path.includes("?page_size=50")) return { items: [], next_cursor: null };
    if (path.includes("/events")) return { items: [{ sequence: 30, event: { type: "needs_input", questions } }], next_cursor: 30 };
    return { session_id: sessionId, run_id: runId, status: "waiting_input", cancel_epoch: 0, reverted: false };
  } });
  component.render().props.ref.current = visiblePanel(); await startPersonal(component);
  assert.equal(dialogue(component).props.open, true); dialogue(component).props.onClose(); await click(component, "回答问题");
  dialogue(component).props.onAnswer("market", "us"); dialogue(component).props.onAnswer("scope", "保留本人自由答复");
  dialogue(component).props.onSubmit(); await tick(); await click(component, "重试同一请求");
  assert.deepEqual(requests[1], requests[2]); assert.equal(requests[1].path, `v1/personal/agent-runs/${runId}/answers`);
  assert.deepEqual(requests[1].body.answers, { market: "us", scope: "保留本人自由答复" });
  assert.equal(dialogue(component).props.open, false);
});
test("late poll for a previous run cannot open or replace the current run questions", async () => {
  const other = "99999999-9999-4999-8999-999999999999";
  let oldPending = false, resolveOld;
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    if (body) return { session_id: sessionId, run_id: runId };
    if (path.includes("?page_size=50")) return { items: [{ run_id: other, goal: "新的运行", status: "waiting_input" }], next_cursor: null };
    if (path.includes("/events")) return { items: path.includes(other) ? [{ sequence: 1, event: { type: "needs_input", questions } }] : [], next_cursor: 1 };
    if (path.endsWith(other)) return { session_id: sessionId, run_id: other, status: "waiting_input", cancel_epoch: 0, reverted: false };
    if (oldPending) return new Promise(resolve => { resolveOld = resolve; });
    return { session_id: sessionId, run_id: runId, status: "running", cancel_epoch: 0, reverted: false };
  } });
  component.render().props.ref.current = visiblePanel(); await startPersonal(component); const poll = capturePoll(component);
  oldPending = true; await poll(); await openHistory(component, "新的运行");
  resolveOld({ run_id: runId, status: "waiting_input", cancel_epoch: 0, reverted: false }); await tick();
  assert.equal(dialogue(component).props.open, false); assert.equal(dialogue(component).props.questions[0].id, "market");
  await click(component, "回答问题"); dialogue(component).props.onAnswer("market", "eu"); assert.equal(dialogue(component).props.answers.market, "eu");
});
test("failed run refresh hides material but restores the original confirmation token and creation key", async () => {
  let readFails = false, creates = 0;
  const requests = [], opened = [];
  const api = async (path, body) => {
    if (body) {
      requests.push({ path, body: structuredClone(body) });
      if (path.endsWith("preview")) return preview(body);
      if (++creates === 1) throw Error("creation response lost");
      return { subject_id: adoption.category_id, id: adoption.receipt_id };
    }
    if (path.includes("?page_size=50")) return { items: [{ run_id: runId, goal: "已有个人任务", status: "completed" }], next_cursor: null };
    if (readFails) throw Error("temporary read failure");
    if (path.includes("/events")) return { items: [{ sequence: 1, event: candidate }], next_cursor: 1 };
    return { session_id: sessionId, run_id: runId, status: "completed", cancel_epoch: 0, reverted: false };
  };
  const parent = session(PersonalXiaopai, { api, onCreated: value => opened.push(value) });
  await openHistory(parent);
  await click(parent, "查看与编辑");
  const original = session(CategoryCreateForm, elements(parent.render(), e => e.type === CategoryCreateForm)[0].props);
  check(original, 3); await click(original, "预览并创建"); await click(original, "确认创建品类");
  readFails = true; await click(parent, "刷新实际结果"); assert.equal(elements(parent.render(), e => e.type === CategoryCreateForm).length, 0);
  readFails = false; await click(parent, "刷新实际结果"); await click(parent, "查看与编辑");
  const restoredProps = elements(parent.render(), e => e.type === CategoryCreateForm)[0].props;
  const restored = session(CategoryCreateForm, restoredProps);
  await click(restored, "再试一次");
  assert.equal(requests.length, 3); assert.deepEqual(requests[1], requests[2]); assert.equal(opened[0].id, adoption.category_id);
  const anotherRun = session(CategoryCreateForm, { ...restoredProps, runId: "other-run" });
  assert.equal(button(anotherRun.render(), "再试一次"), undefined);
  assert.equal(elements(anotherRun.render(), e => e.type === "input" && e.props.type === "checkbox").at(-1).props.checked, false);
});
test("close and Escape dismiss only this question card without answering", () => {
  let closed = 0, stopped = 0, submitted = 0;
  const tree = session(QuestionCard, { open: true, questions, answers: {}, disabled: false,
    onAnswer() {}, onSubmit() { submitted++; }, onClose() { closed++; } }).render();
  elements(tree, e => e.type === QuestionCardHeading)[0].props.onClose();
  const section = elements(tree, e => e.props?.role === "dialog")[0];
  section.props.onKeyDown({ key: "Escape", nativeEvent: {}, stopPropagation() { stopped++; } });
  assert.equal(closed, 2); assert.equal(stopped, 1); assert.equal(submitted, 0);
});

test("personal background keeps the original run and leaves later questions available to reopen", async () => {
  let status = "running", events = [];
  const calls = [];
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    calls.push({ path, body });
    if (body) return { session_id: sessionId, run_id: runId };
    if (path.includes("?page_size=50")) return { items: [{ run_id: runId, goal: "新品类研究", status }], next_cursor: null };
    if (path.includes("/events")) return { items: events, next_cursor: events.at(-1)?.sequence ?? 0 };
    return { session_id: sessionId, run_id: runId, goal: "新品类研究", status, cancel_epoch: 0, reverted: false };
  } });
  component.render().props.ref.current = visiblePanel();
  await startPersonal(component);
  const count = calls.length;
  elements(component.render(), e => e.type === PaiScope)[0].props.onBackground(); await tick();
  assert.equal(calls.length, count);
  const poll = capturePoll(component);
  status = "waiting_input"; events = [{ sequence: 1, event: { type: "needs_input", questions } }];
  await poll();
  assert.equal(dialogue(component), undefined);
  assert.equal(calls.filter(call => call.body).length, 1);
  await click(component, "返回当前对话");
  assert.equal(dialogue(component).props.open, false);
  assert.equal(dialogue(component).props.questions[0].id, "market");
  assert.ok(calls.filter(call => !call.body && !call.path.includes("?page_size=50")).every(call => call.path.includes(runId)));
});


test("个人对话的输入区停止仍只取消本人当前运行", async () => {
  const writes = []; let stopped = false;
  const component = session(PersonalXiaopai, {onCreated() {}, api: async (path, body) => {
    if (body) { writes.push({path,body}); if (path.endsWith("/cancel")) stopped=true; return {session_id:sessionId,run_id:runId}; }
    if (path.includes("/events")) return {items:[],next_cursor:0};
    return {session_id:sessionId,run_id:runId,goal:"本地合成",status:stopped ? "cancelled" : "running",cancel_epoch:0,reverted:false};
  }});
  await startPersonal(component);
  const before=writes.length;
  const continuation=elements(component.render(),e=>e.type===RunContinuation)[0];
  continuation.props.onStop(); continuation.props.onStop(); await tick();
  assert.equal(writes.length,before+1);assert.equal(writes.at(-1).path,`v1/personal/agent-runs/${runId}/cancel`);
  assert.equal(elements(component.render(),e=>e.type===RunContinuation)[0].props.onStop,undefined);
});


test("guide opens with one question and only starts a skill-bound run after the first reply", async t => {
  const priorDocument = globalThis.document;
  globalThis.document = { visibilityState: "visible", addEventListener() {}, removeEventListener() {} };
  t.after(() => { globalThis.document = priorDocument; });
  const calls = [], choice = { skill_key: "category_framing", skill_version: "current@1", skill_digest: "a".repeat(64), enabled: true, available: true };
  const component = session(PersonalXiaopai, { categoryGuide: true, onCreated() {}, api: async (path, body) => {
    if (path === "v1/personal/agent-skills") return { items: [choice, { ...choice, skill_key: "public_research" }] };
    if (body) { calls.push(body); return { session_id: sessionId, run_id: "run" }; }
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    if (path.includes("?page_size=50")) return { items: [], next_cursor: null };
    return { session_id: sessionId, run_id: "run", status: "completed", cancel_epoch: 0, reverted: false };
  } });
  const opening = component.render();
  assert.ok(elements(opening, e => e.type === "h3" && String(e.props.children).includes("你想建立哪一类产品")).length);
  component.mountEffects(); await tick();
  assert.equal(calls.length, 0);
  await startPersonal(component);
  assert.equal(calls[0].goal, "创建品类并调研竞品\n新品类研究");
  assert.deepEqual(calls[0].requested_skills, [choice.skill_key, "public_research"].map(key => ({ key, version: choice.skill_version, digest: choice.skill_digest })));
  component.unmount();
});

test("a disabled category skill explains how to enable the guide", async t => {
  const priorDocument = globalThis.document;
  globalThis.document = { visibilityState: "visible", addEventListener() {}, removeEventListener() {} };
  t.after(() => { globalThis.document = priorDocument; });
  const choice = { skill_key: "category_framing", skill_version: "current@1", skill_digest: "a".repeat(64), enabled: false, available: true };
  const component = session(PersonalXiaopai, { categoryGuide: true, onCreated() {}, api: async path => {
    if (path === "v1/personal/agent-skills") return { items: [choice] };
    if (path.includes("?page_size=50")) return { items: [], next_cursor: null };
    return { items: [], next_cursor: 0 };
  } });
  component.render(); component.mountEffects(); await tick();
  const [status] = elements(component.render(), element => element.type === "p" && element.props?.role === "status");
  assert.match(status.props.children, /请工作区管理员检查「品类边界澄清」/);
  assert.ok(button(component.render(), "重试品类引导"));
  component.unmount();
});

function tabStorage(t, entries = {}) {
  const before = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage"), values = new Map(Object.entries(entries));
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: {
    get length() { return values.size; }, key: index => [...values.keys()][index] ?? null,
    getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, String(value)), removeItem: key => values.delete(key) } });
  t.after(() => { if (before) Object.defineProperty(globalThis, "sessionStorage", before); else delete globalThis.sessionStorage; });
  return values;
}
const openKey = "pdos-next:pai-open:aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const guideChoice = { skill_key: "category_framing", skill_version: "current@1", skill_digest: "a".repeat(64), enabled: true, available: true };
const settle = async () => { for (let index = 0; index < 6; index++) await tick(); };
const offerText = component => elements(component.render(), e => e.type === "span" && [].concat(e.props.children).join("").startsWith("上次的品类创建"))
  .map(e => [].concat(e.props.children).join(""));

test("D746: back on the guide, the creation this tab left unfinished is offered and continues in its own Session", async t => {
  const priorDocument = globalThis.document;
  globalThis.document = { visibilityState: "visible", addEventListener() {}, removeEventListener() {} };
  t.after(() => { globalThis.document = priorDocument; });
  tabStorage(t, { [openKey]: JSON.stringify({ runId, sessionId }) });
  const reads = [], starts = [];
  const stopped = { session_id: sessionId, run_id: runId, goal: "创建品类并调研竞品\n锂电池自行车泵", status: "failed",
    cancel_epoch: 1, reverted: false, error_code: "EXTERNAL_OUTCOME_UNKNOWN", conversation: { previous_run_id: null, next_run_id: null } };
  const component = session(PersonalXiaopai, { categoryGuide: true, onCreated() {}, api: async (path, body) => {
    if (path === "v1/personal/agent-skills") return { items: [guideChoice] };
    if (body) { starts.push(path); return { session_id: sessionId, run_id: runId }; }
    reads.push(path);
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    if (path === `v1/personal/agent-runs/${runId}`) return stopped;
    return { items: [], next_cursor: null };
  } });
  component.render(); component.mountEffects(); await settle();
  assert.deepEqual(offerText(component), ["上次的品类创建：「锂电池自行车泵」· 执行未完成"]);
  // The guide only offers it; "创建品类" was a deliberate click.
  assert.equal(elements(component.render(), e => e.type === RunContinuation).length, 0);
  await click(component, "继续这个对话"); await settle();
  assert.ok(reads.includes(`v1/personal/agent-runs/${runId}/events?after=0&page_size=200`));
  assert.deepEqual(starts, []);
  // The follow-up box now belongs to that Run, so a resend stays in its Session.
  const [continuation] = elements(component.render(), e => e.type === RunContinuation);
  assert.equal(continuation?.props.run.run_id, runId);
  assert.deepEqual(offerText(component), []);
  component.unmount();
});

test("D746: a finished creation is not offered, and a guide run read here is remembered for this tab", async t => {
  const priorDocument = globalThis.document;
  globalThis.document = { visibilityState: "visible", addEventListener() {}, removeEventListener() {} };
  t.after(() => { globalThis.document = priorDocument; });
  const stored = tabStorage(t, { [openKey]: JSON.stringify({ runId, sessionId }) });
  const fresh = "22222222-2222-4222-8222-222222222222";
  const component = session(PersonalXiaopai, { categoryGuide: true, onCreated() {}, api: async (path, body) => {
    if (path === "v1/personal/agent-skills") return { items: [guideChoice, { ...guideChoice, skill_key: "public_research" }] };
    if (body) return { session_id: sessionId, run_id: fresh };
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    if (path === `v1/personal/agent-runs/${runId}`) return { session_id: sessionId, run_id: runId, goal: "创建品类\n合成气泵", status: "completed", cancel_epoch: 0, reverted: false };
    if (path === `v1/personal/agent-runs/${fresh}`) return { session_id: sessionId, run_id: fresh, goal: "创建品类并调研竞品\n新品类研究", status: "running", cancel_epoch: 0, reverted: false };
    return { items: [], next_cursor: null };
  } });
  component.render(); component.mountEffects(); await settle();
  assert.deepEqual(offerText(component), []);
  await startPersonal(component); await settle();
  assert.deepEqual(JSON.parse(stored.get(openKey)), { runId: fresh, sessionId });
  component.unmount();
});

test("D747: a fresh everyday panel reopens the conversation this tab had open, and 新对话 forgets it", async t => {
  const priorDocument = globalThis.document;
  globalThis.document = { visibilityState: "visible", addEventListener() {}, removeEventListener() {} };
  t.after(() => { globalThis.document = priorDocument; });
  const stored = tabStorage(t, { [openKey]: JSON.stringify({ runId, sessionId }) });
  const starts = [];
  const chat = { session_id: sessionId, run_id: runId, goal: "帮我查一下公司资料里桌面空气净化器相关的项目", status: "partial",
    cancel_epoch: 0, reverted: false, conversation: { previous_run_id: null, next_run_id: null } };
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    if (body) { starts.push(path); return { session_id: sessionId, run_id: runId }; }
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    if (path === `v1/personal/agent-runs/${runId}`) return chat;
    return { items: [], next_cursor: null };
  } });
  component.render(); component.mountEffects(); await settle();
  const [continuation] = elements(component.render(), e => e.type === RunContinuation);
  assert.equal(continuation?.props.run.run_id, runId);
  assert.deepEqual(starts, []);
  elements(component.render(), e => e.type === PaiScope)[0].props.onNewConversation(); await settle();
  assert.equal(elements(component.render(), e => e.type === RunContinuation).length, 0);
  assert.equal(stored.has(openKey), false);
  component.unmount();
});

test("D747: a stored conversation the server no longer returns is forgotten and the panel stays fresh", async t => {
  const priorDocument = globalThis.document;
  globalThis.document = { visibilityState: "visible", addEventListener() {}, removeEventListener() {} };
  t.after(() => { globalThis.document = priorDocument; });
  const stored = tabStorage(t, { [openKey]: JSON.stringify({ runId, sessionId }) });
  const component = session(PersonalXiaopai, { onCreated() {}, api: async path => {
    if (path === `v1/personal/agent-runs/${runId}`) throw Object.assign(Error("not found"), { status: 404 });
    return { items: [], next_cursor: null };
  } });
  component.render(); component.mountEffects(); await settle();
  assert.equal(elements(component.render(), e => e.type === RunContinuation).length, 0);
  assert.equal(elements(component.render(), e => e.props?.role === "alert").length, 0);
  assert.equal(stored.has(openKey), false);
  component.unmount();
});

test("guide keeps the answer through skill lookup failure and retry", async t => {
  const priorDocument = globalThis.document;
  globalThis.document = { visibilityState: "visible", addEventListener() {}, removeEventListener() {} };
  t.after(() => { globalThis.document = priorDocument; });
  const calls = []; let available = false;
  const component = session(PersonalXiaopai, { categoryGuide: true, onCreated() {}, api: async (path, body) => {
    if (path === "v1/personal/agent-skills") { if (!available) throw Error("unavailable"); return { items: [{ skill_key: "category_framing", skill_version: "v1", skill_digest: "d".repeat(64), enabled: true, available: true }] }; }
    if (body) { calls.push(body); return { session_id: sessionId, run_id: "run" }; }
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    if (path.includes("?page_size=50")) return { items: [], next_cursor: null };
    return { session_id: sessionId, run_id: "run", status: "completed", cancel_epoch: 0, reverted: false };
  } });
  component.render(); component.mountEffects(); await tick();
  await startPersonal(component);
  assert.deepEqual(calls, []);
  available = true;
  await click(component, "重试品类引导");
  component.render(); component.mountEffects(); await tick();
  assert.equal(elements(component.render(), e => e.type === "textarea")[0].props.value, "新品类研究");
  // The separate research skill is unavailable. Only an explicit opt-out starts a skeleton.
  elements(component.render(), e => e.type === "form")[0].props.onSubmit({ preventDefault() {} });
  await tick(); assert.equal(calls.length, 0);
  check(component, 0, false);
  elements(component.render(), e => e.type === "form")[0].props.onSubmit({ preventDefault() {} }); await tick();
  assert.equal(calls[0].goal, "创建品类\n新品类研究");
  assert.equal(calls[0].requested_skills.length, 1);
  assert.equal(calls[0].requested_skills[0].key, "category_framing");
  component.unmount();
});

test("a stale guide answer reconciles the draft wait and leaves only the composer stop", async () => {
  let waitingForDraft = false;
  const submissions = [];
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    if (path.endsWith("/answers")) {
      submissions.push(body);
      waitingForDraft = true;
      throw Object.assign(new Error("当前问题已结束"), { status: 409, code: "VERSION_CONFLICT" });
    }
    if (path.includes("/events?")) {
      const items = [{ sequence: 7, event: { type: "needs_input", questions } }];
      if (waitingForDraft) items.push({ sequence: 9, event: candidate });
      return { items, next_cursor: items.at(-1).sequence, question_sequence: waitingForDraft ? null : 7 };
    }
    return { session_id: sessionId, run_id: runId, goal: "创建品类\nsup pump", status: "waiting_input", cancel_epoch: 0, reverted: false };
  } });
  component.render().props.ref.current = visiblePanel();
  await startPersonal(component);
  const dialog = elements(component.render(), node => node.type === QuestionCard)[0];
  assert.ok(dialog.props.open);
  dialog.props.onSubmit({ market: "us", scope: "公开" });
  await tick();
  const tree = component.render();
  assert.equal(submissions.length, 1);
  assert.equal(submissions[0].question_sequence, 7);
  assert.equal(elements(tree, node => node.type === QuestionCard).length, 0);
  for (const name of ["回答问题", "重试同一请求", "取消后续执行"]) assert.equal(button(tree, name), undefined);
  assert.equal(elements(tree, node => node.props?.role === "alert").length, 0);
  const draftBanner = elements(tree, node => node.props?.role === "region" && node.props?.["aria-label"] === "请确认这条品类草案")[0];
  assert.ok(draftBanner);
  assert.ok(button(tree, "查看并确认"));
  assert.ok(button(tree, "停止"));
});

test("opening a pending draft moves discussion to the chat and keeps the draft across a follow-up", async () => {
  const second = "99999999-9999-4999-8999-999999999999";
  const root = "v1/personal/agent-runs", sends = [];
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    if (path === root && body) { sends.push(body); return { run_id: second }; }
    const first = path.startsWith(root + "/" + runId);
    if (path.includes("/events?")) return { items: first ? [{ sequence: 1, event: candidate }] : [], next_cursor: 1 };
    return { run_id: first ? runId : second, session_id: sessionId, status: first ? "waiting_input" : "completed", cancel_epoch: 0, reverted: false };
  } });
  await openHistory(component);
  await click(component, "查看与编辑");
  let tree = component.render();
  assert.equal(elements(tree, node => node.type === RunContinuation).length, 0);
  const target = elements(tree, node => node.type === "div" && node.props.className === "chatContinuation")[0];
  target.props.ref({});
  const edits = { name: candidate.input.name, purpose: "还在编辑的场景" };
  let form = elements(component.render(), node => node.type === CategoryCreateForm)[0];
  await form.props.chat.onSend("这个指标怎么测？", edits, []);
  assert.equal(sends[0].session_id, sessionId);
  assert.deepEqual(sends[0].category_revision, { run_id: runId, candidate_digest: candidate.candidate_digest, human_edits: edits });
  tree = component.render();
  form = elements(tree, node => node.type === CategoryCreateForm)[0];
  assert.equal(form.props.runId, runId);
  await form.props.chat.onSend("补充测试方法", edits, []);
  assert.equal(sends[1].continue_from_run_id, second);
  assert.equal(sends.length, 2);
});

test("follow-up, guide start, and D747 restore keep the conversation open without flashing welcome", async t => {
  const priorDocument = globalThis.document;
  globalThis.document = { visibilityState: "visible", addEventListener() {}, removeEventListener() {} };
  t.after(() => { globalThis.document = priorDocument; });
  const second = "99999999-9999-4999-8999-999999999999";
  const welcomeOf = tree => elements(tree, e => e.type?.name === "PersonalPreferenceWelcome");
  let releaseSecond;
  const component = session(PersonalXiaopai, { onCreated() {}, api: async (path, body) => {
    if (body) return { run_id: runId, session_id: sessionId };
    if (path === `v1/personal/agent-runs/${second}`) return new Promise(resolve => { releaseSecond = resolve; });
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    return { run_id: runId, session_id: sessionId, status: "completed", cancel_epoch: 0, reverted: false, goal: "第一轮问题" };
  } });
  await startPersonal(component);
  const continuation = elements(component.render(), e => e.type === RunContinuation)[0];
  const opening = continuation.props.onOpen(second);
  await tick();
  // While the follow-up run is still fetching, stay on the current conversation and never mount welcome.
  assert.equal(welcomeOf(component.render()).length, 0);
  assert.equal(elements(component.render(), e => e.type === RunContinuation)[0]?.props.run.run_id, runId);
  releaseSecond({ run_id: second, session_id: sessionId, status: "running", cancel_epoch: 0, reverted: false, goal: "第二轮问题" });
  await opening;
  assert.equal(welcomeOf(component.render()).length, 0);
  assert.equal(elements(component.render(), e => e.type === RunContinuation)[0]?.props.run.run_id, second);

  // Category guide start never flashes welcome between POST acceptance and initial run load.
  let releaseGuideRun;
  const guide = session(PersonalXiaopai, { categoryGuide: true, onCreated() {}, api: async (path, body) => {
    if (path === "v1/personal/agent-skills") return { items: [{ skill_key: "category_framing", skill_version: "v1", skill_digest: "d".repeat(64), enabled: true, available: true }] };
    if (body) return { run_id: second, session_id: sessionId };
    if (path === `v1/personal/agent-runs/${second}`) return new Promise(resolve => { releaseGuideRun = resolve; });
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    return { items: [], next_cursor: null };
  } });
  guide.render(); guide.mountEffects(); await tick();
  check(guide, 0, false);
  elements(guide.render(), e => e.type === "textarea")[0].props.onChange({ target: { value: "车载充气泵" } });
  elements(guide.render(), e => e.type === "form")[0].props.onSubmit({ preventDefault() {} });
  await tick();
  assert.equal(welcomeOf(guide.render()).length, 0);
  releaseGuideRun({ run_id: second, session_id: sessionId, status: "running", cancel_epoch: 0, reverted: false, goal: "创建品类\n车载充气泵" });
  await tick();
  assert.equal(welcomeOf(guide.render()).length, 0);
  assert.equal(elements(guide.render(), e => e.type === RunContinuation)[0]?.props.run.run_id, second);

  // D747 auto-restore holds off mounting welcome while verifying the remembered run.
  tabStorage(t, { [openKey]: JSON.stringify({ runId, sessionId }) });
  let rejectRestore;
  const restored = session(PersonalXiaopai, { onCreated() {}, api: async path => {
    if (path === `v1/personal/agent-runs/${runId}`) return new Promise((_resolve, reject) => { rejectRestore = reject; });
    return { items: [], next_cursor: null };
  } });
  assert.equal(welcomeOf(restored.render()).length, 0);
  restored.mountEffects(); await tick();
  assert.equal(welcomeOf(restored.render()).length, 0);
  rejectRestore(Object.assign(Error("not found"), { status: 404 }));
  await settle();
  assert.equal(welcomeOf(restored.render()).length, 1);
  restored.unmount();
});
