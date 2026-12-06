"use client";
import { Button } from "@/components/ui/button";
import { Person, StatusChip } from "@/components/ui/list-rows";
import { taskActions, type ProjectWorkView, type WorkOperation, type WorkTask } from "@/lib/project-work";
import styles from "./project-work.module.css";

/** Who is doing what: only tasks that need coordinating get a row; everyone's open load is a compact strip. */
export function ProjectCoordination({data,principalId,disabled,onAction}:{data:ProjectWorkView;principalId:string;disabled:boolean;onAction:(operation:WorkOperation,task:WorkTask)=>void}) {
  const tasks=data.tasks.filter(row=>row.state!=="completed"&&row.state!=="cancelled");
  const promises=data.commitments.filter(row=>row.status==="current");
  const day=(at:string,zone:string)=>new Intl.DateTimeFormat("sv-SE",{timeZone:zone}).format(new Date(at));
  const person=(id:string|null)=>data.members.find(row=>row.id===id)?.name??null;
  const rows=tasks.map(task=>{
    const promise=promises.find(row=>row.task_id===task.id&&row.promisor_id===task.assignee_id);
    const sameDay=promise?.promised_at?promises.filter(row=>row.promisor_id===promise.promisor_id&&row.promised_at&&row.original_timezone===promise.original_timezone&&day(row.promised_at,row.original_timezone)===day(promise.promised_at!,promise.original_timezone)).length:0;
    const need=!task.assignee_id?"待分派":sameDay>1?`同日 ${sameDay} 项交付`:task.state==="assigned"?"待开始":null;
    const actions=taskActions(task,principalId,data.project.owner_id);
    const operation=actions.includes("work.task.assign")?"work.task.assign":actions.includes("work.commitment.accept")?"work.commitment.accept":actions[0];
    return {task,promise,need,operation};
  });
  const needing=rows.filter(row=>row.need);
  const members=data.members.filter(member=>member.can_write).map(member=>({member,open:tasks.filter(task=>task.assignee_id===member.id).length}));
  const peak=Math.max(1,...members.map(row=>row.open));
  return <section className={styles.coordination} aria-label="人员与交付安排">
    <header className={styles.coordHead}><h3>人员与交付安排</h3><span>{tasks.length} 项未完成{needing.length?` · ${needing.length} 项需要协调`:""}</span></header>
    {needing.length ? <ul className="workspace-rows" aria-label="需要协调的任务">{needing.map(({task,promise,need,operation})=><li key={task.id} className="workspace-row" data-static="">
      <span className="workspace-row-main"><span className="workspace-row-title">{task.title}</span></span>
      <span className="workspace-row-meta">
        <StatusChip tone={need==="待分派"?"warning":need?.startsWith("同日")?"danger":"primary"}>{need}</StatusChip>
        <Person name={person(task.assignee_id)}/>
        <span className="workspace-row-date">{promise?.promised_at?day(promise.promised_at,promise.original_timezone):"未承诺"}</span>
        {operation&&<Button type="button" size="xs" variant="outline" disabled={disabled} onClick={()=>onAction(operation,task)}>{operation==="work.task.assign"?"安排负责人":operation==="work.commitment.accept"?"完善承诺":"继续办理"}</Button>}
      </span>
    </li>)}</ul> : <p className={styles.coordCalm}>{tasks.length?"所有未完成任务都已安排，没有需要协调的。":"没有未完成的任务。"}</p>}
    {needing.length>0&&rows.length>needing.length&&<p className={styles.coordCalm}>其余 {rows.length-needing.length} 项安排正常。</p>}
    {members.length>0&&<div className={styles.loadStrip} aria-label="成员未完成任务">{members.map(({member,open})=><div key={member.id} className={styles.loadItem} title={`${member.name} · ${open} 项未完成`}>
      <Person name={member.name}/><span className={styles.loadBar}><i style={{width:`${(open/peak)*100}%`}}/></span><b>{open}</b>
    </div>)}</div>}
  </section>;
}
