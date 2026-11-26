import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
let hooks;
const equal = (a,b) => a && b && a.length === b.length && a.every((value,index) => Object.is(value,b[index]));
const reactShim = { ...React,
 useState(initial) { const own=hooks,index=own.index++; if (!(index in own.values)) own.values[index]=typeof initial === "function"?initial():initial; return [own.values[index],value=>{own.values[index]=typeof value === "function"?value(own.values[index]):value;}]; },
 useRef(initial) { const index=hooks.index++; return hooks.values[index] ??= {current:initial}; },
 useCallback(callback,deps) { const index=hooks.index++,old=hooks.values[index]; if (!old || !equal(old.deps,deps)) hooks.values[index]={deps,value:callback}; return hooks.values[index].value; },
 useEffect(effect,deps) { const own=hooks,index=own.index++,old=own.values[index]; if (!old || !equal(old.deps,deps)) { own.effects.push(()=>{old?.cleanup?.(); own.values[index]={deps,cleanup:effect()};}); } },
};
const modules = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (modules.has(filename)) return modules.get(filename).exports;
  const loaded = new Module(filename); modules.set(filename, loaded);
  loaded.require = specifier => specifier === "react" ? reactShim
    : specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText, filename);
  return loaded.exports;
}
const { RunCandidates, syncCandidatePreviewDialog } = load(path.join(directory,"run-candidates.tsx"));
const workspaceCss = readFileSync(path.join(directory, "./pai-conversation.module.css"), "utf8");
const category="11111111-1111-4111-8111-111111111111", run="22222222-2222-4222-8222-222222222222", event="33333333-3333-4333-8333-333333333333", snapshot="44444444-4444-4444-8444-444444444444";
const original = {command_id:run,idempotency_key:"actual-original-key",category_id:category,product_id:null,operation:"research.snapshot.register",expected_revision:1,source_read_set:[],payload:{snapshot_id:snapshot,prepared_event_id:event}};
const receipt = {id:"receipt",operation:original.operation,subject_id:snapshot,subject_type:"public_web_snapshot",result:{}};
const pendingItem = {event_id:event,state:"pending",command_id:run,idempotency_key:original.idempotency_key,operation:original.operation,command:original,receipt:null,summary:{title:"Actual retained source",url:"https://maker.example/specs",visibility:"private",retrieved_at:"2026-10-16T00:00:00Z"}};
const storage = new Map();
globalThis.localStorage={getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value),removeItem:key=>storage.delete(key)};
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function nodes(tree,predicate) { if (!tree || typeof tree!=="object") return []; if(Array.isArray(tree)) return tree.flatMap(value=>nodes(value,predicate)); return [...(predicate(tree)?[tree]:[]),...nodes(tree.props?.children,predicate)]; }
function text(tree) { if(typeof tree==="string" || typeof tree==="number") return String(tree); if(Array.isArray(tree)) return tree.map(text).join(""); return tree && typeof tree==="object" ? text(tree.props?.children):""; }
function session(api) {
 const state={values:[],index:0,effects:[]};let tree;
 const render=()=>{hooks=state;state.index=0;state.effects=[];try{const wrapper=RunCandidates({api,categoryId:category,principalId:"owner",runId:run,eventSequence:1});tree=wrapper.type(wrapper.props);return tree;}finally{hooks=null;}};
 return {render, async settle(){for(let i=0;i<6;i++){await tick();render();const effects=state.effects;state.effects=[];effects.forEach(effect=>effect());}return tree;},async click(label){render();const button=nodes(tree,node=>node.props?.onClick && text(node.props.children)===label)[0];assert.ok(button,label);assert.ok(!button.props.disabled,label);button.props.onClick({currentTarget:{focus(){}},preventDefault(){}});return this.settle();},unmount(){state.values.forEach(value=>value?.cleanup?.());},text:()=>text(render())};
}
function port(mode) {
 let committed=false,previews=0;const writes=[];
 return {writes,get previews(){return previews;},api:async(path,body)=>{
  if(path.includes("/candidates"))return {run_id:run,items:[committed?{...pendingItem,state:"adopted",command:null,receipt}:pendingItem],next_cursor:null};
  if(path.endsWith("/preview")){previews++;return {command:{...body,payload:{...body.payload,confirmation_token:"actual-preview-token"}},expires_at:"2099-01-01T00:00:00Z",review:{title:pendingItem.summary.title,url:pendingItem.summary.url,visibility:"private",effect:"登记实际读取来源"}};}
  writes.push(structuredClone(body));
  if(mode==="after_commit" && writes.length===1){committed=true;throw Error("Failed to fetch");}
  if(mode==="before_commit" && writes.length===1)throw Error("Failed to fetch");
  committed=true;return receipt;
 }};
}

