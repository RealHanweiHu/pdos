import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Actual component event/hooks and request library; HTTP and localStorage are
// explicit substitutes. This is not browser, server-authority or PostgreSQL proof.
const directory = path.dirname(fileURLToPath(import.meta.url)), root = path.resolve(directory, "../../.."), dependency = createRequire(path.join(root, "package.json"));
const ts = dependency("typescript"), React = dependency("react"), { renderToStaticMarkup } = dependency("react-dom/server");
let hooks = null;
const same = (a, b) => !!a && !!b && a.length === b.length && a.every((value, index) => Object.is(value, b[index]));
const react = { ...React, useContext(context) { return context._currentValue; }, useState(initial) { const own = hooks, index = own.index++; if (!(index in own.slots)) own.slots[index] = typeof initial === "function" ? initial() : initial; return [own.slots[index], value => { if (!own.disposed) { own.slots[index] = typeof value === "function" ? value(own.slots[index]) : value; own.dirty = true; } }]; }, useRef(initial) { const index = hooks.index++; if (!(index in hooks.slots)) hooks.slots[index] = { current: initial }; return hooks.slots[index]; }, useCallback(callback, deps) { const index = hooks.index++; if (!same(hooks.slots[index]?.deps, deps)) hooks.slots[index] = { callback, deps }; return hooks.slots[index].callback; }, useEffect(effect, deps) { const own = hooks, index = own.index++; if (!same(own.slots[index]?.deps, deps)) { const old = own.slots[index], next = { deps, cleanup: old?.cleanup }; own.slots[index] = next; own.effects.push(() => { next.cleanup?.(); next.cleanup = effect(); }); } } };
const modules = new Map();
function load(filename) { if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) }; if (!path.extname(filename)) filename = [".ts", ".tsx"].map(ext => filename + ext).find(existsSync); if (modules.has(filename)) return modules.get(filename).exports; const loaded = new Module(filename); modules.set(filename, loaded); loaded.require = name => name === "react" ? react : name === "@/components/ui/button" ? { Button: props => React.createElement("button", props) } : name === "@/features/builds/build-change-approvals" ? { BuildChangeApprovals: () => React.createElement("section") } : name === "@/features/builds/build-change-implementations" ? { BuildChangeImplementations: () => React.createElement("section") } : name === "@/features/builds/build-change-completion" ? { BuildChangeCompletion: () => React.createElement("section") } : name === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") }) : name.startsWith("@/") ? load(path.join(root, "src", name.slice(2))) : name.startsWith(".") ? load(path.resolve(path.dirname(filename), name)) : dependency(name); loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { fileName: filename, compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText, filename); return loaded.exports; }
const { BuildChangeOrders } = load(path.join(directory, "build-change-orders.tsx"));
const id=n=>`00000000-0000-4000-8000-${String(n).padStart(12,"0")}`;
const scope={productId:id(1),projectId:id(3),principalId:id(2)},changeId=id(4),source={id:id(5),revision:1,kind:"artifact",position:"line:1;quote_sha256:"+"a".repeat(64)},object={id:id(6),revision:1,kind:"engineering_configuration",key:null};
const item={id:id(7),discipline:"engineering",selection:{objects:[object],units:[`object:engineering_configuration:${id(6)}:1:`],conditions:["仅本轮"],sources:[source]},intent:{id:id(8),kind:"new_engineering_configuration",basis:[object],description:"未来建立新配置"},verification_requirement:"另行复验"};
function context(){return {change:{id:id(9),change_id:changeId,revision:2,project_id:scope.projectId,visibility:"private",status:"analysis",current:true,source_status:"current",purpose:"本轮实际调查",request:{id:changeId,revision:2,title:"本轮配置变更",scope:{product_id:scope.productId,project_id:scope.projectId},assessments:[{id:id(10)}],orders:[]}},policy:{current:true,required_disciplines:["engineering","manufacturing"],valid_from:"2026-01-01T00:00:00Z",valid_until:"2099-01-01T00:00:00Z",nature:"synthetic",source},actions:[{issue_id:id(11),issue_revision:1,capa_id:id(12),action_id:id(13),executor_id:scope.principalId}],selections:[],object_options:[{ref:object,label:"实际工程配置",source}],missing:[]};}
function candidate(){const action={issue_id:id(11),expected_issue_revision:1,capa_id:id(12),action_id:id(13)},payload={change_id:changeId,expected_change_revision:2,visibility:"private",item,action,status:"applicable",source,valid_until:null,reason:"明确本项",expected_previous_id:null,expected_previous_revision:null};return {command:{command_id:id(14),idempotency_key:id(15),product_id:scope.productId,expected_revision:3,operation:"change.selection.decide",payload,source_read_set:[{artifact_id:source.id,expected_revision:1}]},material:{schema_version:"pdos-controlled-change-selection-v1",scope:{product_id:scope.productId,project_id:scope.projectId},change_id:changeId,item,issue_id:action.issue_id,capa_id:action.capa_id,action_id:action.action_id,executor_id:scope.principalId,decider_id:scope.principalId,status:"applicable",valid_until:null,reason:payload.reason},required_source_read_set:[{artifact_id:source.id,expected_revision:1}]};}
function store(){return new Map([[`pdos-next:build-change-orders:${scope.principalId}:${scope.productId}:project:${scope.projectId}:change:${changeId}`,JSON.stringify({schema_version:1,product_id:scope.productId,principal_id:scope.principalId,project_id:scope.projectId,selectedChangeId:changeId,pending:null,drafts:{[changeId]:{planId:id(16),selectedSelectionIds:[],dispositions:{},expiresAt:"",reason:"",selectionSource:source,candidate:candidate()}}})]]);}
const nodes = (tree, predicate) => !tree || typeof tree !== "object" ? [] : Array.isArray(tree) ? tree.flatMap(value => nodes(value, predicate)) : [...(predicate(tree) ? [tree] : []), ...nodes(tree.props?.children, predicate)];
const words = tree => typeof tree === "string" ? tree : Array.isArray(tree) ? tree.map(words).join("") : tree && typeof tree === "object" ? words(tree.props?.children) : "";
const tick = () => new Promise(resolve => setImmediate(resolve));
function environment(t, store = new Map()) {
  const previous = globalThis.localStorage, storage = { fail: false, getItem: key => store.get(key) ?? null, setItem(key, value) { if (this.fail) throw new Error("storage unavailable"); store.set(key, value); }, removeItem(key) { store.delete(key); } }; globalThis.localStorage = storage;
  const calls = [], api = (route, body) => new Promise((resolve, reject) => calls.push({ route, body, resolve, reject, done: false })); let refreshed = 0, props = { api, categoryId: scope.categoryId, product: {id:scope.productId, revision:3}, principalId:scope.principalId, projectId:scope.projectId, changeId, onSaved: () => { refreshed++; } }, current, tree;
  const dispose = () => { if (current && !current.disposed) { current.slots.forEach(slot => slot?.cleanup?.()); current.disposed = true; } };
  function render() { const element = BuildChangeOrders(props); if (!current || current.key !== element.key) { dispose(); current = { key: element.key, slots: [], index: 0, effects: [], dirty: false, disposed: false }; } current.index = 0; current.effects = []; current.dirty = false; hooks = current; try { tree = element.type(element.props); } finally { hooks = null; } current.effects.forEach(effect => effect()); }
  render(); t.after(() => { dispose(); globalThis.localStorage = previous; });
  return { store, storage, calls, refreshed: () => refreshed, tree: () => tree, html: () => { const index=current.index; hooks=current; try { return renderToStaticMarkup(tree); } finally {current.index=index;hooks=null;} }, dispose, setProps(next) { props = { ...props, ...next }; render(); }, pending(fragment) { return calls.find(call => !call.done && call.route.includes(fragment)); }, respond(call, value) { assert.ok(call); call.done = true; call.resolve(value); }, reject(call, failure) { assert.ok(call); call.done = true; call.reject(failure); }, async flush() { for (let n = 0; n < 9; n++) { await tick(); if (current.dirty && !current.disposed) render(); } } };
}
async function click(env, label) { const node = nodes(env.tree(), value => words(value.props?.children) === label && typeof value.props?.onClick === "function")[0]; assert.ok(node, label); assert.equal(!!node.props.disabled, false, label); node.props.onClick({currentTarget:{focus(){}}}); await env.flush(); }
async function ready(env){await env.flush();env.respond(env.pending("/change-execution?"),{changes:[context().change]});env.respond(env.pending("/workspace"),{sources:[{id:source.id,revision:1,title:"实际原文",content:"实际材料",status:"active",visibility:"private",original_id:null}]});await env.flush();env.respond(env.pending("/order-context?"),context());await env.flush();}
async function preview(env){await click(env,"预览适用性判断");const input=env.pending("/inputs");env.respond(input,{allowed:true,command:input.body,review:{}});await env.flush();const call=env.pending("/commands/preview"),c=call.body;env.respond(call,{command:{...c,payload:{...c.payload,approval_token:"actual-T2-common-substitute"}},expires_at:null,write_tier:"T2",named_decision:true,review:{operation:c.operation,before:{change_id:changeId,change_revision:2},after:{selection_revision:1,material:candidate().material},effect:"只保存本项适用性"}});await env.flush();}
test("fixed Change mounts the actual chosen scope without defaulting to another indexed Change",async t=>{const env=environment(t,store());await ready(env);assert.ok(env.calls[0].route.includes(`change_id=${changeId}`));assert.doesNotMatch(env.html(),/<option value="">选择变更<\/option>/);assert.match(env.html(),/本轮配置变更/);assert.ok(env.calls.every(call=>call.body===undefined));});
test("parent storage failure before inputs stops the first dependent POST",async t=>{const env=environment(t,store());await ready(env);env.storage.fail=true;await click(env,"预览适用性判断");assert.ok(env.calls.every(call=>call.body===undefined));assert.match(env.html(),/本机未能保存草稿/);});
test("storage failure after inputs stops preview and retains the original pending request",async t=>{const env=environment(t,store());await ready(env);await click(env,"预览适用性判断");const input=env.pending("/inputs");env.storage.fail=true;env.respond(input,{allowed:true,command:input.body});await env.flush();assert.equal(env.calls.some(call=>call.route.endsWith("/commands/preview")),false);const retained=JSON.parse([...env.store.values()][0]).pending;assert.equal(retained.stage,"inputs");assert.deepEqual(retained.command,input.body);});
test("T2 null clock opens one named decision and persistence failure blocks its execution",async t=>{const env=environment(t,store());await ready(env);await preview(env);assert.match(env.html(),/确认适用性判断/);assert.match(env.html(),/有效期：不设期限/);env.storage.fail=true;await click(env,"签字确认适用性");assert.equal(env.calls.some(call=>call.route.endsWith("/commands")),false);assert.match(env.html(),/本机未能保存草稿/);});
test("unknown T2 execution remount keeps its original key/token and performs no automatic POST",async t=>{const saved=store(),first=environment(t,saved);await ready(first);await preview(first);await click(first,"签字确认适用性");const execute=first.pending("/commands");first.reject(execute,new Error("synthetic response lost"));await first.flush();first.dispose();const next=environment(t,saved);await ready(next);assert.ok(next.calls.every(call=>call.body===undefined));await click(next,"重新提交");assert.deepEqual(next.pending("/commands").body,execute.body);});

