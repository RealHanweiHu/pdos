"use client";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { keepChange, objectToChange, setStatusDelegate, type ProjectWorkApi, type WorkScope, type WorkTask } from "@/lib/project-work";
import styles from "./project-work.module.css";

const changeWords: Record<string, string> = { edit: "调整了这项任务", cancel: "取消了这项任务", split: "把这项任务拆分了" };

/** One line a person reads about the owner's direct change (D821, P251 item 7). */
export function ownerChangeText(task: WorkTask, ownerName: string) {
  const change = task.owner_change;
  if (!change) return null;
  const objection = change.objection;
  const head = `${ownerName} 直接${changeWords[change.action] ?? "调整了这项任务"}`;
  if (!objection) return head;
  return objection.kept ? `${head}；执行人提出异议后，负责人维持了修改：${objection.kept.reason}` : `${head}；执行人提出了异议：${objection.reason}`;
}

type Props = { task: WorkTask; principalId: string; projectOwner: string; ownerName: string; api: ProjectWorkApi; scope: WorkScope; editable: boolean; onDone: () => void };

/**
 * D821: the project owner changes a started task without asking first. Its executor sees what
 * changed and may object once; the owner answers by changing it again or keeping it.
 */
export function OwnerChangeNotice({ task, principalId, projectOwner, ownerName, api, scope, editable, onDone }: Props) {
  const [reason, setReason] = useState(""), [open, setOpen] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const change = task.owner_change;
  if (!change) return null;
  const objection = change.objection;
  const executor = principalId === task.assignee_id, owner = principalId === projectOwner;
  const mayObject = executor && !objection && editable;
  const mayKeep = owner && !!objection && !objection.kept && editable;
  const send = async () => {
    if (!reason.trim()) { setError(mayKeep ? "请写一句维持修改的理由。" : "请写一句异议理由。"); return; }
    setBusy(true); setError("");
    try {
      if (mayKeep && objection) await keepChange(api, scope, objection.id, reason);
      else await objectToChange(api, scope, task, reason);
      setReason(""); setOpen(false); onDone();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "没能保存，请刷新后重试。"); }
    finally { setBusy(false); }
  };
  return <div className={styles.callout} role="note" aria-label="负责人直接调整">
    <p>{ownerChangeText(task, ownerName)}</p>
    {owner && objection && !objection.kept && <p>你可以再改一次任务（异议随之结束），或写一句理由维持原修改。</p>}
    {(mayObject || mayKeep) && !open && <Button type="button" size="sm" variant="outline" onClick={() => setOpen(true)}>{mayKeep ? "维持原修改" : "提出异议"}</Button>}
    {open && <div className={styles.objection}>
      <label>{mayKeep ? "维持的理由（执行人会看到）" : "异议理由（负责人会在“要我决定”里看到）"}<textarea value={reason} maxLength={500} onChange={event => setReason(event.target.value)}/></label>
      {error && <p role="alert">{error}</p>}
      <div><Button type="button" size="sm" disabled={busy} onClick={() => void send()}>{mayKeep ? "确认维持" : "提交异议"}</Button><Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => { setOpen(false); setError(""); }}>取消</Button></div>
    </div>}
  </div>;
}

type DelegateProps = { members: { id: string; name: string }[]; ownerId: string; delegateId: string | null; api: ProjectWorkApi; scope: WorkScope; editable: boolean; onDone: () => void };

/** D821 (P251 item 9): the project owner names one team member who may publish the weekly report. */
export function StatusDelegatePicker({ members, ownerId, delegateId, api, scope, editable, onDone }: DelegateProps) {
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const choose = async (value: string) => {
    setBusy(true); setError("");
    try { await setStatusDelegate(api, scope, value || null); onDone(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "没能保存，请刷新后重试。"); }
    finally { setBusy(false); }
  };
  return <div className={styles.objection}>
    <label>周报代发人<select value={delegateId ?? ""} disabled={!editable || busy} onChange={event => void choose(event.target.value)}>
      <option value="">只由我发布</option>
      {members.filter(row => row.id !== ownerId).map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
    </select></label>
    <p className={styles.note}>代发人须是项目团队成员；指定后“本周项目周报”提醒改发给这位成员，由其本人署名发布。</p>
    {error && <p role="alert">{error}</p>}
  </div>;
}