test("mobile CSS keeps ordinary candidate confirmation visible and hides only the controlled editor background", () => {
 assert.match(workspaceCss, /\.workspace\[data-mobile-view="chat"\]\[data-editor-open="true"\] :global\(\.candidate-editor\[open\]:not\(\[data-candidate-preview="true"\]\)\)/);
 assert.match(workspaceCss, /\.workspace\[data-mobile-view="editor"\]\[data-editor-open="true"\]:has\(:global\(\.candidate-editor\[open\]\)\) \.conversation/);
 assert.doesNotMatch(workspaceCss, /\.workspace\[data-mobile-view="chat"\] :global\(\.candidate-editor\[open\]\)/);
});

test("ordinary preview is modal on mobile and returns to non-modal desktop chat", () => {
 const calls = [], dialog = { open: false, modal: false,
  matches(query) { assert.equal(query, ":modal"); return this.modal; },
  close() { calls.push("close"); this.open = false; this.modal = false; },
  show() { calls.push("show"); this.open = true; this.modal = false; },
  showModal() { calls.push("showModal"); this.open = true; this.modal = true; },
 };
 syncCandidatePreviewDialog(dialog, true); assert.deepEqual(calls, ["showModal"]);
 syncCandidatePreviewDialog(dialog, true); assert.deepEqual(calls, ["showModal"]);
 syncCandidatePreviewDialog(dialog, false); assert.deepEqual(calls, ["showModal", "close", "show"]);
 assert.equal(dialog.open, true); assert.equal(dialog.modal, false);
});

test("snapshot is listed without a write, then one preview and one confirmation save it",async()=>{
 storage.clear();const p=port("success"),c=session(p.api);
 try{await c.settle();assert.equal(p.writes.length,0);assert.match(c.text(),/Actual retained source/);assert.match(c.text(),/原私有上下文受众/);
 await c.click("核对并预览研究来源登记");assert.equal(p.previews,1);
 await c.click("确认保存");assert.equal(p.writes.length,1);assert.match(c.text(),/研究来源登记已保存/);assert.equal(storage.size,0);
 }finally{c.unmount();}
});
test("lost success response restores the actual receipt on reopening without a second POST",async()=>{
 storage.clear();const p=port("after_commit"),first=session(p.api);let second;
 try{await first.settle();await first.click("核对并预览研究来源登记");await first.click("确认保存");assert.equal(storage.size,1);assert.ok(!first.text().includes("尚未保存"));first.unmount();
 second=session(p.api);await second.settle();assert.match(second.text(),/研究来源登记已保存/);assert.equal(p.writes.length,1);assert.equal(storage.size,0);
 }finally{first.unmount();second?.unmount();}
});
test("an uncommitted request remains recoverable with exactly its original command and token",async()=>{
 storage.clear();const p=port("before_commit"),first=session(p.api);let second;
 try{await first.settle();await first.click("核对并预览研究来源登记");await first.click("确认保存");first.unmount();second=session(p.api);await second.settle();
 await second.click("核对原请求");assert.equal(p.writes.length,2);assert.deepEqual(p.writes[1],p.writes[0]);assert.equal(p.previews,1);assert.equal(storage.size,0);
 }finally{first.unmount();second?.unmount();}
});


