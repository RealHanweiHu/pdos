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
  useMemo(callback, dependencies) { return hooks ? callback() : React.useMemo(callback, dependencies); },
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
    : specifier === "@phosphor-icons/react" ? Object.fromEntries(["ArrowClockwise", "Check", "CaretRight", "X"].map(key => [key, () => React.createElement("svg")]))
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { fileName:filename, compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText, filename);
  return loaded.exports;
}

const { ProjectGovernance } = load(path.join(directory,"project-governance.tsx"));
const fields={categoryId:"11111111-1111-4111-8111-111111111111",productId:"22222222-2222-4222-8222-222222222222",projectId:"33333333-3333-4333-8333-333333333333",principalId:"44444444-4444-4444-8444-444444444444"};
const gate={stage_id:null,state:"UNKNOWN",checks:[],maturity:{engineering:{state:"UNKNOWN",detail:"unknown"},manufacturing:{state:"UNKNOWN",detail:"unknown"},delivery:{state:"UNKNOWN",detail:"unknown"}},required_source_read_set:[]};
const data={project_id:fields.projectId,product_revision:1,project_revision:1,revision:0,template:null,stages:[],current_stage:null,completed:false,gate,next_gate:null,health:{label:"待核对",reason:"尚未采用"},timeline:{task_key:null,baseline:null,forecast:null,commitments:[],actual:null},can_manage:true,templates:[{id:"standard@1",name:"完整开发",stages:[]}],plan:null,history:[],release_packages:[],release_packages_cursor:null};
function elements(tree,predicate){if(!tree||typeof tree!=="object")return [];if(Array.isArray(tree))return tree.flatMap(v=>elements(v,predicate));return [...(predicate(tree)?[tree]:[]),...elements(tree.props?.children,predicate)];}
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function mounted(api,callback,broken=false){
 const original=globalThis.localStorage;const entries=new Map();
 globalThis.localStorage={getItem:k=>entries.get(k)??null,setItem:(k,v)=>{if(broken)throw Error("quota");entries.set(k,v);}};
 const state={index:0,values:[],effects:[]};
 const render=()=>{hooks=state;state.index=0;state.effects=[];try{return ProjectGovernance({...fields,api});}finally{hooks=null;}};
 try{render();state.effects.forEach(f=>f());await tick();await callback(render,entries);}finally{globalThis.localStorage=original;}
}
for(const status of [undefined,409])test(`failed stage confirmation ${status??"network"} releases modal and retains exact request for retry`,async()=>{
 const writes=[];let fail=true;
 await mounted(async(path,body)=>{
  if(!body)return structuredClone(data);
  writes.push({path,body});
  if(path.endsWith("preview"))return {command:{...body,payload:{...body.payload,confirmation_token:"fixed-token"}},review:{operation:body.operation,name:"Synthetic",reason:body.payload.reason,effect:"Synthetic stage adoption"}};
  if(fail){fail=false;throw Object.assign(Error("synthetic failure"),{status});}
  return {id:"receipt",subject_type:"project_governance"};
 },async(render,entries)=>{
  elements(render(),e=>e.type==="textarea")[0].props.onChange({target:{value:"synthetic reason"}});
  await elements(render(),e=>e.props?.children==="采用模板")[0].props.onClick();await tick();
  const confirm=elements(render(),e=>e.props?.children==="确认")[0];assert.ok(confirm);await confirm.props.onClick();await tick();
  let tree=render();assert.equal(elements(tree,e=>e.type?.name==="DetailSheet").length,0);
  const retry=elements(tree,e=>e.props?.children==="重试")[0];assert.ok(retry);assert.equal(retry.props.disabled,false);
  const cached=JSON.parse([...entries.values()][0]);assert.equal(cached.pending.stage,"execute");
  await retry.props.onClick();await tick();assert.deepEqual(writes[2].body,writes[1].body);assert.equal(JSON.parse([...entries.values()][0]).pending,null);
 });
});
test("stage storage failure prevents every network command",async()=>{
 const writes=[];await mounted(async(path,body)=>{if(body)writes.push(body);return structuredClone(data);},async(render)=>{
  elements(render(),e=>e.type==="textarea")[0].props.onChange({target:{value:"synthetic reason"}});
  await elements(render(),e=>e.props?.children==="采用模板")[0].props.onClick();await tick();
  assert.equal(writes.length,0);assert.ok(elements(render(),e=>e.props?.role==="alert"&&e.props.children.includes("未提交")).length);
 },true);
});

