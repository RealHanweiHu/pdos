"use client";

/* 要我决定 · 小Pai 运行 (D78): one card per run with its unanswered questions and pending
   candidates. A run's T0/T1 candidates can be confirmed as one package (D77, P77): all
   are selected by default, any one can be left out, each is previewed and saved on its
   own, and the result lists every item. Named (T2) and multi-step items stay in the run. */
import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, CheckCircle, Sparkle, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { OnboardingHint } from "./getting-started";
import { proofClockCurrent } from "@/lib/proof-clock";
import { CandidateReviewBody } from "@/features/xiaopai/candidate-review";
import {
  answerableHere, answerOptions, answerRequest, candidateName, confirmPackage, decisionTitle, inboxStatesPath, initialSelection, listedRun, olderRunDecisionsPath, parseOlderRunDecisions, previewPackage, runTitle, setAsideBody, statusNames,
  type PackageFailure, type PackagePreview, type PackageResult, type RunDecision, type RunDecisionsApi, type SetAsideRun,
} from "@/features/my-work/lib/run-decisions";
import { TogetherDialog } from "./run-decisions-together";
import styles from "./run-decisions.module.css";
import { formatMoment } from "@/lib/format-time";

const reviewCodes: Record<string, string> = {
  EXTERNAL_OUTCOME_UNKNOWN: "上次外部操作的结果需要核对",
  SOURCE_UNAVAILABLE: "模型服务暂不可用，可在对话中重试",
};
const separate: Record<string, string> = { separate_entry: "在对话里处理", named_decision: "需本人单独签批" };
const effect = (review: Record<string, unknown>) => typeof review.effect === "string" && review.effect.trim() ? review.effect : "请核对即将保存的内容。";
const candidateTitle = (item: RunDecision["candidates"][number]) => {
  const payload = item.command?.payload ?? {};
  // Platform links differ by platform and reason; show both so same-named items can be told apart.
  const platform = payload.new_platform as { code?: unknown } | undefined;
  if (platform && typeof platform.code === "string") return [platform.code, payload.reason].filter(value => typeof value === "string" && value.trim()).join(" · ");
  const title = payload.title ?? payload.name ?? payload.fact_summary ?? payload.question ?? item.summary?.title;
  return typeof title === "string" && title.trim() ? title : null;
};

const entryLabel = (item: RunDecision, eventId: string, operation: string) => {
  const entry = item.candidates.find(candidate => candidate.event_id === eventId), title = entry ? candidateTitle(entry) : null;
  return `${candidateName({ operation } as RunDecision["candidates"][number])}${title ? ` · ${title}` : ""}`;
};

type Stage =
  | { kind: "previewing" }
  | { kind: "review"; previews: PackagePreview[]; failures: PackageFailure[] }
  | { kind: "saving"; previews: PackagePreview[] }
  | { kind: "result"; result: PackageResult | null; error: string; previews: PackagePreview[] };

/** D424: answer the run's current questions in place; the run resumes as from the conversation. */
function RunAnswers({ api, item, onOpenRun, onChanged }: { api: RunDecisionsApi; item: RunDecision; onOpenRun: () => void; onChanged: () => void }) {
  const [picked, setPicked] = useState<Record<string, string>>({}), [typed, setTyped] = useState<Record<string, string>>({});
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle"), [error, setError] = useState("");
  const requestKey = useRef("");
  const values = Object.fromEntries(item.questions.map(question => [question.id, (typed[question.id] ?? "").trim() || picked[question.id] || ""]));
  const ready = item.questions.every(question => !!values[question.id]);
  async function submit() {
    if (!ready || state !== "idle") return;
    setState("sending"); setError("");
    // One key per filled-in answer set: a retry after a lost response is the same answer.
    requestKey.current ||= crypto.randomUUID();
    try {
      const { path, body } = answerRequest(item, values, requestKey.current);
      await api<unknown>(path, body);
      setState("sent");
      onChanged();
    } catch (failure) { setState("idle"); setError(failure instanceof Error ? failure.message : "回答未提交，请重试。"); }
  }
  const change = (update: () => void) => { requestKey.current = ""; update(); };
  return <section className={styles.block} aria-label="待答问题">
    <h4>待答问题 <span>{item.questions.length}</span></h4>
    <ol className={styles.answers}>{item.questions.map(question => <li key={question.id}>
      <p>{question.question}</p>{question.why && <small>{question.why}</small>}
      {answerOptions(question).length > 0 && <div className={styles.choices} role="group" aria-label={question.question}>{answerOptions(question).map(option =>
        <Button key={option.value} size="xs" variant={picked[question.id] === option.value && !typed[question.id]?.trim() ? "default" : "outline"} aria-pressed={picked[question.id] === option.value && !typed[question.id]?.trim()}
          disabled={state !== "idle"} onClick={() => change(() => { setPicked(old => ({ ...old, [question.id]: option.value })); setTyped(old => ({ ...old, [question.id]: "" })); })}>{option.label}</Button>)}</div>}
      {(question.allow_free_text || !answerOptions(question).length) && <input className={styles.answerText} aria-label={`回答：${question.question}`} placeholder={answerOptions(question).length ? "或直接写你的回答" : "写你的回答"}
        value={typed[question.id] ?? ""} disabled={state !== "idle"} maxLength={2000} onChange={event => { const value = event.target.value; change(() => setTyped(old => ({ ...old, [question.id]: value }))); }}/>}
    </li>)}</ol>
    <div className={styles.actions}>
      {state === "sent"
        ? <span role="status">已提交，小Pai 会接着处理。</span>
        : <Button size="xs" disabled={!ready || state !== "idle"} onClick={() => void submit()}>{state === "sending" ? "正在提交…" : "提交回答"}</Button>}
      <Button size="xs" variant="ghost" onClick={onOpenRun}>在对话中回答</Button>
    </div>
    {error && <p className={styles.error} role="alert">{error}</p>}
  </section>;
}