function pagedRecovery(state = "adopted", operation = original.operation) {
 const reads = [], writes = [], previews = [];
 const material = operation === original.operation ? original : { ...original, operation, payload: { prepared_by_run_id: run, candidate_digest: "a".repeat(64), title: "Retained synthetic proposal" } };
 const savedReceipt = { ...receipt, operation, subject_type: operation === "proposal.create" ? "proposal" : "public_web_snapshot" };
 const currentItem = { ...pendingItem, operation, command: material };
 const command = { ...material, payload: { ...material.payload, confirmation_token: "actual-original-token" } };
 storage.set(`pdos-next:run-candidate:owner:${category}:${run}`, JSON.stringify({ eventId: event, command }));
 const firstPage = Array.from({ length: 50 }, (_, index) => ({
  ...pendingItem, event_id: `older-event-${index}`, sequence: index + 1,
  state: "unavailable", command: null, receipt: null,
 }));
 firstPage[0] = { ...pendingItem, sequence: 1, event_id: "55555555-5555-4555-8555-555555555555", command: { ...original, payload: { ...original.payload, prepared_event_id: "55555555-5555-4555-8555-555555555555" } } };
 const api = async (url, body) => {
  if (url.includes("/candidates")) {
   reads.push(url);
   const after = Number(new URL(url, "https://local.test").searchParams.get("after"));
   return { run_id: run, items: after === 0 ? firstPage : [{
    ...currentItem, sequence: 51, state, command: state === "pending" ? material : null,
    receipt: state === "adopted" ? savedReceipt : null,
   }], next_cursor: after === 0 ? 50 : null };
  }
  if (url.endsWith("/preview")) { previews.push(body); throw Error("No new preview during recovery"); }
  writes.push(structuredClone(body)); return savedReceipt;
 };
 return { api, reads, writes, previews, command };
}

test("unknown saved response after the first 50 candidates can read on and restore its receipt without POST", async () => {
 storage.clear(); const p = pagedRecovery(), c = session(p.api);
 try {
  await c.settle(); assert.equal(p.reads.length, 1); assert.equal(storage.size, 1);
  const newPreviews = nodes(c.render(), node => node.props?.onClick && text(node.props.children) === "核对并预览研究来源登记");
  assert.ok(newPreviews.length > 0); assert.ok(newPreviews.every(node => node.props.disabled));
  await c.click("查看更多候选");
  assert.equal(p.reads.length, 2); assert.match(p.reads[1], /after=50/);
  assert.match(c.text(), /研究来源登记已保存/); assert.equal(storage.size, 0);
  assert.equal(p.previews.length, 0); assert.equal(p.writes.length, 0);
 } finally { c.unmount(); }
});

test("pending candidate on a later page keeps the original request and requires an explicit replay", async () => {
 storage.clear(); const p = pagedRecovery("pending"), c = session(p.api);
 try {
  await c.settle(); const saved = [...storage.values()][0];
  await c.click("查看更多候选");
  assert.equal(p.writes.length, 0); assert.equal([...storage.values()][0], saved);
  assert.ok(nodes(c.render(), node => node.props?.onClick && text(node.props.children) === "核对并预览研究来源登记").every(node => node.props.disabled));
  await c.click("核对原请求"); assert.deepEqual(p.writes, [p.command]);
  assert.equal(p.previews.length, 0); assert.equal(storage.size, 0);
 } finally { c.unmount(); }
});


test("proposal adoption on a later page restores the proposal link from its actual receipt", async () => {
 storage.clear(); const p = pagedRecovery("adopted", "proposal.create"), c = session(p.api);
 try {
  await c.settle(); await c.click("查看更多候选");
  assert.match(c.text(), /立项提案已保存/);
  assert.ok(nodes(c.render(), node => node.props?.href === `/categories/${category}/proposals/${snapshot}`).length > 0);
  assert.equal(storage.size, 0); assert.equal(p.writes.length, 0); assert.equal(p.previews.length, 0);
 } finally { c.unmount(); }
});

