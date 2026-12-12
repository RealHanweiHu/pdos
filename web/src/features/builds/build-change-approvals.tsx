"use client";

import { formatMoment } from "@/lib/format-time";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowClockwise, CheckCircle, ShieldCheck, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DateTimeField } from "@/components/ui/date-time-field";
import { DecisionSummary } from "@/components/ui/decision-summary";
import { ChangeEffectivityReading } from "@/features/quality/change-control/reading";
import { orderPlanReading, type OrderApi, type OrderReadSource, type OrderSource } from "@/features/builds/lib/build-change-orders-view";
import {
  approvalDisciplineNames, approvalInputs, approvalOrderSummary, blankApprovalDraft, blankApprovalLocal, makeApprovalCommand,
  readApprovalScope, restoreApprovals, validApprovalPreview, validApprovalReceipt,
  type ApprovalDraft, type ApprovalLocal, type ApprovalOrder, type ApprovalPending, type ApprovalPreview, type ApprovalScope,
} from "@/features/builds/lib/build-change-approvals-view";
import { qualityRecord, qualitySource, qualitySourceKey, qualityStable, validQualitySource } from "@/lib/build-quality-loop-view";
import { sourceLines, type DefinitionSource } from "@/lib/product-view";

type Props = { projectId?: string; changeId: string; product: { id: string; revision: number }; principalId: string; api: OrderApi; onSaved: () => void | Promise<void>; blocked?: boolean; onLockChange?: (locked: boolean) => void };
const time = (value: string | null) => value === null ? "不设期限" : value === "server_on_save" ? "保存时记录" : Number.isFinite(Date.parse(value)) ? formatMoment(value) : "未提供";