test("stage review binds the selected fixed metric projections and their source versions",async()=>{
 const source={artifact_id:"metric-source",expected_revision:3};
 const stage={id:"stage-evt",key:"evt",name:"EVT",rules:[],status:"current"};
 const metric={key:"evt_pass",name:"EVT 合格率",minimum_percent:95,state:"unmet",percent:90,rule_version:"fixed_test_coverage_pass_percent@1"};
 const actual={...structuredClone(data),template:{id:"framework",name:"完整开发"},current_stage:stage,stages:[stage],bindings:{},gate:{...gate,state:"READY",stage_id:stage.id,review_metrics:[metric]},metric_inputs:{items:[{id:"projection-1",revision:1,run_id:"test-run-1",run_revision:6,result:"pass",final:true,basis_sha256:"fixed",required_source_read_set:[source]}],has_more:false},plan_tasks:[]};
 const writes=[];
 await mounted(async(path,body)=>{
  if(!body)return path.includes("review-inputs")?actual.gate:actual;
  writes.push(body);
  return {command:{...body,payload:{...body.payload,confirmation_token:"fixed-token"}},review:{operation:body.operation,name:"Synthetic review",reason:body.payload.reason,effect:"Fixed stage submission",gate:actual.gate}};
 },async(render)=>{
  elements(render(),e=>e.type==="textarea")[0].props.onChange({target:{value:"actual bound metric review"}});
  const selection=elements(render(),e=>e.type==="input"&&e.props.type==="checkbox")[0];
  assert.ok(selection);selection.props.onChange({target:{checked:true}});
  await elements(render(),e=>e.props?.children==="提交评审")[0].props.onClick();await tick();
  assert.deepEqual(writes[0].payload.metric_bindings,[{key:"evt_pass",projections:[{id:"projection-1",revision:1}]}]);
  assert.deepEqual(writes[0].source_read_set,[source]);
  assert.equal(writes[0].operation,"work.stage.review.submit");
 });
});

test("D682 gate preflight summarizes missing exit checks/metrics and hands structured prompt to Pai",async()=>{
 const { summarizeGatePreflight } = load(path.join(webRoot,"src/lib/project-governance.ts"));
 const stage={
  id:"stage-dvt",
  key:"dvt",
  name:"DVT 设计验证",
  rules:[],
  freeze_points:[{key:"design_bom_freeze",name:"设计定型与 BOM v1.0 冻结",scope:"冻结工程 BOM v1.0 与安规认证样机状态"}],
  status:"current",
 };
 const sample={
  ...structuredClone(data),
  current_stage:stage,
  stages:[stage],
  plan:{id:"plan-1",revision:2},
  baseline:null,
  specification:{id:"def-1",revision:1,title:"规格书",state:"draft",receipt_id:null,source_status:"current",open_items:[]},
  gate:{
   ...gate,
   state:"BLOCKED",
   stage_id:stage.id,
   checks:[
    {key:"bom",label:"BOM v1.0",state:"READY",detail:"已通过"},
    {key:"rel",label:"可靠性报告",state:"UNKNOWN",detail:"尚缺高低温报告"},
    {key:"cert",label:"强制认证报告",state:"BLOCKED",detail:"EMC 辐射超标未闭环"},
   ],
   review_metrics:[{key:"fpy",name:"首测直通率",minimum_percent:95,state:"unmet",percent:88.5}],
  },
 };
 const preflight=summarizeGatePreflight(sample);
 assert.equal(preflight.readyCount,1);
 assert.equal(preflight.totalChecks,3);
 assert.equal(preflight.blockedChecks.length,1);
 assert.equal(preflight.unknownChecks.length,1);
 assert.equal(preflight.freezePoints.length,1);
 assert.equal(preflight.specUnfrozen,true);
 assert.equal(preflight.baselineUnapproved,true);
 assert.match(preflight.paiPrompt,/EMC 辐射超标未闭环/);
 assert.match(preflight.paiPrompt,/首测直通率/);
 assert.match(preflight.paiPrompt,/设计定型与 BOM v1\.0 冻结/);
});

