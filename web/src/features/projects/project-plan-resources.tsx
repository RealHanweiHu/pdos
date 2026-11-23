"use client";
import { useEffect, useState } from "react";
import { Package, Plus, Trash } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/list-states";
import type { ProjectApi, ProjectDraft, ResourceDemand } from "@/lib/project-plan-view";
import { utcText } from "@/lib/project-plan-view";
import styles from "./project-plan-compact.module.css";

export type ResourceOption = { id: string; kind: "person" | "resource"; label: string; capacity: string | null };
export type ResourceAnalysis = { items: (ResourceDemand & {label: string; coordinator_name?: string; task_title: string; start: string | null; finish: string | null; state: string; reason?:string|null; conflicts: {start: string; finish: string; project_name: string; task_title?: string; source: string}[]})[]; conflict_count: number; unknown_count: number; effect: string };
export type PlanComparison = { commitments?: {id:string;task_title:string;promisor_id:string;recipient_id:string;promised_at:string|null;forecast:string|null;impact:string}[]; catalog: { items: ResourceOption[]; coordinators: {id: string; name: string}[] }; resources: ResourceAnalysis | null; proposal_id: string | null };
export function ResourceInputs({api,productId,draft,onChange}:{api:ProjectApi;productId:string;draft:ProjectDraft;onChange:(v:ProjectDraft)=>void}) {
  const [value,setValue]=useState<PlanComparison | null>(null), [error,setError]=useState("");
  useEffect(()=>{let active=true; void api<PlanComparison>(`v1/products/${productId}/projects/${draft.projectId}/plan-comparison`).then(v=>{if(active){setValue(v);setError("");}}).catch(e=>{if(active)setError(e.message);});return()=>{active=false;};},[api,productId,draft.projectId]);
  const demands=draft.resources??[];
  const update=(index:number,patch:Partial<ResourceDemand>)=>onChange({...draft,resources:demands.map((d,i)=>i===index?{...d,...patch}:d)});
  return <details className="my-5 border-b border-border pb-3"><summary className="cursor-pointer text-sm font-medium">资源需求 · {demands.length}</summary>{error&&<p role="alert">资源目录读取失败：{error}</p>}{demands.map((d,index)=><fieldset key={index} className="mb-3 grid gap-3 rounded-lg border border-border p-3 sm:grid-cols-2"><legend className="px-1 text-xs">资源需求 {index+1}</legend><label>用于任务<select value={d.task_key} onChange={e=>update(index,{task_key:e.target.value})}>{draft.tasks.map(t=><option key={t.key} value={t.key}>{t.title||t.key}</option>)}</select></label><label>资源<select value={`${d.kind}:${d.resource_id}`} onChange={e=>{const [kind,resource_id]=e.target.value.split(":");update(index,{kind:kind as ResourceDemand["kind"],resource_id});}}><option value="">选择资源</option>{value?.catalog.items.map(r=><option key={`${r.kind}:${r.id}`} value={`${r.kind}:${r.id}`}>{r.label}</option>)}</select></label><label>协调人<select value={d.coordinator_id} onChange={e=>update(index,{coordinator_id:e.target.value})}><option value="">选择协调人</option>{value?.catalog.coordinators.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label><label>需求数量<input type="number" min={1} max={10000} value={d.units} onChange={e=>update(index,{units:Number(e.target.value)})}/></label><label className="sm:col-span-2">用途<input maxLength={500} value={d.purpose} onChange={e=>update(index,{purpose:e.target.value})}/></label><Button type="button" size="xs" variant="ghost" onClick={()=>onChange({...draft,resources:demands.filter((_,i)=>i!==index)})}><Trash/>移除此需求</Button></fieldset>)}<Button type="button" size="xs" variant="outline" disabled={!value||!draft.tasks.length||!value.catalog.items.length} onClick={()=>onChange({...draft,resources:[...demands,{task_key:draft.tasks[0].key,kind:"person",resource_id:"",coordinator_id:"",purpose:"",units:1}]})}><Plus/>添加资源需求</Button>{value&&!value.catalog.items.some(r=>r.kind==="resource")&&<p className="subtle mt-2">设备目录尚无当前项目的有效资源日历，请先在试制与验证中登记真实资源。</p>}</details>;
}
export function ResourceResults({value}:{value:ResourceAnalysis|null}) {
  if(!value?.items.length)return <p className="subtle py-4">当前计划没有资源需求。</p>;
  const names:Record<string,string>={conflict:"存在冲突",unknown:"待核对",unreserved:"未发现已知冲突 · 未预约"};
  return <div className={styles.page}><div className={styles.rows}>{value.items.map((d,i)=><div key={i} className={styles.resourceRow}>
    <div><strong>{d.label}</strong><small>{d.units} 份 · 协调人 {d.coordinator_name??"待核对"}</small></div>
    <div>{d.task_title}{d.purpose&&<small>{d.purpose}</small>}</div>
    <div>{utcText(d.start)}<small>至 {utcText(d.finish)}</small></div>
    <div><span className={styles.state} data-tone={d.state==="conflict"?"danger":undefined}>{names[d.state]??"待核对"}</span>{d.reason&&<small>{d.reason}</small>}{d.conflicts.length>0&&<details><summary>查看 {d.conflicts.length} 项重叠</summary>{d.conflicts.map((c,j)=><p key={j}>{c.project_name}{c.task_title?` · ${c.task_title}`:""}<br/>{utcText(c.start)} — {utcText(c.finish)}<br/>{c.source==="reservation"?"实际占用":"计划需求"}</p>)}</details>}</div>
  </div>)}</div><p className="subtle mt-3">{value.effect}</p></div>;
}
export function ProjectPlanResources({api,productId,projectId,readVersion}:{api:ProjectApi;productId:string;projectId:string;readVersion?:number}) {
  const [result,setResult]=useState<PlanComparison|null>(null),[error,setError]=useState("");
  useEffect(()=>{let active=true;void api<PlanComparison>(`v1/products/${productId}/projects/${projectId}/plan-comparison`).then(v=>{if(active){setResult(v);setError("");}}).catch(e=>{if(active)setError(e.message);});return()=>{active=false;};},[api,productId,projectId,readVersion]);
  const value=result?.resources??null;
  return <section aria-label="项目资源需求" className="mb-6">{error?<p role="alert" className={styles.notice} data-tone="danger">{error}</p>:!result?<p role="status" className="subtle">正在读取资源需求…</p>:!value?.items.length?<EmptyState compact icon={<Package/>} title="还没有资源需求" hint="编辑计划时，可以为任务加上人员或设备需求。"/>:<>
    <div className={styles.summaryLine}><p><span><strong>{value.items.length} 项资源需求</strong></span><span>{value.conflict_count} 项冲突</span><span>{value.unknown_count} 项待核对</span></p></div>
    <ResourceResults value={value}/>
  </>}</section>;
}
