"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowClockwise, Check, CaretRight } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { categoryTransport } from "@/lib/category-transport";
import { refusedOutright } from "@/lib/named-command";
import { utcText, type ProjectApi } from "@/lib/project-plan-view";
import { gateStateNames, summarizeGatePreflight, type Governance, type GateFact, type GateCheck, type StageFollowUp } from "@/lib/project-governance";
import { nativePilotMetricWarnings } from "@/lib/native-pilots";
import styles from "./project-governance.module.css";
import { SpecificationFreeze } from "./specification-freeze";
import { DecisionSummary } from "@/components/ui/decision-summary";
import { ReviewPackCard, StageConditionResolution, StageRiskCosign, StageDecision, changeText, decisionFields, finishLine, packReason, type ConditionEdits } from "./stage-decision";
import type { BasisChange, StageCondition } from "@/lib/project-governance";

type Command={command_id:string;idempotency_key:string;operation:string;product_id:string;expected_revision:number;source_read_set:{artifact_id:string;expected_revision:number}[];payload:Record<string,unknown>};
type Prepared={command:Command;review:{operation:string;name:string;on_behalf_of?:string;label?:string;reason:string;effect:string;stage_name?:string;outcome?:string;gate?:GateFact;template?:{name:string;stages:{name:string}[]};plan?:{revision:number};forecast?:{latest_finish?:string|null};task_dates?:Record<string,{latest_finish?:string|null}>;previous_baseline?:{forecast?:{latest_finish?:string|null};task_dates?:Record<string,{latest_finish?:string|null}>}|null;baseline?:{plan:{revision:number}};conditions?:StageCondition[];basis_refixed?:{changes:BasisChange[]};task_title?:string;waiver?:{outcome:{name:string};framework:{revision:number};definition:{revision:number}};follow_ups?:StageFollowUp[]};confirmation_token?:string};
type Pending={stage:"preview"|"execute";command:Command};
/** The latest task finish a baseline fixes, else the plan forecast's (D850 J-13). */
function baselineFinish(value?:{forecast?:{latest_finish?:string|null};task_dates?:Record<string,{latest_finish?:string|null}>}|null){
 const dates=Object.values(value?.task_dates??{}).map(item=>item.latest_finish).filter((item):item is string=>!!item).sort();
 return dates.at(-1)??value?.forecast?.latest_finish??null;
}
function conditionLine(item:StageCondition,actorText:(id:string,fallback?:string)=>string=(_,fallback="项目成员")=>fallback){
 const parts=[item.label, `期限 ${item.due_date}`];
 const risk=item.risk_acceptance;
 if(risk) parts.push(`本人接受风险：${risk.reason}`);
 if(risk?.cosignature) parts.push(`${actorText(risk.cosignature.actor_id, "项目成员")}已会签：${risk.cosignature.reason}`);
 return parts.join(" · ");
}
function PreparedSummary({review,actorText}:{review:Prepared["review"];actorText?:(id:string,fallback?:string)=>string}){
 if(review.operation==="work.baseline.approve"&&review.plan)return <DecisionSummary label="基线批准" conclusion={`批准当前计划 v${review.plan.revision} 为基线`} lines={[["完工",finishLine({forecast:baselineFinish(review),baseline:baselineFinish(review.previous_baseline)})],["会改什么","以后的延期、提前都和这版基线比"]]}/>;
 if(review.operation!=="work.stage.decide")return null;
 const conditions=review.conditions??[];
 const approved=review.outcome==="approved";
 return <DecisionSummary label="阶段决定" tone={approved&&!conditions.length?"ok":"warn"} conclusion={!approved?`退回${review.stage_name??"本阶段"}评审`:conditions.length?`带条件通过${review.stage_name??"本阶段"}，${conditions.length} 项转入下一阶段跟进`:`批准${review.stage_name??"本阶段"}，进入下一阶段`}
  lines={[...(review.baseline?[["同时批准",`当前计划 v${review.baseline.plan.revision} 为基线`] as [string,string]]:[]),...(review.basis_refixed?[["依据",`按当前依据重新固定（提交后 ${review.basis_refixed.changes.length} 处变化）`] as [string,string]]:[])]}
  first={conditions.length?{title:"跟进项",items:conditions.map(item=>conditionLine(item,actorText))}:review.basis_refixed?.changes.length?{title:"提交后的变化",items:review.basis_refixed.changes.map(changeText)}:undefined}/>;
}
const actions:Record<string,string>={"work.outcome.bind":"确认成果依据","work.stage.risk.cosign":"具名会签风险","work.stage.condition.resolve":"办理遗留条件","work.stage.adopt":"采用阶段模板","work.baseline.approve":"批准当前计划基线","work.stage.review.submit":"提交阶段评审","work.stage.decide":"阶段决定","work.stage.milestone.bind":"关联门禁里程碑","work.outcome.waive":"豁免条件成果"};

