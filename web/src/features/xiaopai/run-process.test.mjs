import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Installed compiler only; no Next build, service, shared cache or external data.
const directory = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(root, "package.json"));
const ts = dependency("typescript");
const React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
const cache = new Map();
function load(filename) {
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (!filename) throw new Error("Owned test module not found");
  if (cache.has(filename)) return cache.get(filename).exports;
  const mod = new Module(filename);
  cache.set(filename, mod);
  const requireLocal = createRequire(filename);
  mod.require = specifier => specifier.endsWith(".module.css") ? { __esModule: true, default: new Proxy({}, { get: (_target, key) => String(key) }) }
    : specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : specifier.startsWith("@/") ? load(path.join(root, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : requireLocal(specifier);
  mod._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017,
    jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText, filename);
  return mod.exports;
}
const { RunProcess } = load(path.join(directory, "run-process.tsx"));
const value={run_id:"run",status:"partial",reverted:false,error_code:null,started_at:"2026-10-16T00:00:00Z",observed_at:"2026-10-16T00:01:00Z",last_recorded_at:"2026-10-16T00:01:00Z",ended_at:"2026-10-16T00:01:00Z",elapsed_seconds:60,call_counts:{total:2,completed:2,pending:0,failed:0},source_count:1,sources:[{id:"source",title:"Actual private filename <script>",bound_revision:1,current_revision:1}],next_source_cursor:null,business_receipt_count:1,receipts:[{id:"actual-receipt",operation:"evidence.claim.record",subject_id:"claim",subject_revision:1}],next_receipt_cursor:null,steps:[{id:"step",sequence:1,at:"2026-10-16T00:01:00Z",kind:"run_state",tool:null,skill:null,version:null,status:"partial"}],next_before:null};
const render=value=>renderToStaticMarkup(React.createElement(RunProcess,{value,api:()=>{throw new Error("Rendering cannot fetch or execute");},root:"v1/agent-runs"}));
test("过程保留真实部分结果与提交记录，绑定依据转义且不渲染模型原文",()=>{
 const html=render({...value,model_text:"PRIVATE REASONING",tool_arguments:"PRIVATE PARAMETERS"});
 for(const text of ["处理过程","1 分 0 秒","已提交 1 条动作","actual-receipt","仍有待完成事项","Actual private filename &lt;script&gt;","步骤返回不等于业务批准"]) assert.ok(html.includes(text),text);
 for(const secret of ["PRIVATE REASONING","PRIVATE PARAMETERS","<script>"]) assert.ok(!html.includes(secret));
});
test("空过程与旧终态如实显示，等待不会误显示已完成",()=>{
 assert.equal(render(undefined),"");
 const html=render({...value,status:"waiting_input",ended_at:null,elapsed_seconds:null,receipts:[],business_receipt_count:0,sources:[],steps:[]});
 assert.match(html,/等待你的答复或确认/); assert.match(html,/尚无已登记的处理步骤/); assert.match(html,/含等待/);
 assert.match(render({...value,status:"failed",ended_at:null,elapsed_seconds:null}),/结束时刻未记录/);
});

const { conversationProgress } = load(path.join(root, "src/lib/run-process.ts"));
const event = (sequence, kind, extra={}) => ({id:`step-${sequence}`,sequence,kind,at:value.started_at,tool:null,skill:null,version:null,status:null,...extra});
test("重复查询按工具分别计算返回数，保留跨页返回与未返回的尝试", () => {
 const entries = conversationProgress([
   event(1,"accepted"), event(2,"context_projected"), event(3,"model_started"),
   event(4,"skill_loaded",{skill:"work_management"}),
   event(5,"tool_finished",{tool:"assistant.search"}), event(6,"tool_started",{tool:"memory.search"}),
   event(7,"tool_finished",{tool:"memory.search"}), event(8,"tool_started",{tool:"assistant.search",arguments:"PRIVATE INPUT"}),
   event(9,"text_delta",{text:"SECRET"}), event(10,"finished",{status:"partial"}),
 ]);
 assert.deepEqual(entries.map(e => [e.text,e.returned,e.pending]), [
   ["使用「项目行动与承诺」",0,0],["查找公司资料",1,0],["查找个人记忆",1,0],["查找公司资料",0,1],
 ]);
 assert.doesNotMatch(JSON.stringify(entries), /PRIVATE INPUT|SECRET|work_management/);
});
test("活动按时间显示，运行结束仍可展开实际动作", () => {
 const inline = (status, steps) => renderToStaticMarkup(React.createElement(RunProcess,{value:{...value,status,steps},api:async()=>{},root:"v1/agent-runs",presentation:"conversation"}));
 const steps=[event(1,"model_started"),event(2,"tool_started",{tool:"assistant.search"}),event(3,"tool_finished",{tool:"assistant.search"}),event(4,"tool_started",{tool:"assistant.search"})];
 const running=inline("running",steps);assert.match(running,/查找公司资料…/);assert.match(running,/1 次返回 · 1 次进行中/);assert.doesNotMatch(running,/<details[^>]*open=/);
 const partial=inline("partial",steps);assert.match(partial,/部分完成/);assert.match(partial,/1 次返回 · 1 次未见返回/);assert.doesNotMatch(partial,/actual-receipt|PRIVATE|上下文计量/);
 assert.match(inline("completed",steps),/处理完成/);assert.match(inline("completed",steps),/查找公司资料/);assert.doesNotMatch(inline("running",[event(1,"model_started")]),/<details/);
});
test("操作失败和资料拒绝保留，常规准备与重复的模型调用不占步骤", () => {
 const rows=conversationProgress([event(1,"context_projected"),event(2,"context_projected",{status:"rejected"}),event(3,"model_started"),event(4,"model_unavailable"),event(5,"reconciliation_required"),event(6,"unknown_event",{tool:"SECRET TOOL"})]);
 assert.deepEqual(rows.map(r=>r.text),["所需资料未能载入","模型暂不可用","调用结果待核对"]);
});
test("门面工具按 facade_kind 展示具体可读步骤名称", () => {
 const rows = conversationProgress([
   event(1, "tool_started", { tool: "workspace.search", facade_kind: "web" }),
   event(2, "tool_finished", { tool: "workspace.search", facade_kind: "web" }),
   event(3, "tool_started", { tool: "workspace.inspect", facade_kind: "project_status" }),
   event(4, "tool_finished", { tool: "workspace.inspect", facade_kind: "project_status" }),
 ]);
 assert.deepEqual(rows.map(r => [r.text, r.returned, r.pending]), [
   ["搜索公开资料", 1, 0],
   ["读取项目状态", 1, 0],
 ]);
});

function metric(overrides={}) {
 return {version:1,window:32000,window_configured:false,reserve:6000,focus:26000,
  estimated_input_tokens:16000,admission_tokens:18400,actual_input_tokens:20000,actual_output_tokens:10,
  segments:{system:{estimated_tokens:9000,actual_tokens:null},tools:{estimated_tokens:4000,actual_tokens:null},skills:{estimated_tokens:0,actual_tokens:null},envelope:{estimated_tokens:1000,actual_tokens:null},history:{estimated_tokens:1000,actual_tokens:null},loop:{estimated_tokens:1000,actual_tokens:null}},
  estimation_error_ratio:.2,estimation_error_streak:2,calibration_factor:1.15,estimation_basis:"first_call_estimate",
  cache:{read_tokens:5000,creation_tokens:0,read_hit_ratio:.25,reporting:"positive_usage_reported",status:null,input_includes_cache:true},
  cleanup:{triggered:true,applied:true,minimum_tokens:5200,before_tokens:32000,after_tokens:26000,saved_tokens:6000,candidate_saved_tokens:6000,eligible_results:2,protected_results:4,retained_latest_results:2,replaced_results:2,cache_invalidation_from_message:2,reason:"minimum_reached"},cleanup_count:3,
  history:{carried:3,kept:2,updated:1,hidden:1,unclassified:0,truncated:1,directories:0},
  work_state:{revision:7,context_incomplete:false,item_counts:{constraints:1,exclusions:2,focus_objects:1,citations:3}},
  run_budget:{limit:100000,used:9000,held:1000,remaining:90000},context_incomplete:false,call_state:"completed",usage_status:"recorded",isolation:"main",
  warnings:["fixed_over_half_focus","cleanup_more_than_twice","persistent_estimation_error"],
  reductions_count:1,reductions:[{kind:"older_tool_result",field:"messages[2]",recoverable:true}],missing_count:0,missing:[],...overrides};
}
function metricStep(sequence=2, overrides={}) {return event(sequence,"context_observed",{context_metrics:metric(overrides)});}
test("原运行过程默认一行收起携带和省略，展开包含实际指标且不渲染未选字段",()=>{
 const html=render({...value,steps:[metricStep(2,{private_body:"PRIVATE SOURCE",charged_tokens:999999})]});
 assert.match(html,/携带历史 3 轮 · 工作状态第 7 版 · 本次新增省略 1 项/);
 assert.match(html,/<details aria-label="上下文携带与省略详情"[^>]*>/);
 assert.doesNotMatch(html,/<details aria-label="上下文携带与省略详情"[^>]*open=/);
 for(const text of ["模型窗口 W","32,000","预留 R","6,000","聚焦上限 F","26,000","本次实际输入","20,000","5,000","25%","各段计量","受保护结果","可按当前权限续读","因权限隐藏","已记账"])assert.ok(html.includes(text),text);
 for(const hidden of ["PRIVATE SOURCE","999999"])assert.ok(!html.includes(hidden),hidden);
 assert.ok(!html.includes(">0%</dd>"));
});
test("四类告警只用实际事件标记，未知用量不会显示为0或预约实测",()=>{
 const metrics=metric({actual_input_tokens:null,actual_output_tokens:null,usage_status:"unavailable",call_state:"unknown",cache:{read_tokens:0,creation_tokens:0,read_hit_ratio:null,reporting:"zero_or_unreported",status:null,input_includes_cache:true},context_incomplete:true,warnings:["fixed_over_half_focus","context_incomplete","cleanup_more_than_twice","persistent_estimation_error","PRIVATE WARNING"],missing_count:1,missing:[{field:"work_state.constraints",estimated_tokens:9000}]});
 const html=render({...value,steps:[event(2,"context_admission_observed",{context_metrics:metrics})]});
 for(const text of ["4 项告警","本次模型调用已停止","已清理超过 2 次","连续至少两次","调用实际用量尚未核实","未装入的必需内容","约束","未知","0 无法区分"])assert.ok(html.includes(text),text);
 assert.ok(!html.includes("PRIVATE WARNING"));
 assert.ok(!html.includes("999,999"));
});
test("上下文指标留在运行记录，聊天中隐藏计量",()=>{
 const html=renderToStaticMarkup(React.createElement(RunProcess,{value:{...value,steps:[metricStep()]},api:()=>{throw Error("Rendering must not execute");},root:"v1/agent-runs",presentation:"conversation"}));
 assert.doesNotMatch(html,/上下文携带与省略详情|本次新增省略/);
 assert.ok(!html.includes("actual-receipt"));assert.ok(!html.includes("Actual private filename"));
 const legacy=render({...value,steps:[event(1,"model_started")]});
 assert.ok(!legacy.includes("上下文携带与省略详情"));
});
test("后续页可展示较早调用，最近摘要按实际步骤顺序且不合计每次重复携带",()=>{
 const html=render({...value,steps:[metricStep(8,{history:{carried:2},reductions_count:0}),metricStep(3,{history:{carried:5},reductions_count:4})]});
 assert.match(html,/携带历史 2 轮.*本次新增省略 0 项/);
 assert.match(html,/较早计量 · 步骤 3/);
 assert.ok(!html.includes("携带历史 7 轮"));
});

test("主调用摘要不被较晚只读抽取的未知工作状态替代，子任务计量独立标注",()=>{
 const html=render({...value,steps:[metricStep(8,{history:{carried:3},isolation:"main"}),metricStep(9,{history:null,work_state:null,isolation:"assistant_extract"})]});
 assert.match(html,/携带历史 3 轮/);assert.match(html,/最近主调用计量 · 步骤 8/);assert.match(html,/其他计量 · 步骤 9 · 证据抽取/);
});


test("撤回过程引导查看实际记录，保留内容的结果独立展示", () => {
 const html=render({...value,reverted:true});
 assert.match(html,/撤回已办理，请核对实际结果/);
 const conversation=renderToStaticMarkup(React.createElement(RunProcess,{value:{...value,reverted:true},api:async()=>{},root:"v1/agent-runs",presentation:"conversation"}));
 assert.match(conversation,/撤回已办理/);
});

// W19 (P259): the run trace panel.
const { RunTraceBody } = load(path.join(directory, "run-trace.tsx"));
const trace = {
  version: 1,
  run: { run_id: "run-trace-1", status: "completed", error_code: null, trigger: "conversation", request_id: "req-1", started_at: value.started_at, ended_at: value.ended_at, prompt_versions: { main: "2.1.1-h2-draft" }, reply_profile: null, nodes_recorded: true },
  summary: { model_calls: 2, model_calls_failed: 0, model_resends: 0, model_failovers: 0, tool_calls: 1, tool_failures: 0, node_attempts: 3, input_tokens: 20000, output_tokens: 400, cache_read_tokens: 15000, skills_loaded: 1, context_incomplete: 0 },
  time: { wall_ms: 30000, waiting_input_ms: 0, active_ms: 30000, model_ms: 18000, first_output_ms: 2100, tool_ms: 2600, node_ms: 27000, queue_ms: 200, lease_ms: 0, node_overhead_ms: 6400, overhead_by_node: { prepare_context: 5000 }, subtask_ms: 0, unattributed_ms: 9400, gap_ms: 2800 },
  nodes: [{ sequence: 3, ended_at: value.ended_at, graph: "main", node: "prepare_context", work_call_id: null, attempt: 1, queued_ms: 120, lease_ms: 0, duration_ms: 5000, outcome: "completed", error_code: null }],
  model_calls: [{ call_id: "c1", at: value.started_at, isolation: "main", model_version: "MiniMax-M3", state: "completed", error_code: null, input_tokens: 9000, output_tokens: 150, cache_read_tokens: 0, cache_hit_ratio: 0, streamed: true, headers_ms: 900, first_output_ms: 2100, total_ms: 6000, requested_tools: ["result.read"], failover: false, skills: [{ key: "work_management", version: "0.1.18-draft" }], context: { window: 200000, focus: 60000, estimated_input_tokens: 9100, segments: { system: 3600, tools: 3600, skills: 26, envelope: 538, history: null, loop: null }, cache_read_tokens: 0, cache_creation_tokens: 0, cleanup_applied: false, cleanup_saved_tokens: null, history: {}, work_state_items: {}, prefix: { basis: "first_call", first_changed: null, expected_reusable_tokens: null, stable_prefix_tokens: 7200, reason: "first_call_in_run" }, warnings: [], reductions: 0 } }],
  tools: [{ call_id: "t1", subtask: null, tool: "result.read", facade_kind: null, started_at: value.started_at, finished_at: value.ended_at, duration_ms: 2600, outcome: "completed", code: null, reason_key: null }],
  context: { projected: [{ sequence: 2, at: value.started_at, fields: ["goal", "work_state"], omitted: [], issues: [] }], skills_loaded: [] },
  findings: [{ code: "node_overhead", impact_ms: 6400, message: "节点内除模型和工具外的处理共 6.4 秒", evidence: {} }],
};
test("耗时与调用链列出节点、模型调用、工具、注入字段与可能原因，只有名称与数字", () => {
  const html = renderToStaticMarkup(React.createElement(RunTraceBody, { trace }));
  for (const text of ["活动耗时", "30.0 秒", "整理上下文", "MiniMax-M3", "首个输出 2.1 秒", "system 3600", "work_management@0.1.18-draft", "要求调用：result.read", "result.read", "goal、work_state", "节点内除模型和工具外的处理共 6.4 秒", "节点外间隔 2.8 秒"]) assert.ok(html.includes(text), text);
});
test("处理过程里有按需读取的“耗时与调用链”，渲染时不发请求", () => {
  assert.match(render(value), /耗时与调用链/);
});

test("运行中的对话显示计划步骤并逐项打勾，结束后收起", () => {
 const plan={plan_steps:[{step_id:"a",tool:"assistant.search",status:"done",turn:1},{step_id:"b",tool:"project.status.read",status:"in_progress",turn:1},{step_id:"c",tool:"assistant.search",status:"pending",turn:2}]};
 const inline=(status)=>renderToStaticMarkup(React.createElement(RunProcess,{value:{...value,status,steps:[event(1,"model_started")],working_state:{...(value.working_state??{}),...plan}},api:async()=>{},root:"v1/agent-runs",presentation:"conversation"}));
 const running=inline("running");
 assert.match(running,/我准备这样做 · 已完成 1\/3/); assert.match(running,/data-status="done"><i aria-hidden="true">✓<\/i>/);
 assert.doesNotMatch(inline("completed"),/我准备这样做/);
});
