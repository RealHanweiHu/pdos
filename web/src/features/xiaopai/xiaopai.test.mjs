import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";
// D747: the panel stores the conversation it has open in sessionStorage, which Node 25
// provides per process; each test starts with nothing stored.
test.beforeEach(() => { try { globalThis.sessionStorage?.clear(); } catch { /* No storage. */ } });

const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
const browserStorageDescriptor = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
const localValues = new Map();
Object.defineProperty(globalThis, "localStorage", { configurable: true, writable: true, value: { getItem: key => localValues.get(key) ?? null, setItem: (key, value) => localValues.set(key, value), removeItem: key => localValues.delete(key) } });
after(() => { if (browserStorageDescriptor) Object.defineProperty(globalThis, "localStorage", browserStorageDescriptor); else delete globalThis.localStorage; });
let hooks = null;
/* eslint-disable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps -- In-memory event dispatcher; SSR forwards hooks unchanged. */
const shim = { ...React,
  useState(initial) {
    if (!hooks) return React.useState(initial);
    const state = hooks, index = state.index++;
    if (!(index in state.values)) state.values[index] = typeof initial === "function" ? initial() : initial;
    return [state.values[index], value => { state.values[index] = typeof value === "function" ? value(state.values[index]) : value; }];
  },
  useRef(initial) {
    if (!hooks) return React.useRef(initial);
    const state = hooks, index = state.index++;
    if (!(index in state.values)) state.values[index] = { current: initial };
    return state.values[index];
  },
  useCallback(callback, dependencies) { return hooks ? callback : React.useCallback(callback, dependencies); },
  useMemo(callback, dependencies) { return hooks ? callback() : React.useMemo(callback, dependencies); },
  useEffect(effect, dependencies) { if (!hooks) React.useEffect(effect, dependencies); else hooks.effects.push(effect); },
};
/* eslint-enable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps */
const cache = new Map();
function load(filename) {
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename); cache.set(filename, loaded);
  loaded.require = specifier => specifier === "react" ? shim
    : specifier === "next/dynamic" ? { __esModule: true, default: loader => {
      const src = String(loader);
      const reqMatch = src.match(/require\(["']([^"']+)["']\)/);
      const propMatch = src.match(/\.([A-Za-z0-9_$]+)\s*\)\s*;?\s*\}?$/);
      if (!reqMatch) return () => null;
      const target = reqMatch[1].startsWith("@/") ? path.join(webRoot, "src", reqMatch[1].slice(2)) : path.resolve(path.dirname(filename), reqMatch[1]);
      const mod = load(target);
      return propMatch ? mod[propMatch[1]] : mod.default;
    } }
    : specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : specifier.endsWith(".module.css") ? { __esModule: true, default: new Proxy({}, { get: (_target, key) => String(key) }) }
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { fileName: filename, compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText, filename);
  return loaded.exports;
}
const { Xiaopai } = load(path.join(directory, "xiaopai.tsx"));
const { PersonalXiaopai } = load(path.join(directory, "../categories/create/personal-xiaopai.tsx"));
const { FileUpload } = load(path.join(directory, "file-upload.tsx"));
const { SourcePicker, RunSourceBindings, sourcePickerScope } = load(path.join(directory, "source-picker.tsx"));
const { RunContinuation } = load(path.join(directory, "run-continuation.tsx"));
const { SessionHistory } = load(path.join(directory, "session-history.tsx"));
const { PaiRail } = load(path.join(directory, "pai-rail.tsx"));
const { SkillPicker } = load(path.join(directory, "skill-picker.tsx"));
const { AnswerSources, SourceSnippet, sourceObjectHref } = load(path.join(directory, "answer-sources.tsx"));
const { AnswerComparison } = load(path.join(directory, "answer-comparison.tsx"));
const { loadedSkillFacts, PaiScope, PaiPolicy, PaiResponse, PaiMessage, PaiDocumentCard } = load(path.join(directory, "pai-conversation.tsx"));
function elements(tree, predicate) {
  if (!tree || typeof tree !== "object") return [];
  if (Array.isArray(tree)) return tree.flatMap(item => elements(item, predicate));
  if (["PaiResponse", "PaiHiddenResponse", "PaiGoal", "PaiDocumentCard", "PaiComposer"].includes(tree.type?.name)) return elements(tree.type(tree.props), predicate);
  return [...(predicate(tree) ? [tree] : []), ...elements([tree.props?.children, tree.props?.headerActions, tree.props?.contextControl], predicate)];
}
function session(props, Component = Xiaopai) {
  const levels = [];
  return { render(next) {
    if (next) props = { ...props, ...next };
    let call = Component, input = props, depth = 0;
    try { for (;;) {
      const prior = levels[depth], key = input.__key ?? "root";
      if (!prior || prior.key !== key) levels[depth] = { values: [], index: 0, effects: [], key };
      const state = levels[depth]; hooks = state; state.index = 0; state.effects = [];
      const tree = call(input);
      if (!tree || typeof tree.type !== "function" || !/^(ScopedXiaopai|PersonalIdentity|ScopedPersonalXiaopai)$/.test(tree.type.name)) return tree;
      call = tree.type; input = { ...tree.props, __key: tree.key }; depth++;
    } } finally { hooks = null; }
  }, mountEffects() { return levels.flatMap(state => state.effects.map(effect => effect())); } };
}
function button(tree, label) { return elements(tree, e => e.props?.children === label && e.props.onClick)[0]; }
const tick = () => new Promise(resolve => setImmediate(resolve));
async function click(component, label) { const found = button(component.render(), label); assert.ok(found, label); found.props.onClick(); await tick(); }
const props = { productId: "product", sources: [], composeOpen: false, onComposeChange() {}, categoryId: "category", categoryName: "真实品类", principalId: "person" };
const run = { session_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", run_id: "server-run", goal: "核对真实资料", status: "running", product_id: "server-product", proposal_id: null, cancel_epoch: 0, reverted: false, result: {} };

for (const [name, Component, root] of [["project", Xiaopai, "v1/agent-runs"], ["personal", PersonalXiaopai, "v1/personal/agent-runs"]]) {
 test(`${name} hidden GET stops all event, candidate and result operations while retaining a new-conversation entry`, async () => {
  const hidden = { run_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", session_id: run.session_id, goal: "撤权后保留的原始目标",
   status: "hidden", history_hidden: true, hidden_reason: "source_unavailable", hidden_message: "原回答所依据的资料已不可读，保留你的原话。",
   recorded_at: "2026-10-17T12:34:56.123456+00:00", created_at: null, result: null, versions: {},
   product_id: null, project_id: null, proposal_id: null, session_proposal_id: null,
   conversation: { previous_run_id: null, next_run_id: null, links_unavailable: true }, error_code: null,
   reconciliation: null, process: null, reverted: null, reverted_at: null, reverted_by: null, revert_receipt_id: null, cancel_epoch: null };
  const calls = [], api = async (path, body) => { calls.push({ path, body }); assert.equal(path, `${root}/${hidden.run_id}`); return hidden; };
  const component = session({ ...props, api, onCreated() {} }, Component);
  elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(hidden.run_id, hidden.session_id);
  await tick(); const tree = component.render();
  assert.deepEqual(calls, [{ path: `${root}/${hidden.run_id}`, body: undefined }]);
  assert.ok(elements(tree, e => e.props?.children === hidden.goal).length);
  assert.ok(elements(tree, e => e.props?.children === hidden.hidden_message).length);
  assert.ok(elements(tree, e => e.type === "time" && e.props.dateTime === hidden.recorded_at).length);
  assert.equal(elements(tree, e => ["RunContinuation", "RunCandidates", "RunFeedback", "RunProcess", "RunReconciliation", "WorkProductActions", "RunSourceBindings", "PaiRunRecord"].includes(e.type?.name)).length, 0);
  assert.equal(typeof elements(tree, e => e.type === PaiScope)[0].props.onNewConversation, "function");
 });
}

test("project case action delegates to the existing start journal and opens its same-session continuation", async () => {
  const id = n => `${String(n).padStart(8, "0")}-1111-4111-8111-111111111111`, calls = [];
  const projectId = id(1), productId = id(2), parentId = id(3), childId = id(4);
  const parent = { ...run, run_id: parentId, project_id: projectId, product_id: productId, status: "completed", result: { summary: "已整理案例", result: { assistant: { task_result: { version: 1, format: "cases", rows: [] }, sources: [] } } } };
  const child = { ...parent, run_id: childId, continued_from_id: parentId, result: { summary: "正在准备复验请求" } };
  const api = async (path, body) => {
    calls.push({ path, body: structuredClone(body) });
    if (body) return { run_id: childId, continued_from_id: parentId };
    if (path.endsWith("/events?after=0&page_size=200")) return { items: [], next_cursor: 0 };
    return path.includes(childId) ? child : parent;
  };
  const component = session({ ...props, projectId, productId, api });
  elements(component.render(), node => node.type === SessionHistory)[0].props.onSelectRun(parentId, parent.session_id); await tick();
  const action = elements(component.render(), node => node.type?.name === "VerificationPreparationAction")[0]; assert.ok(action);
  const intent = { path: "v1/agent-runs", body: { goal: "准备复验请求", idempotency_key: "original-verification-key", continue_from_run_id: parentId, sources: [], verification_action: { selection: { id: id(5), revision: 1, product_id: productId, project_id: projectId, engineering_configuration: { id: id(6), revision: 2 }, manufacturing_configuration: { id: id(7), revision: 3 } }, citation_ids: [id(8)] } } };
  action.props.onStart(intent); await tick();
  const writes = calls.filter(call => call.body !== undefined); assert.equal(writes.length, 1); assert.deepEqual(writes[0], intent);
  const history = elements(component.render(), node => node.type === SessionHistory)[0];
  assert.equal(history.props.currentSessionId, parent.session_id); assert.equal(history.props.currentRunId, childId);
});

test("公司引用只展示服务器来源且渲染时不读原文，历史更新有明确提示", () => {
  const original = globalThis.fetch;
  globalThis.fetch = () => { throw Error("Rendering a citation cannot fetch"); };
  try {
    const html = renderToStaticMarkup(React.createElement(AnswerSources, { answer: {
      lookup: "cited", notice: "资料已更新，请核对当前事实。", sources: [{
        citation_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", title: "<script>标题</script>",
        quote: "<img src=x onerror=alert(1)>", source_revision: 2, currentness: "updated",
        locator: { line_start: 3 }, url: "https://untrusted.invalid/raw",
      }, { citation_id: "forged", title: "不应显示", quote: "伪造行", source_revision: 1 }],
      unknowns: ["复验结果待确认"],
    } }));
    assert.match(html, /来源 · 1/); assert.match(html, /v2 · 第 3 行 · 资料已更新/);
    assert.match(html, /&lt;script&gt;/); assert.match(html, /&lt;img/);
    assert.doesNotMatch(html, /<script>|<img |untrusted.invalid|不应显示/);
    assert.match(html, /复验结果待确认/);
    assert.equal(renderToStaticMarkup(React.createElement(AnswerSources, { answer: { lookup: "not_run" } })), "");
    assert.match(renderToStaticMarkup(React.createElement(AnswerSources, { answer: { lookup: "no_match", notice: "在当前品类中没有找到相关记录" } })), /在当前品类中没有找到相关记录/);
  } finally { globalThis.fetch = original; }
});

test("更新后的引用仅在服务器明确核对原正文仍可读时提供原固定片段入口", () => {
  const source = { citation_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", title: "原知识", quote: "原逐字引用", source_revision: 1, currentness: "updated", url: "/api/v1/personal/agent-runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/assistant-sources/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" };
  const original = globalThis.fetch; globalThis.fetch = () => { throw Error("render cannot read a source"); };
  try {
    const html = fixed => renderToStaticMarkup(React.createElement(AnswerSources, { answer: { lookup: "cited", sources: [{ ...source, fixed_body_available: fixed }] } }));
    assert.match(html(true), /资料已更新/); assert.match(html(true), /查看原固定片段/);
    for (const value of [undefined, false, "true", 1]) assert.doesNotMatch(html(value), /查看原固定片段|查看资料段落/);
    const external = renderToStaticMarkup(React.createElement(AnswerSources, { answer: { lookup: "cited", sources: [{ ...source, fixed_body_available: true, url: "https://untrusted.invalid/raw" }] } }));
    assert.doesNotMatch(external, /查看原固定片段|untrusted.invalid/);
  } finally { globalThis.fetch = original; }
});

test("固定资料差异表保留两侧原文、表格定位、公式与未知影响，渲染时不读取原件", () => {
  const original = globalThis.fetch; globalThis.fetch = () => { throw Error("render must not fetch"); };
  const left = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", right = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
  const data = { version: 1, format: "comparison", complete: false, citation_ids: [left, right], unmatched: [{ citation_id: right, sheet: "规格", reason: "ambiguous_row_keys", count: 2 }], stats: { changes: 2, unmatched_sections: 2, unaligned_changes: 0 }, alignment_basis: [{ sheet: "规格", key_header: "参数" }], rows: [{
    change_id: "a".repeat(64), kind: "modified", aligned: true, label: "压力条件",
    old: { citation_id: left, quote: "10 bar", value_kind: "text", locator: { native: ['cell:["规格","B2"]'] } },
    new: { citation_id: right, quote: "=A1+A2", value_kind: "formula", locator: { native: ['cell:["规格","C3"]'] } },
    impact: null, questions: ["<script>核对工况</script>"],
  }] };
  try {
    const html = renderToStaticMarkup(React.createElement(AnswerComparison, { value: data }));
    assert.match(html, /差异表，可横向滚动/); assert.match(html, /10 bar/); assert.match(html, /=A1\+A2/);
    assert.match(html, /公式原文（未计算）/); assert.match(html, /待确认/); assert.match(html, /不能视为无变化/);
    assert.match(html, /新版 · 规格：作为行标识的首列有空值或重复/);
    assert.match(html, /规格.*B2/); assert.match(html, /规格.*C3/); assert.doesNotMatch(html, /<script>/);
    assert.match(renderToStaticMarkup(React.createElement(AnswerComparison, { value: { ...data, complete: true } })), /暂不可核对/);
  } finally { globalThis.fetch = original; }
});

test("比较来源续读保留服务器签发的差异定位，不接受额外查询字段", async () => {
  const original = globalThis.fetch, calls = [];
  const url = "/api/v1/personal/agent-runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/assistant-sources/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb?change_id=" + "a".repeat(64);
  try {
    globalThis.fetch = async path => { calls.push(path); return Response.json({ text: "固定差异段落", next_cursor: null }); };
    const component = session({ url, onUnavailable() {} }, SourceSnippet); component.render(); component.mountEffects();
    await button(component.render(), "查看资料段落").props.onClick();
    const query = new URL(calls[0], "http://localhost").searchParams;
    assert.equal(query.get("change_id"), "a".repeat(64)); assert.equal(query.get("cursor"), "0"); assert.equal(query.get("page_chars"), "1600");
    const invalid = session({ url: url + "&tenant_id=other", onUnavailable() {} }, SourceSnippet); invalid.render(); invalid.mountEffects();
    await button(invalid.render(), "查看资料段落").props.onClick(); assert.equal(calls.length, 1);
  } finally { globalThis.fetch = original; }
});

test("手动续读引用使用有界同源页，撤权清正文，卸载后的迟到响应不再显示", async () => {
  const original = globalThis.fetch, calls = [];
  const url = "/api/v1/personal/agent-runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/assistant-sources/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
  let unavailable = 0;
  try {
    globalThis.fetch = async (path, init) => {
      calls.push({ path, init });
      return calls.length === 1 ? Response.json({ text: "当前可读正文", next_cursor: 30 }) : new Response("", { status: 403 });
    };
    const component = session({ url, onUnavailable: () => { unavailable++; } }, SourceSnippet);
    component.render(); component.mountEffects();
    assert.equal(calls.length, 0);
    await button(component.render(), "查看资料段落").props.onClick();
    assert.equal(elements(component.render(), e => e.type === "pre")[0].props.children, "当前可读正文");
    await button(component.render(), "继续读取").props.onClick();
    assert.equal(elements(component.render(), e => e.type === "pre").length, 0);
    assert.equal(unavailable, 1);
    assert.equal(calls[1].path, `${url}?cursor=30&page_chars=1600`);
    assert.equal(calls[0].init.credentials, "same-origin"); assert.equal(calls[0].init.cache, "no-store");
    let changed = 0;
    globalThis.fetch = async () => Response.json({ code: "SOURCE_STALE" }, { status: 409 });
    const updated = session({ url, onUnavailable: () => { unavailable++; }, onChanged: () => { changed++; } }, SourceSnippet);
    updated.render(); updated.mountEffects();
    await button(updated.render(), "查看资料段落").props.onClick();
    assert.equal(changed, 1); assert.equal(unavailable, 1);
    let finish;
    globalThis.fetch = () => new Promise(resolve => { finish = resolve; });
    const late = session({ url, onUnavailable: () => { unavailable++; } }, SourceSnippet);
    late.render(); const cleanups = late.mountEffects();
    const pending = button(late.render(), "查看资料段落").props.onClick();
    cleanups.forEach(cleanup => cleanup?.());
    finish(Response.json({ text: "不再显示的旧正文", next_cursor: null })); await pending;
    assert.equal(elements(late.render(), e => e.type === "pre").length, 0);
    assert.equal(unavailable, 1);
  } finally { globalThis.fetch = original; }
});

test("小Pai初次呈现不调用API，实际技能记录才生成chips", () => {
  const api = () => { throw Error("Rendering cannot fetch or execute"); };
  const html = renderToStaticMarkup(React.createElement(Xiaopai, { ...props, api }));
  for (const text of ["真实品类", "新对话", "会话信息", "确认与签批规则"]) assert.ok(html.includes(text), text);
  assert.ok(!html.includes("public_research"));
  for (const Component of [Xiaopai, PersonalXiaopai]) {
    const chat = session({ ...props, api, onCreated() {} }, Component);
    const form = elements(chat.render(), e => e.type === "form" && e.props.onSubmit).at(-1);
    assert.ok(form);
    assert.equal(elements(form, e => e.type === SkillPicker || e.props?.["aria-label"] === "查看携带上下文").length, 0);
    assert.ok(elements(chat.render(), e => e.type === PaiScope)[0].props.children);
  }
  const skills = loadedSkillFacts([{ event: { type: "model_started", key: "not-loaded" } },
    { event: { type: "skill_loaded", key: "public_research", version: "v1" } },
    { event: { type: "skill_loaded", key: "public_research", version: "v1" } }]);
  assert.deepEqual(skills, [{ key: "public_research", version: "v1" }]);
  const scope = renderToStaticMarkup(React.createElement(PaiScope, { scope: "真实范围", skills, hasRun: true }));
  assert.match(scope, /公开研究/); assert.doesNotMatch(scope, /公开研究 · v1/); assert.ok(!scope.includes("not-loaded"));
});

test("转后台只收起同一运行，从历史返回只读原记录", async () => {
  const calls = []; let closed = 0;
  const component = session({ ...props, onBackground() { closed++; }, api: async (path, body) => {
    calls.push({ path, body }); assert.equal(body, undefined);
    if (path.includes("?page_size")) return { items: [{ ...run, created_at: "2026-10-17T00:00:00Z" }], next_cursor: null };
    if (path.includes("/events")) return { items: [{ sequence: 1, event: { type: "skill_loaded", key: "public_research", version: "v1" } }], next_cursor: 1 };
    return run;
  } });
  const open = () => elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(run.run_id, run.session_id);
  open(); await tick();
  const before = calls.length;
  const scope = elements(component.render(), e => e.type === PaiScope)[0].props;
  assert.equal(scope.scope, "真实品类 · 运行绑定型号"); assert.equal(scope.skills[0].key, "public_research");
  scope.onBackground(); await tick(); assert.equal(closed, 1); assert.equal(calls.length, before);
  assert.equal(typeof elements(component.render(), e => e.type === PaiScope)[0].props.onBackground, "function"); // Rail closure preserves the mounted thread and confirmation state.
  open(); await tick();
  assert.ok(calls.slice(before).every(call => call.path.includes("/server-run")));
  assert.equal(calls.some(call => call.body), false);
});

test("会话入口携带真实范围，失败刷新清除旧正文和技能，携带区保留来源语义", async () => {
  let fail = false;
  const component = session({ ...props, proposalId: "proposal", api: async path => {
    if (fail) throw Error("权限已变化");
    if (path.includes("/events")) return { items: [{ sequence: 1, event: { type: "skill_loaded", key: "public_research", version: "v1" } }], next_cursor: 1 };
    return { ...run, proposal_id: "proposal", result: { summary: "私有正文" } };
  } });
  const history = elements(component.render(), e => e.type === SessionHistory)[0];
  assert.deepEqual(history.props.scope, { categoryId: "category", proposalId: "proposal" });
  history.props.onSelectRun(run.run_id, run.session_id); await tick();
  assert.ok(elements(component.render(), e => e.props?.children === "私有正文").length);
  fail = true; await click(component, "核对当前状态");
  assert.equal(elements(component.render(), e => e.props?.children === "私有正文").length, 0);
  assert.deepEqual(elements(component.render(), e => e.type === PaiScope)[0].props.skills, []);
  assert.ok(button(component.render(), "核对所选运行"));
  assert.ok(!/T[012]|token/.test(renderToStaticMarkup(React.createElement(PaiPolicy))));
});

test("立项书页恢复同一绑定链的空立项书祖先并拒绝其他运行", async () => {
  const component = session({ ...props, proposalId: "proposal", api: async path => {
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    if (path.includes("other-run")) return { ...run, run_id: "other-run", session_proposal_id: null, result: { summary: "不应显示" } };
    return { ...run, session_proposal_id: "proposal", result: { summary: "绑定前的真实正文" } };
  } });
  const select = id => elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(id, run.session_id);
  select(run.run_id); await tick();
  assert.ok(elements(component.render(), e => e.props?.children === "绑定前的真实正文").length);
  select("other-run"); await tick();
  assert.equal(elements(component.render(), e => e.props?.children === "不应显示").length, 0);
  assert.ok(elements(component.render(), e => e.props?.children === "运行不属于当前立项书，请刷新本立项书的运行历史。").length);
});

test("会话与Run不匹配拒绝结果，身份和API切换同步清除原线程", async () => {
  const api = async path => path.includes("/events") ? { items: [], next_cursor: 0 } : { ...run, result: { summary: "原私有结果" } };
  const component = session({ ...props, api });
  const select = () => elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(run.run_id, run.session_id);
  select(); await tick();
  assert.ok(elements(component.render(), e => e.props?.children === "原私有结果").length);
  assert.equal(elements(component.render({ principalId: "different" }), e => e.props?.children === "原私有结果").length, 0);
  elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(run.run_id, "wrong-session"); await tick();
  assert.equal(elements(component.render(), e => e.props?.children === "原私有结果").length, 0);
  const changed = component.render({ api: async () => { throw Error("new API"); } });
  assert.equal(changed, null);
});

test("展开与缩回工作区保留同一小Pai组件、范围、运行和挂载key", () => {
  const component = session({ open: true, onClose() {}, categoryId: "category", categoryName: "当前品类",
    paiContext: { categoryId: "category", productId: "product", sources: [] }, focusRun: { categoryId: "category", runId: "same-run" },
    session: { name: "实际用户", principal_id: "person" }, onCreated() {},
  }, PaiRail);
  const before = elements(component.render(), element => element.type === Xiaopai)[0];
  elements(component.render(), element => element.props?.["aria-label"] === "展开小Pai 对话工作区")[0].props.onClick();
  assert.equal(component.render().props["aria-label"], "小Pai 对话工作区");
  const expanded = elements(component.render(), element => element.type === Xiaopai)[0];
  assert.equal(expanded.type, before.type); assert.equal(expanded.key, before.key);
  assert.equal(expanded.props.initialRunId, "same-run"); assert.equal(expanded.props.categoryId, before.props.categoryId);
  elements(component.render(), element => element.props?.["aria-label"] === "缩回小Pai 工作栏")[0].props.onClick();
  assert.equal(component.render().props["aria-label"], "小Pai 工作栏");
  assert.equal(elements(component.render(), element => element.type === Xiaopai)[0].key, before.key);
});

test("明确续接仍打开同Session的具体Run，更新会话列表不会清除已读child结果", async () => {
  const calls = []; let child = false;
  const component = session({ ...props, api: async (path, body) => {
    calls.push({ path, body });
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    return { ...run, run_id: child ? "child-run" : run.run_id, result: { summary: child ? "续接实际结果" : "原结果" } };
  } });
  elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(run.run_id, run.session_id); await tick();
  const before = elements(component.render(), e => e.type === SessionHistory)[0].props.refreshVersion;
  child = true;
  await elements(component.render(), e => e.type === RunContinuation)[0].props.onOpen("child-run");
  const tree = component.render(), history = elements(tree, e => e.type === SessionHistory)[0];
  assert.equal(history.props.currentSessionId, run.session_id); assert.equal(history.props.currentRunId, "child-run");
  assert.equal(history.props.refreshVersion, before + 1);
  const transcript = elements(tree, e => e.type?.name === "ConversationHistory")[0];
  const previousMaterials = transcript.props.renderMaterials(run);
  const previousCandidate = elements(previousMaterials, e => e.type?.name === "RunCandidates")[0];
  assert.equal(previousCandidate.props.runId, run.run_id);
  assert.equal(previousCandidate.props.categoryId, props.categoryId);
  assert.equal(previousCandidate.props.principalId, props.principalId);
  assert.equal(typeof previousCandidate.props.onEditMaterial, "function");
  assert.ok(elements(tree, e => e.props?.children === "续接实际结果").length);
  assert.ok(calls.every(call => call.body === undefined));
});

test("搜索或切换清理线程后，旧Run迟到详情不能恢复结果、候选或技能", async () => {
  let resolveOld;
  const component = session({ ...props, api: async () => new Promise(resolve => { resolveOld = resolve; }) });
  const history = elements(component.render(), e => e.type === SessionHistory)[0].props;
  history.onSelectRun(run.run_id, run.session_id); await tick(); history.onClearSelection();
  resolveOld({ ...run, result: { summary: "迟到的私有结果" } }); await tick();
  const tree = component.render(); assert.equal(elements(tree, e => e.props?.children === "迟到的私有结果").length, 0);
  assert.equal(elements(tree, e => e.type === RunContinuation).length, 0);
  assert.deepEqual(elements(tree, e => e.type === PaiScope)[0].props.skills, []);
});

function selectFixedSource(component, id = "11111111-1111-4111-8111-111111111111", revision = 3) {
  const picker = elements(component.render(), element => element.type === SourcePicker)[0];
  picker.props.onChange({ scope: sourcePickerScope(picker.props.scope), items: [{ artifact_id: id, expected_revision: revision, title: "固定来源名称" }] });
}
function submitNewWork(component) {
  elements(component.render(), e => e.type === "textarea")[0].props.onChange({ target: { value: "核对固定来源与版本" } });
  elements(component.render(), e => e.type === "form")[0].props.onSubmit({ preventDefault() {} });
}

test("new Run submits exactly pinned Artifact versions; next prop revision cannot silently update them", async () => {
  const calls = [], artifactId = "11111111-1111-4111-8111-111111111111";
  const component = session({ ...props, sources: [{ id: artifactId, title: "旧props来源", revision: 3, status: "active" }], api: async (path, body) => {
    calls.push({ path, body: structuredClone(body) });
    if (body) return { run_id: run.run_id };
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    return run;
  } });
  selectFixedSource(component, artifactId, 3);
  component.render({ sources: [{ id: artifactId, title: "后续Current", revision: 9, status: "active" }] });
  submitNewWork(component); await tick();
  assert.equal(calls[0].path, "v1/agent-runs"); assert.deepEqual(calls[0].body.sources, [{ artifact_id: artifactId, expected_revision: 3 }]);
  assert.equal(calls[0].body.product_id, null); assert.equal("title" in calls[0].body.sources[0], false);
  const actual = elements(component.render(), e => e.type === RunSourceBindings)[0].props;
  assert.equal(actual.runId, run.run_id); assert.equal(actual.sessionId, run.session_id); assert.equal(actual.scope.productId, run.product_id);
});

test("definite 409 start rejection clears pinned sources and catalog, while 503 retains exact original request", async () => {
  for (const status of [409, 503]) {
    const calls = []; const component = session({ ...props, api: async (path, body) => { calls.push({ path, body: structuredClone(body) }); throw Object.assign(Error("来源暂不可用"), { status }); } });
    selectFixedSource(component);
    const beforeKey = elements(component.render(), e => e.type === SourcePicker)[0].key;
    submitNewWork(component); await tick();
    const tree = component.render(), picker = elements(tree, e => e.type === SourcePicker)[0];
    if (status === 409) {
      assert.equal(picker.props.value, null); assert.notEqual(picker.key, beforeKey);
      assert.equal(button(tree, "再试一次"), undefined);
      assert.ok(elements(tree, e => typeof e.props?.children === "string" && e.props.children.includes("重新核对范围并选择固定来源")).length);
    } else {
      assert.equal(picker.props.value.items[0].expected_revision, 3); assert.equal(picker.key, beforeKey);
      assert.ok(elements(tree, e => Array.isArray(e.props?.children) && e.props.children.includes("这次提问带了")).length);
      await click(component, "再试一次"); assert.equal(calls.length, 2); assert.deepEqual(calls[0], calls[1]);
    }
  }
});

test("restored unknown start shows original fixed product and sources without posting or borrowing the composer selection", async () => {
  const originalStorage = globalThis.localStorage;
  const product = "22222222-2222-4222-8222-222222222222", artifact = "11111111-1111-4111-8111-111111111111";
  const original = { path: "v1/agent-runs", body: { goal: "原型号的未明受理请求", idempotency_key: "original-fixed-request-key", product_id: product, sources: [{ artifact_id: artifact, expected_revision: 2 }] } };
  globalThis.localStorage = { getItem: () => JSON.stringify(original) };
  let calls = 0;
  try {
    const component = session({ ...props, productId: "33333333-3333-4333-8333-333333333333", api: async () => { calls++; throw Error("No automatic POST or GET"); } });
    component.render(); const cleanups = component.mountEffects(); await tick();
    const html = renderToStaticMarkup(React.createElement("div", {}, component.render().props.children));
    assert.ok(html.includes(product)); assert.ok(html.includes(artifact)); assert.match(html, /版本 2/);
    assert.match(html, /这次提问带了1 份资料/); assert.match(html, /不是当前输入框的选择/);
    assert.equal(elements(component.render(), e => e.type === SourcePicker)[0].props.value, null); assert.equal(calls, 0);
    cleanups.forEach(cleanup => cleanup?.());
  } finally { globalThis.localStorage = originalStorage; }
});

test("accepted new Run followed by GET403 keeps acceptance truthful and never exposes or resends the old request", async () => {
  const calls = [];
  const component = session({ ...props, api: async (path, body) => {
    calls.push({ path, body });
    if (body) return { run_id: run.run_id };
    throw Object.assign(Error("当前结果已不可读"), { status: 403 });
  } });
  selectFixedSource(component); submitNewWork(component); await tick();
  const tree = component.render();
  assert.equal(calls.filter(call => call.body).length, 1); assert.equal(button(tree, "再试一次"), undefined);
  assert.ok(elements(tree, e => e.props?.children === "新工作已保存，实际运行资料暂不可读；不会重新提交原委派。").length);
  assert.equal(elements(tree, e => typeof e.props?.children === "string" && e.props.children.includes("原新工作请求已被明确拒绝")).length, 0);
  assert.equal(elements(tree, e => e.type === SourcePicker)[0].props.value, null);
  assert.equal(elements(tree, e => e.type === RunSourceBindings).length, 0);
});

test("file upload stays scoped to the new-work composer and does not add files to Run start or continuation payloads", async () => {
  const calls = [], component = session({ ...props, proposalId: "proposal", api: async (path, body) => {
    calls.push({ path, body }); if (body) return { run_id: run.run_id };
    if (path.includes("/events")) return { items: [], next_cursor: 0 }; return { ...run, proposal_id: "proposal" };
  } });
  const uploader = elements(component.render(), e => e.type === FileUpload)[0].props;
  assert.deepEqual(uploader.scope, { principalId: props.principalId, categoryId: props.categoryId, productId: null, proposalId: "proposal" });
  assert.equal(uploader.onPendingChange, undefined); assert.equal(uploader.disabled, false);
  submitNewWork(component); await tick(); assert.deepEqual(calls[0].body.sources, []); assert.equal("content_base64" in calls[0].body, false);
  const continuation = elements(component.render(), e => e.type === RunContinuation)[0]; assert.equal(continuation.props.files, undefined);
});

test("manual methods stay pinned across an unknown start and exact original retry", async () => {
  const calls = [], component = session({ ...props, api: async (path, body) => {
    calls.push({ path, body: structuredClone(body) }); throw Object.assign(Error("回传丢失"), { status: 503 });
  } });
  const chosen = [{ key: "gap_check", version: "0.2.0-draft", digest: "a".repeat(64) }];
  elements(component.render(), e => e.type === SkillPicker)[0].props.onChange(chosen);
  submitNewWork(component); await tick();
  assert.deepEqual(calls[0].body.requested_skills, chosen);
  assert.equal(elements(component.render(), e => e.type === SkillPicker)[0].props.disabled, true);
  await click(component, "再试一次");
  assert.deepEqual(calls[1], calls[0]);
});

test("unified rail auto-carries current page context, opens any historical conversation seamlessly, and resets on identity change", () => {
  const pageContext = { categoryId: "category", categoryName: "品类", productId: "product", projectId: "project", projectName: "真实项目", sources: [] };
  const component = session({ open: true, onClose() {}, categoryName: "", paiContext: null, pageContext, focusRun: null,
    session: { name: "本人", principal_id: "person" }, onCreated() {} }, PaiRail);
  const bound = elements(component.render(), e => e.type === Xiaopai)[0];
  assert.equal(bound.props.projectId, pageContext.projectId); assert.equal(bound.props.productId, pageContext.productId);
  assert.equal(bound.props.categoryId, pageContext.categoryId); assert.equal(bound.props.unifiedHistory, true);
  // Clearing the auto-carried page context returns seamlessly to general chat without a modal picker.
  bound.props.contextControl.props.onClick();
  const personal = elements(component.render(), e => e.type === PersonalXiaopai)[0];
  assert.equal(personal.props.unifiedHistory, true);
  // Picking any scoped conversation from the unified history opens it right in place.
  personal.props.onSelectConversation({
    session_id: "s-1", revision: 1, created_at: "2026-12-04T00:00:00Z", run_count: 1,
    scope: { category_id: "category", product_id: "product", proposal_id: null, project_id: "project" },
    context_label: "真实项目",
    latest_run: { run_id: "run-9", goal: "查进度", status: "completed", error_code: null, created_at: "2026-12-04T00:00:00Z", continued_from_id: null, reverted: false },
    matched_run: null,
    presentation: { id: null, revision: 0, title: null, pinned: false, archived: false, created_at: null },
  });
  const reopened = elements(component.render(), e => e.type === Xiaopai)[0];
  assert.equal(reopened.props.initialRunId, "run-9"); assert.equal(reopened.props.categoryId, "category");
  // Switching principal drops prior selection cleanly.
  component.render({ session: { name: "另一人", principal_id: "peer" }, pageContext: null });
  assert.equal(elements(component.render(), e => e.type === Xiaopai).length, 0);
  assert.equal(elements(component.render(), e => e.type === PersonalXiaopai).length, 1);
});

test("material editor survives folding and continuation; denied reads clear it and fresh authorized reads recover", async () => {
 const {RunCandidates}=load(path.join(directory,"run-candidates.tsx"));
 const {PaiMaterialWorkspace}=load(path.join(directory,"material-workspace.tsx"));
 let denied=false;
 const component=session({...props,api:async(path,body)=>{
  if(body)return {run_id:run.run_id};
  if(denied)throw Object.assign(Error("权限已撤回"),{status:403});
  if(path.includes("/events"))return {items:[],next_cursor:0};return run;
 }});
 submitNewWork(component);await tick();
 const draft={event_id:"candidate-event",state:"pending",command:{operation:"category.knowledge.add",payload:{kind:"voice"}}};
 elements(component.render(),e=>e.type===RunCandidates)[0].props.onEditMaterial(draft);
 let editor=elements(component.render(),e=>e.type===PaiMaterialWorkspace)[0];assert.equal(editor.props.open,true);
 assert.equal(component.render().props["data-mobile-view"],"editor");
 editor.props.onMobileChat();assert.equal(component.render().props["data-mobile-view"],"chat");assert.equal(elements(component.render(),e=>e.type===PaiMaterialWorkspace)[0].props.open,true);
 elements(component.render(),e=>e.type?.name==="PaiMobileWorkspaceSwitch"&&e.props.view==="editor")[0].props.onClick();assert.equal(component.render().props["data-mobile-view"],"editor");
 editor.props.onContextChange(draft.event_id,{kind:"voice",title:"未保存声音",draft:{label:"人工输入"}});
 editor.props.onClose();editor=elements(component.render(),e=>e.type===PaiMaterialWorkspace)[0];assert.equal(editor.props.open,false);assert.equal(editor.key,draft.event_id);
 elements(component.render(),e=>e.type===RunCandidates)[0].props.onEditMaterial(draft);
 editor=elements(component.render(),e=>e.type===PaiMaterialWorkspace)[0];assert.equal(editor.props.open,true);
 let continuation=elements(component.render(),e=>e.type===RunContinuation)[0];assert.match(continuation.props.contextText,/人工输入/);
 await continuation.props.onOpen(run.run_id);assert.equal(elements(component.render(),e=>e.type===PaiMaterialWorkspace)[0].key,draft.event_id);
 denied=true;await click(component,"核对当前状态");assert.equal(elements(component.render(),e=>e.type===PaiMaterialWorkspace).length,0);
 denied=false;submitNewWork(component);await tick();
 elements(component.render(),e=>e.type===RunCandidates)[0].props.onEditMaterial(draft);
 assert.equal(elements(component.render(),e=>e.type===PaiMaterialWorkspace).length,1);
 continuation=elements(component.render(),e=>e.type===RunContinuation)[0];assert.doesNotMatch(continuation.props.contextText,/人工输入/);
});


test("实际回复与失败保持真实，消息和材料使用同一简洁对话表面", () => {
  const response = renderToStaticMarkup(React.createElement(PaiMessage, { from: "pai" }, React.createElement(PaiResponse, { run: { ...run, status: "completed", result: { summary: "已整理实际资料" } } })));
  assert.match(response, /已整理实际资料/);
  assert.ok(!response.includes("执行完成"));
  const failure = renderToStaticMarkup(React.createElement(PaiResponse, { run: { ...run, status: "failed", error_code: "INTERNAL_ERROR" } }));
  assert.match(failure, /没能完成回复/);
  assert.ok(!failure.includes("INTERNAL_ERROR"));
  const user = renderToStaticMarkup(React.createElement(PaiMessage, { from: "user" }, "你好"));
  assert.ok(!user.includes('>你<'));
  let opened = 0;
  const card = PaiDocumentCard({ title: "实际立项书", metadata: "立项书 · 已保存", action: "返回编辑", onOpen: () => opened++ });
  const open = elements(card, item => item.props?.["aria-label"] === "返回编辑：实际立项书")[0];
  assert.ok(open); assert.equal(opened, 0); open.props.onClick(); assert.equal(opened, 1);
});


test("输入区停止只取消当前运行，不发送新消息，终态恢复普通输入", async () => {
  const calls = []; let stopped = false;
  const component = session({ ...props, api: async (path, body) => {
    calls.push({path,body});
    if (body) { assert.equal(path, "v1/agent-runs/server-run/cancel"); stopped = true; return {run_id:run.run_id}; }
    if (path.includes("/events")) return {items:[],next_cursor:0};
    return {...run,status:stopped ? "cancelled" : "running"};
  }});
  elements(component.render(),e=>e.type===SessionHistory)[0].props.onSelectRun(run.run_id,run.session_id); await tick();
  assert.equal(button(component.render(), "停止后续执行"), undefined);
  const continuation = elements(component.render(),e=>e.type===RunContinuation)[0];
  continuation.props.onStop(); continuation.props.onStop(); await tick();
  assert.equal(calls.filter(call=>call.body).length,1);
  assert.deepEqual(calls.find(call=>call.body).body,{});
  assert.equal(elements(component.render(),e=>e.type===RunContinuation)[0].props.onStop,undefined);
  assert.equal(elements(component.render(),e=>e.type===PaiScope)[0].props.onBackground,undefined);
});


test("ordinary replies show just the answer and keep the server lookup label in the run record", () => {
  const { PaiRunRecord } = load(path.join(directory, "pai-conversation.tsx"));
  const run = { run_id: "greeting", status: "completed", reverted: false, result: { summary: "你好！", result: { assistant: { lookup: "not_run" } } } };
  const html = renderToStaticMarkup(React.createElement(PaiResponse, { run }));
  assert.equal(html.replace(/<[^>]*>/g, ""), "你好！");
  const record = current => renderToStaticMarkup(React.createElement(PaiRunRecord, { run: current, dialog: { current: null }, actionsRef() {} }));
  assert.match(record(run), /<dialog[^>]*>[\s\S]*未查公司资料/);
  assert.doesNotMatch(record({ ...run, status: "partial" }), /未查公司资料/);
  assert.doesNotMatch(record({ ...run, reverted: true }), /未查公司资料/);
  assert.doesNotMatch(record({ ...run, result: {} }), /未查公司资料/);
});


test("关联引用保留版本并只打开服务器当前对象路径，不接受任意链接或混合目标", () => {
  const id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const params = new URLSearchParams({ area: "cockpit", category: id, product: id, project: id, projectView: "issues", panel: "quality", build: id, issue: id });
  const href = `/?${params}`;
  assert.equal(sourceObjectHref(href), href);
  const fieldParams = new URLSearchParams({ area: "cockpit", category: id, product: id, project: id, projectView: "feedback", panel: "field", feedback: id });
  const fieldHref = `/?${fieldParams}`;
  assert.equal(sourceObjectHref(fieldHref), fieldHref);
  assert.equal(sourceObjectHref(fieldHref + "&change=" + id), null);
  assert.equal(sourceObjectHref(fieldHref.replace("&feedback=" + id, "")), null);
  const fieldHtml = renderToStaticMarkup(React.createElement(AnswerSources, { answer: { lookup: "cited", sources: [{ citation_id: id, title: "现场反馈固定v1", source_revision: 1, quote: "客户报告", relation: { type: "field_response" }, object_url: fieldHref, object_label: "查看当前现场反馈" }] } }));
  assert.match(fieldHtml, /此反馈的独立跟进/);
  assert.match(fieldHtml, /查看当前现场反馈/);
  const source = { citation_id: id, title: "固定问题 v2", source_revision: 2, quote: "原登记结论", currentness: "history", relation: { type: "change_issue" }, object_url: href, object_label: "查看当前问题" };
  const html = renderToStaticMarkup(React.createElement(AnswerSources, { answer: { lookup: "cited", sources: [source] } }));
  assert.match(html, /显式关联 · 变更依据中的问题/);
  assert.match(html, /原登记结论/);
  assert.match(html, /历史版本/);
  assert.match(html, /查看当前问题/);
  assert.match(html, /本回答保留引用的版本/);
  for (const invalid of ["javascript:alert(1)", "https://example.com/?" + params, "/?" + params + "&issue=" + id, "/?" + params + "&run=" + id, "/?" + params + "&writer=someone", "/?" + params + "#x", href.replace(id, "-".repeat(36)), href.replace("quality", "unknown"), href.replace("&build=" + id, "")]) {
    assert.equal(sourceObjectHref(invalid), null);
  }
  const malformed = renderToStaticMarkup(React.createElement(AnswerSources, { answer: { lookup: "cited", sources: [{ ...source, relation: { type: "__proto__" }, object_url: "https://example.com", object_label: {} }] } }));
  assert.doesNotMatch(malformed, /<a |显式关联/);
});

test("撤回预览与实际结果分别显示逐项保留原因和记录", () => {
  const { RunWithdrawalResult } = load(path.join(directory, "run-withdrawal-result.tsx"));
  const retained = [{ receipt_id: "protected-receipt", operation: "work.task.create", reason: "任务已经由成员承接。" }];
  const preview = renderToStaticMarkup(React.createElement(RunWithdrawalResult, { preview: true, value: { npi_changes: [], retained_items: retained } }));
  assert.match(preview, /将保留的结果/);
  assert.match(preview, /任务已经由成员承接/);
  assert.doesNotMatch(preview, /已办理/);
  const saved = renderToStaticMarkup(React.createElement(RunWithdrawalResult, { value: { receipt_id: "withdrawal-receipt", npi_changes: [{ kind: "task", id: "original-task", state: "cancelled", revision: 2, receipt_id: "cancellation-receipt" }], retained_items: retained } }));
  for (const label of ["实际撤回结果", "任务已取消", "original-task", "withdrawal-receipt", "cancellation-receipt", "protected-receipt"]) assert.ok(saved.includes(label));
});

test("P282：整次撤回保留的公开网页快照在预览与结果里都显示，预览不说已撤回", () => {
  const { RunWithdrawalResult } = load(path.join(directory, "run-withdrawal-result.tsx"));
  const kept = [{ receipt_id: "snapshot-receipt", snapshot_id: "kept-snapshot", reason_code: "immutable_public_snapshot", reason: "公开网页快照是不可变的公开引用，整次撤回不删除，只撤回本次运行产生的可撤回草稿。" }];
  const preview = renderToStaticMarkup(React.createElement(RunWithdrawalResult, { preview: true, value: { kept_public_snapshots: kept } }));
  assert.match(preview, /将保留的公开网页快照/);
  assert.match(preview, /共 1 份/);
  assert.doesNotMatch(preview, /kept-snapshot/);
  assert.doesNotMatch(preview, /已办理|已一并撤回|撤回记录/);
  const saved = renderToStaticMarkup(React.createElement(RunWithdrawalResult, { value: { receipt_id: "withdrawal-receipt", kept_public_snapshots: kept } }));
  for (const label of ["保留的公开网页快照", "共 1 份", "整次撤回不删除", "撤回记录 withdrawal-receipt"]) assert.ok(saved.includes(label));
  assert.equal(renderToStaticMarkup(React.createElement(RunWithdrawalResult, { value: { receipt_id: "withdrawal-receipt" } })), "");
});


test("撤回后主答复引导核对实际与保留结果，原摘要保持历史", () => {
  const html = renderToStaticMarkup(React.createElement(PaiResponse, { run: { ...run, status: "completed", reverted: true, result: { summary: "原摘要声称全部计划已经生效" } } }));
  assert.match(html, /撤回已办理，实际结果与保留原因见运行记录/);
  assert.doesNotMatch(html, /原摘要声称全部计划已经生效/);
});

test("an incomplete search receipt is displayed once when it is the answer", () => {
  const notice = "一项查询已完成，另一项未能完成。";
  const assistant = { kind: "general", lookup: "incomplete", notice };
  const result = { summary: notice, result: { assistant } };
  const html = renderToStaticMarkup(React.createElement(PaiResponse, { run: { ...run, status: "partial", result } }));
  assert.equal(html.split(notice).length - 1, 1);
});

test("partial searches lead with the verified scope and preserve the full answer and unfinished work", () => {
  const answer = { kind: "general", lookup: "no_match", notice: "在可读公司资料中没有找到记录", sources: [], unknowns: ["负责人", "截止时间"] };
  const result = { summary: "已经逐项核对了资料。", unfinished: ["请指定要查询的项目。", "还需要核对负责人。"], result: { assistant: answer, findings_count: 0 } };
  const render = payload => renderToStaticMarkup(React.createElement(PaiResponse, { run: { ...run, status: "partial", result: payload } }));
  const html = render(result);
  assert.match(html.split("<details")[0], /在可读公司资料中没有找到记录.*请指定要查询的项目。/s);
  assert.doesNotMatch(html.split("<details")[0], /已经逐项|负责人/);
  assert.match(html, /查看完整回复.*已经逐项.*还需要核对负责人.*待确认 · 2 项/s);
  assert.equal(html.split(answer.notice).length, 2);
  const mixed = render({ ...result, result: { ...result.result, document: { title: "初稿" } } });
  assert.match(mixed.split("<details")[0], /已经逐项核对/);
  assert.doesNotMatch(mixed, /查看完整回复/);
});

test("reply Markdown preserves semantic blocks without activating model-provided HTML, links or media", () => {
  const summary = [
    "**已整理两项。**", "", "- 第一个", "- 第二个", "", "```text", "示例", "```", "",
    "[参考](https://example.org/ref) ![示意图](https://example.org/photo.jpg)", "",
    '<img src="remote.png" onerror="example()">',
  ].join("\n");
  const html = renderToStaticMarkup(React.createElement(PaiResponse, { run: { ...run, status: "completed", result: { summary } } }));
  assert.match(html, /<strong>已整理两项。<\/strong>/);
  assert.match(html, /<ul>.*<li>第一个<\/li>.*<li>第二个<\/li>/s);
  assert.match(html, /<pre><code[^>]*>示例/);
  assert.match(html, /参考.*example.org\/ref.*示意图/s);
  assert.doesNotMatch(html, /<(img|a|link)\b|<script\b/i);
});

test("historic context diagnostics are not counted as user tasks", () => {
  const render = unfinished => renderToStaticMarkup(React.createElement(PaiResponse, { run: {
    status: "partial", reverted: false, result: {
      summary: "context_incomplete：本轮所需内容超过预算。", unfinished,
      result: { context_incomplete: true, missing: [{field:"system"}, {field:"tool_definitions"}] },
    },
  } }));
  assert.doesNotMatch(render(["system", "tool_definitions"]), /待完成|context_incomplete|tool_definitions/);
  assert.match(render(["system", "请确认品类名称"]), /待完成 · 1 项/);
  assert.match(render(["system", "请确认品类名称"]), /请确认品类名称/);
});

test("daily reply renders native chunks before completion and discards a withdrawn stream", () => {
  const { DailyReplyStream } = load(path.join(directory, "daily-reply-stream.tsx"));
  const original = globalThis.EventSource;
  const listeners = new Map();
  const connections = [];
  let closed = 0;
  globalThis.EventSource = class {
    constructor(url) { assert.equal(url, "/api/v1/personal/agent-runs/run/stream"); connections.push(this); }
    addEventListener(type, callback) { listeners.set(type, callback); }
    close() { closed++; }
  };
  try {
    const component = session({ runId: "run", categoryId: null }, DailyReplyStream);
    assert.equal(component.render(), null);
    const [unmount] = component.mountEffects();
    const chunk = (id, text) => listeners.get("process")({
      lastEventId: String(id), data: JSON.stringify({ type: "daily_text_delta", text }),
    });
    chunk(1, "2.");
    assert.equal(component.render().props.children, "2.");
    connections.at(-1).onerror();
    assert.equal(component.render(), null);
    connections.at(-1).onopen?.();
    assert.equal(component.render(), null);
    listeners.get("ready")();
    assert.equal(component.render().props.children, "2.");
    chunk(1, "duplicate");
    chunk(2, "54 厘米");
    assert.equal(component.render().props.children, "2.54 厘米");
    listeners.get("process")({ lastEventId: "3", data: '{"type":"model_resent"}' });
    assert.equal(component.render(), null);
    chunk(4, "重新生成的答案");
    assert.equal(component.render().props.children, "重新生成的答案");
    listeners.get("unavailable")();
    assert.equal(component.render(), null);
    assert.equal(closed, 1);
    unmount();
  } finally {
    if (original) globalThis.EventSource = original;
    else delete globalThis.EventSource;
  }
});

test("live reply streams answer_text_delta with dedup, turn reset and clean clear on end or unavailable", () => {
  const { DailyReplyStream, LiveReplyStream } = load(path.join(directory, "daily-reply-stream.tsx"));
  const original = globalThis.EventSource;
  let listeners = new Map();
  const connections = [];
  let closed = 0, seenUrl;
  globalThis.EventSource = class {
    constructor(url) { seenUrl = url; listeners = new Map(); connections.push(this); }
    addEventListener(type, callback) { listeners.set(type, callback); }
    close() { closed++; }
  };
  try {
    const component = session({ runId: "biz-run", categoryId: "cat-1", mode: "live" }, DailyReplyStream);
    assert.equal(component.render(), null);
    const [unmount] = component.mountEffects();
    assert.equal(seenUrl, "/api/v1/categories/cat-1/agent-runs/biz-run/stream");

    const push = (id, event) => listeners.get("process")({
      lastEventId: String(id), data: JSON.stringify(event),
    });
    // Raw text_delta and daily_text_delta are ignored in live mode.
    push(1, { type: "text_delta", text: "raw secret" });
    push(2, { type: "daily_text_delta", text: "daily chunk" });
    assert.equal(component.render(), null);

    // answer_text_delta renders live with muted caption.
    push(3, { type: "answer_text_delta", text: "已完成第一项核对。" });
    let html = renderToStaticMarkup(component.render());
    assert.match(html, /data-live-reply="streaming"/);
    assert.match(html, /已完成第一项核对。/);
    assert.match(html, /生成中，完成后核对引用与结果…/);

    // Reconnect hides draft until a confirmed event arrives and deduplicates <= cursor.
    connections.at(-1).onerror();
    assert.equal(component.render(), null);
    push(3, { type: "answer_text_delta", text: "duplicate" });
    html = renderToStaticMarkup(component.render());
    assert.match(html, /已完成第一项核对。/);
    assert.doesNotMatch(html, /duplicate/);

    push(4, { type: "answer_text_delta", text: "第二项已完成。" });
    html = renderToStaticMarkup(component.render());
    assert.match(html, /已完成第一项核对。第二项已完成。/);
    push(5, { type: "model_resent", isolation: "research" });
    assert.match(renderToStaticMarkup(component.render()), /已完成第一项核对。第二项已完成。/);
    push(6, { type: "model_resent", isolation: "main" });
    assert.equal(component.render(), null);
    push(7, { type: "answer_text_delta", text: "重发后的正文。" });
    assert.match(renderToStaticMarkup(component.render()), /重发后的正文。/);

    // A new model turn resets earlier preamble cleanly.
    push(8, { type: "model_started", turn: 2 });
    assert.equal(component.render(), null);
    push(9, { type: "answer_text_delta", text: "最终答复草稿。" });
    assert.match(renderToStaticMarkup(component.render()), /最终答复草稿。/);

    // On end (even completed), live draft clears and closes so settled PaiResponse has zero duplicate text.
    listeners.get("end")({ data: JSON.stringify({ status: "completed", reverted: false }) });
    assert.equal(component.render(), null);
    assert.equal(closed, 1);
    unmount();

    // LiveReplyStream convenience wrapper defaults to mode="live" and clears on unavailable.
    const wrapper = session({ runId: "personal-run", categoryId: null }, LiveReplyStream);
    const wrappedElement = wrapper.render();
    assert.equal(wrappedElement.type, DailyReplyStream);
    assert.equal(wrappedElement.props.mode, "live");
    assert.equal(wrappedElement.props.categoryId, null);
  } finally {
    if (original) globalThis.EventSource = original;
    else delete globalThis.EventSource;
  }
});

test("a source-blocked category draft opens the current conversation's attachment picker", async () => {
  const blocked = { ...run, status: "partial", result: { summary: "尚未生成可确认的品类草稿",
    result: { category_draft_needs_sources: true } } };
  const writes = [];
  const api = async (path, body) => {
    if (body !== undefined) writes.push(path);
    if (path === `v1/personal/agent-runs/${run.run_id}`) return blocked;
    return { items: [], next_cursor: null };
  };
  const component = session({ ...props, api, onCreated() {} }, PersonalXiaopai);
  elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(run.run_id, run.session_id);
  await settled();
  elements(component.render(), e => e.props?.children === "选择起草所用资料")[0].props.onClick();
  const continuation = elements(component.render(), e => e.type?.name === "RunContinuation")[0];
  const picker = elements(continuation.props.sourceTools, e => e.type?.name === "PersonalAttachments")[0];
  assert.equal(picker.props.open, true);
  assert.equal(continuation.props.run.session_id, run.session_id);
  assert.deepEqual(writes, []);
});

test("Xiaopai and PersonalXiaopai mount live stream for active business runs and daily stream for daily runs", async () => {
  const { DailyReplyStream } = load(path.join(directory, "daily-reply-stream.tsx"));
  for (const [Component, root] of [[Xiaopai, "v1/agent-runs"], [PersonalXiaopai, "v1/personal/agent-runs"]]) {
    const businessRun = { ...run, status: "running", versions: {} };
    const dailyRun = { ...run, run_id: "daily-run", status: "running", versions: { reply_profile: "daily-text/v1" } };
    const completedRun = { ...run, run_id: "done-run", status: "completed", result: { summary: "已核对" }, versions: {} };
    const byId = { [businessRun.run_id]: businessRun, [dailyRun.run_id]: dailyRun, [completedRun.run_id]: completedRun };
    const api = async path => {
      if (path.includes("/events")) return { items: [], next_cursor: 0 };
      const matched = Object.keys(byId).find(id => path === `${root}/${id}`);
      if (matched) return byId[matched];
      return { items: [], next_cursor: null };
    };
    const component = session({ ...props, api, onCreated() {} }, Component);
    elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(businessRun.run_id, businessRun.session_id);
    await settled();
    const liveStreams = elements(component.render(), e => e.type === DailyReplyStream);
    assert.equal(liveStreams.length, 1);
    assert.equal(liveStreams[0].props.mode, "live");

    elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(dailyRun.run_id, dailyRun.session_id);
    await settled();
    const dailyStreams = elements(component.render(), e => e.type === DailyReplyStream);
    assert.equal(dailyStreams.length, 1);
    assert.equal(dailyStreams[0].props.mode, undefined);
    const reconciliation = elements(component.render(), e => e.type?.name === "RunReconciliation")[0];
    assert.notEqual(dailyStreams[0].key, reconciliation.key);

    elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(completedRun.run_id, completedRun.session_id);
    await settled();
    assert.equal(elements(component.render(), e => e.type === DailyReplyStream).length, 0);
  }
});

const { fitsCategoryPage } = load(path.join(directory, "../categories/create/open-conversation.ts"));
const { PaiAnswers } = load(path.join(directory, "run-answers.tsx"));
const categoryOpenKey = "pdos-next:pai-open:person:category:category";
const settled = async () => { for (let index = 0; index < 8; index++) await tick(); };

test("D747: a fresh category panel brings back the conversation this tab had open in the category, and 新对话 forgets it", async () => {
  sessionStorage.setItem(categoryOpenKey, JSON.stringify({ runId: run.run_id, sessionId: run.session_id }));
  const writes = [];
  const opened = { ...run, status: "completed", result: { summary: "已核对" }, conversation: { previous_run_id: null, next_run_id: null } };
  const api = async (path, body) => {
    if (body) { writes.push(path); return {}; }
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    if (path === `v1/agent-runs/${run.run_id}`) return opened;
    return { items: [], next_cursor: null };
  };
  const component = session({ ...props, projectId: "project-a", api });
  component.render(); component.mountEffects(); await settled();
  assert.equal(elements(component.render(), e => e.type === RunContinuation)[0]?.props.run.run_id, run.run_id);
  assert.deepEqual(writes, [], "reopening never starts or writes anything");
  elements(component.render(), e => e.type === PaiScope)[0].props.onNewConversation(); await tick();
  assert.equal(elements(component.render(), e => e.type === RunContinuation).length, 0);
  assert.equal(sessionStorage.getItem(categoryOpenKey), null);
});

test("D747: a remembered category conversation of another project or proposal stays stored but does not open on this page", async () => {
  sessionStorage.setItem(categoryOpenKey, JSON.stringify({ runId: run.run_id, sessionId: run.session_id }));
  const reads = [];
  const api = async path => { reads.push(path); return { ...run, project_id: "project-b", status: "completed" }; };
  const component = session({ ...props, projectId: "project-a", api });
  component.render(); component.mountEffects(); await settled();
  assert.equal(elements(component.render(), e => e.type === RunContinuation).length, 0);
  assert.deepEqual(reads, [`v1/agent-runs/${run.run_id}`]);
  assert.ok(sessionStorage.getItem(categoryOpenKey), "back on project B's page it can still come back");
  assert.equal(fitsCategoryPage({ project_id: null }, { projectId: "project-a" }), true);
  assert.equal(fitsCategoryPage({ project_id: "project-b" }, {}), true, "the category's own pages show any of its conversations");
  assert.equal(fitsCategoryPage({ proposal_id: null, session_proposal_id: null }, { proposalId: "proposal-a" }), false);
  assert.equal(fitsCategoryPage({ proposal_id: null, session_proposal_id: "proposal-a" }, { proposalId: "proposal-a" }), true);
});

test("D747: a stored category conversation the server no longer returns is forgotten without an error", async () => {
  sessionStorage.setItem(categoryOpenKey, JSON.stringify({ runId: run.run_id, sessionId: run.session_id }));
  const api = async () => { throw Object.assign(new Error("not found"), { status: 404 }); };
  const component = session({ ...props, api });
  component.render(); component.mountEffects(); await settled();
  assert.equal(elements(component.render(), e => e.props?.role === "alert").length, 0);
  assert.equal(sessionStorage.getItem(categoryOpenKey), null);
});

test("D648: the answers the person gave stay in the thread as their own message, with the question each answers", async () => {
  const answers = [{ question_sequence: 4, answered_at: "2026-11-24T08:00:00+00:00", items: [
    { question_id: "users", question: "主要给谁用？", answer: "户外骑行爱好者" },
    { question_id: "price", question: "目标价位？", answer: "两百元以内" }] }];
  const html = renderToStaticMarkup(React.createElement(PaiAnswers, { answers }));
  for (const text of ["主要给谁用？", "户外骑行爱好者", "目标价位？", "两百元以内", "答复小Pai 的提问"]) assert.ok(html.includes(text), text);
  assert.equal(renderToStaticMarkup(React.createElement(PaiAnswers, { answers: null })), "");
  const api = async path => path.includes("/events") ? { items: [], next_cursor: 0 } : { ...run, status: "completed", answers };
  const component = session({ ...props, api });
  elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(run.run_id, run.session_id); await settled();
  assert.deepEqual(elements(component.render(), e => e.type === PaiAnswers)[0]?.props.answers, answers);
});

test("same-session continuation and D747 restore keep category Xiaopai out of welcome screen", async () => {
  const second = "server-run-2";
  const welcomeOf = tree => elements(tree, e => e.type?.name === "PaiWelcome");
  let releaseSecond;
  const api = async path => {
    if (path === `v1/agent-runs/${second}`) return new Promise(resolve => { releaseSecond = resolve; });
    if (path.includes("/events")) return { items: [], next_cursor: 0 };
    return { ...run, status: "completed" };
  };
  const component = session({ ...props, api });
  elements(component.render(), e => e.type === SessionHistory)[0].props.onSelectRun(run.run_id, run.session_id);
  await settled();
  const continuation = elements(component.render(), e => e.type === RunContinuation)[0];
  const opening = continuation.props.onOpen(second);
  await tick();
  assert.equal(welcomeOf(component.render()).length, 0);
  assert.equal(elements(component.render(), e => e.type === RunContinuation)[0]?.props.run.run_id, run.run_id);
  releaseSecond({ ...run, run_id: second, status: "running" });
  await opening;
  assert.equal(welcomeOf(component.render()).length, 0);
  assert.equal(elements(component.render(), e => e.type === RunContinuation)[0]?.props.run.run_id, second);

  // D747 restore holds off mounting PaiWelcome until server check finishes.
  sessionStorage.setItem(categoryOpenKey, JSON.stringify({ runId: run.run_id, sessionId: run.session_id }));
  let rejectRestore;
  const restored = session({ ...props, api: async () => new Promise((_resolve, reject) => { rejectRestore = reject; }) });
  assert.equal(welcomeOf(restored.render()).length, 0);
  restored.mountEffects(); await tick();
  assert.equal(welcomeOf(restored.render()).length, 0);
  rejectRestore(Object.assign(new Error("not found"), { status: 404 }));
  await settled();
  assert.equal(welcomeOf(restored.render()).length, 1);
});