function FrameworkReview({value}:{value:GateFact}) {
 const review = value.framework_review;
 if (!review?.redlines.length) return null;
 return <section className={styles.history}><h3>框架更新后新增的红线</h3><p>v{review.from.revision} → v{review.to.revision}</p><ul>{review.redlines.map(item => <li key={item.key}>{item.name}</li>)}</ul></section>;
}
type EvidenceRef = {id:string;revision:number;name?:string};
function EvidenceBinding({check,onBind,disabled}:{check:GateCheck;onBind?:(check:GateCheck,ref:EvidenceRef)=>void;disabled?:boolean}){
 const [id,setId]=useState(""),[revision,setRevision]=useState("1");
 const candidate=check.suggestion;
 if(!check.bindable && !candidate)return null;
 return <>
   {candidate&&<div><p>候选依据 · {candidate.name?.trim() || "最新版记录"}</p>
      {onBind&&<Button size="xs" disabled={disabled} onClick={()=>onBind(check,candidate)}>确认此依据</Button>}</div>}
   {onBind&&<details><summary>指定证据版本</summary><div className={styles.formRow}>
     <label>记录 ID<input value={id} onChange={event=>setId(event.target.value.trim())}/></label>
     <label>版本<input type="number" min={1} step={1} value={revision} onChange={event=>setRevision(event.target.value)}/></label>
     <Button size="xs" disabled={disabled || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id) || !/^[1-9]\d*$/.test(revision)} onClick={()=>onBind(check,{id,revision:Number(revision)})}>绑定此版本</Button>
   </div></details>}
 </>;
}
function Checks({value,onBind,disabled}:{value:GateFact;onBind?:(check:GateCheck,ref:EvidenceRef)=>void;disabled?:boolean}) {return <div className={styles.checks}>{value.checks.map(c=><details key={c.key}><summary><span>{c.label}</span><span data-state={c.state}>{gateStateNames[c.state]}</span></summary><p>{c.detail}</p><EvidenceBinding check={c} onBind={onBind} disabled={disabled}/>{(c.key.startsWith("follow_up:") || c.key.startsWith("condition:")) && c.ref != null && <p>期限 {(c.ref as StageFollowUp).due_date}</p>}{c.assessment&&<ul>{[...c.assessment.blocked,...c.assessment.unknown].map((v,i)=><li key={i}>{v}</li>)}</ul>}{c.scope&&<p>{c.purpose} · {c.scope.quantity??"数量未知"} {c.scope.unit} · {c.scope.site??c.scope.regions?.join("、")??"地点未知"}</p>}</details>)}</div>;}
function Maturity({name,value}:{name:string;value:GateCheck}) {return <section><h3>{name}</h3><p data-state={value.state} title={value.detail}>{gateStateNames[value.state]}</p>{!!value.decisions?.length&&<small>{value.decisions.length} 项签核</small>}</section>;}