function dispositionPanel(change, api) {
  const { BuildChangeDisposition } = load(path.join(directory, "build-change-disposition.tsx"));
  const state = { slots: [], effects: [], dirty: false, index: 0 };
  const locks = [];
  let refreshed = 0;
  const props = { change, product: { id: scope.productId, revision: 3 }, disabled: false,
    onLock: value => locks.push(value), onSaved: async () => { refreshed++; }, api };
  const find = predicate => {
    state.index = 0;
    hooks = state;
    try {
      const tree = BuildChangeDisposition(props);
      state.effects.splice(0).forEach(effect => effect());
      return nodes(tree, predicate)[0];
    } finally { hooks = null; }
  };
  return { find, locks, refreshed: () => refreshed };
}

test("withdrawing a selected change saves the named reason once and retries the same request", async () => {
  const calls = [];
  const { find, locks, refreshed } = dispositionPanel(context().change, async (route, body) => {
    calls.push({ route, body });
    if (calls.length === 1) throw new Error("Response lost");
    return { operation: body.operation, product_id: body.product_id,
      subject_revision: 3, result: { change_id: changeId } };
  });
  find(n => n.type === "select").props.onChange({ target: { value: "change.request.withdraw" } });
  assert.ok(find(n => words(n.props?.children) === "撤回变更请求" && n.props?.onClick).props.disabled);
  find(n => n.type === "textarea").props.onChange({ target: { value: "需求方已撤回本次改动" } });
  const submit = () => find(n => words(n.props?.children) === "撤回变更请求" && n.props?.onClick).props.onClick();
  submit(); await tick();
  submit(); await tick();
  assert.deepEqual(calls[0], calls[1]);
  assert.equal(calls[0].route, "v1/commands");
  assert.deepEqual(calls[0].body.payload, {
    change_id: changeId, expected_change_revision: 2, visibility: "private", reason: "需求方已撤回本次改动",
  });
  assert.deepEqual(locks, [true, false, true, false]);
  assert.equal(refreshed(), 1);
});