function Evidence({ reference, sources }: { reference: OrderReadSource; sources: DefinitionSource[] }) {
  if (!validQualitySource(reference)) return <p className="subtle">{reference.kind === "command" ? "保存记录" : "系统记录"} · v{reference.revision}</p>;
  const row = sources.find(source => source.id === reference.id && source.revision === reference.revision), line = Number(reference.position.split(";")[0].slice(5));
  return <blockquote className="space-y-1 border-l-2 border-primary pl-3 text-sm [overflow-wrap:anywhere]"><p className="font-medium">{row?.title ?? "资料（名称未知）"} · v{reference.revision} · 第 {line} 行</p><p className="whitespace-pre-wrap">{row ? sourceLines(row.content)[line - 1] ?? "该行不可读" : "资料不可读，请刷新。"}</p></blockquote>;
}
export function EvidenceChoice({ sources, chosen, disabled, onChange, label = "批准依据" }: { label?: string; sources: DefinitionSource[]; chosen: OrderSource[]; disabled: boolean; onChange: (sources: OrderSource[]) => void }) {
  const [id, setId] = useState(""), [line, setLine] = useState(1), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const alive = useRef(true), selection = useRef(0), selected = sources.find(row => row.id === id);
  const invalidate = useCallback(() => { selection.current++; }, []);
  useEffect(() => { alive.current = true; return () => { alive.current = false; invalidate(); }; }, [invalidate]);
  async function choose() {
    if (!selected || disabled || busy) return;
    const read = ++selection.current; setBusy(true); setError("");
    try { const ref = await qualitySource(selected, line); if (alive.current && read === selection.current) onChange(chosen.some(row => qualitySourceKey(row) === qualitySourceKey(ref)) ? chosen : [...chosen, ref]); }
    catch (failure) { if (alive.current && read === selection.current) setError(failure instanceof Error ? failure.message : "请检查所选的行。"); }
    finally { if (alive.current && read === selection.current) setBusy(false); }
  }
  return <fieldset disabled={disabled || busy} className="space-y-3"><legend className="mb-2 font-medium">{label}</legend><div className="grid gap-3 sm:grid-cols-2"><label>资料<select value={id} onChange={event => { selection.current++; setId(event.target.value); setLine(1); }}><option value="">选择资料</option>{sources.map(row => <option key={row.id} value={row.id} disabled={row.status !== "active"}>{row.title} · v{row.revision}{row.status !== "active" ? " · 不可用" : ""}</option>)}</select></label><label>行号<input type="number" min={1} step={1} value={line} onChange={event => { selection.current++; setLine(Number(event.target.value)); }}/></label></div>{selected && <blockquote className="whitespace-pre-wrap border-l-2 border-border pl-3 text-sm [overflow-wrap:anywhere]">{sourceLines(selected.content)[line - 1] ?? "该行不存在"}</blockquote>}<Button type="button" variant="outline" disabled={!selected || selected.status !== "active"} onClick={() => void choose()}>添加为依据</Button>{error && <p role="alert" className="text-sm text-destructive">{error}</p>}{chosen.map(ref => <div key={qualitySourceKey(ref)} className="flex items-start gap-3 rounded-lg border border-border p-3"><div className="min-w-0 grow"><Evidence reference={ref} sources={sources}/></div><Button variant="ghost" size="icon" aria-label="移除此依据" onClick={() => onChange(chosen.filter(row => qualitySourceKey(row) !== qualitySourceKey(ref)))}><X/></Button></div>)}</fieldset>;
}
const checkLabels: Record<string, string> = { authority: "职责与权限", policy: "适用政策", authorized: "有操作权限", qualified: "有专业资质", roles: "专业职责", missing: "尚未满足的条件", reason_codes: "不满足的条件", code: "原因", detail: "缺项", reason: "原因", unknown: "未知影响", effect: "作用", required_disciplines: "需批准的专业", valid_from: "政策生效起点", valid_until: "政策有效至", expires_at: "有效至", nature: "数据类型", text: "说明", purpose: "用途", engineering: "工程", manufacturing: "制造", customer: "客户", regulatory: "法规", synthetic: "演练数据", real: "真实数据" };
function ServerChecks({ value }: { value: unknown }) {
  if (value == null) return <p className="subtle">暂无信息。</p>;
  if (typeof value === "boolean") return <span>{value ? "是" : "否"}</span>;
  if (typeof value === "string") return <span className="whitespace-pre-wrap text-sm [overflow-wrap:anywhere]">{checkLabels[value] ?? value}</span>;
  if (Array.isArray(value)) return value.length ? <ul className="list-disc space-y-2 pl-5">{value.map((row, index) => <li key={index}><ServerChecks value={row}/></li>)}</ul> : <p className="subtle">无。</p>;
  if (!qualityRecord(value)) return null;
  return <dl className="space-y-3">{Object.entries(value).filter(([key]) => !!checkLabels[key]).map(([key, row]) => <div key={key}><dt className="subtle mb-1">{checkLabels[key]}</dt><dd><ServerChecks value={row}/></dd></div>)}</dl>;
}
/** D850 M-8: what this change order touches, before anyone approves it. */
function OrderSummary({ order }: { order: ApprovalOrder }) {
  const summary = approvalOrderSummary(order), { dispositions } = summary;
  const conclusion = summary.waiting.length ? `还差 ${summary.waiting.map(role => approvalDisciplineNames[role]).join("、")}批准` : "各专业都已批准";
  return <DecisionSummary label="变更影响摘要" tone={dispositions.unknown ? "warn" : "neutral"} conclusion={conclusion}
    facts={[["影响对象", `${summary.objects} 件`], ["已纳入计划", `${dispositions.covered} 件`], ["评估后不变", `${dispositions.unchanged} 件`], ["处置未定", `${dispositions.unknown} 件`]]}
    lines={[["生效点", summary.units.length ? summary.units.join("；") : "未写明"], ["落地方式", summary.effects.join("、") || "未写明"], ["成本影响", "变更令未登记成本影响，请在批准说明里写明"]]}
    first={summary.unknownObjects.length ? { title: "处置还没定的对象", items: summary.unknownObjects } : undefined}/>;
}
function Decisions({ order, principalId, sources }: { order: ApprovalOrder; principalId: string; sources: DefinitionSource[] }) {
  return <div className="grid gap-3 sm:grid-cols-2">{order.required_disciplines.map(role => { const decision = order.approvals.find(row => row.discipline === role); return <section key={role} className="space-y-3 rounded-lg border border-border p-3"><h4 className="font-medium">{approvalDisciplineNames[role]} · {decision?.self_approved ? "提出人自批" : decision ? "已批准" : "待批准"}</h4>{decision ? <><p className="text-sm">{decision.actor_id === principalId ? "你" : "其他批准人"} · {time(decision.at)}<br/>有效期：{time(decision.expires_at)}</p><p className="whitespace-pre-wrap text-sm">{decision.review_decision && (decision.review_decision === "reconfirmed" ? "已复签 · " : "无需重新认证或签样 · ")}{decision.text}</p>{decision.self_approved && <p className="whitespace-pre-wrap text-sm">自批理由：{decision.reason}</p>}{decision.sources.map((ref, index) => <Evidence key={index} reference={ref} sources={sources}/>)}</> : <p className="subtle">尚未批准。</p>}</section>; })}</div>;
}

