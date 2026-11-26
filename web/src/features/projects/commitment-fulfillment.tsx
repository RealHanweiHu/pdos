"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowClockwise, CheckCircle, ClipboardText } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { Person } from "@/components/ui/list-rows";
import { blankFulfillmentLocal, canReviewFulfillment, fulfillmentDraft, fulfillmentDraftCurrent, fulfillmentPreviewCurrent, fulfillmentStorageKey, newFulfillmentCommand, readFulfillment, restoreFulfillmentLocal, runFulfillmentRequest, type FulfillmentCommitment, type FulfillmentLocal, type FulfillmentPayload, type FulfillmentPending, type FulfillmentPrepared, type FulfillmentView } from "@/features/projects/lib/commitment-fulfillment";
import type { ProjectWorkApi, WorkCheck, WorkScope } from "@/lib/project-work";
import styles from "./commitment-fulfillment.module.css";

type Props = { api: ProjectWorkApi; scope: WorkScope; onRefresh: () => void; readVersion?: number; members?: { id: string; name: string }[] };
// People by name and instants in the reader's own clock; identifiers stay in hover text.
const at = (value: string | null | undefined, timeZone?: string) => { if (!value || !Number.isFinite(Date.parse(value))) return "未定"; try { return new Date(value).toLocaleString("zh-CN", { dateStyle: "medium", timeStyle: "short", timeZone }); } catch { return new Date(value).toLocaleString("zh-CN", { dateStyle: "medium", timeStyle: "short" }); } };
const json = (v: unknown) => JSON.stringify(v, null, 2);
const taskStates = { proposed: "待分派", assigned: "待接受", accepted: "已接受", in_progress: "进行中", submitted: "待验收", completed: "验收通过", cancelled: "已取消" };
const resultStates = { present: "已提供", partial: "部分提供", missing: "缺失" };
const checkStates = { accepted: "满足", rejected: "不满足", unknown: "待确认" };

export function CommitmentFulfillment(props: Props) { const s = props.scope; return <ScopedCommitmentFulfillment key={json([s.principalId, s.categoryId, s.productId, s.projectId])} {...props}/>; }

