"use client";

import { formatMoment } from "@/lib/format-time";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { CaretRight } from "@phosphor-icons/react";
import { actionLabel, contextIssueLabel, conversationPhases, conversationProgress, mergeProcessSteps, processAge, processStepLabel, progressCounts, progressTitle } from "@/lib/run-process";
import type { ProcessStep, ProgressPhase, RunProcessData } from "@/lib/run-process";
import styles from "./run-progress.module.css";
import { ContextMetricsDetails } from "./context-metrics";
import { RunTraceDetails } from "./run-trace";

type Api = <T>(path: string, body?: unknown) => Promise<T>;
export function RunProcess({ value, api, root, presentation = "record", waitingLabel, onUnavailable }: { value?: RunProcessData; api: Api; root: string; presentation?: "record" | "conversation"; waitingLabel?: string; onUnavailable?: () => void }) {
  const [older, setOlder] = useState<ProcessStep[]>([]);
  const [cursor, setCursor] = useState<number | null | undefined>(undefined);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [hiddenSnapshot, setHiddenSnapshot] = useState<string | null>(null);
  const [extra, setExtra] = useState<Partial<Pick<RunProcessData,"sources" | "receipts" | "next_source_cursor" | "next_receipt_cursor">>>({});
  const [clock, setClock] = useState({ snapshot: "", seconds: 0 });
  const generation = useRef(0);
  const lock = useRef(false);
  const active = !!value && !["completed", "partial", "failed", "cancelled"].includes(value.status) && !value.reverted;
  useEffect(() => {
    if (!value || !active) return;
    const snapshot = value.observed_at;
    const started = Date.now();
    const timer = setInterval(() => setClock({ snapshot, seconds: Math.max(0, (Date.now()-started)/1000) }), 1000);
    return () => clearInterval(timer);
  }, [active, value?.observed_at, value]);
  useEffect(() => { const version = generation; return () => { version.current++; }; }, []);
  if (!value) return null;
  const steps = mergeProcessSteps(older, value.steps);
  const before = cursor === undefined ? value.next_before : cursor;
  const more = async () => {
    if (lock.current || before === null) return;
    lock.current = true; setBusy(true); setError("");
    const own = generation.current;
    try {
      const next = await api<RunProcessData>(`${root}/${value.run_id}/process?before=${before}`);
      if (own !== generation.current) return;
      if (next.run_id !== value.run_id) throw new Error("过程记录与当前工作不一致。");
      setOlder(old => mergeProcessSteps(next.steps, mergeProcessSteps(old, value.steps)));
      setCursor(next.next_before);
    } catch (failure) { if (own === generation.current) { setError(failure instanceof Error ? failure.message : "早期记录暂不可读。"); if ([401, 403, 404].includes((failure as {status?:number}).status ?? 0)) { setOlder([]); setExtra({}); setCursor(undefined); setHiddenSnapshot(value.observed_at); onUnavailable?.(); } } }
    finally { if (own === generation.current) { lock.current=false; setBusy(false); } }
  };
  const latest = value.steps.at(-1);
  const moreRecords = async (kind:"sources"|"receipts") => {
    const key = kind === "sources" ? "next_source_cursor" : "next_receipt_cursor";
    const nextCursor = extra[key] === undefined ? value[key] : extra[key];
    if (lock.current || !nextCursor) return;
    const own = generation.current;
    lock.current=true; setBusy(true); setError("");
    try {
      const next = await api<RunProcessData>(`${root}/${value.run_id}/process?${kind === "sources" ? "source_cursor" : "receipt_cursor"}=${nextCursor}`);
      if (own !== generation.current) return;
      if (next.run_id !== value.run_id) throw new Error("过程记录与当前工作不一致。");
      setExtra(old => ({...old, [kind]:[...new Map([...(old[kind] ?? value[kind]), ...next[kind]].map(row=>[row.id,row])).values()], [key]:next[key]}));
    } catch (failure) { if (own === generation.current) { setError(failure instanceof Error ? failure.message : "记录暂不可读。"); if ([401, 403, 404].includes((failure as {status?:number}).status ?? 0)) { setExtra({}); setOlder([]); setCursor(undefined); setHiddenSnapshot(value.observed_at); onUnavailable?.(); } } }
    finally { if (own===generation.current) { lock.current=false;setBusy(false); } }
  };
  const sources = extra.sources ?? value.sources, receipts = extra.receipts ?? value.receipts;
  const sourceCursor = extra.next_source_cursor === undefined ? value.next_source_cursor : extra.next_source_cursor;
  const receiptCursor = extra.next_receipt_cursor === undefined ? value.next_receipt_cursor : extra.next_receipt_cursor;
  if (hiddenSnapshot === value.observed_at) return <section aria-label="小Pai处理过程" className="rounded-lg border p-3"><p role="alert" className="text-sm">当前无权读取处理过程。请核对当前状态，原记录不会因此重发。</p></section>;
  if (presentation === "conversation") {
    const entries = conversationProgress(steps);
    if (!entries.length && before === null && value.status === "completed" && !value.reverted && !value.error_code) return null;
    const phases = conversationPhases(entries);
    const renderPhase = (phase: ProgressPhase) => {
      if (phase.kind === "note") return <li key={phase.id} className={styles.note}>{phase.label}</li>;
      return <li key={phase.id}><details className={styles.activity} data-kind={phase.kind}><summary>
        {phase.kind === "issue" && <i className={styles.issueDot} aria-hidden="true" />}
        <span>{phase.label}</span>
        <CaretRight size={12} className={styles.chevron} aria-hidden="true" />
      </summary><div className={styles.detail}>{phase.entries.map(entry => {
        const count = entry.kind !== "context" ? progressCounts(entry, value.status === "running") : "";
        return <div key={entry.id} className={styles.detailGroup}>
          {phase.entries.length > 1 && <p className={styles.detailTitle}>{entry.text}{count && <small>{count}</small>}</p>}
          {entry.steps.map(step =>
            <p key={step.id}><time dateTime={step.at}>{new Date(step.at).toLocaleTimeString("zh-CN",{hour:"2-digit", minute:"2-digit"})}</time>
              <span>{entry.kind === "context" ? "已整理此前的对话资料" : step.label}</span></p>)}
          {phase.entries.length === 1 && count && <small>{count}</small>}
        </div>;
      })}</div></details></li>;
    };
    const earlier = phases.slice(0, -4);
    const reading = before !== null && <button type="button" className={styles.more} disabled={busy} onClick={() => void more()}>{busy ? "正在读取…" : "读取更早步骤"}</button>;
    const feed = <>
      {(earlier.length > 0 || before !== null) && <details className={styles.history}><summary><span>查看更早步骤</span><CaretRight size={12} className={styles.chevron} aria-hidden="true"/></summary>
        <div className={styles.historyBody}>{reading}<ol>{earlier.map(renderPhase)}</ol></div></details>}
      {error && <p role="alert">{error}</p>}
      <ol>{phases.slice(-4).map(renderPhase)}</ol>
    </>;
    // Quiet hierarchical disclosure: finished runs fold into one clean line above the answer.
    if (!active && entries.length) {
      const failed = value.status === "failed" || Boolean(value.error_code);
      return <section className={styles.feed} aria-label="小Pai处理进展"><details className={styles.done} data-state={failed ? "failed" : "done"}>
        <summary>{failed && <i className={styles.issueDot} aria-hidden="true" />}<span>{progressTitle(value, steps)} · {processAge(value, 0)}</span><CaretRight size={13} className={styles.chevron} aria-hidden="true"/></summary>
        <div className={styles.doneSteps}>{feed}<RunTraceDetails api={api} root={root} runId={value.run_id} /></div>
      </details></section>;
    }
    return <section className={styles.feed} aria-label="小Pai处理进展">
      <p className={styles.status} data-active={active || undefined}>{active && <i className={styles.pulseDot} aria-hidden="true" />}<span>{waitingLabel ?? progressTitle(value, steps)}</span><small>{processAge(value, clock.snapshot === value.observed_at ? clock.seconds : 0)}</small></p>
      {active && value.working_state && value.working_state.plan_steps.length > 1 && <div className={styles.plan} aria-label="本次执行步骤板">
        <p>我准备这样做 · 已完成 {value.working_state.plan_steps.filter(step => step.status === "done").length}/{value.working_state.plan_steps.length}</p>
        <ol>{value.working_state.plan_steps.map(step => <li key={step.step_id} data-status={step.status}><i aria-hidden="true">{step.status === "done" ? "✓" : step.status === "failed" ? "!" : ""}</i>{actionLabel(step.tool)}</li>)}</ol>
      </div>}
      {(phases.length > 0 || before !== null || error) && <div className={styles.liveSteps}>{feed}</div>}
    </section>;
  }
  const title = value.reverted ? "撤回已办理，请核对实际结果" : value.status === "failed" ? "执行未完成，记录已保留" : value.status === "cancelled" ? "后续执行已停止" : value.status === "waiting_input" ? value.error_code === "EXTERNAL_OUTCOME_UNKNOWN" ? "原调用结果待核对" : value.error_code ? "等待执行条件恢复" : "等待你的答复或确认" : latest ? processStepLabel(latest) : "已保存，等待执行服务";
  return <section aria-label="小Pai处理过程" className="rounded-lg border border-border p-3 space-y-2">
    <div className="flex flex-wrap items-center justify-between gap-2 text-sm"><span className="font-medium">处理过程</span><span className="subtle">{value.ended_at ? "受理至结束" : active ? "从受理起（含等待）" : ""} {processAge(value, clock.snapshot === value.observed_at ? clock.seconds : 0)}</span></div>
    <p role="status" className="text-sm break-words">{title}</p>
    <p className="subtle">已保存 {value.call_counts.completed} 次处理 · 已提交 {value.business_receipt_count} 条动作{value.call_counts.pending > 0 ? ` · ${value.call_counts.pending} 次处理中或待核实` : ""}</p>
    {value.working_state && value.working_state.plan_steps.length > 0 && (
      <div className="space-y-1 text-xs" aria-label="本次执行步骤板">
        <p className="subtle">执行进度 · 已完成 {value.working_state.plan_steps.filter(s => s.status === "done").length}/{value.working_state.plan_steps.length}</p>
        <ol className="space-y-0.5">{value.working_state.plan_steps.map(step => (
          <li key={step.step_id} className="subtle">{step.status === "done" ? "✓" : step.status === "failed" ? "!" : "…"} {actionLabel(step.tool)}</li>
        ))}</ol>
      </div>
    )}
    <ContextMetricsDetails steps={steps} />
    <RunTraceDetails api={api} root={root} runId={value.run_id} />
    <details><summary className="cursor-pointer text-sm">查看步骤、依据与提交记录</summary>
      <div className="mt-3 space-y-3 text-sm">
        <p className="subtle">以下为实际行动记录；步骤返回不等于业务批准。绑定依据 {value.source_count} 份，人员等待计入总历时。</p>
        {error && <p role="alert">{error}</p>}
        {before !== null && <Button size="sm" variant="outline" disabled={busy} onClick={() => void more()}>{busy ? "正在读取…" : "读取更早步骤"}</Button>}
        {!steps.length && <p className="subtle">尚无已登记的处理步骤。</p>}
        {sources.length > 0 && <div className="space-y-2"><p className="font-medium">本次绑定依据</p>{sources.map(source => <p key={source.id} className="break-words">{source.title} · 第 {source.bound_revision} 版{source.current_revision !== source.bound_revision ? "（当前版本已变化）" : ""}</p>)}{sourceCursor && <Button size="sm" variant="outline" disabled={busy} onClick={()=>void moreRecords("sources")}>更多绑定依据</Button>}</div>}
        <ol className="space-y-3">{steps.map(step => <li key={step.id} className="space-y-1 break-words"><p>{processStepLabel(step)}</p>{[...(step.context_omitted ?? []), ...(step.context_issues ?? [])].map((issue, index) => <p key={index} className="subtle">{contextIssueLabel(issue)}</p>)}<time className="subtle" dateTime={step.at}>{formatMoment(step.at)}</time></li>)}</ol>
        {receipts.length > 0 && <div className="space-y-2"><p className="font-medium">实际提交记录</p>{receipts.map(receipt => <p key={receipt.id} className="subtle break-all">{receipt.operation} · 第 {receipt.subject_revision} 版<br/>记录 {receipt.id}</p>)}{receiptCursor && <Button size="sm" variant="outline" disabled={busy} onClick={()=>void moreRecords("receipts")}>更多提交记录</Button>}</div>}
        <p className="subtle">运行中按实际记录更新；关闭或刷新页面不启动新的模型调用。</p>
      </div>
    </details>
  </section>;
}