test("failed later-page read retains the exact request and refresh can recover the saved receipt", async () => {
 storage.clear(); const p = pagedRecovery(); let fail = true;
 const c = session(async (url, body) => {
  if (url.includes("after=50") && fail) { fail = false; throw Error("Synthetic page unavailable"); }
  return p.api(url, body);
 });
 try {
  await c.settle(); const saved = [...storage.values()][0]; await c.click("查看更多候选");
  assert.match(c.text(), /Synthetic page unavailable/); assert.equal([...storage.values()][0], saved);
  await c.click("刷新材料"); await c.click("查看更多候选");
  assert.match(c.text(), /研究来源登记已保存/); assert.equal(storage.size, 0);
  assert.equal(p.writes.length, 0); assert.equal(p.previews.length, 0);
 } finally { c.unmount(); }
});

for (const state of ["cancelled", "unavailable"]) test(`later-page ${state} candidate keeps unknown intent and blocks replay or a new preview`, async () => {
 storage.clear(); const p = pagedRecovery(state), c = session(p.api);
 try {
  await c.settle(); const saved = [...storage.values()][0]; await c.click("查看更多候选");
  const replay = nodes(c.render(), node => node.props?.onClick && text(node.props.children) === "核对原请求")[0];
  assert.ok(replay.props.disabled); assert.equal([...storage.values()][0], saved);
  const previews = nodes(c.render(), node => node.props?.onClick && text(node.props.children) === "核对并预览研究来源登记");
  assert.ok(previews.length > 0); assert.ok(previews.every(node => node.props.disabled));
  assert.equal(p.writes.length, 0); assert.equal(p.previews.length, 0);
 } finally { c.unmount(); }
});

test("later-page authority loss removes local recovery and does not send the original command", async () => {
 storage.clear(); const p = pagedRecovery();
 const c = session(async (url, body) => {
  if (url.includes("after=50")) throw Object.assign(Error("Synthetic current authority revoked"), { status: 403 });
  return p.api(url, body);
 });
 try {
  await c.settle(); await c.click("查看更多候选");
  assert.equal(storage.size, 0); assert.ok(!c.text().includes("保存结果待核对，已保留原请求"));
  assert.equal(p.writes.length, 0); assert.equal(p.previews.length, 0);
 } finally { c.unmount(); }
});

test("candidate confirmation authorization failure clears private material but preserves its error", async () => {
 storage.clear(); const p = port("success"), c = session(async (path, body) => {
  if (path === "v1/commands") throw Object.assign(new Error("Access revoked"), {status: 403});
  return p.api(path, body);
 });
 try { await c.settle(); await c.click("核对并预览研究来源登记"); await c.click("确认保存");
  assert.match(c.text(), /Access revoked/); assert.doesNotMatch(c.text(), /Actual retained source|确认保存/); assert.equal(storage.size, 0);
 } finally { c.unmount(); }
});

// D715: an expired preview is checked again on confirm instead of asking the person to reopen it.
function expiringPort({ secondReview, lapseOnce = false } = {}) {
 let committed = false, previews = 0, lapsed = false; const writes = [], tokens = [];
 const review = { title: pendingItem.summary.title, url: pendingItem.summary.url, visibility: "private", effect: "登记实际读取来源" };
 return { writes, tokens, get previews() { return previews; }, api: async (path, body) => {
  if (path.includes("/candidates")) return { run_id: run, items: [committed ? { ...pendingItem, state: "adopted", command: null, receipt } : pendingItem], next_cursor: null };
  if (path.endsWith("/preview")) {
   previews++; const token = `preview-token-${previews}`; tokens.push(token);
   return { command: { ...body, payload: { ...body.payload, confirmation_token: token } }, expires_at: previews === 1 && !lapseOnce ? "2020-01-01T00:00:00Z" : "2099-01-01T00:00:00Z", review: previews > 1 && secondReview ? secondReview : review };
  }
  writes.push(structuredClone(body));
  if (lapseOnce && !lapsed) { lapsed = true; throw Object.assign(new Error("请重新查看此次操作的实际范围。"), { status: 409, code: "CONFIRMATION_REQUIRED" }); }
  committed = true; return receipt;
 } };
}