function RunCard({ api, item, focusEvent, asideDisabled, onAside, onOpenRun, onChanged }: { api: RunDecisionsApi; item: RunDecision; focusEvent: string | null | undefined; asideDisabled?: boolean; onAside?: () => void; onOpenRun: (runId: string, categoryId: string) => void; onChanged: () => void }) {
  const [selected, setSelected] = useState(() => initialSelection(item, focusEvent ?? null));
  const [stage, setStage] = useState<Stage | null>(null);
  const [error, setError] = useState("");
  const [showAll, setShowAll] = useState(false);
  const card = useRef<HTMLElement>(null), dialog = useRef<HTMLDialogElement>(null), trigger = useRef<HTMLButtonElement>(null);
  const eligible = item.candidates.filter(entry => entry.package);
  const categoryId = item.category?.id ?? "";
  useEffect(() => {
    if (focusEvent === undefined || !card.current) return;
    card.current.scrollIntoView({ block: "center" });
    card.current.focus({ preventScroll: true });
  }, [focusEvent]);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (stage && !element.open) element.showModal();
    else if (!stage && element.open) { element.close(); trigger.current?.focus(); }
  }, [stage]);
  const label = (eventId: string, operation: string) => entryLabel(item, eventId, operation);
  const toggle = (id: string) => setSelected(old => old.includes(id) ? old.filter(value => value !== id) : [...old, id]);
  async function review() {
    setError(""); setStage({ kind: "previewing" });
    try {
      const { previews, failures } = await previewPackage(api, item, selected);
      setStage({ kind: "review", previews, failures });
    } catch (failure) { setStage(null); setError((failure as Error).message); }
  }
  async function save(previews: PackagePreview[]) {
    if (previews.some(preview => !proofClockCurrent("T1", preview.expiresAt))) { setStage(null); setError("本次核对已过期，请重新核对整包。"); return; }
    setStage({ kind: "saving", previews });
    try { setStage({ kind: "result", result: await confirmPackage(api, item, previews), error: "", previews }); }
    catch (failure) { setStage({ kind: "result", result: null, error: (failure as Error).message, previews }); }
  }
  function close() {
    const done = stage?.kind === "result";
    setStage(null);
    if (done) onChanged();
  }
  const busy = stage?.kind === "previewing" || stage?.kind === "saving";
  return <article ref={card} tabIndex={-1} className={styles.card} data-focused={focusEvent !== undefined || undefined} aria-label={`小Pai 运行：${decisionTitle(item)}`}>
    <header className={styles.heading}>
      <Sparkle size={15} aria-hidden="true"/>
      <div><h3 title={item.goal}>{decisionTitle(item)}</h3><p>{item.category?.name ?? "个人对话"} · <time dateTime={item.created_at}>{formatMoment(item.created_at)}</time></p></div>
      {onAside && <Button size="xs" variant="ghost" disabled={busy || asideDisabled} title="先收起这一包；候选不会删除，运行有新进展时会重新出现" onClick={onAside}>忽略</Button>}
      <Button size="xs" variant="ghost" onClick={() => onOpenRun(item.run_id, categoryId)}>在对话中查看<ArrowUpRight size={12}/></Button>
    </header>
    {item.questions.length > 0 && (answerableHere(item)
      ? <RunAnswers api={api} item={item} onOpenRun={() => onOpenRun(item.run_id, categoryId)} onChanged={onChanged}/>
      : <section className={styles.block} aria-label="待答问题">
        <h4>待答问题 <span>{item.questions.length}</span></h4>
        <ol>{item.questions.map(question => <li key={question.id || question.question}><p>{question.question}</p>{question.why && <small>{question.why}</small>}</li>)}</ol>
        <Button size="xs" variant="outline" onClick={() => onOpenRun(item.run_id, categoryId)}>回答问题</Button>
      </section>)}
    {item.needs_review && <p className={styles.note}>{reviewCodes[item.error_code ?? ""] ?? "运行在等待你查看"}，请在对话中处理。</p>}
    {item.candidates.length > 0 && <section className={styles.block} aria-label="待确认草案">
      <h4>待确认草案 <span>{item.candidates.length}</span></h4>
      <ul className={styles.candidates}>{(showAll || item.candidates.length <= 5 || item.candidates.slice(4).some(entry => entry.event_id === focusEvent) ? item.candidates : item.candidates.slice(0, 4)).map(entry => {
        const title = candidateTitle(entry);
        return <li key={entry.event_id} data-preselected={focusEvent === entry.event_id || undefined}>
          {entry.package
            ? <label><input type="checkbox" checked={selected.includes(entry.event_id)} disabled={busy} onChange={() => toggle(entry.event_id)}/><span><strong>{candidateName(entry)}</strong>{title && <em>{title}</em>}</span><small>{entry.write_tier === "T1" ? "待确认" : "小Pai 起草"}</small></label>
            : <div><span><strong>{candidateName(entry)}</strong>{title && <em>{title}</em>}</span><small>{separate[entry.separate_reason ?? ""] ?? "需单独确认"}</small></div>}
        </li>;
      })}</ul>
      {!showAll && item.candidates.length > 5 && !item.candidates.slice(4).some(entry => entry.event_id === focusEvent) && <button type="button" className={styles.more} onClick={() => setShowAll(true)}>展开其余 {item.candidates.length - 4} 项{selected.filter(id => item.candidates.slice(4).some(entry => entry.event_id === id)).length ? `（已选 ${selected.filter(id => item.candidates.slice(4).some(entry => entry.event_id === id)).length} 项）` : ""}</button>}
      {item.more_candidates && <p className={styles.note}>内容较多，仅显示前 200 条，其余请在对话中查看。</p>}
      {eligible.length > 0 && <div className={styles.actions}>
        <Button ref={trigger} size="sm" disabled={busy || !selected.length} onClick={() => void review()}>{stage?.kind === "previewing" ? "正在核对…" : `确认所选（${selected.length} 项）`}</Button>
        <span>{focusEvent && eligible.some(entry => entry.event_id === focusEvent) ? "已为你预选这一条，其他项可按需勾选。" : selected.length < eligible.length ? `已取消 ${eligible.length - selected.length} 项，未选的会留在原对话里。` : "默认全选，可取消单条。"}</span>
      </div>}
    </section>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
    <dialog ref={dialog} className={styles.dialog} aria-label="确认保存" onCancel={event => { event.preventDefault(); if (!busy) close(); }}>
      {stage && <div className={styles.dialogBody}>
        <header><h3>{stage.kind === "result" ? "保存结果" : "确认以下内容"}</h3><Button size="icon-xs" variant="ghost" aria-label="关闭" disabled={busy} onClick={close}><X/></Button></header>
        <p className={styles.dialogScope}>{decisionTitle(item)} · {item.category?.name}</p>
        {stage.kind === "previewing" && <p role="status">正在准备预览…</p>}
        {stage.kind === "review" && <>
          {stage.previews.length > 0 && <ol className={styles.previewList}>{stage.previews.map((preview, index) => <li key={preview.eventId}><strong>{label(preview.eventId, preview.operation)}</strong><p>{effect(preview.review)}</p><details className={styles.review} open={stage.previews.length === 1 || undefined}><summary>查看第 {index + 1} 项明细</summary><CandidateReviewBody preview={{ command: preview.command, review: preview.review, expires_at: preview.expiresAt ?? "" }}/></details></li>)}</ol>}
          {stage.failures.length > 0 && <div className={styles.failures} role="alert"><p>以下 {stage.failures.length} 项暂时无法预览：</p><ul>{stage.failures.map(failure => <li key={failure.eventId}>{label(failure.eventId, failure.operation)}：{failure.message}</li>)}</ul></div>}
          <p className={styles.note}>逐条保存，单条失败不影响其他项。</p>
          <div className={styles.actions}><Button disabled={!stage.previews.length} onClick={() => void save(stage.previews)}><CheckCircle/>确认保存（{stage.previews.length} 项）</Button><Button variant="outline" onClick={close}>返回</Button></div>
        </>}
        {stage.kind === "saving" && <p role="status">正在逐条保存 {stage.previews.length} 项…</p>}
        {stage.kind === "result" && <>
          {stage.error ? <p role="alert">{stage.error} 已保存的候选以原运行为准，请刷新后核对。</p> : stage.result && <>
            <p role="status">已保存 {stage.result.adopted} 项{stage.result.items.length > stage.result.adopted ? `，另有 ${stage.result.items.length - stage.result.adopted} 项未保存` : ""}。</p>
            <ol className={styles.previewList}>{stage.result.items.map(entry => <li key={entry.event_id} data-status={entry.status}><strong>{label(entry.event_id, entry.operation)}</strong><span>{statusNames[entry.status]}</span>{entry.error && <p>{entry.error.message}</p>}{entry.receipt?.subject_type === "proposal" && categoryId && <a href={`/categories/${categoryId}/proposals/${entry.receipt.subject_id}`}>打开立项书</a>}</li>)}</ol>
          </>}
          <div className={styles.actions}><Button onClick={close}>完成</Button></div>
        </>}
      </div>}
    </dialog>
  </article>;
}

