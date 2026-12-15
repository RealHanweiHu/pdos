"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { categoryTransport } from "@/lib/category-transport";
import { refusedOutright } from "@/lib/named-command";
import { proofClockCurrent } from "@/lib/proof-clock";
import { mergeWorkOutcomes, workSame, workUuid, type ProjectWorkApi, type ProjectWorkView, type WorkPayload, type WorkScope, type WorkTaskChange } from "@/lib/project-work";
import styles from "./project-work.module.css";

type Command = {
  command_id:string; idempotency_key:string; product_id:string; expected_revision:number;
  operation:"work.task.change.propose"|"work.task.change.decide"|"work.task.assign"|"work.task.revise";
  source_read_set:WorkTaskChange["reads"]; payload:WorkPayload;
};
type Pending = { stage:"inputs"|"preview"|"execute";command:Command };
type Prepared = { command:Command;review:Record<string,unknown>;expires_at:string };
type Props = { api:ProjectWorkApi;scope:WorkScope;data:ProjectWorkView;disabled:boolean;onSaved:()=>void };
const states = {pending:"待执行人确认",ready:"待负责人应用",returned:"已退回",withdrawn:"已撤回",invalid:"需重新提议",applied:"已应用"};
const decisions:Record<string,string> = {accepted:"接受",returned:"退回",withdrawn:"撤回"};

export function TaskChanges(props:Props) {
  return <Changes key={`${props.scope.categoryId}:${props.scope.projectId}:${props.scope.principalId}`} {...props}/>;
}