test("D715: an expired preview reading the same is checked again once and saved with the new token", async () => {
 storage.clear(); const p = expiringPort(), c = session(p.api);
 try { await c.settle(); await c.click("核对并预览研究来源登记");
  assert.match(c.text(), /确认时会先重新核对/);
  await c.click("确认保存");
  assert.equal(p.previews, 2); assert.equal(p.writes.length, 1);
  assert.equal(p.writes[0].payload.confirmation_token, "preview-token-2");
  assert.match(c.text(), /研究来源登记已保存/);
  const undo = nodes(c.render(), node => node.type?.name === "CandidateUndo")[0];
  assert.equal(undo?.props.operation, "research.snapshot.register", "the saved card carries its undo line (here: no single-item undo)");
 } finally { c.unmount(); }
});

test("D715: an expired preview that now reads differently is shown with its changes and nothing is saved until confirmed again", async () => {
 storage.clear(); const p = expiringPort({ secondReview: { title: "来源标题已更新", url: pendingItem.summary.url, visibility: "private", effect: "登记实际读取来源" } }), c = session(p.api);
 try { await c.settle(); await c.click("核对并预览研究来源登记"); await c.click("确认保存");
  assert.equal(p.previews, 2); assert.equal(p.writes.length, 0);
  const shown = nodes(c.render(), node => node.type?.name === "ReviewChangeList")[0];
  assert.deepEqual(shown?.props.changes, [{ key: "title", before: pendingItem.summary.title, after: "来源标题已更新" }]);
  await c.click("看过变化，确认保存");
  assert.equal(p.writes.length, 1); assert.equal(p.writes[0].payload.confirmation_token, "preview-token-2");
 } finally { c.unmount(); }
});

test("D715: when the server says the confirmation lapsed, the same candidate is checked again once and saved", async () => {
 storage.clear(); const p = expiringPort({ lapseOnce: true }), c = session(p.api);
 try { await c.settle(); await c.click("核对并预览研究来源登记"); await c.click("确认保存");
  assert.equal(p.previews, 2); assert.equal(p.writes.length, 2);
  assert.deepEqual(p.writes.map(write => write.payload.confirmation_token), ["preview-token-1", "preview-token-2"]);
  assert.doesNotMatch(c.text(), /请重新查看此次操作的实际范围/);
  assert.match(c.text(), /研究来源登记已保存/); assert.equal(storage.size, 0);
 } finally { c.unmount(); }
});

// D712: a generic candidate (server-recorded after checking run, model call and loaded skill).
const domain = load(path.join(webRoot, "src/lib/domain-candidate.ts"));
const genericCommand = { command_id: "66666666-6666-4666-8666-666666666666", idempotency_key: `agent:${run}:model:77777777-7777-4777-8777-777777777777:0`, category_id: category, product_id: "88888888-8888-4888-8888-888888888888", operation: "work.task.review", expected_revision: 3, source_read_set: [{ artifact_id: snapshot, expected_revision: 1 }], payload: { project_id: "99999999-9999-4999-8999-999999999999", decision: "accepted", reason: "报告与原件一致" } };
const genericItem = { kind: "generic", event_id: event, sequence: 2, state: "pending", operation: genericCommand.operation, command_id: genericCommand.command_id, idempotency_key: genericCommand.idempotency_key, command: genericCommand, receipt: null, summary: { label: "验收任务成果", title: "报告与原件一致" } };

