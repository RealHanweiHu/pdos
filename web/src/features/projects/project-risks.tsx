"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowClockwise, CheckCircle, ClipboardText } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { Person, StatusChip } from "@/components/ui/list-rows";
import { WorkSourcePicker } from "./work-source-picker";
import { blankRiskLocal, canRecordRisk, newRiskCommand, readProjectRisks, restoreRiskLocal, riskDraft, riskDraftCurrent, riskPreviewCurrent, riskStorageKey, runRiskRequest, type ProjectRisk, type ProjectRiskView, type RiskDraft, type RiskLocal, type RiskPending, type RiskPrepared } from "@/features/projects/lib/project-risks";
import { workRecord, type ProjectWorkApi, type WorkScope, type WorkSource } from "@/lib/project-work";
import styles from "./project-risks.module.css";

type Props = { api: ProjectWorkApi; scope: WorkScope; onRefresh: () => void; readVersion?: number };
const json = (v: unknown) => JSON.stringify(v, null, 2);
const taskStates = { proposed: "待分派", assigned: "待承接", accepted: "已承接", in_progress: "进行中", submitted: "待成果验收", completed: "任务已验收" };
const states = { open: "跟进中", closed: "已关闭", unknown: "状态未知" };

export function ProjectRisks(props: Props) { const s = props.scope; return <ScopedProjectRisks key={json([s.principalId, s.categoryId, s.productId, s.projectId])} {...props}/>; }