export function RunDecisions({ api, runs: firstRuns, setAside = [], setAsideCount, agedDays = 14, focus, older: olderFrom = null, unavailable = 0, onOpenRun, onChanged }: { api: RunDecisionsApi; runs: RunDecision[]; setAside?: SetAsideRun[]; setAsideCount?: number; agedDays?: number; focus: { runId: string; eventId: string | null } | null; /** Where the next older page starts (D426); null when every run is listed. */ older?: string | null; unavailable?: number; onOpenRun: (runId: string, categoryId: string) => void; onChanged: () => void }) {
  // D798: 忽略 writes only the person's own inbox state for the run (what 归档 in the inbox
  // writes). The run and its candidates are not touched and can still be confirmed there.
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), [confirmAll, setConfirmAll] = useState(false), [together, setTogether] = useState(false);
  // D426: older pages the person asked for, kept with where the next one starts.
  const [older, setOlder] = useState<RunDecision[]>([]), [olderNext, setOlderNext] = useState<string | null | undefined>(undefined);
  const runs = [...firstRuns, ...older.filter(item => !firstRuns.some(first => first.run_id === item.run_id))];
  const nextBefore = olderNext === undefined ? olderFrom : olderNext;
  if (!runs.length && !setAside.length && !nextBefore) return olderFrom ? <p className={styles.note} role="status">更早的运行里也没有需要你决定的了。</p> : null;
  async function loadOlder() {
    if (busy || !nextBefore) return;
    setBusy(true); setError("");
    try {
      const page = parseOlderRunDecisions(await api<unknown>(olderRunDecisionsPath(nextBefore)));
      setOlder(previous => [...previous, ...page.runs.filter(item => !previous.some(seen => seen.run_id === item.run_id))]);
      setOlderNext(page.nextBefore);
    } catch (failure) { setError(failure instanceof Error ? failure.message : "更早的待决定运行暂时读不出。"); }
    finally { setBusy(false); }
  }
  const listed = runs.filter(listedRun), aged = runs.filter(item => item.aged);
  const earlier = (runId: string) => runs.filter(item => item.superseded_by === runId);
  async function change(items: Pick<RunDecision, "run_id" | "reading_token" | "inbox">[], archived: boolean) {
    if (busy || !items.length) return;
    setBusy(true); setError("");
    let failed = 0;
    // One at a time: each run has its own state revision, and a failure names how many are left.
    for (const item of items) {
      try { await api<unknown>(inboxStatesPath, setAsideBody(item, archived, crypto.randomUUID())); } catch { failed += 1; }
    }
    setBusy(false); setConfirmAll(false);
    if (failed) setError(`有 ${failed} 包没有${archived ? "忽略" : "恢复"}成功，可能刚有新进展，请刷新后再试。`);
    onChanged();
  }
  const card = (item: RunDecision) => <RunCard key={`${item.run_id}:${item.reading_token}:${item.candidates.map(entry => entry.sequence).join(".")}:${focus?.runId === item.run_id ? focus.eventId ?? "" : "-"}`} api={api} item={item} focusEvent={focus?.runId === item.run_id ? focus.eventId : undefined} asideDisabled={busy} onAside={item.inbox ? () => void change([item], true) : undefined} onOpenRun={onOpenRun} onChanged={onChanged}/>;
  const holdsFocus = (items: RunDecision[]) => items.some(item => item.run_id === focus?.runId);
  const canSetAside = listed.filter(item => item.inbox);
  // Only cards that are listed and can be confirmed in one step; older and aged ones stay folded.
  const confirmable = listed.filter(item => item.category && item.candidates.some(entry => entry.package));
  return <div className={styles.list} aria-label="小Pai 运行的待决定事项">
    <OnboardingHint hintKey="run_decisions" />
    {(nextBefore || unavailable > 0) && <p className={styles.note} role="status">{nextBefore ? runs.length ? `已列出最近 ${runs.length} 个需要你决定的运行，还有更早的。` : "最近的运行里没有需要你决定的，还有更早的。" : ""}{unavailable > 0 ? `另有 ${unavailable} 个运行的资料当前不可读，未列出。` : ""}{nextBefore && <> <Button size="xs" variant="ghost" disabled={busy} onClick={() => void loadOlder()}>{busy ? "正在读取…" : "查看更早"}</Button></>}</p>}
    {(canSetAside.length > 1 || confirmable.length > 1) && <div className={styles.toolbar}>
      {confirmable.length > 1 && !confirmAll && <Button size="xs" variant="outline" disabled={busy} onClick={() => setTogether(true)}>选几项一起确认</Button>}
      {confirmAll
        ? <><span>把这 {canSetAside.length} 包都收起？候选不会删除，仍可在各自的对话里确认；运行有新进展时会重新出现。</span><Button size="xs" disabled={busy} onClick={() => void change(canSetAside, true)}>{busy ? "正在忽略…" : `确认忽略 ${canSetAside.length} 包`}</Button><Button size="xs" variant="outline" disabled={busy} onClick={() => setConfirmAll(false)}>取消</Button></>
        : canSetAside.length > 1 && <Button size="xs" variant="ghost" disabled={busy} onClick={() => setConfirmAll(true)}>全部忽略</Button>}
    </div>}
    {together && <TogetherDialog api={api} runs={confirmable} label={entryLabel} onClose={() => setTogether(false)} onChanged={onChanged}/>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
    {listed.map(item => {
      const older = earlier(item.run_id);
      return <div key={item.run_id} className={styles.group}>
        {card(item)}
        {older.length > 0 && <details className={styles.fold} open={holdsFocus(older) || undefined}><summary>同一立项书还有 {older.length} 包较早的候选</summary>{older.map(card)}</details>}
      </div>;
    })}
    {aged.length > 0 && <details className={styles.fold} open={holdsFocus(aged) || undefined}><summary>超过 {agedDays} 天未处理的候选（{aged.length} 包，不计入待决定）</summary>{aged.map(card)}</details>}
    {setAside.length > 0 && <details className={styles.fold}><summary>已忽略（{setAsideCount ?? setAside.length} 包）</summary>
      <ul className={styles.asideList}>{setAside.map(item => <li key={item.run_id}>
        <span title={item.goal}>{item.subject?.title?.trim() || runTitle(item.goal)}</span>
        <small>{item.category?.name ?? "个人对话"} · <time dateTime={item.created_at}>{formatMoment(item.created_at)}</time></small>
        <Button size="xs" variant="ghost" onClick={() => onOpenRun(item.run_id, item.category?.id ?? "")}>在对话中查看</Button>
        <Button size="xs" variant="outline" disabled={busy} onClick={() => void change([item], false)}>恢复</Button>
      </li>)}</ul>
      {(setAsideCount ?? 0) > setAside.length && <p className={styles.note}>只列出最近 {setAside.length} 包，其余可在收件箱的“已归档”里找到。</p>}
    </details>}
  </div>;
}