test("generic candidates are bound only as this run's frozen model command", () => {
 assert.equal(domain.boundCandidateCommand(genericCommand, category, run, event, "generic"), true);
 // Without the generic kind the command is not one of the client's dedicated candidates.
 assert.equal(domain.boundCandidateCommand(genericCommand, category, run, event), false);
 assert.equal(domain.boundCandidateCommand({ ...genericCommand, idempotency_key: "agent:other-run:model:x:0" }, category, run, event, "generic"), false);
 assert.equal(domain.boundCandidateCommand({ ...genericCommand, operation: "ai.skill.qualify" }, category, run, event, "generic"), false);
 assert.equal(domain.boundCandidateCommand({ ...genericCommand, payload: { ...genericCommand.payload, approval_token: "x" } }, category, run, event, "generic"), false);
 assert.equal(domain.boundCandidateCommand(genericCommand, category, run, "not-a-uuid", "generic"), false);
 assert.equal(domain.candidateLabel(genericItem), "验收任务成果");
 assert.equal(domain.candidateLabel({ ...genericItem, summary: { label: " ", title: "x" } }), "验收任务成果");
 assert.equal(domain.candidateTitle(genericItem), "报告与原件一致");
 assert.equal(domain.candidateTitle({ ...genericItem, summary: { label: "验收任务成果", title: "验收任务成果" } }), "");
});

test("the client's generic labels mirror the server's closed allowlist exactly", () => {
 const source = readFileSync(path.resolve(webRoot, "../server/pdos_next/agent/domain_bindings/generic_candidates.py"), "utf8");
 const block = source.slice(source.indexOf("OPERATION_LABELS: dict[str, str] = {"), source.indexOf("OPERATIONS = frozenset(OPERATION_LABELS)"));
 const server = Object.fromEntries([...block.matchAll(/"([a-z_.]+)": "([^"]+)"/g)].map(match => [match[1], match[2]]));
 assert.ok(Object.keys(server).length > 0);
 assert.deepEqual(domain.genericCandidateLabels, server);
});

test("a generic candidate shows the server label and title, previews, and saves with one confirmation", async () => {
 storage.clear(); let committed = false, previews = 0; const writes = [];
 const api = async (url, body) => {
  if (url.includes("/candidates")) return { run_id: run, items: [committed ? { ...genericItem, state: "adopted", command: null, receipt: { id: "receipt-g", operation: "work.task.review", subject_id: "task", subject_type: "work_task", result: {} } } : genericItem], next_cursor: null };
  if (url.endsWith("/preview")) { previews++; return { command: { ...body, payload: { ...body.payload, confirmation_token: "generic-preview-token" } }, expires_at: "2099-01-01T00:00:00Z", review: { effect: "登记本次验收" } }; }
  writes.push(structuredClone(body)); committed = true; return { id: "receipt-g", operation: "work.task.review", subject_id: "task", subject_type: "work_task", result: {} };
 };
 const c = session(api);
 try {
  await c.settle(); assert.match(c.text(), /验收任务成果/); assert.match(c.text(), /报告与原件一致/);
  await c.click("核对并预览验收任务成果"); assert.equal(previews, 1); assert.equal(writes.length, 0);
  await c.click("确认保存"); assert.equal(writes.length, 1);
  assert.equal(writes[0].payload.confirmation_token, "generic-preview-token");
  assert.equal(writes[0].idempotency_key, genericCommand.idempotency_key);
  assert.match(c.text(), /验收任务成果已保存/);
 } finally { c.unmount(); }
});

test("two pending generic candidates join the one-pass batch with their server labels", () => {
 const { batchEligible, batchLabel } = load(path.join(directory, "candidate-batch.ts"));
 const second = { ...genericItem, event_id: "55555555-5555-4555-8555-555555555555", command_id: "55555555-5555-4555-8555-555555555556", command: { ...genericCommand, command_id: "55555555-5555-4555-8555-555555555556", operation: "work.task.accept" }, operation: "work.task.accept", summary: { label: "承接任务", title: "承接底座图纸" } };
 const eligible = batchEligible([genericItem, second], category, run);
 assert.equal(eligible.length, 2);
 assert.equal(batchLabel(eligible[1]), "承接任务 · 承接底座图纸");
});