export function BuildChangeApprovals(props: Props) { return <ApprovalPanel key={`${props.principalId}:${props.product.id}:${props.projectId ?? ""}:${props.changeId}`} {...props}/>; }
function ApprovalPanel({ product, principalId, api, onSaved, changeId, projectId = "", blocked = false, onLockChange }: Props) {
  const [local, setLocal] = useState<ApprovalLocal>(blankApprovalLocal), [data, setData] = useState<ApprovalScope | null>(null), [loading, setLoading] = useState(true), [busy, setBusy] = useState(false), [error, setError] = useState(""), [notice, setNotice] = useState(""), [inputs, setInputs] = useState<unknown>(null), [preview, setPreview] = useState<ApprovalPreview | null>(null), [previewScope, setPreviewScope] = useState("");
  const state = useRef(local), alive = useRef(true), restored = useRef(false), sequence = useRef(0), lock = useRef(false), scopeRef = useRef(""), dialog = useRef<HTMLDialogElement>(null), trigger = useRef<HTMLElement | null>(null);
  const invalidateReads = useCallback(() => { sequence.current++; }, []);
  const storageKey = `pdos-next:build-change-approvals:${principalId}:${product.id}:project:${projectId}:change:${changeId}`;
  const scope = JSON.stringify(qualityStable([principalId, product.id, product.revision, projectId, changeId, data])), pending = local.pending, draft = local.drafts[local.selectedOrderId] ?? blankApprovalDraft(), selected = data?.orders.find(row => row.id === local.selectedOrderId), latest = data?.orders.at(-1);
  useEffect(() => { scopeRef.current = scope; }, [scope]);
  const activePreview = preview && previewScope === scope ? preview : null, unlocked = !blocked && !loading && !!data && !busy && !pending && !preview;
  useEffect(() => { onLockChange?.(busy || !!pending || !!preview); }, [busy, pending, preview, onLockChange]);
  useEffect(() => () => { onLockChange?.(false); }, [onLockChange]);
  function save(patch: Partial<ApprovalLocal>): boolean {
    const next = { ...state.current, ...patch }; state.current = next; setLocal(next);
    try { localStorage.setItem(storageKey, JSON.stringify({ schema_version: 1, product_id: product.id, principal_id: principalId, project_id: projectId, change_id: changeId, ...next })); return true; }
    catch { setNotice("本机未能保存草稿，本次未提交。请检查浏览器存储后重试。"); return false; }
  }
  const refresh = useCallback(async () => {
    const read = ++sequence.current, current = () => alive.current && read === sequence.current;
    try { const value = await readApprovalScope(api, product.id, changeId, projectId, current); if (!value || !current()) return; setData(value); setLoading(false); setError(""); }
    catch (failure) { if (!current()) return; setData(null); setInputs(null); setPreview(null); setLoading(false); throw failure; }
  }, [api, product.id, changeId, projectId]);
  useEffect(() => {
    alive.current = true;
    void Promise.resolve().then(() => {
      if (!alive.current) return;
      if (!restored.current) { try { const value = restoreApprovals(JSON.parse(localStorage.getItem(storageKey) ?? "null"), product.id, principalId, projectId, changeId); if (value) { state.current = value; setLocal(value); } } catch { /* Only this exact named project/Change slot can restore. */ } restored.current = true; }
      return refresh();
    }).catch(failure => { if (alive.current) setError(failure instanceof Error ? failure.message : "没能读取变更令，请重试。"); });
    return () => { alive.current = false; invalidateReads(); };
  }, [refresh, storageKey, product.id, principalId, projectId, changeId, invalidateReads]);
  useEffect(() => { if (activePreview) { if (!dialog.current?.open) dialog.current?.showModal(); } else { dialog.current?.close(); if (preview) void Promise.resolve().then(() => { if (alive.current) { setPreview(null); setNotice("变更已更新，请重新核对。"); } }); } }, [activePreview, preview]);
  function reread() { if (lock.current || blocked) return; setPreview(null); setInputs(null); setLoading(true); void refresh().catch(failure => { if (alive.current) setError(failure instanceof Error ? failure.message : "没能读取，请重试。"); }); }
  function chooseOrder(id: string) { if (!unlocked) return; save({ selectedOrderId: id, drafts: id && !state.current.drafts[id] ? { ...state.current.drafts, [id]: blankApprovalDraft() } : state.current.drafts }); setInputs(null); }
  function edit(patch: Partial<ApprovalDraft>) { if (!unlocked || !selected) return; save({ drafts: { ...state.current.drafts, [selected.id]: { ...(state.current.drafts[selected.id] ?? blankApprovalDraft()), ...patch } } }); }
  function closePreview() { if (lock.current || state.current.pending) return; setPreview(null); dialog.current?.close(); trigger.current?.focus(); }
  async function perform(waiting: ApprovalPending, element?: HTMLElement) {
    if (lock.current || blocked || loading || !data || waiting.command.payload.change_id !== changeId || waiting.orderId !== state.current.selectedOrderId) return;
    const originalScope = scopeRef.current; sequence.current++; lock.current = true; setBusy(true); setError(""); setNotice(""); if (element) trigger.current = element;
    let current = waiting, committed = false;
    try {
      if (!save({ pending: current })) return;
      if (current.stage === "inputs") {
        const value = await api<unknown>(`v1/products/${product.id}/change-execution/inputs`, current.command);
        if (!alive.current) return;
        setInputs(value);
        const command = approvalInputs(value, current.command);
        if (!command) { save({ pending: null }); setError("暂不能批准，请查看下方缺项。本次未提交。"); return; }
        current = { ...current, stage: "preview", command }; if (!save({ pending: current })) return;
      }
      if (current.stage === "preview") {
        const value = await api<unknown>("v1/commands/preview", current.command);
        if (!alive.current) return;
        if (originalScope !== scopeRef.current) { save({ pending: null }); setNotice("内容已变化，请重新核对。"); return; }
        if (!validApprovalPreview(value, current.command, data, current.orderId, principalId)) throw new Error("没能取得有效的预览，请重试。");
        save({ pending: null }); setPreview(value); setPreviewScope(originalScope); return;
      }
      const value = await api<unknown>("v1/commands", current.command);
      if (!validApprovalReceipt(value, current.command, principalId)) throw new Error("没能确认是否提交成功，请点“重新提交”核对。");
      committed = true;
      if (!alive.current) return;
      save({ pending: null }); setPreview(null); setInputs(null); dialog.current?.close(); setNotice("已批准。"); await refresh(); await onSaved();
    } catch (failure) {
      if (!alive.current) return;
      const status = qualityRecord(failure) && typeof failure.status === "number" ? failure.status : undefined;
      setPreview(null); dialog.current?.close();
      if (committed) { setNotice("已批准，但没能刷新。请点刷新，不要重复批准。"); }
      else if (status === 403 && qualityRecord(failure) && qualityRecord(failure.detail) && failure.detail.reason === "SELF_APPROVAL_FORBIDDEN") {
        save({ pending: null });
        setInputs(null);
        setError(failure instanceof Error ? failure.message : "请由其他具备本专业资格的成员批准。");
      }
      else if (status === 401 || status === 403) { setData(null); setInputs(null); setError("你没有权限或资料不可用，请刷新后重试。"); }
      else { setError(failure instanceof Error ? failure.message : "暂不能批准，请重试。"); if (current.stage !== "execute" && [400, 404, 409, 410, 422].includes(status ?? 0)) save({ pending: null }); }
    } finally { lock.current = false; if (alive.current) setBusy(false); }
  }
  function prepare(element: HTMLElement) {
    if (!unlocked || !data) return;
    try { const command = makeApprovalCommand(product, data, local.selectedOrderId, draft, crypto.randomUUID(), crypto.randomUUID()); void perform({ stage: "inputs", orderId: local.selectedOrderId, command }, element); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "请选择专业、填写说明并添加依据。"); }
  }
  const selfApproval = data?.context.change.request.requester_id === principalId;
  const selfApprovalUsed = selfApproval && selected?.approvals.some(row => row.self_approved);
  const canPrepare = !selfApprovalUsed && unlocked && selected?.id === latest?.id && data?.context.change.status === "review";
  return <section className="space-y-4 rounded-lg border border-border p-4 [&_*]:min-w-0 [overflow-wrap:anywhere]" aria-label="专业批准"><header className="flex flex-wrap items-start justify-between gap-3"><div><h3 className="flex items-center gap-2 font-semibold"><ShieldCheck/>3 · 专业批准</h3></div><Button variant="outline" disabled={busy || blocked} onClick={reread}><ArrowClockwise/>刷新</Button></header>
    {loading && <p role="status" className="subtle">正在读取…</p>}{error && <p role="alert" className="rounded-lg border border-destructive p-3 text-sm">{error}</p>}{notice && <p role="status" className="rounded-lg border border-border p-3 text-sm">{notice}</p>}
    {pending && <div className="space-y-3 rounded-lg border border-primary p-3"><p className="text-sm">{!data ? "资料不可读，请刷新后继续。" : pending.stage === "execute" ? "上次提交没有确认结果。" : "有一次未完成的核对。"}</p><Button disabled={busy || blocked || loading || !data} onClick={event => void perform(pending, event.currentTarget)}>{pending.stage === "execute" ? "重新提交" : "继续核对"}</Button></div>}
    {data && <><p className="text-sm">{String(data.context.change.request.title ?? "所选变更")} · {data.context.change.status === "review" ? "待批准" : data.context.change.status === "approved" ? "已批准" : "其他状态"}</p>{data.context.policy?.nature === "synthetic" && <p className="rounded-lg border border-primary p-3 text-sm">演练数据，不代表真实批准。</p>}{data.context.missing.length > 0 && <section className="rounded-lg border border-border p-3"><ServerChecks value={{ missing: data.context.missing }}/></section>}
      <label className="block">变更令<select disabled={!unlocked} value={local.selectedOrderId} onChange={event => chooseOrder(event.target.value)}><option value="">选择变更令</option>{data.orders.map((order, index) => <option key={order.id} value={order.id}>第 {index + 1} 版变更令 · {order === latest ? "当前" : "历史（只读）"} · {order.approvals.length}/{order.required_disciplines.length} 专业已批准</option>)}</select></label>{!data.orders.length && <p className="subtle">还没有变更令。</p>}
      {selected && <><OrderSummary order={selected}/><Decisions order={selected} principalId={principalId} sources={data.sources}/><details className="rounded-lg border border-border p-3"><summary className="cursor-pointer font-medium">查看变更计划</summary><div className="mt-3"><ChangeEffectivityReading plan={orderPlanReading(selected.plan, Array.isArray(data.context.change.request.audience) ? data.context.change.request.audience.map(String) : [])}/></div></details>
        {selected.id === latest?.id && data.context.change.status === "review" && selfApprovalUsed ? <p className="subtle">你已自批一个专业，另一专业须由其他具名人员批准。</p> : selected.id === latest?.id && data.context.change.status === "review" ? <><fieldset disabled={!canPrepare} className="space-y-4"><label className="block">你的专业<select value={draft.discipline} onChange={event => edit({ discipline: event.target.value as ApprovalDraft["discipline"], review_decision: undefined })}><option value="">选择专业</option>{selected.required_disciplines.map(role => <option key={role} value={role} disabled={selected.approvals.some(row => row.discipline === role)}>{approvalDisciplineNames[role]}{selected.approvals.some(row => row.discipline === role) ? " · 已批准" : " · 待批准"}</option>)}</select></label>{(draft.discipline === "customer" || draft.discipline === "regulatory") && <label className="block">复签结论<select required value={draft.review_decision ?? ""} onChange={event => edit({ review_decision: event.target.value as ApprovalDraft["review_decision"] })}><option value="">选择结论</option><option value="reconfirmed">已重新确认</option><option value="no_recertification_needed">无需重新认证或签样</option></select></label>}<label className="block">{draft.discipline === "customer" || draft.discipline === "regulatory" ? "复签依据或豁免理由" : "批准说明"}<textarea required rows={4} maxLength={2000} value={draft.text} onChange={event => edit({ text: event.target.value })}/></label>{selfApproval && <label className="block">自批理由<textarea required rows={2} maxLength={2000} value={draft.reason ?? ""} onChange={event => edit({ reason: event.target.value })}/></label>}<DateTimeField key={selected.id} label="有效期至" optional emptyText="不设期限" value={draft.expiresAt || null} onChange={value => edit({ expiresAt: value ?? "" })}/><EvidenceChoice key={selected.id} sources={data.sources} chosen={draft.sources} disabled={!canPrepare} onChange={sources => edit({ sources })}/></fieldset><Button disabled={!canPrepare || !draft.discipline || !draft.text.trim() || ((draft.discipline === "customer" || draft.discipline === "regulatory") && !draft.review_decision) || (selfApproval && !draft.reason?.trim()) || !draft.sources.length} onClick={event => prepare(event.currentTarget)}>预览批准</Button></> : <p className="subtle">此变更令当前不能批准。</p>}
      </>}
    </>}
    {inputs !== null && <details className="rounded-lg border border-border p-3" open><summary className="cursor-pointer font-medium">核对结果与缺项</summary><div className="mt-3"><ServerChecks value={qualityRecord(inputs) ? inputs.review ?? inputs : inputs}/></div></details>}
    <dialog ref={dialog} className="m-auto max-h-[85dvh] w-[calc(100%-2rem)] max-w-3xl overflow-y-auto rounded-lg border border-border bg-background p-5 text-foreground backdrop:bg-black/50" onCancel={event => { event.preventDefault(); closePreview(); }}>{activePreview && data && selected && <div className="space-y-4"><div className="flex items-start justify-between gap-3"><h3 className="font-semibold">确认批准（{approvalDisciplineNames[activePreview.command.payload.discipline]}）</h3><Button variant="ghost" size="icon" disabled={busy || !!pending} aria-label="关闭" onClick={closePreview}><X/></Button></div><OrderSummary order={selected}/><p className="text-sm">{activePreview.review.effect}</p><p className="subtle">批准后不能撤回。</p><p className="whitespace-pre-wrap text-sm">{activePreview.command.payload.review_decision && (activePreview.command.payload.review_decision === "reconfirmed" ? "已重新确认 · " : "无需重新认证或签样 · ")}{activePreview.command.payload.text}</p>{selfApproval && <p className="whitespace-pre-wrap text-sm">自批理由：{activePreview.command.payload.reason}</p>}<p className="subtle">有效期至：{time(activePreview.command.payload.expires_at)}</p>{activePreview.command.payload.sources.map(ref => <Evidence key={qualitySourceKey(ref)} reference={ref} sources={data.sources}/>)}<ServerChecks value={{ authority: activePreview.review.authority, policy: activePreview.review.policy, unknown: activePreview.review.unknown }}/><ChangeEffectivityReading plan={orderPlanReading(selected.plan, Array.isArray(data.context.change.request.audience) ? data.context.change.request.audience.map(String) : [])}/>{activePreview.expires_at !== null && <p className="subtle">请在 {time(activePreview.expires_at)} 前确认。</p>}<div className="flex flex-wrap gap-3"><Button disabled={busy || !!pending || blocked} onClick={() => { const original = { ...activePreview.command, payload: { ...activePreview.command.payload, approval_token: undefined } }; if (!validApprovalPreview(activePreview, original, data, selected.id, principalId)) { closePreview(); setError("预览已过期或内容已变化，请重新核对。"); return; } void perform({ stage: "execute", orderId: selected.id, command: activePreview.command }); }}><CheckCircle/>确认批准</Button><Button variant="outline" disabled={busy || !!pending} onClick={closePreview}>返回</Button></div></div>}</dialog>
  </section>;
}