for (const operation of ["change.order.void", "change.order.rescope"]) {
  test(`${operation} previews, waits for a named signature and submits the prepared command`, async () => {
    const change = context().change;
    change.status = "approved";
    change.request.orders = [{ approvals: [{ actor_id: scope.principalId }], plan: { items: [item] } }];
    const calls = [];
    let prepared;
    const { find, refreshed } = dispositionPanel(change, async (route, body) => {
      calls.push({ route, body });
      if (route.endsWith("/preview")) {
        prepared = { ...body, payload: { ...body.payload, approval_token: "server-named-proof" } };
        return { command: prepared, review: { material: body.payload }, write_tier: "T2",
          named_decision: true, expires_at: null };
      }
      return { id: id(80), subject_type: "change_request", subject_id: id(81), operation,
        product_id: body.product_id, subject_revision: 3, result: { change_id: changeId } };
    });
    find(n => n.type === "select").props.onChange({ target: { value: operation } });
    if (operation === "change.order.rescope") {
      find(n => n.type === "select" && n.props.value === "").props.onChange({ target: { value: item.id } });
      find(n => n.props?.type === "checkbox").props.onChange({ target: { checked: true } });
    }
    find(n => n.type === "textarea").props.onChange({ target: { value: "复核范围" } });
    find(n => n.props?.onClick && words(n.props.children) === "核对处置").props.onClick();
    await tick();
    assert.deepEqual(calls.map(c => c.route), ["v1/commands/preview"]);
    const card = find(n => n.props?.onConfirm);
    assert.equal(card.props.prepared.tier, "T2");
    card.props.onConfirm();
    await tick();
    assert.deepEqual(calls[1], { route: "v1/commands", body: prepared });
    assert.equal(refreshed(), 1);
  });
}