test("D820 decision card passes with prefilled conditions, the plan baseline and the current basis",async()=>{
 const stage={id:"stage-plan",key:"planning",name:"计划",rules:["baseline"],status:"current"};
 const owner=fields.principalId,peer="55555555-5555-4555-8555-555555555555";
 const actual={...structuredClone(data),template:{id:"small-change@1",name:"小改项目"},current_stage:stage,stages:[stage,{id:"stage-design",key:"design",name:"设计",rules:[],status:"upcoming"}],bindings:{},plan_tasks:[],
  plan:{id:"plan-1",revision:2,finish:{forecast:"2027-01-20T10:00:00+00:00",baseline:"2027-01-15T10:00:00+00:00"}},
  gate:{...gate,state:"UNKNOWN",stage_id:stage.id,review_current:false,checks:[{key:"baseline",label:"当前计划的具名批准基线",state:"UNKNOWN",detail:"x"},{key:"rel",label:"可靠性报告",state:"BLOCKED",detail:"y"}]},
  review:{id:"review-1",revision:3,stage_id:stage.id,submitted_at:"2026-12-01T00:00:00Z"},
  decision:{basis_digest:"a".repeat(64),basis_changes:[{key:"rel",label:"可靠性报告",before:"UNKNOWN",after:"BLOCKED"}],baseline_plan:{id:"plan-1",revision:2},
   conditions:[{check_key:"rel",label:"可靠性报告",state:"BLOCKED",owner_id:owner,due_date:"2026-12-22"}],open_checks:1,next_stage_name:"设计",people:[{id:owner,name:"负责人"},{id:peer,name:"同事"}]}};
 const writes=[];
 await mounted(async(path,body)=>{if(!body)return actual;writes.push(body);return {command:{...body,payload:{...body.payload,approval_token:"fixed-token-fixed-token"}},review:{operation:body.operation,name:"x",reason:body.payload.reason,effect:"x",outcome:"approved",stage_name:"计划",conditions:[{...actual.decision.conditions[0],owner_id:peer}],baseline:{plan:{revision:2}}}};},async(render)=>{
  const decision=()=>{const element=elements(render(),e=>e.type?.name==="StageDecision")[0];assert.ok(element,"decision card at the top");return element.type(element.props);};
  const card=decision();
  assert.equal(card.props.label,"阶段决定");assert.match(card.props.conclusion,/依据有变化/);
  const text=JSON.stringify(card,(key,value)=>key==="_owner"||key==="_store"?undefined:value);
  assert.match(text,/可靠性报告：/);assert.match(text,/比上版基线晚 5 天/);
  elements(card,e=>e.type==="select")[0].props.onChange({target:{value:peer}});
  elements(decision(),e=>e.type==="textarea")[0].props.onChange({target:{value:"带条件通过计划阶段"}});
  await elements(decision(),e=>e.props?.children==="带条件通过，进入下一阶段")[0].props.onClick();await tick();
  const payload=writes[0].payload;
  assert.equal(writes[0].operation,"work.stage.decide");
  assert.deepEqual(payload.conditions,[{check_key:"rel",owner_id:peer,due_date:"2026-12-22"}]);
  assert.deepEqual(payload.plan,{id:"plan-1",revision:2});
  assert.equal(payload.basis_digest,"a".repeat(64));
  const summary=elements(render(),e=>e.type?.name==="PreparedSummary")[0];assert.ok(summary);
  assert.match(summary.type(summary.props).props.conclusion,/带条件通过计划，1 项转入下一阶段跟进/);
 });
});

test("D823 review pack is assembled for the owner and submits in one step with its bound package",async()=>{
 const stage={id:"stage-concept",key:"concept",name:"概念",rules:[],status:"current"};
 const pack={stage_id:stage.id,stage_name:"概念",gate_state:"UNKNOWN",ready:2,total:3,gaps:[{key:"rel",label:"可靠性报告",state:"BLOCKED"}],release_package:{id:"pkg-1",revision:4},review_date:"2026-12-14T10:00:00+00:00",milestone_done:false,trigger:"date",basis:"weekdays_estimate"};
 const actual={...structuredClone(data),template:{id:"small-change@1",name:"小改项目"},current_stage:stage,stages:[stage],bindings:{},plan_tasks:[],review:null,review_pack:pack,
  gate:{...gate,state:"UNKNOWN",stage_id:stage.id,checks:[{key:"a",label:"A",state:"READY",detail:"x"},{key:"b",label:"B",state:"READY",detail:"x"},{key:"rel",label:"可靠性报告",state:"BLOCKED",detail:"y"}]}};
 const writes=[],reads=[];
 await mounted(async(path,body)=>{if(!body){reads.push(path);return path.includes("/review-inputs")?{...actual.gate,required_source_read_set:[]}:actual;}writes.push(body);return {command:{...body,payload:{...body.payload,confirmation_token:"fixed-token-fixed-token"}},review:{operation:body.operation,name:"x",reason:body.payload.reason,effect:"x",stage_name:"概念"}};},async(render)=>{
  const card=()=>{const element=elements(render(),e=>e.type?.name==="ReviewPackCard")[0];assert.ok(element,"review pack card");return element.type(element.props);};
  const shown=card();
  assert.equal(shown.props.label,"阶段评审");
  assert.match(shown.props.conclusion,/2\/3 项就绪，1 项未就绪可在决定时带条件通过/);
  assert.deepEqual(shown.props.lines[0],["为什么现在","阶段评审日临近"]);
  await elements(shown,e=>e.props?.children==="提交评审")[0].props.onClick();await tick();
  assert.ok(reads.some(path=>path.includes("/review-inputs?package_id=pkg-1")),"evidence read for the bound package");
  assert.equal(writes[0].operation,"work.stage.review.submit");
  assert.deepEqual(writes[0].payload.release_package,{id:"pkg-1",revision:4});
  assert.equal(writes[0].payload.stage_id,stage.id);
  assert.match(writes[0].payload.reason,/按系统备好的概念评审包提交/);
 });
});