function GatePreflight({data,onAskPai,onPrefillReady}:{data:Governance;onAskPai?:(prompt?:string)=>void;onPrefillReady?:(summary:string)=>void}) {
 const preflight = summarizeGatePreflight(data);
 if (!preflight) return null;
 return <section className={styles.history} aria-label="门禁评审预检">
  <div className={styles.titleRow}>
   <h3>评审前检查 · {preflight.stageName}</h3>
   <span>{`出口项 ${preflight.readyCount}/${preflight.totalChecks} 就绪${preflight.metricsTotal ? ` · 指标 ${preflight.metricsMet}/${preflight.metricsTotal} 达标` : ""}`}</span>
  </div>
  <p className={styles.muted}>
   {preflight.readyForSubmit
    ? "本阶段硬性出口条件已齐备，可生成评审摘要并提交阶段评审（评审决定仍须负责人本人签批）。"
    : `尚有 ${preflight.blockedChecks.length} 项阻塞、${preflight.unknownChecks.length} 项待补齐证据${preflight.pendingMetrics.length ? `、${preflight.pendingMetrics.length} 项指标未达标` : ""}${preflight.specUnfrozen ? "（规格尚未冻结）" : ""}${preflight.baselineUnapproved ? "（计划基线待批准）" : ""}。`}
  </p>
  {!!preflight.freezePoints.length && <ul>
   {preflight.freezePoints.map(fp => <li key={fp.key}><strong>冻结点 · {fp.name}</strong>：{fp.scope}</li>)}
  </ul>}
  <div className={styles.actions}>
   {onAskPai && <Button type="button" size="sm" variant={preflight.readyForSubmit ? "outline" : "default"} onClick={() => onAskPai(preflight.paiPrompt)}>{preflight.readyForSubmit ? "让小Pai起草评审提交包" : "让小Pai追讨缺项并打包评审"}</Button>}
   {preflight.readyForSubmit && data.can_manage && onPrefillReady && <Button type="button" size="sm" variant="ghost" onClick={() => onPrefillReady(`${preflight.stageName}阶段预检通过：出口条件 ${preflight.readyCount}/${preflight.totalChecks} 就绪${preflight.metricsTotal ? `，指标 ${preflight.metricsMet}/${preflight.metricsTotal} 满足` : ""}，提请门禁评审。`)}>填入标准评审说明</Button>}
  </div>
 </section>;
}

