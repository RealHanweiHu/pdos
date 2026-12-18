"use client";

/* P290 item 5: confirm cards of several runs in one sitting. Every card keeps its own
   preview, token and command and goes through its own run's package entry, so one
   refusal never stops another. Nothing is preselected: these cards are unrelated work. */
import { useEffect, useRef, useState } from "react";
import { CheckCircle, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { proofClockCurrent } from "@/lib/proof-clock";
import { CandidateReviewBody } from "@/features/xiaopai/candidate-review";
import { confirmTogether, previewTogether, runTitle, statusNames, TOGETHER_LIMIT, type RunDecision, type RunDecisionsApi, type TogetherPreview, type TogetherResult } from "./lib/run-decisions";
import styles from "./run-decisions.module.css";

type Stage =
  | { kind: "pick" } | { kind: "previewing" } | { kind: "saving"; count: number }
  | { kind: "review"; groups: TogetherPreview[] }
  | { kind: "result"; groups: TogetherResult[] };
/** What the cards are about; the count is already visible in the list below it. */
const groupTitle = (item: RunDecision) => item.subject?.title?.trim() || runTitle(item.goal);
type Props = { api: RunDecisionsApi; runs: RunDecision[]; label: (item: RunDecision, eventId: string, operation: string) => string; onClose: () => void; onChanged: () => void };

export function TogetherDialog({ api, runs, label, onClose, onChanged }: Props) {
  const [picked, setPicked] = useState<string[]>([]), [stage, setStage] = useState<Stage>({ kind: "pick" }), [error, setError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null), sending = useRef(false);
  useEffect(() => { const element = dialog.current, trigger = document.activeElement as HTMLElement | null; element?.showModal(); return () => { element?.close(); if (trigger?.isConnected) trigger.focus(); }; }, []);
  const eligible = runs.flatMap(item => item.candidates.filter(entry => entry.package).map(entry => entry.event_id));
  const busy = stage.kind === "previewing" || stage.kind === "saving";
  const toggle = (id: string) => setPicked(old => old.includes(id) ? old.filter(value => value !== id) : old.length < TOGETHER_LIMIT ? [...old, id] : old);
  function close() { if (busy) return; onClose(); if (stage.kind === "result") onChanged(); }
  async function review() {
    setError(""); setStage({ kind: "previewing" });
    try { setStage({ kind: "review", groups: await previewTogether(api, runs, picked) }); }
    catch (failure) { setStage({ kind: "pick" }); setError(failure instanceof Error ? failure.message : "没有核对成，请重试。"); }
  }
  async function save(groups: TogetherPreview[]) {
    if (sending.current) return;
    const previews = groups.flatMap(group => group.previews);
    if (previews.some(preview => !proofClockCurrent("T1", preview.expiresAt))) { setStage({ kind: "pick" }); setError("本次核对已过期，请重新核对。"); return; }
    sending.current = true;
    setError(""); setStage({ kind: "saving", count: previews.length });
    setStage({ kind: "result", groups: await confirmTogether(api, groups) });
  }
  const ready = stage.kind === "review" ? stage.groups.reduce((total, group) => total + group.previews.length, 0) : 0;
  const saved = stage.kind === "result" ? stage.groups.reduce((total, group) => total + (group.result?.adopted ?? 0), 0) : 0;
  const sent = stage.kind === "result" ? stage.groups.reduce((total, group) => total + group.previews.length, 0) : 0;
  return <dialog ref={dialog} className={styles.dialog} aria-label="一起确认" onCancel={event => { event.preventDefault(); close(); }}>
    <div className={styles.dialogBody}>
      <header><h3>{stage.kind === "result" ? "保存结果" : stage.kind === "review" ? "确认以下内容" : "选择要一起确认的"}</h3><Button size="icon-xs" variant="ghost" aria-label="关闭" disabled={busy} onClick={close}><X/></Button></header>
      {error && <p role="alert" className={styles.dialogError}>{error}</p>}
      {stage.kind === "pick" && <>
        {runs.map(item => <section key={item.run_id} className={styles.together} aria-label={groupTitle(item)}><h4>{groupTitle(item)}</h4>
          <ul className={styles.candidates}>{item.candidates.filter(entry => entry.package).map(entry => <li key={entry.event_id}><label><input type="checkbox" checked={picked.includes(entry.event_id)} disabled={!picked.includes(entry.event_id) && picked.length >= TOGETHER_LIMIT} onChange={() => toggle(entry.event_id)}/><span><strong>{label(item, entry.event_id, entry.operation ?? "")}</strong></span></label></li>)}</ul>
        </section>)}
        {eligible.length > TOGETHER_LIMIT && <p className={styles.note}>一次最多 {TOGETHER_LIMIT} 项。</p>}
        <div className={styles.actions}><Button disabled={!picked.length} onClick={() => void review()}>核对所选（{picked.length} 项）</Button><Button variant="outline" onClick={() => setPicked(picked.length ? [] : eligible.slice(0, TOGETHER_LIMIT))}>{picked.length ? "清空" : "全选"}</Button></div>
      </>}
      {stage.kind === "previewing" && <p role="status">正在准备预览…</p>}
      {stage.kind === "saving" && <p role="status">正在逐项保存 {stage.count} 项…</p>}
      {stage.kind === "review" && <>
        {stage.groups.map(group => <section key={group.item.run_id} className={styles.together} aria-label={groupTitle(group.item)}><h4>{groupTitle(group.item)}</h4>
          <ol className={styles.previewList}>{group.previews.map(preview => <li key={preview.eventId}><strong>{label(group.item, preview.eventId, preview.operation)}</strong>{typeof preview.review.effect === "string" && <p>{preview.review.effect}</p>}<details className={styles.review}><summary>查看明细</summary><CandidateReviewBody preview={{ command: preview.command, review: preview.review, expires_at: preview.expiresAt ?? "" }}/></details></li>)}
            {group.failures.map(failure => <li key={failure.eventId} data-status="failed"><strong>{label(group.item, failure.eventId, failure.operation)}</strong><span>不会保存</span><p>{failure.message}</p></li>)}</ol>
        </section>)}
        <p className={styles.note}>逐项保存，某一项失败不影响其他项。</p>
        <div className={styles.actions}><Button disabled={!ready} onClick={() => void save(stage.groups)}><CheckCircle/>确认保存（{ready} 项）</Button><Button variant="outline" onClick={() => setStage({ kind: "pick" })}>返回</Button></div>
      </>}
      {stage.kind === "result" && <>
        <p role="status">已保存 {saved} 项{sent > saved ? `，另有 ${sent - saved} 项没有保存或需要核对` : ""}。</p>
        {stage.groups.map(group => <section key={group.item.run_id} className={styles.together} aria-label={groupTitle(group.item)}><h4>{groupTitle(group.item)}</h4>
          {group.error && <p role="alert">{group.error} 请刷新后核对下面各项。</p>}
          {!group.result && <ol className={styles.previewList}>{group.previews.map(preview => <li key={preview.eventId} data-status="unknown"><strong>{label(group.item, preview.eventId, preview.operation)}</strong><span>{statusNames.unknown}</span></li>)}</ol>}
          {group.result && <ol className={styles.previewList}>{group.result.items.map(entry => <li key={entry.event_id} data-status={entry.status}><strong>{label(group.item, entry.event_id, entry.operation)}</strong><span>{statusNames[entry.status]}</span>{entry.error && <p>{entry.error.message}</p>}</li>)}</ol>}
        </section>)}
        <div className={styles.actions}><Button onClick={close}>完成</Button></div>
      </>}
    </div>
  </dialog>;
}