function ScopedProjectRisks({ api, scope, onRefresh, readVersion = 0 }: Props) {
  const { categoryId, productId, projectId, principalId } = scope, storageKey = riskStorageKey(scope);
  const [local, setLocal] = useState<RiskLocal>(() => blankRiskLocal(scope));
  const localRef = useRef(local), epoch = useRef(0), alive = useRef(false), lock = useRef(false);
  const [hydrated, setHydrated] = useState(false), [storageOk, setStorageOk] = useState(false), [busy, setBusy] = useState(false), [denied, setDenied] = useState(false);
  const [attempt, setAttempt] = useState(0), [notice, setNotice] = useState(""), [error, setError] = useState(""), [prepared, setPrepared] = useState<RiskPrepared | null>(null);
  const [reading, setReading] = useState<{ api: ProjectWorkApi; attempt: number; version: number; data: ProjectRiskView | null; error: string } | null>(null);
  const data = reading?.api === api && reading.attempt === attempt && reading.version === readVersion && !denied ? reading.data : null;
  const readError = reading?.api === api && reading.attempt === attempt && reading.version === readVersion ? reading.error : "";
  const draft = local.draft, selected = data?.risks.find(row => row.id === draft?.risk.id);
  const current = !!draft && !!selected && riskDraftCurrent(draft, selected, scope);
  const preparedRow = data?.risks.find(row => row.id === prepared?.command.payload.risk.id);
  const preparedCurrent = !!prepared && !!preparedRow && !!data && prepared.command.expected_revision === data.product_revision && riskDraftCurrent(prepared.command.payload, preparedRow, scope);
  const before = prepared && workRecord(prepared.review.before) ? prepared.review.before : null, after = prepared && workRecord(prepared.review.after) ? prepared.review.after : null;
  const editable = hydrated && storageOk && !!data && !denied && !busy && !local.pending && !prepared;
  const name = (id: string) => data?.members.find(row => row.id === id)?.name ?? id;

  function persist(value: RiskLocal) { localStorage.setItem(storageKey, json(value)); localRef.current = value; setLocal(value); setStorageOk(true); }
  function saveEvent(value: RiskLocal) { try { persist(value); return true; } catch { setStorageOk(false); setNotice("浏览器无法保存，未提交。请检查浏览器存储设置后重试。"); return false; } }
  function change(value: Partial<RiskDraft>) { if (localRef.current.draft) saveEvent({ ...localRef.current, draft: { ...localRef.current.draft, ...value }, receipt: null, completed: null }); }
  const clearPrivate = useCallback((message: string) => {
    epoch.current++; lock.current = false; setBusy(false);
    let removed = true; try { localStorage.removeItem(storageKey); } catch { removed = false; }
    const empty = blankRiskLocal({ categoryId, productId, projectId, principalId }); localRef.current = empty; setLocal(empty); setPrepared(null); setReading(null); setDenied(true); setError(message);
    setNotice(removed ? "你已无权查看，本机草稿已清除。" : "你已无权查看，本机草稿无法清除，请勿继续使用。");
  }, [storageKey, categoryId, productId, projectId, principalId]);
  useEffect(() => {
    const generation = ++epoch.current; alive.current = true; lock.current = false;
    void Promise.resolve().then(() => { if (!alive.current || epoch.current !== generation) return; try { const raw = localStorage.getItem(storageKey), saved = raw ? restoreRiskLocal(JSON.parse(raw), { categoryId, productId, projectId, principalId }) : null; const value = saved ?? blankRiskLocal({ categoryId, productId, projectId, principalId }); localRef.current = value; setLocal(value); setStorageOk(true); setHydrated(true); setBusy(false); setPrepared(null); if (saved?.pending) setNotice("已恢复上次未完成的提交，请核对后继续。"); } catch { setStorageOk(false); setHydrated(true); setNotice("无法读取本机草稿，暂时不能提交。"); } });
    return () => { alive.current = false; epoch.current = generation + 1; lock.current = false; };
  }, [api, storageKey, categoryId, productId, projectId, principalId]);
  useEffect(() => { let active = true; void readProjectRisks(api, { categoryId, productId, projectId, principalId }).then(value => { if (active) { setReading({ api, attempt, version: readVersion, data: value, error: "" }); setDenied(false); } }).catch(failure => { if (active) { setReading({ api, attempt, version: readVersion, data: null, error: (failure as Error).message }); if ([401, 403].includes((failure as Error & { status?: number }).status ?? 0)) clearPrivate((failure as Error).message); } }); return () => { active = false; }; }, [api, categoryId, productId, projectId, principalId, attempt, readVersion, clearPrivate]);

  async function run(pending: RiskPending) {
    if (lock.current || !alive.current || !storageOk || denied) return;
    lock.current = true; setBusy(true); setError(""); const generation = epoch.current, active = () => alive.current && epoch.current === generation;
    try {
      const result = await runRiskRequest(api, pending, scope, step => { if (active()) persist({ ...localRef.current, pending: step, receipt: null, completed: null }); }, active);
      if (!active() || !result) return;
      if (result.stage === "preview") { setPrepared(result.prepared); setNotice("请确认后保存。"); }
      else { persist({ ...localRef.current, draft: null, pending: null, receipt: result.receipt, completed: result.command }); setPrepared(null); setNotice(""); setAttempt(value => value + 1); onRefresh(); }
    } catch (failure) { if (active()) { const err = failure as Error & { status?: number }; if ([401, 403].includes(err.status ?? 0)) clearPrivate(err.message); else { setError(err.message); setNotice(localRef.current.pending?.stage === "execute" ? "保存结果未确认，请重试，不要重新登记。" : "未完成，可以重试。"); } } }
    finally { if (active()) { lock.current = false; setBusy(false); } }
  }
  function choose(row: ProjectRisk) { if (!editable) return; try { const next = { ...localRef.current, draft: riskDraft(row, scope), receipt: null, completed: null }; if (saveEvent(next)) { setError(""); setNotice(""); } } catch (failure) { setError((failure as Error).message); } }
  function start() { if (!editable || !current || !draft || !selected || !data) return; try { const command = newRiskCommand(scope, data.product_revision, draft, selected), pending: RiskPending = { stage: "inputs", command }; if (saveEvent({ ...localRef.current, pending, receipt: null, completed: null })) void run(pending); } catch (failure) { setError((failure as Error).message); } }
  function confirm() { if (!prepared || busy || !preparedCurrent) return; if (!riskPreviewCurrent(prepared)) { setError("确认已过期，请重新提交。"); return; } const pending: RiskPending = { stage: "execute", command: prepared.command }; if (saveEvent({ ...localRef.current, pending, receipt: null, completed: null })) { setPrepared(null); void run(pending); } }
  return <section className={styles.root} aria-label="风险跟进">
    <header className={styles.listHead}><h3>风险跟进</h3>{data && <span>{data.risks.length} 项{data.risks.some(row => row.state === "open") ? ` · ${data.risks.filter(row => row.state === "open").length} 项跟进中` : ""}</span>}<Button variant="ghost" size="xs" disabled={busy} aria-label="刷新风险跟进" onClick={() => setAttempt(value => value + 1)}><ArrowClockwise aria-hidden="true"/>刷新</Button></header>
    {!!data?.risks.length && <p className={styles.hint}>关闭跟进不等于接受风险或放行；任务验收后风险也不会自动关闭。</p>}
    {notice && <p className={styles.notice} role="status">{notice}</p>}{error && <p className={styles.error} role="alert">{error}</p>}
    {!data && !readError && !denied && <p role="status">正在加载…</p>}
    {readError && <p className={styles.error} role="alert">风险加载失败：{readError}。请刷新重试。</p>}
    {data && <>{data.risks.length === 0 ? <p className={styles.hint}>还没有风险。</p> : <div className={styles.riskList}>{data.risks.map(row => <details className={styles.riskRow} key={row.id} open={draft?.risk?.id === row.id || undefined}>
      <summary><span className="workspace-dot" data-tone={row.state === "open" ? "warning" : row.state === "closed" ? "success" : "hollow"} aria-hidden="true"/><span className={styles.riskTitle}>{row.title}</span><span className={styles.riskMeta}><Person name={name(row.responsible_id)}/><span className="workspace-row-date">{row.due_date}</span><StatusChip tone={row.state === "open" ? "warning" : row.state === "closed" ? "success" : "hollow"}>{states[row.state]}</StatusChip></span></summary>
      <div className={styles.riskBody}>
      {row.note && <p>{row.note}</p>}
      <dl className={styles.facts}><dt>跟进人</dt><dd>{name(row.responsible_id)}{row.responsible_id === principalId ? "（本人）" : ""}</dd><dt>跟进期限</dt><dd>{row.due_date}</dd><dt>来源</dt><dd>{row.source.kind === "question" ? "问题" : "规格"}</dd><dt>跟进记录</dt><dd>{row.state === "unknown" ? "未知" : row.current ? "已登记" : "尚未登记"}</dd><dt>关联任务</dt><dd>{row.task ? taskStates[row.task.state] : "未关联任务"}</dd></dl>
      {row.summary && <p>最近跟进结果：{row.summary}</p>}
      {row.blocked && <p className={styles.error} role="status">{row.blocked.message}</p>}
      {row.history.length > 0 && <details className={styles.history}><summary>跟进历史（{row.history.length}）</summary>{row.history.map(value => <div key={value.id}><p>{value.action === "close" ? "关闭跟进" : "重开跟进"} · {value.created_at}</p><p>{value.summary}</p><p>登记人 {name(value.actor_id)}</p></div>)}</details>}
      {canRecordRisk(row, scope) ? <Button size="sm" variant="outline" disabled={!editable} onClick={() => choose(row)}><ClipboardText aria-hidden="true"/>{row.state === "closed" ? "重开跟进" : "关闭跟进"}</Button> : <p className={styles.note}>{row.state === "unknown" ? "状态未知，暂不能关闭或重开。" : `由跟进人 ${name(row.responsible_id)} 办理。`}</p>}
      </div>
    </details>)}</div>}
    {draft && !local.receipt && !denied && <section className={styles.panel} aria-label="本次风险跟进表"><h3>{draft.action === "close" ? "关闭跟进" : "重开跟进"}</h3>{selected && <p className={styles.note}>{selected.title}</p>}{!current && <p className={styles.error}>这条风险已有变化，请重新选择。</p>}<fieldset className={styles.form} disabled={!editable || !current}>
      <label>{draft.action === "close" ? "关闭结果与依据" : "重开原因与下一步"}<textarea value={draft.summary} onChange={event => change({ summary: event.target.value })}/></label>
      <label>理由<textarea value={draft.reason} onChange={event => change({ reason: event.target.value })}/></label>
      <div className={styles.sourcePick}><span>依据资料</span><WorkSourcePicker api={api} scope={scope} disabled={!editable || !current} value={(() => { try { const list: unknown = JSON.parse(draft.sources || "[]"); return Array.isArray(list) ? list as WorkSource[] : []; } catch { return []; } })()} onChange={sources => change({ sources: JSON.stringify(sources) })}/></div>
      <Button type="button" onClick={start}>下一步</Button>
    </fieldset></section>}
    </>}
    {local.pending && !denied && <section className={styles.pending} aria-label="未完成的风险跟进"><h3>{local.pending.stage === "execute" ? "保存结果未确认" : "风险跟进还未确认"}</h3><Button disabled={busy || !storageOk} onClick={() => void run(local.pending!)}>{local.pending.stage === "execute" ? "重试" : "继续"}</Button>{local.pending.stage !== "execute" && !prepared && <Button variant="outline" disabled={busy || !storageOk} onClick={() => saveEvent({ ...localRef.current, pending: null })}>返回编辑</Button>}</section>}
    {prepared && !denied && <section className={styles.preview} role="dialog" aria-modal="false" aria-label="确认风险跟进登记"><h3>{prepared.command.payload.action === "close" ? "确认关闭跟进" : "确认重开跟进"}</h3><p>登记人：{name(principalId)}（本人）</p><dl className={styles.facts}><dt>登记前</dt><dd>{before?.state === "closed" ? "已关闭" : before?.state === "open" || prepared.review.before === null ? "跟进中" : "未知"}{typeof before?.summary === "string" ? ` · ${before.summary}` : ""}</dd><dt>登记后</dt><dd>{after?.state === "closed" ? "已关闭" : after?.state === "open" ? "跟进中" : "未知"}{typeof after?.summary === "string" ? ` · ${after.summary}` : ""}</dd></dl>{!preparedCurrent && <p className={styles.error}>这条风险已有变化，请刷新后重新选择。</p>}<div className={styles.actions}><Button disabled={busy || !storageOk || !preparedCurrent} onClick={confirm}><CheckCircle aria-hidden="true"/>保存</Button><Button variant="outline" disabled={busy || !storageOk} onClick={() => { if (saveEvent({ ...localRef.current, pending: null })) setPrepared(null); }}>返回编辑</Button></div></section>}
    {local.receipt && !denied && <p className={styles.success}>风险跟进已保存。</p>}
  </section>;
}