export function ProjectGovernance({api,categoryId,productId,projectId,principalId,onSaved,onAskPai,readVersion=0}:{api:ProjectApi;categoryId:string;productId:string;projectId:string;principalId:string;onSaved?:()=>void;onAskPai?:(prompt?:string)=>void;readVersion?:number}) {
 const scoped=useMemo(()=>categoryTransport(categoryId,api),[api,categoryId]);
 const storageKey=`pdos:governance:${principalId}:${categoryId}:${productId}:${projectId}`;
 const [data,setData]=useState<Governance|null>(null),[error,setError]=useState(""),[notice,setNotice]=useState(""),[busy,setBusy]=useState(false),[attempt,setAttempt]=useState(0);
 const [template,setTemplate]=useState("standard@1"),[packageId,setPackageId]=useState(""),[taskKey,setTaskKey]=useState(""),[reason,setReason]=useState("");
 const [waiverKey,setWaiverKey]=useState("");
 const [packageChoices,setPackageChoices]=useState<{id:string;inputs:Governance["metric_inputs"]}|null>(null);
 const [metricSelections,setMetricSelections]=useState<Record<string,string[]>>({});
 const [followUpDates,setFollowUpDates]=useState<Record<string,string>>({});
 const [conditionEdits,setConditionEdits]=useState<ConditionEdits>({});
 const [prepared,setPrepared]=useState<Prepared|null>(null),[pending,setPending]=useState<Pending|null>(null),[rejected,setRejected]=useState(false);
 const lock=useRef(false),alive=useRef(true);
 useEffect(()=>{alive.current=true;void Promise.resolve().then(()=>{if(!alive.current)return;try {const saved=JSON.parse(localStorage.getItem(storageKey)??"null");if(saved?.pending?.command?.product_id===productId&&saved.pending.command.payload.project_id===projectId)setPending(saved.pending);if(typeof saved?.reason==="string")setReason(saved.reason);}catch{}});return()=>{alive.current=false;};},[storageKey,productId,projectId]);
 useEffect(()=>{let active=true;void scoped<Governance>(`v1/products/${productId}/projects/${projectId}/governance`).then(v=>{if(v.project_id!==projectId)throw new Error("项目范围不一致，请刷新。");if(active){setData(v);setPackageId(v.bindings?.[v.current_stage?.id??""]?.release_package?.id??"");setError("");}}).catch(e=>{if(active){setData(null);setError(e.message);}});return()=>{active=false;};},[scoped,productId,projectId,attempt,readVersion]);
 const boundPackage=data?.bindings?.[data.current_stage?.id??""]?.release_package?.id??"";
 const hasMetrics=!!data?.gate.review_metrics?.length;
 const metricInputs=packageId===boundPackage ? data?.metric_inputs : packageChoices?.id===packageId ? packageChoices.inputs : undefined;
 useEffect(()=>{
  if(!hasMetrics || packageId===boundPackage)return;
  let active=true;
  const path=`v1/products/${productId}/projects/${projectId}/governance/review-inputs${packageId?`?package_id=${packageId}`:""}`;
  void scoped<GateFact & Pick<Governance,"metric_inputs">>(path).then(value=>{
   if(active)setPackageChoices({id:packageId,inputs:value.metric_inputs});
  },failure=>{if(active)setError(failure.message);});
  return ()=>{active=false;};
 },[scoped,productId,projectId,packageId,boundPackage,hasMetrics,attempt,readVersion]);
 function remember(value:Pending|null,text=reason,required=false){try{localStorage.setItem(storageKey,JSON.stringify({pending:value,reason:text}));}catch{if(required)throw new Error("浏览器无法保存本次填写，未提交。请检查浏览器存储设置后重试。");}setPending(value);}
 async function run(value:Pending){
  if(lock.current)return;lock.current=true;setBusy(true);setError("");setRejected(false);
  let committed=false;
  try{
   remember(value,reason,true);
   if(value.stage==="preview"){
    const result=await scoped<Prepared>("v1/commands/preview",value.command);
    if(result.command.command_id!==value.command.command_id||result.command.product_id!==productId||result.command.payload.project_id!==projectId||result.review.operation!==value.command.operation)throw new Error("确认信息不完整，请重试。");
    if(!alive.current)return;remember(null);setPrepared(result);
   }else{
    const receipt=await scoped<{id:string;subject_type:string}>("v1/commands",value.command);
    if(!receipt.id||receipt.subject_type!=="project_governance")throw new Error("保存结果未确认，请重试。");
    committed=true;if(!alive.current)return;remember(null);setPrepared(null);setNotice(`${actions[value.command.operation]}已完成。`);if(value.command.operation==="work.stage.decide"){setFollowUpDates({});setConditionEdits({});}setAttempt(v=>v+1);onSaved?.();
   }
  }catch(e){if(!alive.current)return;const failure=e as Error&{status?:number};setError(failure.message);if(value.stage==="execute")setPrepared(null);setRejected(!committed&&[400,401,403,404,409,422].includes(failure.status??0));if(!committed&&refusedOutright(failure.status)){setPrepared(null);try{remember(null);}catch{/* The refusal stays visible through the error. */}}if(failure.status===403||failure.status===401)setData(null);}
  finally{lock.current=false;if(alive.current)setBusy(false);}
 }
 function metricSelection(key:string){
  const stage=data?.current_stage?.id;
  return metricSelections[`${stage}:${key}`] ?? data?.bindings[stage ?? ""]?.metric_bindings?.[key]?.map(ref=>ref.id) ?? [];
 }
 async function prepare(operation:string,fields:Record<string,unknown>,options:{packageId?:string;reason?:string;immediate?:boolean}={}){
  if(!data||lock.current)return;
  // D823: the prepared review pack submits with its own bound package and a default note.
  const chosenPackage=options.packageId??packageId,note=(options.immediate ? options.reason || "" : reason.trim() || options.reason || "").trim();
  if(note.length<3){setError("请先填写说明（至少 3 个字）。");return;}
  lock.current=true;setBusy(true);setError("");
  try{
   const evidence=operation==="work.stage.review.submit"?await scoped<GateFact & Pick<Governance,"metric_inputs">>(`v1/products/${productId}/projects/${projectId}/governance/review-inputs${chosenPackage?`?package_id=${chosenPackage}`:""}`):data.gate;
   const inputs=("metric_inputs" in evidence ? (evidence as Pick<Governance,"metric_inputs">).metric_inputs : undefined)??metricInputs;
   const metricBindings=operation==="work.stage.review.submit" ? (data.gate.review_metrics??[]).flatMap(metric=>{
    const selected=metricSelection(metric.key);
    const references=selected.map(id=>{
     const input=inputs?.items.find(row=>row.id===id);
     if(!input)throw new Error("所选结果已失效，请重新选择。");
     return {id:input.id,revision:input.revision};
    });
    return references.length ? [{key:metric.key,...(metric.stage==="pvt" || data.current_stage?.key==="pvt" ? {pilot_results:references} : {projections:references})}] : [];
   }) : [];
   const metricReads=metricBindings.flatMap(binding=>("projections" in binding ? binding.projections : binding.pilot_results).flatMap(ref=>inputs!.items.find(row=>row.id===ref.id)!.required_source_read_set));
   const reads=[...new Map([...evidence.required_source_read_set,...metricReads].map(ref=>[ref.artifact_id,ref])).values()];
   const command:Command={command_id:crypto.randomUUID(),idempotency_key:crypto.randomUUID(),operation,product_id:productId,expected_revision:data.product_revision,source_read_set:reads,payload:{project_id:projectId,expected_project_revision:data.project_revision,expected_governance_revision:data.revision,reason:note,...fields,...(metricBindings.length?{metric_bindings:metricBindings}:{})}};
   lock.current=false;setBusy(false);await run({stage:options.immediate?"execute":"preview",command});
  }catch(e){setError((e as Error).message);lock.current=false;setBusy(false);}
 }
 async function morePackages(){
  if(!data?.release_packages_cursor||lock.current)return;
  lock.current=true;setBusy(true);setError("");
  try{const page=await scoped<{items:Governance["release_packages"];next_cursor:string|null}>(`v1/products/${productId}/release-packages?project_id=${projectId}&history_cursor=${data.release_packages_cursor}`);if(alive.current)setData(current=>current?{...current,release_packages:[...new Map([...current.release_packages,...page.items].map(p=>[p.id,p])).values()],release_packages_cursor:page.next_cursor}:null);}catch(e){setError((e as Error).message);}finally{lock.current=false;if(alive.current)setBusy(false);}
 }
 const disabled=busy||!!pending||!!prepared;
 const peopleNames=new Map((data?.decision?.people??[]).map(person=>[person.id,person.name]));
 const actorText=(actorId:string,fallback="项目成员")=>actorId===principalId?"本人":peopleNames.get(actorId)??fallback;
 return <div className={styles.page}><header className={styles.heading}><div><h2>阶段与门禁</h2>{data?.template&&<p>{data.template.name}</p>}</div><Button size="xs" variant="ghost" disabled={busy||!!prepared} onClick={()=>setAttempt(v=>v+1)}><ArrowClockwise/>刷新</Button></header>
 {error&&<p role="alert" className={styles.error}>{error}</p>}{notice&&<p role="status">{notice}</p>}
 {pending&&<div className={styles.recovery}><p>上次提交的结果未确认。</p><Button size="sm" disabled={busy} onClick={()=>void run(pending)}>重试</Button>{(pending.stage==="preview"||rejected)&&<Button size="sm" variant="ghost" disabled={busy} onClick={()=>{remember(null);setPrepared(null);}}>放弃，重新提交</Button>}</div>}
 {!data&&!error&&<p role="status">正在加载…</p>}
 {data&&<ol className={styles.stages} aria-label="项目阶段位置">{data.stages.map(stage=><li key={stage.id} data-state={stage.status}><span>{stage.status==="passed"?<Check size={12}/>:stage.status==="current"?<CaretRight size={12}/>:null}</span><span>{stage.name}{stage.actual&&<small className={styles.stageActual}>{utcText(stage.actual)}</small>}</span></li>)}</ol>}
 <SpecificationFreeze api={api} categoryId={categoryId} productId={productId} projectId={projectId} principalId={principalId} readVersion={readVersion} onSaved={()=>{setAttempt(value=>value+1);onSaved?.();}}/>
 {data&&<>
 <div className={styles.titleRow}><h3>{data.current_stage?`${data.current_stage.name} · 出口条件`:data.completed?"全部阶段已完成":"尚未采用阶段模板"}</h3><span title={data.health.reason}>{data.health.label}</span></div>
 {data.can_manage&&data.review_pack&&<ReviewPackCard pack={data.review_pack} reason={reason} onReason={text=>{setReason(text);remember(pending,text);}} disabled={disabled} onSubmit={()=>void prepare("work.stage.review.submit",{stage_id:data.review_pack!.stage_id,release_package:data.review_pack!.release_package},{packageId:data.review_pack!.release_package?.id??"",reason:packReason(data.review_pack!)})}/>}
 {(data.can_approve ?? data.can_manage)&&<StageDecision data={data} reason={reason} onReason={text=>{setReason(text);remember(pending,text);}} edits={conditionEdits} onEdit={(key,value)=>setConditionEdits(current=>({...current,[key]:value}))} followUpDates={followUpDates} onFollowUpDate={(id,value)=>setFollowUpDates(current=>({...current,[id]:value}))} disabled={disabled} onDecide={outcome=>void prepare("work.stage.decide",decisionFields(data,outcome,conditionEdits,(data.available_follow_ups??[]).filter(item=>!!followUpDates[item.task.id]).map(item=>({...item,due_date:followUpDates[item.task.id],next_stage_id:""}))))}/>}
 {data.current_stage&&<GatePreflight data={data} onAskPai={onAskPai} onPrefillReady={text=>{setReason(text);remember(pending,text);}}/>}
 {data.current_stage&&<Checks value={data.gate} disabled={disabled} onBind={data.can_manage ? (c,candidate)=>{
   const source=c.key.startsWith("condition:") ? c.ref as {source_stage_id:string;check_key:string} : null;
   void prepare("work.outcome.bind",{stage_id:source?.source_stage_id??data.current_stage!.id,outcome_key:source?.check_key??c.key,evidence:{id:candidate.id,revision:candidate.revision}},{reason:candidate.name?.trim()?`确认「${c.label}」依据：${candidate.name.trim()}`:`确认「${c.label}」依据`,immediate:true});
 } : undefined}/>}
 {data.review && !!data.risks_to_cosign?.length && <StageRiskCosign key={`risk-${data.review.id}-${data.revision}`} items={data.risks_to_cosign} disabled={disabled}
   onSign={(keys,note)=>void prepare("work.stage.risk.cosign",{review:{id:data.review!.id,revision:data.review!.revision},check_keys:keys},{reason:note,immediate:true})}/>}
 {data.can_manage && <StageConditionResolution key={`conditions-${data.project_id}-${data.revision}`} data={data} disabled={disabled}
   onResolve={(key,action,note)=>void prepare("work.stage.condition.resolve",{condition_key:key,action},{reason:note,immediate:true})}/>}
 <FrameworkReview value={data.gate}/>
 {data.can_manage && data.waiver_basis && !!data.waiver_basis.outcomes.length && <details className={styles.history}><summary>豁免条件成果</summary>
 <p className={styles.muted}>豁免理由写在下方“说明”中。</p>
 <label>条件成果<select value={waiverKey} onChange={event=>setWaiverKey(event.target.value)}><option value="">选择成果</option>{data.waiver_basis.outcomes.filter(item=>!data.waiver_basis!.current[item.key]).map(item=><option key={item.key} value={item.key}>{item.name}</option>)}</select></label>
 <Button size="sm" disabled={!waiverKey || busy || !!pending || !!prepared} onClick={()=>void prepare("work.outcome.waive",{framework:data.waiver_basis!.framework,definition:data.waiver_basis!.definition,outcome_key:waiverKey})}>豁免</Button>
 {Object.entries(data.waiver_basis.current).map(([key,value])=><p key={key}>{data.waiver_basis!.outcomes.find(item=>item.key===key)?.name ?? key} · {value.reason}</p>)}</details>}

 {!!data.gate.review_metrics?.length && <section className={styles.history}>
   <h3>评审指标</h3>
   {data.gate.review_metrics.map(metric => <div key={metric.key}><p className={styles.muted}>{metric.name} ≥ {metric.minimum_percent}% · {{met:"满足",unmet:"未满足",unknown:"未知"}[metric.state]}{metric.percent != null ? ` · ${metric.percent.toFixed(1)}%（${metric.counts?.pass}/${metric.total}）` : ""}</p>{metric.reason&&<p className={styles.muted}>{metric.reason}</p>}{metric.warnings?.map(warning=><p key={warning} className={styles.muted}>{nativePilotMetricWarnings[warning]??warning}</p>)}</div>)}
 </section>}

 <div className={styles.maturity}><Maturity name="产品与验证" value={data.gate.maturity.engineering}/><Maturity name="制造" value={data.gate.maturity.manufacturing}/><Maturity name="交付适用性" value={data.gate.maturity.delivery}/></div>
 <div className={styles.columns}><section><h3>下一阶段进入条件</h3>{data.next_gate?<Checks value={data.next_gate}/>:<p className={styles.muted}>没有下一阶段。</p>}</section><section><h3>门禁时间</h3><dl className={styles.times}><dt>基线</dt><dd>{utcText(data.timeline.baseline?.latest_finish??null)}</dd><dt>预测</dt><dd>{utcText(data.timeline.forecast?.latest_finish??null)}</dd><dt>实际</dt><dd>{utcText(data.timeline.actual)}</dd></dl><p className={styles.muted}>{data.timeline.task_key?`门禁里程碑：${data.plan_tasks.find(t=>t.key===data.timeline.task_key)?.title??data.timeline.task_key}`:"关联计划任务后显示日期。"}</p></section></div>
 {(data.can_manage || (data.can_approve && data.plan))&&<details className={styles.manage} open={!data.template || undefined}><summary>{data.template?"阶段与计划基线":"采用阶段模板"}</summary><fieldset disabled={disabled}><label>说明<textarea maxLength={2000} value={reason} onChange={e=>{setReason(e.target.value);remember(pending,e.target.value);}} placeholder="依据和后续事项"/></label>{data.can_manage&&!data.template&&<div className={styles.formRow}><label>阶段路径<select value={data.templates.length === 1 ? data.templates[0].id : template} onChange={e=>setTemplate(e.target.value)}>{data.templates.map(t=><option key={t.id} value={t.id}>{t.name} · {t.stages.map(v=>v.name).join(" → ")}</option>)}</select></label><Button size="sm" disabled={!data.templates.length} onClick={()=>void prepare("work.stage.adopt",{template:data.templates.length === 1 ? data.templates[0].id : template})}>采用模板</Button></div>}{data.plan&&<div className={styles.formRow}><p>当前计划 v{data.plan.revision} · {data.baseline?.plan.id===data.plan.id?"已批准为基线":data.decision?.baseline_plan?"阶段决定时一并批准为基线":"未批准为基线"} · {finishLine(data.plan.finish)}</p><Button size="sm" variant="outline" disabled={data.baseline?.plan.id===data.plan.id || !!data.specification && data.specification.state !== "published"} onClick={()=>void prepare("work.baseline.approve",{plan:{id:data.plan!.id,revision:data.plan!.revision}})}>批准为基线</Button></div>}
 {data.can_manage && !!data.gate.review_metrics?.length && <fieldset><legend>评审指标数据</legend>
 {data.gate.review_metrics.map(metric=><div key={metric.key}><p>{metric.name}</p>
 {(metricInputs?.items??[]).map(input=><label className={styles.formRow} key={input.id}><input type="checkbox" checked={metricSelection(metric.key).includes(input.id)} onChange={event=>{
  const selected=metricSelection(metric.key);
  setMetricSelections({...metricSelections,[`${data.current_stage?.id}:${metric.key}`]:event.target.checked?[...selected,input.id]:selected.filter(id=>id!==input.id)});
 }}/>{`${input.kind==="pilot_result"?"试产批次":"测试执行"} ${input.run_id.slice(0,8)} · v${input.run_revision} · ${input.final?"已出最终结果":"未出最终结果"}`}</label>)}
 {!metricInputs?.items.length&&<p className={styles.muted}>暂无可选结果。</p>}
 <Button type="button" size="xs" variant="ghost" onClick={()=>setMetricSelections({...metricSelections,[`${data.current_stage?.id}:${metric.key}`]:[]})}>清空</Button>
 </div>)}{metricInputs?.has_more&&<p className={styles.muted}>仅显示最近 100 条结果。</p>}</fieldset>}
 {data.can_manage&&data.current_stage&&<><div className={styles.formRow}><label>门禁里程碑<select value={taskKey} onChange={e=>setTaskKey(e.target.value)}><option value="">选择计划任务</option>{data.plan_tasks.map(t=><option key={t.key} value={t.key}>{t.title}</option>)}</select></label><Button size="sm" variant="outline" disabled={!taskKey} onClick={()=>void prepare("work.stage.milestone.bind",{stage_id:data.current_stage!.id,task_key:taskKey})}>关联里程碑</Button></div><div className={styles.formRow}><label>发布包<select value={packageId} onChange={e=>setPackageId(e.target.value)}><option value="">不选（概念、计划阶段可不选）</option>{data.release_packages.map(p=><option key={p.id} value={p.id}>{p.purpose} · v{p.revision}{p.current?.version.id!==p.id?" · 旧版本":""}</option>)}</select>{data.release_packages_cursor&&<Button type="button" size="xs" variant="ghost" onClick={()=>void morePackages()}>加载更多发布包</Button>}</label><Button size="sm" onClick={()=>void prepare("work.stage.review.submit",{stage_id:data.current_stage!.id,release_package:packageId?{id:packageId,revision:data.release_packages.find(p=>p.id===packageId)!.revision}:null})}>提交评审</Button></div>{data.review&&<p className={styles.muted}>{data.decision?"评审已提交，在页顶的“阶段决定”里批准或退回。":"评审材料有变化，请重新提交。"}</p>}</>}
 </fieldset></details>}
 {data.customer_acceptances?.length?<section className={styles.history} aria-label="客户承认"><h3>客户承认</h3>{data.customer_acceptances.map(a=><p key={a.id} className={styles.muted}>{a.customer} · v{a.revision} · 覆盖：{a.covered.join("、")||"无"} · 未覆盖：{a.not_covered.join("、")||"无"}</p>)}</section>:null}
 <section className={styles.history}><h3>阶段历史</h3>{!data.history.length?<p className={styles.muted}>还没有阶段记录。</p>:data.history.slice().reverse().map(h=><details key={h.id}><summary><span>{actions[h.operation]}{h.stage_name?` · ${h.stage_name}`:""}{h.withdrawal_receipt_id?" · 已撤回":""}{h.outcome?` · ${h.outcome==="approved"?"已批准":"已退回"}`:""}</span><time>{utcText(h.at)}</time></summary><p>{h.reason}</p>{h.follow_ups?.map(item => <p key={item.task.id}>{item.title} · 期限 {item.due_date}</p>)}{h.conditions?.map(item => <p key={item.check_key}>带条件：{item.label} · 期限 {item.due_date}{item.risk_acceptance && <span> · {actorText(item.risk_acceptance.actor_id, "负责人")}已接受风险：{item.risk_acceptance.reason}{item.risk_acceptance.cosignature && ` · ${actorText(item.risk_acceptance.cosignature.actor_id, "项目成员")}已会签：${item.risk_acceptance.cosignature.reason}`}</span>}</p>)}{h.baseline_plan&&<p>同时批准计划（第 {h.baseline_plan.revision} 版）为基线</p>}{h.basis_refixed&&<p>按当前依据重新固定后决定</p>}<small>{h.actor_id===principalId?"本人办理":peopleNames.has(h.actor_id)?`办理人 ${peopleNames.get(h.actor_id)}`:"项目成员办理"}</small></details>)}</section></>}
 {prepared && <DetailSheet onClose={()=>{if(!busy&&!pending)setPrepared(null);}} title={prepared?actions[prepared.command.operation]:"确认"}>{prepared&&<div className={styles.review}><PreparedSummary review={prepared.review} actorText={actorText}/>{prepared.review.on_behalf_of && <p>你将具名代项目负责人作出此决定。</p>}<p>{prepared.review.name}</p>{prepared.review.label&&<p>{prepared.review.label}</p>}<p>{prepared.review.reason}</p>{prepared.review.template&&<p>{prepared.review.template.name}：{prepared.review.template.stages.map(s=>s.name).join(" → ")}</p>}{prepared.review.plan&&<p>批准当前计划 v{prepared.review.plan.revision} 为基线</p>}{prepared.review.task_title&&<p>关联里程碑：{prepared.review.task_title}</p>}{prepared.review.waiver&&<p>豁免 {prepared.review.waiver.outcome.name}</p>}{prepared.review.gate&&<><Checks value={prepared.review.gate}/><FrameworkReview value={prepared.review.gate}/></>}{prepared.review.follow_ups?.map(item=><p key={item.task.id}>{item.title} · 期限 {item.due_date}</p>)}<p className={styles.muted}>{prepared.review.effect}</p>{error&&<p role="alert" className={styles.error}>{error}</p>}<div className={styles.actions}><Button variant="outline" disabled={busy||!!pending} onClick={()=>setPrepared(null)}>返回</Button><Button disabled={busy||!!pending} onClick={()=>void run({stage:"execute",command:prepared.command})}>{prepared.command.operation==="work.stage.decide"?(prepared.review.outcome==="approved"?(prepared.review.conditions?.length?"带条件通过":"批准，进入下一阶段"):"退回") : prepared.command.operation==="work.baseline.approve"?"批准为基线":"确认"}</Button></div></div>}</DetailSheet>}
 </div>;
}