function Changes({api,scope,data,disabled,onSaved}:Props) {
  const transport=useMemo(()=>categoryTransport(scope.categoryId,api),[api,scope.categoryId]);
  const storageKey=`pdos:task-changes:${scope.principalId}:${scope.categoryId}:${scope.productId}:${scope.projectId}`;
  const [targetId,setTargetId]=useState("");
  // P253 step 4: reassigning is done directly on the task; only merges go through a request here.
  const [operation]=useState<"work.task.assign"|"work.task.revise">("work.task.revise");
  const [assignee,setAssignee]=useState("");
  const [recipient,setRecipient]=useState("");
  const [mergeIds,setMergeIds]=useState<string[]>([]);
  const [reason,setReason]=useState("");
  const [pending,setPending]=useState<Pending|null>(null);
  const [prepared,setPrepared]=useState<Prepared|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [rejected,setRejected]=useState(false);
  const alive=useRef(false),lock=useRef(false);
  const owner=data.project.owner_id===scope.principalId;
  const canDecide=(data.change_requests??[]).some(row=>
    owner && ["pending","ready","invalid"].includes(row.state)
    || row.state==="pending" && row.required_actors.includes(scope.principalId)
      && !row.history.some(item=>item.actor_id===scope.principalId));
  const tasks=data.tasks.filter(task=>["proposed","assigned","accepted","in_progress"].includes(task.state));
  const target=tasks.find(task=>task.id===targetId);
  const name=(id:string)=>data.members.find(person=>person.id===id)?.name??id;

  useEffect(()=>{
    alive.current=true;
    void Promise.resolve().then(()=>{
      if(!alive.current)return;
      try {
        const saved=JSON.parse(localStorage.getItem(storageKey)??"null");
        if(saved && ["inputs","preview","execute"].includes(saved.stage)
          && workUuid(saved.command?.command_id) && workUuid(saved.command?.idempotency_key)
          && saved.command.product_id===scope.productId && saved.command.payload?.project_id===scope.projectId
          && ["work.task.change.propose","work.task.change.decide","work.task.assign","work.task.revise"].includes(saved.command.operation))setPending(saved);
      }catch{setError("无法读取本机保存的草稿。");}
    });
    return()=>{alive.current=false;};
  },[storageKey,scope.productId,scope.projectId]);

  function remember(value:Pending|null){localStorage.setItem(storageKey,JSON.stringify(value));setPending(value);}

  async function run(original:Pending){
    if(lock.current)return;
    lock.current=true;setBusy(true);setError("");setRejected(false);
    let value=original;
    try {
      remember(value);
      if(value.stage==="inputs"){
        const material=await transport<{payload:WorkPayload;required_source_read_set:Command["source_read_set"]}>(`v1/products/${scope.productId}/project-work/inputs`,value.command);
        if(!alive.current)return;
        value={stage:"preview",command:{...value.command,payload:material.payload,source_read_set:material.required_source_read_set}};
        remember(value);
      }
      if(value.stage==="preview"){
        const result=await transport<Prepared>("v1/commands/preview",value.command);
        if(!alive.current)return;
        const actual={...result.command.payload};delete actual.confirmation_token;
        const expected={...value.command.payload};delete expected.confirmation_token;
        if(result.command.command_id!==value.command.command_id || result.command.operation!==value.command.operation
          || result.command.product_id!==scope.productId || !workSame(actual,expected)
          || typeof result.command.payload.confirmation_token!=="string"
          || !proofClockCurrent("T1",result.expires_at)
          || !workSame(result.command.source_read_set,value.command.source_read_set))throw new Error("确认信息不一致，请重试。");
        remember(null);setPrepared(result);
      }else{
        const receipt=await transport<{id:string;operation:string;subject_type:string}>("v1/commands",value.command);
        if(!alive.current)return;
        if(!workUuid(receipt.id) || receipt.operation!==value.command.operation
          || receipt.subject_type!==(value.command.operation.startsWith("work.task.change.")?"work_task_change":"work_task"))throw new Error("保存结果未确认，请重试。");
        remember(null);setPrepared(null);setNotice("已保存。");onSaved();
      }
    }catch(failure){
      if(!alive.current)return;
      const problem=failure as Error & {status?:number};setError(problem.message);
      setRejected([400,401,403,404,409,422].includes(problem.status??0));
      if(refusedOutright(problem.status)){setPrepared(null);try{remember(null);}catch{/* The refusal stays visible through the error. */}}
      if([401,403].includes(problem.status??0)){
        setPrepared(null);
        try{localStorage.removeItem(storageKey);setPending(null);}catch{setError("你已无权查看，本机草稿无法清除。");}
        onSaved();
      }
    }finally{lock.current=false;if(alive.current)setBusy(false);}
  }

  function command(operation:Command["operation"],payload:WorkPayload,reads:Command["source_read_set"]):Command{
    return {command_id:crypto.randomUUID(),idempotency_key:crypto.randomUUID(),operation,
      product_id:scope.productId,expected_revision:data.product_revision,source_read_set:reads,payload};
  }

  function propose(){
    try{
      if(!target || !reason.trim())throw new Error("请选择任务并填写变更说明。");
      const selected=[target,...tasks.filter(task=>mergeIds.includes(task.id) && task.id!==target.id)];
      const sources=[...new Map(selected.flatMap(task=>task.sources).map(source=>[`${source.id}:${source.revision}:${source.position}`,source])).values()];
      const change:WorkPayload={project_id:scope.projectId,sources,reason:reason.trim(),task:{id:target.id,revision:target.revision}};
      if(operation==="work.task.assign"){
        if(!assignee || !recipient)throw new Error("请选择新执行人及成果接收人。");
        change.assignee_id=assignee;change.recipient_id=recipient;
      }else{
        if(selected.length<2)throw new Error("请至少选择一个要合并的任务。");
        const merged=mergeWorkOutcomes(selected);
        Object.assign(change,{action:"merge",title:null,goal:null,outcomes:merged.outcomes,
          ...(merged.links.length?{outcome_links:merged.links}:{}),
          merge_from:selected.slice(1).map(task=>({id:task.id,revision:task.revision}))});
      }
      void run({stage:"inputs",command:command("work.task.change.propose",{project_id:scope.projectId,sources,
        reason:reason.trim(),request_key:crypto.randomUUID(),operation,change},[])});
    }catch(failure){setError((failure as Error).message);}
  }

  function decide(row:WorkTaskChange,decision:"accepted"|"returned"|"withdrawn"){
    if(!reason.trim()){setError("请先填写说明。");return;}
    void run({stage:"inputs",command:command("work.task.change.decide",{
      project_id:scope.projectId,sources:decision==="withdrawn"?[]:row.change.sources,reason:reason.trim(),
      request:{id:row.id,revision:row.revision},expected_change_revision:row.change_revision,decision,
    },decision==="withdrawn"?[]:row.reads)});
  }

  function apply(row:WorkTaskChange){
    void run({stage:"preview",command:command(row.operation,{
      ...row.change,change_request:{id:row.id,revision:row.revision},
    },row.reads)});
  }

  return <section className={styles.panel} aria-label="已开始任务变更">
    <h3>已开始任务变更</h3>
    {error && <p role="alert" className={styles.error}>{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {pending && <div className={styles.notice}><p>上次提交的结果未确认。</p>
      <Button size="sm" disabled={busy} onClick={()=>void run(pending)}>重试</Button>
      {(pending.stage!=="execute" || rejected) && <Button size="sm" variant="ghost" disabled={busy} onClick={()=>{try{remember(null);setPrepared(null);}catch{setError("浏览器无法保存，请检查浏览器存储设置。");}}}>放弃，重新提交</Button>}
    </div>}
    <fieldset disabled={disabled || busy || !!pending || !!prepared}>
      {canDecide && <label>说明<textarea value={reason} onChange={event=>setReason(event.target.value)} maxLength={4000}/></label>}
      {owner && <details><summary>提出合并</summary>
        {!canDecide && <label>说明<textarea value={reason} onChange={event=>setReason(event.target.value)} maxLength={4000}/></label>}
        <label>保留任务<select value={targetId} onChange={event=>{setTargetId(event.target.value);setMergeIds([]);}}><option value="">选择任务</option>{tasks.map(task=><option key={task.id} value={task.id}>{task.title}</option>)}</select></label>
        {operation==="work.task.assign" ? <>
          <label>新执行人<select value={assignee} onChange={event=>setAssignee(event.target.value)}><option value="">选择成员</option>{data.members.filter(person=>person.can_write).map(person=><option key={person.id} value={person.id}>{person.name}</option>)}</select></label>
          <label>成果接收人<select value={recipient} onChange={event=>setRecipient(event.target.value)}><option value="">选择成员</option>{data.members.filter(person=>person.can_write).map(person=><option key={person.id} value={person.id}>{person.name}</option>)}</select></label>
        </> : <fieldset><legend>合并来源</legend>{tasks.filter(task=>task.id!==targetId).map(task=><label key={task.id} className={styles.inline}><input type="checkbox" checked={mergeIds.includes(task.id)} onChange={event=>setMergeIds(event.target.checked?[...mergeIds,task.id]:mergeIds.filter(id=>id!==task.id))}/>{task.title}</label>)}</fieldset>}
        <p className={styles.note}>相关执行人确认后由你应用。改派不用在这里提：直接在任务上点“分派任务”，原执行人会收到通知。</p>
        <Button size="sm" onClick={propose}>提出变更</Button>
      </details>}
      {(data.change_requests??[]).map(row=><article className={styles.statement} key={row.id}>
        <h4>{row.tasks.map(task=>task.title).join("、")} · {states[row.state]}</h4>
        <p>{row.change.reason}</p>
        {row.operation==="work.task.assign" ? <p>改派给 {name(row.change.assignee_id!)} · 成果接收人 {name(row.change.recipient_id!)}</p> : <ul>{row.change.outcomes?.map(item=><li key={item.key}>{item.text}{item.required?" · 必需":""}</li>)}</ul>}
        <p>需确认的执行人 {row.required_actors.map(name).join("、")}</p>
        {row.invalid_reason && <p>{row.invalid_reason}</p>}
        {row.history.map(item=><p key={item.revision}>{name(item.actor_id)} · {decisions[item.decision]??item.decision} · {item.reason}</p>)}
        {row.state==="pending" && row.required_actors.includes(scope.principalId) && !row.history.some(item=>item.actor_id===scope.principalId) && <><Button size="sm" onClick={()=>decide(row,"accepted")}>接受</Button><Button size="sm" variant="outline" onClick={()=>decide(row,"returned")}>退回</Button></>}
        {owner && row.state==="ready" && <Button size="sm" onClick={()=>apply(row)}>应用变更</Button>}
        {owner && ["pending","ready","invalid"].includes(row.state) && <Button size="sm" variant="ghost" onClick={()=>decide(row,"withdrawn")}>撤回</Button>}
      </article>)}
    </fieldset>
    {prepared && <DetailSheet title="确认任务变更" onClose={()=>{if(!busy && !pending)setPrepared(null);}}>
      <p>{String(prepared.command.payload.reason)}</p>
      <p>办理人：{name(scope.principalId)}（本人）</p>
      <ReviewMaterial prepared={prepared} name={name}/>
      <p className={styles.note}>请在 {new Date(prepared.expires_at).toLocaleTimeString("zh-CN",{hour12:false})} 前确认</p>
      <Button disabled={busy || !!pending || !proofClockCurrent("T1",prepared.expires_at)} onClick={()=>void run({stage:"execute",command:prepared.command})}>确认</Button>
    </DetailSheet>}
  </section>;
}

function ReviewMaterial({prepared,name}:{prepared:Prepared;name:(id:string)=>string}) {
  const declaration=prepared.command.payload;
  const request=prepared.review.request as {change:WorkTaskChange["change"];tasks:WorkTaskChange["tasks"];required_actors:string[]}|undefined;
  const change=(declaration.change??request?.change??declaration) as WorkTaskChange["change"];
  const tasks=(prepared.review.tasks??request?.tasks??[]) as WorkTaskChange["tasks"];
  const actors=(prepared.review.required_actors??request?.required_actors??[]) as string[];
  return <>
    {tasks.map(task=><p key={task.id}>{task.title}</p>)}
    {change.assignee_id && <p>新执行人 {name(change.assignee_id)} · 接收人 {name(change.recipient_id!)}</p>}
    {change.outcomes && <ul>{change.outcomes.map(item=><li key={item.key}>{item.text}{item.required?" · 必需":""}</li>)}</ul>}
    {!!actors.length && <p>需确认的执行人 {actors.map(name).join("、")}</p>}
    {declaration.decision!=null && <p>意见 {decisions[String(declaration.decision)]}</p>}
  </>;
}
