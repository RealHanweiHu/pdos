"use client";

import { formatMoment } from "@/lib/format-time";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowClockwise, Hourglass, Plus, Warning, X } from "@phosphor-icons/react";
import { WorkSourcePicker } from "./work-source-picker";
import { Button } from "@/components/ui/button";
import { availableExternalWaitActions, externalWaitTargets, blankExternalWaitLocal, externalWaitStorageKey, isExternalCalendarRef, newExternalWaitCommand, parseExternalWaitPayload, readExternalWaits, restoreExternalWaitLocal, runExternalWaitRequest, type ExternalWaitAction, type ExternalWaitEvent, type ExternalWaitLocal, type ExternalWaitPayload, type ExternalWaitPending, type ExternalWaitRecord, type ExternalWaitSnapshot, type ExternalWaitView } from "@/features/projects/lib/external-waits";
import { parseWorkSources, workSame, type ProjectWorkApi, type WorkRef, type WorkScope, type WorkSource } from "@/lib/project-work";
import styles from "./external-waits.module.css";

// P253 step 3: open project tasks a new wait may name, so the task shows as 受阻 while it blocks.
type WaitTask = { id: string; revision: number; title: string };
type Props = { api: ProjectWorkApi; scope: WorkScope; readVersion?: number; onRefresh?: () => void | Promise<void>; tasks?: WaitTask[] };
/** P265 (D824): the drafted chase message; the person sends it through their own channel. */
function ChaseDraft({ text }: { text: string }) {
  const [copied, setCopied] = useState("");
  async function copy() { try { await navigator.clipboard.writeText(text); setCopied("已复制"); } catch { setCopied("没能复制，请手动选择文字复制"); } }
  return <div className={styles.chase} aria-label="催办消息草稿"><strong>催办消息（系统起草）</strong><p>{text}</p><div className={styles.chaseActions}><Button type="button" size="sm" variant="outline" onClick={() => void copy()}>复制</Button>{copied && <span role="status">{copied}</span>}</div><p className={styles.note}>请用你和对方常用的方式发出。系统不会代你发送；发出后点“记录已发出”或“编辑等待”设下次跟进时间。</p></div>;
}
export const externalWaitActionNames: Record<ExternalWaitAction, string> = { create: "新建外部等待", details: "编辑等待", initiate: "记录已发出", delivery: "记录送达", commitment: "记录对方承诺", reply: "记录对方回复", close: "关闭等待", reopen: "重新打开", transfer_request: "转交跟进人", transfer_accept: "接手跟进", transfer_cancel: "撤回转交" };
const deliveryNames = { effective: "已送达", unverified: "送达待确认", conflict: "送达有冲突" };
const replyNames = { partial: "部分回复", received: "已回复", conflict: "回复有冲突", unknown: "回复情况不明" };
const clockNames: Record<ExternalWaitSnapshot["clock"]["status"], string> = { closed: "已关闭，停止计时", delivery_unknown: "送达未确认，暂不计时", delivery_conflict: "送达有冲突，暂不计时", calendar_unknown: "未选工作日历，暂不计算等待时长", calendar_unavailable: "工作日历不可用，暂不计算等待时长", running: "计时中" };
const pretty = (value: unknown) => JSON.stringify(value, null, 2);
const zone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
const unknownTime = (value: string | null | undefined) => value && Number.isFinite(Date.parse(value)) ? formatMoment(value, { form: "long" }) : "未知";
function blankDraft(wait?: ExternalWaitSnapshot): Record<string, string> { return { title: wait?.title ?? "", target: wait?.target ?? "", request: wait?.request_content ?? "", closure: wait?.closure_condition ?? "", blocking: String(wait?.blocking ?? false), nextCheck: wait?.next_check_at ?? "", timezone: wait?.original_timezone ?? zone(), calendar: wait?.calendar ? pretty(wait.calendar) : "", milestoneId: wait?.milestone?.id ?? "", milestoneRevision: wait?.milestone ? String(wait.milestone.revision) : "", buildId: wait?.build?.id ?? "", buildRevision: wait?.build ? String(wait.build.revision) : "", replaces: "", waitRevision: wait ? String(wait.revision) : "", transferRequestId: wait?.transfer?.request_id ?? "", at: "", text: "", promisedAt: "", deliveryStatus: "unverified", replyStatus: "unknown", closeResult: "", toId: "", sources: "[]", reason: "" }; }
function sameCalendar(a: unknown, b: unknown) { return isExternalCalendarRef(a) && isExternalCalendarRef(b) && workSame({ ...a, resource_id: a.resource_id ?? null }, { ...b, resource_id: b.resource_id ?? null }); }
function reference(id: string, revision: string): WorkRef | null { if (!id && !revision) return null; return { id, revision: Number(revision) }; }
function payload(local: ExternalWaitLocal, wait: ExternalWaitSnapshot | undefined, scope: WorkScope): ExternalWaitPayload {
  const d = local.draft, schedule = { next_check_at: d.nextCheck || null, original_timezone: d.timezone, calendar: d.calendar ? JSON.parse(d.calendar) : null };
  let record: ExternalWaitRecord;
  switch (local.action) {
    case "create": record = { action: "create", ...schedule, title: d.title, target: d.target, request_content: d.request, closure_condition: d.closure, blocking: d.blocking === "true", milestone: reference(d.milestoneId, d.milestoneRevision), build: reference(d.buildId, d.buildRevision), replaces: d.replaces ? JSON.parse(d.replaces) : null, ...(d.taskRef ? { task: JSON.parse(d.taskRef) } : {}) }; break;
    case "details": record = { action: "details", ...schedule, title: d.title, closure_condition: d.closure, blocking: d.blocking === "true" }; break;
    case "initiate": record = { action: "initiate", at: d.at || null, text: d.text, original_timezone: d.timezone }; break;
    case "delivery": record = { action: "delivery", at: d.at || null, text: d.text, original_timezone: d.timezone, status: d.deliveryStatus as "effective" | "unverified" | "conflict" }; break;
    case "commitment": record = { action: "commitment", promised_at: d.promisedAt || null, text: d.text, original_timezone: d.timezone }; break;
    case "reply": record = { action: "reply", at: d.at || null, text: d.text, original_timezone: d.timezone, status: d.replyStatus as "partial" | "received" | "conflict" | "unknown" }; break;
    case "close": record = { action: "close", result: d.closeResult }; break;
    case "reopen": record = { action: "reopen" }; break;
    case "transfer_request": record = { action: "transfer_request", to_id: d.toId }; break;
    case "transfer_accept": case "transfer_cancel": record = { action: local.action, request_id: d.transferRequestId ?? "" }; break;
  }
  return parseExternalWaitPayload({ project_id: scope.projectId, wait: local.action === "create" ? null : wait && { id: wait.id, revision: wait.revision }, sources: parseWorkSources(d.sources ?? "[]"), reason: d.reason, record }, scope);
}
function EventView({ label, event, name }: { label: string; event: ExternalWaitEvent | null; name: (id: string) => string }) {
  return <div className={styles.event}><strong>{label}</strong>{event ? <><p>{event.text}</p><p className={styles.note}>发生时间 {unknownTime(event.at)} · {name(event.actor_id)} 记录</p></> : <p className={styles.note}>暂无。</p>}</div>;
}
export function ExternalWaits(props: Props) { return <ScopedExternalWaits key={JSON.stringify([props.scope.principalId, props.scope.categoryId, props.scope.productId, props.scope.projectId])} {...props}/>; }
function ScopedExternalWaits({ api, scope, readVersion = 0, onRefresh, tasks = [] }: Props) {
  const { categoryId, productId, projectId, principalId } = scope, storageKey = externalWaitStorageKey(scope);
  const [editorOpen, setEditorOpen] = useState(false);
  const [local, setLocal] = useState<ExternalWaitLocal>(() => ({ ...blankExternalWaitLocal(scope), draft: blankDraft() }));
  const localRef = useRef(local), epoch = useRef(0), alive = useRef(false), lock = useRef(false);
  const [hydrated, setHydrated] = useState(false), [storageOk, setStorageOk] = useState(false), [busy, setBusy] = useState(false), [denied, setDenied] = useState(false);
  const [attempt, setAttempt] = useState(0), [notice, setNotice] = useState(""), [error, setError] = useState("");
  const [reading, setReading] = useState<{ api: ProjectWorkApi; attempt: number; version: number; data: ExternalWaitView | null; error: string } | null>(null);
  const currentRead = reading?.api === api && reading.attempt === attempt && reading.version === readVersion;
  const data = currentRead ? reading.data : null, readError = currentRead ? reading.error : "";
  const [linkedItem] = useState(() => typeof window === "undefined" ? null : new URLSearchParams(window.location.search).get("wait"));
  const hasLinkedItem = !!linkedItem && !!data?.waits?.some(item => item.id === linkedItem);
  useEffect(() => {
    if (!hasLinkedItem) return;
    const card = document.getElementById("wait-" + linkedItem);
    const details = card?.closest("details");
    if (details) details.open = true;
    card?.focus();
  }, [hasLinkedItem, linkedItem]);
  const selected = data?.waits.find(wait => wait.id === local.selectedId), canWrite = data?.members.some(member => member.id === principalId && member.can_write) === true;
  const editable = hydrated && storageOk && !!data && !denied && !busy && !local.pending && canWrite;
  let replaces: unknown = null; try { replaces = local.draft.replaces ? JSON.parse(local.draft.replaces) : null; } catch { replaces = false; }
  const replacementCurrent = !local.draft.replaces || data?.waits.some(wait => workSame(replaces, { id: wait.id, revision: wait.revision }));
  const replacedTitle = data?.waits.find(wait => typeof replaces === "object" && replaces !== null && wait.id === (replaces as { id?: unknown }).id)?.title;
  const selectedCurrent = !!selected && String(selected.revision) === local.draft.waitRevision && (!["transfer_accept", "transfer_cancel"].includes(local.action) || selected.transfer?.request_id === local.draft.transferRequestId);
  const mayAct = local.action === "create" ? canWrite && replacementCurrent : selectedCurrent && availableExternalWaitActions(selected!, principalId, data?.project.owner_id ?? "").includes(local.action);
  const members = data?.members ?? [], name = (id: string) => members.find(member => member.id === id)?.name ?? id;
  function persist(value: ExternalWaitLocal) { localStorage.setItem(storageKey, JSON.stringify(value)); localRef.current = value; setLocal(value); setStorageOk(true); }
  function saveEvent(value: ExternalWaitLocal) { try { persist(value); return true; } catch { setStorageOk(false); setNotice("草稿没能保存，请重试。"); return false; } }
  function change(field: string, value: string) { saveEvent({ ...localRef.current, receipt: null, completed: null, draft: { ...localRef.current.draft, [field]: value } }); }
  const clearPrivate = useCallback((message: string) => {
    let removed = true; try { localStorage.removeItem(storageKey); } catch { removed = false; }
    const value = { ...blankExternalWaitLocal({ categoryId, productId, projectId, principalId }), draft: blankDraft() }; localRef.current = value; setLocal(value); setDenied(true); setError(message); setNotice(removed ? "你已无权访问这个项目，本机草稿已清除。" : "你已无权访问这个项目，本机草稿没能清除。");
  }, [storageKey, categoryId, productId, projectId, principalId]);
  useEffect(() => {
    const generation = ++epoch.current; alive.current = true; lock.current = false;
    void Promise.resolve().then(() => { if (!alive.current || generation !== epoch.current) return; try { const raw = localStorage.getItem(storageKey), saved = raw ? restoreExternalWaitLocal(JSON.parse(raw), { categoryId, productId, projectId, principalId }) : null, value = saved ?? { ...blankExternalWaitLocal({ categoryId, productId, projectId, principalId }), draft: blankDraft() }; localRef.current = value; setLocal(value); setStorageOk(true); setHydrated(true); setBusy(false); if (saved?.pending) setNotice("上次的提交没有完成，请重试提交。"); } catch { setStorageOk(false); setHydrated(true); setNotice("草稿没能读取，暂时不能保存，请刷新重试。"); } });
    return () => { alive.current = false; epoch.current = generation + 1; lock.current = false; };
  }, [api, storageKey, categoryId, productId, projectId, principalId]);
  useEffect(() => {
    let active = true;
    void readExternalWaits(api, { categoryId, productId, projectId, principalId }).then(value => { if (active) { setReading({ api, attempt, version: readVersion, data: value, error: "" }); setDenied(false); } }).catch(failure => { if (active) { const message = failure instanceof Error ? failure.message : "外部等待没能加载"; setReading({ api, attempt, version: readVersion, data: null, error: message }); if ([401, 403].includes((failure as { status?: number })?.status ?? 0)) clearPrivate(message); } });
    return () => { active = false; };
  }, [api, categoryId, productId, projectId, principalId, attempt, readVersion, clearPrivate]);
  async function run(pending: ExternalWaitPending) {
    if (lock.current || !alive.current || !storageOk || denied) return;
    lock.current = true; setBusy(true); setError(""); const generation = epoch.current, active = () => alive.current && generation === epoch.current;
    try {
      const result = await runExternalWaitRequest(api, pending, { categoryId, productId, projectId, principalId }, step => { if (active()) persist({ ...localRef.current, pending: step, receipt: null, completed: null }); }, active);
      if (!active() || !result) return;
      persist({ ...localRef.current, pending: null, receipt: result.receipt, completed: result.command }); setNotice(""); setAttempt(value => value + 1);
      try { await onRefresh?.(); } catch { if (active()) setNotice("已保存，但列表没能刷新，请手动刷新，不要再次提交。"); }
    } catch (failure) { if (active()) { const message = failure instanceof Error ? failure.message : "保存失败"; if ([401, 403].includes((failure as { status?: number })?.status ?? 0)) clearPrivate(message); else { setError(message); setNotice(localRef.current.pending?.stage === "execute" ? "还不确定是否保存成功，请重试这次提交。" : "没能提交，请重试提交。"); } } }
    finally { if (active()) { lock.current = false; setBusy(false); } }
  }
  function start() { if (!editable || !mayAct || !data) return; try { const material = payload(local, selected, { categoryId, productId, projectId, principalId });
    if ((material.record.action === "create" || material.record.action === "details") && material.record.calendar && !data.available_calendars.some(calendar => sameCalendar(calendar.ref, material.record.action === "create" || material.record.action === "details" ? material.record.calendar : null)) && !(local.action === "details" && selected?.calendar && sameCalendar(selected.calendar, material.record.calendar))) throw new Error("所选工作日历已不可用，请重新选择。");
    const command = newExternalWaitCommand({ categoryId, productId, projectId, principalId }, data.product_revision, material), pending: ExternalWaitPending = { stage: "inputs", command }; if (saveEvent({ ...localRef.current, pending, receipt: null, completed: null })) void run(pending); } catch (failure) { setError(failure instanceof Error ? failure.message : "请检查填写内容。"); } }
  function choose(action: ExternalWaitAction, wait?: ExternalWaitSnapshot, replacement = false) { if (!editable) return; setEditorOpen(true); const draft = blankDraft(wait); if (replacement && wait) draft.replaces = pretty({ id: wait.id, revision: wait.revision }); saveEvent({ ...localRef.current, action, selectedId: action === "create" ? "" : wait?.id ?? "", draft, pending: null, receipt: null, completed: null }); setError(""); }
  const d = local.draft, scheduled = ["create", "details"].includes(local.action), timed = ["create", "details", "initiate", "delivery", "commitment", "reply"].includes(local.action);
  const calendarIsAvailable = !d.calendar || data?.available_calendars.some(calendar => { try { const ref = JSON.parse(d.calendar); return isExternalCalendarRef(ref) && sameCalendar(calendar.ref, ref); } catch { return false; } });
  return <section className={styles.root} aria-label="外部等待">
    <header className={styles.summary}><p><Hourglass size={15} aria-hidden="true"/><strong>外部等待</strong>{data && !readError && !denied && data.waits.length > 0 && <span>{data.waits.filter(wait => wait.state === "open").length} 条进行中{data.waits.some(wait => wait.state !== "open") ? ` · ${data.waits.filter(wait => wait.state !== "open").length} 条已关闭` : ""}</span>}</p><div className={styles.actions}>{data && !readError && !denied && <Button type="button" size="sm" variant="outline" disabled={!editable} onClick={() => choose("create")}><Plus aria-hidden="true"/>新建外部等待</Button>}<Button type="button" size="sm" variant="ghost" disabled={busy} aria-label="刷新外部等待" onClick={() => setAttempt(value => value + 1)}><ArrowClockwise aria-hidden="true"/>刷新</Button></div></header>

    {notice && <p className={styles.notice} role="status">{notice}</p>}{error && <p className={styles.error} role="alert">{error}</p>}
    {!storageOk && hydrated && <Button type="button" variant="outline" onClick={() => saveEvent(localRef.current)}>重试保存草稿</Button>}
    {readError ? <p className={styles.error} role="alert">外部等待没能加载：{readError}。请刷新重试。</p> : !data ? <p className={styles.note} role="status">正在加载…</p> : !denied && <>
      {data.waits.length === 0 ? <p className={styles.empty}>还没有外部等待。向供应商、客户或认证机构要东西时，记一条方便跟进。</p> : <div className={styles.cards}>{data.waits.map(wait => <article className={styles.card} key={wait.id} id={"wait-" + wait.id} tabIndex={-1}>
        <header className={styles.heading}><h4>{wait.title}</h4><span className={styles.badge}>{wait.state === "open" ? "进行中" : "已关闭"}</span></header>
        <dl className={styles.facts}><div><dt>等待对象</dt><dd>{wait.target}</dd></div><div><dt>跟进人</dt><dd>{name(wait.responsible_id)}</dd></div><div><dt>请求内容</dt><dd>{wait.request_content}</dd></div><div><dt>关闭条件</dt><dd>{wait.closure_condition}</dd></div><div><dt>下次跟进</dt><dd>{wait.next_check_at ? unknownTime(wait.next_check_at) : "未定"}</dd></div><div><dt>阻塞进展</dt><dd>{wait.blocking ? "是" : "否"}</dd></div></dl>
        <div className={styles.clock}><strong>{clockNames[wait.clock.status]}</strong>{wait.clock.working_minutes !== null && <p>已等待 {wait.clock.working_minutes.toLocaleString("zh-CN", { maximumSignificantDigits: 12 })} 分钟（工作时间）</p>}{wait.state !== "closed" && <>{wait.clock.check_due === true && <p>已到跟进时间</p>}{wait.clock.claimed_commitment_due === true && <p>对方承诺的时间已过</p>}</>}</div>
        {wait.chase_draft && <ChaseDraft text={wait.chase_draft}/>}
        <EventView label="已发出" event={wait.initiation} name={name}/><EventView label={wait.delivery ? deliveryNames[wait.delivery.status] : "送达"} event={wait.delivery} name={name}/>
        <div className={styles.event}><strong>对方承诺</strong>{wait.counterparty_commitment ? <><p>{wait.counterparty_commitment.text}</p><p className={styles.note}>承诺时间 {unknownTime(wait.counterparty_commitment.promised_at)} · {name(wait.counterparty_commitment.actor_id)} 记录</p></> : <p className={styles.note}>暂无。</p>}</div>
        <EventView label={wait.reply ? replyNames[wait.reply.status] : "对方回复"} event={wait.reply} name={name}/>
        {wait.last_closure && <p className={styles.event}>关闭说明：{wait.last_closure.result} · {name(wait.last_closure.actor_id)} · {unknownTime(wait.last_closure.recorded_at)}</p>}
        {wait.transfer && <p className={styles.transfer}><Warning size={14} aria-hidden="true"/>已转交给 {name(wait.transfer.to_id)}，对方接手前仍由 {name(wait.transfer.from_id)} 跟进。</p>}
        <div className={styles.actions}>{availableExternalWaitActions(wait, principalId, data.project.owner_id).map(action => <Button key={action} type="button" size="sm" variant="outline" disabled={!editable} onClick={() => choose(action, wait)}>{externalWaitActionNames[action]}</Button>)}<Button type="button" size="sm" variant="outline" disabled={!editable} onClick={() => choose("create", wait, true)}>新建替代等待</Button></div>
        {(wait.replaces || wait.history.length > 0) && <details className={styles.details}><summary>历史</summary>{wait.replaces && <p>替代：{data.waits.find(other => other.id === wait.replaces?.id)?.title ?? "另一条等待"}</p>}{wait.history.map(history => <p key={history.id}>{externalWaitActionNames[history.action]} · {name(history.actor_id)} · {unknownTime(history.created_at)}</p>)}</details>}
      </article>)}</div>}
      {editorOpen && !local.pending && <section className={styles.formPanel} aria-label={externalWaitActionNames[local.action]}><div className={styles.heading}><h4>{externalWaitActionNames[local.action]}{selected && ` · ${selected.title}`}</h4><Button type="button" size="icon-xs" variant="ghost" aria-label="收起" onClick={()=>setEditorOpen(false)}><X/></Button></div><fieldset className={styles.form} disabled={!editable || !mayAct}>
        {local.action === "create" && <>{d.replaces && <p className={styles.note}>替代「{replacedTitle ?? "已有等待"}」，原等待保留不变。</p>}<label>等待对象<textarea value={d.target ?? ""} onChange={event => change("target", event.target.value)}/></label>{externalWaitTargets(data, d.target).length > 0 && <p className={styles.targets} aria-label="用过的等待对象"><span>用过的对象</span>{externalWaitTargets(data, d.target).map(value => <button type="button" key={value} disabled={!editable || !mayAct} onClick={() => change("target", value)}>{value}</button>)}</p>}<label>请求内容<textarea value={d.request ?? ""} onChange={event => change("request", event.target.value)}/></label><label>卡住的任务（可选）<select value={d.taskRef ?? ""} onChange={event => change("taskRef", event.target.value)}><option value="">不关联任务</option>{tasks.map(task => <option key={task.id} value={JSON.stringify({ id: task.id, revision: task.revision })}>{task.title}</option>)}</select></label><details><summary>关联里程碑或试制轮次（可选）</summary><div className={styles.reference}><label>里程碑编号<input value={d.milestoneId ?? ""} onChange={event => change("milestoneId", event.target.value)}/></label><label>里程碑版本<input inputMode="numeric" value={d.milestoneRevision ?? ""} onChange={event => change("milestoneRevision", event.target.value)}/></label><label>轮次编号<input value={d.buildId ?? ""} onChange={event => change("buildId", event.target.value)}/></label><label>轮次版本<input inputMode="numeric" value={d.buildRevision ?? ""} onChange={event => change("buildRevision", event.target.value)}/></label></div></details></>}
        {scheduled && <><label>标题<input maxLength={200} value={d.title ?? ""} onChange={event => change("title", event.target.value)}/></label><label>关闭条件<textarea value={d.closure ?? ""} onChange={event => change("closure", event.target.value)}/></label><label className={styles.inline}><input type="checkbox" checked={d.blocking === "true"} onChange={event => change("blocking", String(event.target.checked))}/>阻塞项目进展</label><label>下次跟进时间（可空）<input value={d.nextCheck ?? ""} onChange={event => change("nextCheck", event.target.value)} placeholder="2030-10-20T09:00:00+08:00"/></label><label>工作日历<select value={d.calendar ?? ""} onChange={event => change("calendar", event.target.value)}><option value="">不使用</option>{!calendarIsAvailable && <option value={d.calendar}>原日历（已不可用）</option>}{data.available_calendars.map((calendar, index) => <option key={index} value={pretty(calendar.ref)}>{calendar.label}</option>)}</select></label></>}
        {["initiate", "delivery", "reply"].includes(local.action) && <label>发生时间（可空）<input value={d.at ?? ""} onChange={event => change("at", event.target.value)}/></label>}
        {local.action === "delivery" && <><label>送达情况<select value={d.deliveryStatus ?? "unverified"} onChange={event => change("deliveryStatus", event.target.value)}><option value="unverified">待确认</option><option value="effective">已送达（已核对原件）</option><option value="conflict">有冲突</option></select></label><p className={styles.note}>选“已送达”时须填写发生时间。</p></>}
        {local.action === "commitment" && <label>对方承诺时间（可空）<input value={d.promisedAt ?? ""} onChange={event => change("promisedAt", event.target.value)}/></label>}
        {local.action === "reply" && <label>回复情况<select value={d.replyStatus ?? "unknown"} onChange={event => change("replyStatus", event.target.value)}><option value="unknown">不明</option><option value="partial">部分回复</option><option value="received">已回复</option><option value="conflict">有冲突</option></select></label>}
        {["initiate", "delivery", "commitment", "reply"].includes(local.action) && <label>内容<textarea value={d.text ?? ""} onChange={event => change("text", event.target.value)}/></label>}
        {timed && <label>时区<input value={d.timezone ?? ""} onChange={event => change("timezone", event.target.value)}/></label>}
        {local.action === "close" && <label>关闭说明<textarea value={d.closeResult ?? ""} onChange={event => change("closeResult", event.target.value)}/></label>}
        {local.action === "transfer_request" && <label>转交给<select value={d.toId ?? ""} onChange={event => change("toId", event.target.value)}><option value="">请选择成员</option>{members.filter(member => member.can_write && member.id !== selected?.responsible_id).map(member => <option key={member.id} value={member.id}>{member.name}</option>)}</select><small>对方接手后才生效。</small></label>}
        {["transfer_accept", "transfer_cancel"].includes(local.action) && <p className={styles.note}>{local.action === "transfer_accept" ? "接手后由你跟进。" : "撤回后仍由当前跟进人负责。"}</p>}
        <label>说明<textarea value={d.reason ?? ""} onChange={event => change("reason", event.target.value)}/></label><WorkSourcePicker api={api} scope={scope} disabled={!editable || !mayAct} value={(() => {try {return JSON.parse(d.sources ?? "[]") as WorkSource[];} catch {return [];}})()} onChange={sources=>change("sources",pretty(sources))}/><Button type="button" disabled={!editable || !mayAct} onClick={start}>保存</Button>
      </fieldset>{!canWrite && <p className={styles.note}>你没有编辑权限。</p>}{!mayAct && canWrite && <p className={styles.note}>这条等待已有更新，请重新选择操作。</p>}</section>}
    </>}
    {local.pending && !denied && <section className={styles.pending} aria-label="未完成的提交"><h4>{local.pending.stage === "execute" ? "还不确定是否保存成功" : "提交没有完成"}</h4><Button type="button" disabled={busy || !storageOk} onClick={() => void run(local.pending!)}>重试提交</Button>{local.pending.stage === "inputs" && <Button type="button" variant="outline" disabled={busy || !storageOk} onClick={() => saveEvent({ ...localRef.current, pending: null })}>返回编辑</Button>}</section>}
    {local.receipt && !denied && <p className={styles.success} role="status">已保存。</p>}
  </section>;
}