function ScopedCommitmentFulfillment({ api, scope, onRefresh, readVersion = 0, members = [] }: Props) {
  const person = (id: string) => members.find(item => item.id === id)?.name ?? "姓名暂不可读";
  const { categoryId, productId, projectId, principalId } = scope, storageKey = fulfillmentStorageKey(scope);
  const [local, setLocal] = useState<FulfillmentLocal>(() => blankFulfillmentLocal(scope));
  const localRef = useRef(local), epoch = useRef(0), alive = useRef(false), lock = useRef(false);
  const [hydrated, setHydrated] = useState(false), [storageOk, setStorageOk] = useState(false), [busy, setBusy] = useState(false), [denied, setDenied] = useState(false);
  const [attempt, setAttempt] = useState(0), [notice, setNotice] = useState(""), [error, setError] = useState(""), [prepared, setPrepared] = useState<FulfillmentPrepared | null>(null);
  const [reading, setReading] = useState<{ api: ProjectWorkApi; attempt: number; version: number; data: FulfillmentView | null; error: string } | null>(null);
  const data = reading?.api === api && reading.attempt === attempt && reading.version === readVersion && !denied ? reading.data : null;
  const readError = reading?.api === api && reading.attempt === attempt && reading.version === readVersion ? reading.error : "";
  const draft = local.draft, selected = data?.commitments.find(row => row.id === draft?.commitment.id);
  const current = !!draft && !!selected && fulfillmentDraftCurrent(draft, selected, scope);
  const editable = hydrated && storageOk && !!data && !denied && !busy && !local.pending && !prepared;

  function persist(value: FulfillmentLocal) { localStorage.setItem(storageKey, json(value)); localRef.current = value; setLocal(value); setStorageOk(true); }
  function saveEvent(value: FulfillmentLocal) { try { persist(value); return true; } catch { setStorageOk(false); setNotice("草稿没能保存，请重试。"); return false; } }
  function change(value: Partial<FulfillmentPayload>) { if (localRef.current.draft) saveEvent({ ...localRef.current, draft: { ...localRef.current.draft, ...value }, receipt: null, completed: null }); }
  function updateCheck(key: string, value: Partial<WorkCheck>) { if (localRef.current.draft) change({ checks: localRef.current.draft.checks.map(row => row.key === key ? { ...row, ...value } : row) }); }
  const clearPrivate = useCallback((message: string) => {
    epoch.current++; lock.current = false; setBusy(false);
    let removed = true; try { localStorage.removeItem(storageKey); } catch { removed = false; }
    const empty = blankFulfillmentLocal({ categoryId, productId, projectId, principalId }); localRef.current = empty; setLocal(empty); setPrepared(null); setReading(null); setDenied(true); setError(message);
    setNotice(removed ? "你已无权访问这个项目，本机草稿已清除。" : "你已无权访问这个项目，本机草稿没能清除。");
  }, [storageKey, categoryId, productId, projectId, principalId]);
  useEffect(() => {
    const generation = ++epoch.current; alive.current = true; lock.current = false;
    void Promise.resolve().then(() => { if (!alive.current || epoch.current !== generation) return; try { const raw = localStorage.getItem(storageKey), saved = raw ? restoreFulfillmentLocal(JSON.parse(raw), { categoryId, productId, projectId, principalId }) : null; const value = saved ?? blankFulfillmentLocal({ categoryId, productId, projectId, principalId }); localRef.current = value; setLocal(value); setStorageOk(true); setHydrated(true); setBusy(false); setPrepared(null); if (saved?.pending) setNotice("上次的提交没有完成，请重试提交。"); } catch { setStorageOk(false); setHydrated(true); setNotice("草稿没能读取，暂时不能保存，请刷新重试。"); } });
    return () => { alive.current = false; epoch.current = generation + 1; lock.current = false; };
  }, [api, storageKey, categoryId, productId, projectId, principalId]);
  useEffect(() => { let active = true; void readFulfillment(api, { categoryId, productId, projectId, principalId }).then(value => { if (active) { setReading({ api, attempt, version: readVersion, data: value, error: "" }); setDenied(false); } }).catch(failure => { if (active) { setReading({ api, attempt, version: readVersion, data: null, error: (failure as Error).message }); if ([401, 403].includes((failure as Error & { status?: number }).status ?? 0)) clearPrivate((failure as Error).message); } }); return () => { active = false; }; }, [api, categoryId, productId, projectId, principalId, attempt, readVersion, clearPrivate]);

  async function run(pending: FulfillmentPending) {
    if (lock.current || !alive.current || !storageOk || denied) return;
    lock.current = true; setBusy(true); setError(""); const generation = epoch.current, active = () => alive.current && epoch.current === generation;
    try {
      const result = await runFulfillmentRequest(api, pending, scope, step => { if (active()) persist({ ...localRef.current, pending: step, receipt: null, completed: null }); }, active);
      if (!active() || !result) return;
      if (result.stage === "preview") { setPrepared(result.prepared); setNotice(""); }
      else { persist({ ...localRef.current, draft: null, pending: null, receipt: result.receipt, completed: result.command }); setPrepared(null); setNotice(""); setAttempt(value => value + 1); onRefresh(); }
    } catch (failure) { if (active()) { const err = failure as Error & { status?: number }; if ([401, 403].includes(err.status ?? 0)) clearPrivate(err.message); else { setError(err.message); setNotice(localRef.current.pending?.stage === "execute" ? "还不确定是否保存成功，请重试这次提交。" : "没能提交，请重试提交。"); } } }
    finally { if (active()) { lock.current = false; setBusy(false); } }
  }
  function choose(row: FulfillmentCommitment) { if (!editable) return; try { const next = { ...localRef.current, draft: fulfillmentDraft(row, scope), receipt: null, completed: null }; if (saveEvent(next)) { setError(""); setNotice(""); } } catch (failure) { setError((failure as Error).message); } }
  function start() { if (!editable || !current || !draft || !selected || !data) return; try { const command = newFulfillmentCommand(scope, data.product_revision, draft, selected), pending: FulfillmentPending = { stage: "inputs", command }; if (saveEvent({ ...localRef.current, pending, receipt: null, completed: null })) void run(pending); } catch (failure) { setError((failure as Error).message); } }
  function confirm() { if (!prepared || busy) return; if (!fulfillmentPreviewCurrent(prepared)) { setError("确认已超时，请返回编辑后重新点“下一步”。"); return; } const pending: FulfillmentPending = { stage: "execute", command: prepared.command }; if (saveEvent({ ...localRef.current, pending, receipt: null, completed: null })) void run(pending); }
  const preparedTitle = prepared ? data?.commitments.find(row => row.id === prepared.command.payload.commitment.id)?.task.title : undefined;
  const allPresent = !!selected &&selected.outcome_keys.every(key => selected.submission?.results.find(row => row.key === key)?.status === "present");
  return <section className={styles.root} aria-label="承诺履行核对">
    <header className={styles.listHead}><h3>承诺履行</h3>{data && <span>{data.commitments.length} 项{data.commitments.some(row => canReviewFulfillment(row, scope)) ? ` · ${data.commitments.filter(row => canReviewFulfillment(row, scope)).length} 项等你核对` : ""}</span>}<Button variant="ghost" size="xs" disabled={busy} aria-label="刷新承诺履行" onClick={() => setAttempt(value => value + 1)}><ArrowClockwise aria-hidden="true"/>刷新</Button></header>
    <p className={styles.hint}>任务验收通过后，承诺接收人还需各自核对承诺是否履行。</p>
    {notice && <p className={styles.notice} role="status">{notice}</p>}{error && <p className={styles.error} role="alert">{error}</p>}
    {!data && !readError && !denied && <p role="status">正在加载…</p>}
    {readError && <p className={styles.error} role="alert">承诺履行没能加载：{readError}。请刷新重试。</p>}
    {data && <>{data.commitments.length === 0 ? <p className={styles.hint}>还没有承诺。</p> : <div className={styles.rowList}>{data.commitments.map(row => <details className={styles.foldRow} key={row.id} open={draft?.commitment?.id === row.id || undefined}>
      <summary><span className="workspace-dot" data-tone={row.status.startsWith("released") ? "hollow" : row.fulfillment.state === "fulfilled" ? "success" : canReviewFulfillment(row, scope) ? "primary" : "warning"} aria-hidden="true"/><span className={styles.foldTitle}>{row.task.title}</span><span className={styles.foldMeta}><span className={styles.parties}><Person name={person(row.promisor_id)}/><span aria-hidden="true">→</span><Person name={person(row.recipient_id)}/></span><span className="workspace-row-date">{at(row.promised_at, row.original_timezone)}</span><span className="workspace-chip">{row.status === "released_by_reassignment" ? "因改派取消的承诺" : row.status === "released_by_cancellation" ? "因任务取消失效的承诺" : `${row.fulfillment.state === "fulfilled" ? "已履行" : "待履行"}${row.status === "superseded" ? " · 已被替换" : ""}`}</span></span></summary>
      <div className={styles.foldBody}>
      <dl className={styles.facts}><dt>承诺人</dt><dd>{person(row.promisor_id)}</dd><dt>接收人</dt><dd>{person(row.recipient_id)}{row.recipient_id === principalId ? "（你）" : ""}</dd><dt>承诺完成日期</dt><dd>{at(row.promised_at, row.original_timezone)}</dd><dt>任务状态</dt><dd>{taskStates[row.task.state]}</dd></dl>
      <p className={styles.note}>承诺成果：{row.outcome_keys.join("、")}</p>
      {row.submission ? <><p className={styles.note}>{person(row.submission.actor_id)} 提交于 {at(row.submission.time.actual_at, row.submission.time.original_timezone)}</p>{row.submission.results.map(result => <div className={styles.result} key={result.key}><strong>{result.key} · {resultStates[result.status]}{row.outcome_keys.includes(result.key) ? "" : " · 不在承诺内"}</strong><p>{result.text}</p></div>)}</> : <p className={styles.note}>还没有提交成果。</p>}
      {row.release && <p className={styles.note}>取消原因：{row.release.reason} · {person(row.release.actor_id)} · {at(row.release.recorded_at)}</p>}
      {row.fulfillment.history.length > 0 && <details className={styles.history}><summary>核对历史（{row.fulfillment.history.length}）</summary>{row.fulfillment.history.map(value => <div key={value.id}><p>{value.decision === "accepted" ? "确认履行" : "退回补充"} · {person(value.actor_id)} · {at(value.recorded_at)}</p><ul>{value.checks.map(check => <li key={check.key}>{check.key}：{checkStates[check.decision]} · {check.reason}</li>)}</ul></div>)}</details>}
      {canReviewFulfillment(row, scope) ? <Button size="sm" variant="outline" disabled={!editable} onClick={() => choose(row)}><ClipboardText aria-hidden="true"/>核对履行</Button> : <p className={styles.note}>{row.status === "released_by_reassignment" ? "任务已改派，这条承诺已取消。" : row.status === "released_by_cancellation" ? "任务已取消，这条承诺已失效。" : row.fulfillment.state === "fulfilled" ? "已确认履行。" : "成果提交后，由接收人核对。"}</p>}
      </div>
    </details>)}</div>}
    {draft && !local.receipt && !denied && <section className={styles.panel} aria-label="核对履行"><h3>核对承诺成果{selected && ` · ${selected.task.title}`}</h3>{!current && <p className={styles.error}>这条承诺已有更新，请重新选择核对。</p>}<fieldset className={styles.form} disabled={!editable || !current}>
      <label>结论<select value={draft.decision} onChange={event => change({ decision: event.target.value as FulfillmentPayload["decision"] })}><option value="" disabled>请选择（不设默认）</option><option value="accepted" disabled={!allPresent}>确认履行</option><option value="returned">退回补充</option></select></label>{!allPresent && <p className={styles.note}>还有成果未提供，暂不能确认履行。</p>}
      {draft.checks.map(check => { const result = selected?.submission?.results.find(row => row.key === check.key); return <div className={styles.result} key={check.key}><h4>{check.key} · {result ? resultStates[result.status] : "未提供"}</h4><p>{result?.text ?? "没有提交这项成果。"}</p><label>{check.key} 结论<select value={check.decision} onChange={event => updateCheck(check.key, { decision: event.target.value as WorkCheck["decision"] })}><option value="unknown">待确认</option><option value="accepted">满足</option><option value="rejected">不满足</option></select></label><label>{check.key} 说明<textarea value={check.reason} onChange={event => updateCheck(check.key, { reason: event.target.value })}/></label></div>; })}
      <label>说明<textarea value={draft.reason} onChange={event => change({ reason: event.target.value })}/></label><p className={styles.note}>确认履行需每项都满足；退回需至少一项不满足。</p><Button type="button" onClick={start}>下一步</Button>
    </fieldset></section>}
    </>}
    {local.pending && !denied && !prepared && <section className={styles.pending} aria-label="未完成的提交"><h3>{local.pending.stage === "execute" ? "还不确定是否保存成功" : "提交没有完成"}</h3><Button disabled={busy || !storageOk} onClick={() => void run(local.pending!)}>{local.pending.stage === "execute" ? "重试提交" : "继续确认"}</Button>{local.pending.stage !== "execute" && !prepared && <Button variant="outline" disabled={busy || !storageOk} onClick={() => saveEvent({ ...localRef.current, pending: null })}>返回编辑</Button>}</section>}
    {prepared && !denied && <section className={styles.preview} role="dialog" aria-modal="false" aria-label={prepared.command.payload.decision === "accepted" ? "确认履行" : "退回补充"}><h3>{prepared.command.payload.decision === "accepted" ? "确认履行" : "退回补充"}</h3>{preparedTitle && <p>{preparedTitle}</p>}<div className={styles.actions}><Button disabled={busy || !storageOk} onClick={confirm}><CheckCircle aria-hidden="true"/>确认保存</Button><Button variant="outline" disabled={busy || !storageOk} onClick={() => { if (saveEvent({ ...localRef.current, pending: null })) setPrepared(null); }}>返回编辑</Button></div></section>}
    {local.receipt && !denied && <p className={styles.success} role="status">已保存。</p>}
  </section>;
}
