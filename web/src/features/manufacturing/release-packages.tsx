"use client";
import { DispositionNote, ReleaseDisposition, terminalState } from "./release-disposition";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowClockwise, Package, Plus } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DateTimeField } from "@/components/ui/date-time-field";
import { DecisionSummary } from "@/components/ui/decision-summary";
import { formatMoment } from "@/lib/format-time";
import { mpRecord, mpRevision, mpSame, mpStatus, mpUuid } from "@/features/manufacturing/preparation/manufacturing-preparation-contract";
import {
  approvalDraft, blankReleaseLocal, newReleaseCommand, parseReleasePayload, releaseAssessments, releaseAuthorityReady, releaseDetail, releaseDiscipline, releaseDraftKey, releaseHeader, releaseOperations, restoreReleaseLocal, runReleaseRequest,
  type ReleaseApi, type ReleaseAssessment, type ReleaseDetail, type ReleaseHeader, type ReleaseInputs, type ReleaseLocal, type ReleaseOperation, type ReleasePending, type ReleasePrepared, type ReleaseScope, blankAssemblyDraft, releaseDraftText, withReleaseField,
} from "@/lib/releases";
import { ReleasePackageForm } from "./release-package-form";
import styles from "./release-packages.module.css";

export type ReleasePackagesProps = { categoryId: string; projectId: string; product: { id: string; revision: number }; principalId: string; api: ReleaseApi; onSaved: () => void | Promise<void>; onPendingChange?: (busy: boolean) => void; blocked?: boolean };
const names = { engineering: "工程", manufacturing: "制造" };
const states = { BLOCKED: "未通过", UNKNOWN: "未知", READY_WITH_CONDITIONS: "附条件通过", READY: "已通过" };
const operationNames: Record<ReleaseOperation, string> = { "release.package.assemble": "发布包", "release.engineering.approve": "工程决定", "release.manufacturing.approve": "制造决定" };
const diagnosticNames: Record<string, string> = {
  RELEASE_POLICY_MISSING: "缺少发布政策",
  RELEASE_POLICY_OWNER_UNCONNECTED: "发布政策数据未接入",
  DOCUMENT_CONFIGURATION_APPLICABILITY_UNKNOWN: "文档与配置的对应关系待确认",
  PUBLICATION_RECHECK_REQUIRED: "制造发布待重新确认",
  RESOURCE_QUALIFICATION_OWNER_UNCONNECTED: "资源资质数据未接入",
};
function Diagnostic({ value, prefix = "" }: { value: unknown; prefix?: string }) {
  const raw = mpRecord(value) ? value.code ?? value.key : value;
  const code = typeof raw === "string" && /^[A-Z][A-Z0-9_]+$/.test(raw) ? raw : null;
  const detail = mpRecord(value) && typeof value.detail === "string" ? value.detail : typeof value === "string" && !code ? value : null;
  const message = code && diagnosticNames[code] ? diagnosticNames[code] : detail ?? "此项待确认";
  return <div><p>{prefix}{message}</p></div>;
}
function FixedContent({ plan }: { plan: Record<string, unknown> }) {
  const declaration = mpRecord(plan.declaration) ? plan.declaration : plan, configuration = mpRecord(declaration.subject_config) ? declaration.subject_config : {}, range = mpRecord(declaration.release_scope) ? declaration.release_scope : {}, reason = declaration.reason ?? (mpRecord(plan.input_snapshot) ? plan.input_snapshot.reason : undefined);
  const basedOnPackage = !mpRecord(declaration.subject_config) && mpRecord(declaration.package) && mpUuid(declaration.package.id) && mpRevision(declaration.package.revision) ? declaration.package : null;
  return <div className={styles.stack}><p>用途：{String(declaration.purpose ?? "未知")}</p>{basedOnPackage && <p>基于所选发布包（第 {String(basedOnPackage.revision)} 版）</p>}<dl className={styles.facts}>{!basedOnPackage && [["definition", "产品定义"], ["engineering_configuration", "工程配置"], ["manufacturing_configuration", "制造配置"]].map(([key, name]) => <div key={key}><dt>{name}</dt><dd>{mpRecord(configuration[key]) ? `已指定第 ${String(configuration[key].revision)} 版` : "未知"}</dd></div>)}{[["quantity", "数量"], ["unit", "单位"], ["site", "场地"], ["lots", "批次"], ["lines", "产线"], ["regions", "地区"]].map(([key, name]) => <div key={key}><dt>{name}</dt><dd>{range[key] == null ? "未知" : Array.isArray(range[key]) ? range[key].length ? range[key].map(v => mpRecord(v) ? `第 ${String(v.revision)} 版` : String(v)).join("；") : "无" : String(range[key])}</dd></div>)}</dl>{Array.isArray(declaration.limits) && declaration.limits.map((v, i) => <p key={i}>限制：{mpRecord(v) ? String(v.text) : "待确认"}</p>)}{typeof reason === "string" && <p>说明：{reason}</p>}{["verifications", "pilots", "residuals", "documents", "exceptions"].map(key => Array.isArray(declaration[key]) && declaration[key].length > 0 && <p key={key}>{({ verifications: "测试", pilots: "试产", residuals: "遗留问题与变更", documents: "文档", exceptions: "例外" } as Record<string, string>)[key]}：{declaration[key].length} 项</p>)}{typeof declaration.expiry === "string" && <p>期限：{formatMoment(declaration.expiry, { form: "long" })}</p>}</div>;
}
/** D850 M-5: the answer first — can this be released, how many checks fail, and the worst one. */
export function ReleaseSummary({ assessments, policyMissing = false, current = true, discipline }: { assessments: ReleaseAssessment[]; policyMissing?: boolean; current?: boolean; discipline?: "engineering" | "manufacturing" | null }) {
  const rows = (["engineering", "manufacturing"] as const).filter(name => !discipline || name === discipline).map(name => ({ name, row: assessments.find(v => v.discipline === name) }));
  const blocked = rows.flatMap(({ row }) => row?.blocked ?? []), unknown = rows.flatMap(({ row }) => row?.unknown ?? []);
  const conditions = rows.reduce((sum, { row }) => sum + (row?.conditions.length ?? 0), 0);
  const results = rows.map(({ row }) => row?.state ?? "UNKNOWN");
  const tone = policyMissing || results.includes("BLOCKED") ? "block" : results.includes("UNKNOWN") || !current ? "warn" : "ok";
  const conclusion = policyMissing ? "缺少发布政策，暂不能放行"
    : !current ? "依据已变化，须重新确认后才能放行"
    : results.includes("BLOCKED") ? `不能放行：${blocked.length} 项检查未通过`
    : results.includes("UNKNOWN") ? `暂不能放行：${unknown.length} 项待确认`
    : results.includes("READY_WITH_CONDITIONS") ? `可以有条件放行：${conditions} 项例外随附`
    : "检查全部通过，可以放行";
  const message = (value: unknown) => { const code = mpRecord(value) ? value.code ?? value.key : value; return typeof code === "string" && diagnosticNames[code] ? diagnosticNames[code] : mpRecord(value) && typeof value.detail === "string" ? value.detail : typeof value === "string" && !/^[A-Z][A-Z0-9_]+$/.test(value) ? value : "一项检查待确认"; };
  return <DecisionSummary label="放行结论" tone={tone} conclusion={conclusion}
    facts={[...rows.map(({ name, row }) => [`${names[name]}检查`, row ? states[row.state] : "未知"] as [string, string]), ["未通过", `${blocked.length} 项`], ["待确认", `${unknown.length} 项`]]}
    first={blocked.length + unknown.length ? { title: blocked.length ? "最先要解决" : "最先要确认", items: [...blocked, ...unknown].map(message), total: blocked.length + unknown.length } : undefined}/>;
}
export function ReleaseAssessmentReading({ assessments }: { assessments: ReleaseAssessment[] }) {
  return <div className={styles.grid}>{(["engineering", "manufacturing"] as const).map(discipline => { const row = assessments.find(v => v.discipline === discipline); return <section className={styles.card} key={discipline} aria-label={`${names[discipline]}检查`}><h4>{names[discipline]}：{row ? states[row.state] : "未知"}</h4>{row?.checks.map((v, i) => <div key={i}><Diagnostic value={v}/>{v.non_waivable === true && <p>不允许例外</p>}</div>)}{row?.blocked.map((v, i) => <Diagnostic key={`b${i}`} value={v} prefix="未通过："/>)}{row?.unknown.map((v, i) => <Diagnostic key={`u${i}`} value={v} prefix="待确认："/>)}{row?.conditions.length ? <p>附条件：{row.conditions.length} 项已签例外</p> : null}</section>; })}</div>;
}
function ConfigurationChanges({ tested, target }: { tested: unknown; target: unknown }) {
  if (!mpRecord(tested) || !mpRecord(target)) return null;
  const parts = [["bom", "BOM"], ["engineering_configuration", "工程配置"], ["manufacturing_configuration", "制造配置"]].flatMap(([key, label]) => {
    const from = tested[key], to = target[key];
    if (!mpRecord(from) && !mpRecord(to)) return [];
    const same = mpRecord(from) && mpRecord(to) && from.id === to.id && from.revision === to.revision;
    const name = mpRecord(to) && typeof to.name === "string" && to.name.trim() ? `（${to.name.trim()}）` : "";
    return [`${label}${name}${same ? "未变更" : "已更新"}`];
  });
  return parts.length ? <p>受测与放行配置对比：{parts.join("、")}</p> : null;
}

function CarryoverReceipts({ values }: { values: unknown }) {
  if (!Array.isArray(values) || !values.length) return null;
  return <section><h4>跨配置沿用的测试</h4>{values.filter(mpRecord).map((item, index) => <div key={String(item.id)}>
    <p>{typeof item.title === "string" && item.title.trim() ? item.title.trim() : `沿用测试 ${index + 1}`}</p>
    {Array.isArray(item.tested) && item.tested.map((pin, i) => <ConfigurationChanges key={i} tested={pin} target={item.target}/>)}
    <p>沿用理由：{String(item.reason)}</p>
    <p>{typeof item.actor_name === "string" && item.actor_name.trim() ? `具名确认人：${item.actor_name.trim()}` : "已由本人具名确认沿用"}</p>
  </div>)}</section>;
}
export function ReleasePackageReading({ detail }: { detail: ReleaseDetail }) {
  const assessments = releaseAssessments(detail.assessments) ?? [];
  return <section className={styles.card} aria-label="已保存发布包"><h3>发布包 · {String((mpRecord(detail.package.declaration) ? detail.package.declaration.purpose : null) ?? "未写用途")}</h3><ReleaseSummary assessments={assessments} policyMissing={detail.package.policy == null} current={detail.applicability === "current"}/><p>{mpSame(detail.current.version, { id: detail.id, revision: detail.revision }) ? "当前版本" : "历史版本"} · {terminalState(detail.applicability) ?? (detail.applicability === "current" ? "依据有效" : "依据需要重新确认")}</p><DispositionNote value={detail.disposition}/><FixedContent plan={detail.package}/><CarryoverReceipts values={detail.verification_carryovers}/>{detail.package.policy == null && <p>缺少发布政策，暂不能做工程或制造决定。</p>}<ReleaseAssessmentReading assessments={assessments}/>{(["engineering", "manufacturing"] as const).map(discipline => <div key={discipline}><h4>{names[discipline]}决定</h4>{detail.decisions.filter(d => d.discipline === discipline).length ? detail.decisions.filter(d => d.discipline === discipline).map(d => <details key={String(d.id)}><summary>第 {String(d.revision)} 版决定 · {terminalState(d.applicability) ?? (d.applicability === "current" ? "有效" : "待重新确认")}</summary><DispositionNote value={d.disposition}/>{mpRecord(d.decision) && <><FixedContent plan={d.decision}/><p>签署人：{Array.isArray(d.decision.signers) ? d.decision.signers.join("、") : "待确认"}；期限：{d.decision.expiry == null ? "未另设期限" : formatMoment(String(d.decision.expiry), { form: "long" })}</p></>}</details>) : <p>还没有决定。</p>}</div>)}</section>;
}
export function ReleasePackages(props: ReleasePackagesProps) { return <ReleasePanel key={`${props.categoryId}:${props.principalId}:${props.product.id}:${props.projectId}`} {...props}/>; }
function ReleasePanel({ categoryId, projectId, product, principalId, api, onSaved, onPendingChange, blocked = false }: ReleasePackagesProps) {
  const scope = useMemo<ReleaseScope>(() => ({ categoryId, productId: product.id, projectId, principalId }), [categoryId, product.id, projectId, principalId]);
  const key = `pdos-release-v1:${categoryId}:${principalId}:${product.id}:${projectId}`;
  const [local, setLocal] = useState<ReleaseLocal>(() => blankReleaseLocal(scope)), state = useRef(local);
  const [items, setItems] = useState<ReleaseHeader[]>([]), [detail, setDetail] = useState<ReleaseDetail | null>(null), [cursor, setCursor] = useState<string | null>(null);
  const [reading, setReading] = useState(true), [failed, setFailed] = useState(true), [busy, setBusy] = useState(false), [denied, setDenied] = useState(false), [notice, setNotice] = useState("");
  const [material, setMaterial] = useState<ReleaseInputs | null>(null), [prepared, setPrepared] = useState<ReleasePrepared | null>(null), [filling, setFilling] = useState(false);
  const alive = useRef(false), lock = useRef(false), sequence = useRef(0), dialog = useRef<HTMLDialogElement>(null);
  const invalidate = useCallback(() => { sequence.current++; }, []);
  const persist = useCallback((next: ReleaseLocal) => { try { localStorage.setItem(key, JSON.stringify(next)); } catch { throw new Error("本机未能保存草稿，本次未提交。请检查浏览器存储后重试。"); } state.current = next; setLocal(next); }, [key]);
  function save(next: ReleaseLocal) { try { persist(next); return true; } catch (e) { setNotice(e instanceof Error ? e.message : "浏览器存储不可用。"); return false; } }
  const failure = useCallback((error: unknown) => { if ([401, 403].includes(mpStatus(error) ?? 0)) { sequence.current++; state.current = blankReleaseLocal(scope); setLocal(state.current); setItems([]); setDetail(null); setMaterial(null); setPrepared(null); setDenied(true); setNotice("你已无权访问，本页内容已隐藏。"); } else setNotice(error instanceof Error ? error.message : "操作失败，请重试。"); }, [scope]);
  const refresh = useCallback(async () => {
    const epoch = ++sequence.current; setReading(true); setFailed(true); setMaterial(null); setPrepared(null);
    try { const raw = await api<unknown>(`v1/products/${product.id}/release-packages?project_id=${projectId}`); if (!alive.current || epoch !== sequence.current) return;
      if (!mpRecord(raw) || !Array.isArray(raw.items) || !raw.items.every(v => releaseHeader(v, projectId)) || !(raw.next_cursor === null || typeof raw.next_cursor === "string")) throw new Error("没能读取发布包，请重试。");
      setItems(raw.items); setCursor(raw.next_cursor); const selected = state.current.selected;
      if (selected) { const fixed = await api<unknown>(`v1/products/${product.id}/release-packages/${selected.id}`); if (!alive.current || epoch !== sequence.current) return; if (!releaseDetail(fixed, scope) || fixed.id !== selected.id || fixed.revision !== selected.revision) throw new Error("所选发布包已变化，请刷新。"); setDetail(fixed); } else setDetail(null);
      setFailed(false);
    } catch (error) { if (alive.current && epoch === sequence.current) failure(error); }
    finally { if (alive.current && epoch === sequence.current) setReading(false); }
  }, [api, product.id, projectId, scope, failure]);
  useEffect(() => { alive.current = true; void Promise.resolve().then(async () => { if (!alive.current) return; try { const restored = restoreReleaseLocal(JSON.parse(localStorage.getItem(key) ?? "null"), scope); if (restored) persist(restored); } catch { /* Invalid local content cannot authorize a submission. */ } await refresh(); }); return () => { alive.current = false; invalidate(); }; }, [key, scope, persist, refresh, invalidate]);
  useEffect(() => { if (material || prepared) dialog.current?.showModal(); else dialog.current?.close(); }, [material, prepared]);
  useEffect(() => { onPendingChange?.(busy || !!local.pending || !!material || !!prepared); return () => onPendingChange?.(false); }, [busy, local.pending, material, prepared, onPendingChange]);
  const disabled = busy || reading || denied || blocked, editable = !disabled && !failed && !local.pending && !material && !prepared;
  const draftKey = releaseDraftKey(local.operation, local.selected), rawDraft = local.drafts[draftKey] ?? "";
  let draftError = "", parsed: ReturnType<typeof parseReleasePayload> | null = null;
  if (rawDraft) { try { parsed = parseReleasePayload(rawDraft, local.operation, scope, local.selected); } catch (error) { draftError = error instanceof Error ? error.message : "格式有误，请检查。"; } }
  let draftObject: Record<string, unknown> | null = null;
  try { const value: unknown = JSON.parse(rawDraft); draftObject = mpRecord(value) ? value : null; } catch { /* The developer entry may hold an unfinished draft. */ }
  function setField(name: "purpose" | "reason" | "expiry", value: string | null) { const next = withReleaseField(rawDraft, name, value); if (next !== null) edit({ ...local, drafts: { ...local.drafts, [draftKey]: next } }); }
  const discipline = releaseDiscipline(local.operation), assessment = detail && discipline ? (releaseAssessments(detail.assessments) ?? []).find(v => v.discipline === discipline) : undefined;
  const canDecide = !discipline || !!detail && detail.applicability === "current" && mpRecord(detail.package.policy) && typeof detail.package.policy.version === "string" && !!detail.package.policy.version;
  function edit(next: ReleaseLocal) { if (!editable) return; setMaterial(null); setPrepared(null); save({ ...next, receipt: null, completed: null }); }
  async function selectPackage(identity: string) {
    if (!editable) return; const selected = items.find(v => v.id === identity); if (!selected) return;
    if (!save({ ...local, selected: { id: selected.id, revision: selected.revision }, receipt: null, completed: null })) return;
    const epoch = ++sequence.current; setBusy(true); setDetail(null);
    try { const fixed = await api<unknown>(`v1/products/${product.id}/release-packages/${identity}`); if (!alive.current || epoch !== sequence.current) return; if (!releaseDetail(fixed, scope) || fixed.id !== identity || fixed.revision !== selected.revision) throw new Error("所选发布包已变化，请刷新。"); setDetail(fixed); }
    catch (error) { if (alive.current && epoch === sequence.current) failure(error); }
    finally { if (alive.current && epoch === sequence.current) setBusy(false); }
  }
  function chooseOperation(operation: ReleaseOperation) {
    if (!editable) return; const next = { ...local, operation, drafts: { ...local.drafts }, receipt: null, completed: null };
    const slot = releaseDraftKey(operation, next.selected); if (operation !== releaseOperations[0] && detail && next.drafts[slot] === undefined) next.drafts[slot] = approvalDraft(detail); edit(next);
  }
  async function run(waiting: ReleasePending) {
    if (lock.current || denied || blocked) return; lock.current = true; setBusy(true); setNotice("");
    try { const answer = await runReleaseRequest(api, waiting, scope, next => persist({ ...state.current, pending: next }), () => alive.current);
      if (!answer || !alive.current) return;
      if (answer.stage === "review") { setMaterial(answer.inputs); return; }
      if (answer.stage === "preview") { setPrepared(answer.prepared); return; }
      const command = waiting.command, selected = command.operation === releaseOperations[0] ? { id: answer.receipt.subject_id, revision: answer.receipt.subject_revision } : state.current.selected;
      persist({ ...state.current, selected, pending: null, receipt: answer.receipt, completed: command }); setMaterial(null); setPrepared(null); setNotice("已保存。"); await refresh();
      try { await onSaved(); } catch { if (alive.current) setNotice("已保存，但页面没能刷新，请手动刷新。"); }
    } catch (error) { if (alive.current) { if (waiting.stage === "execute" && ![401, 403].includes(mpStatus(error) ?? 0)) setNotice("没能确认是否提交成功，请点“重新提交”核对。"); else failure(error); } }
    finally { lock.current = false; if (alive.current) setBusy(false); }
  }
  function start() {
    if (!editable || !parsed || !canDecide || local.receipt) return;
    try { const command = newReleaseCommand(scope, product.revision, local.operation, parsed), pending = { stage: "inputs" as const, command }; if (save({ ...local, pending, receipt: null, completed: null })) void run(pending); } catch (error) { failure(error); }
  }
  function confirm() {
    if (disabled || !local.pending) return;
    const command = prepared?.command ?? local.pending.command;
    if (command.operation !== releaseOperations[0] && (!prepared || (prepared.expires_at !== null && Date.parse(prepared.expires_at) <= Date.now()))) { setPrepared(null); setNotice("预览已过期，请重新核对。"); return; }
    if (command.operation === releaseOperations[0] && (!material || local.pending.stage !== "review")) return;
    const pending = { ...local.pending, stage: "execute" as const, command }; if (!save({ ...local, pending })) return; setMaterial(null); setPrepared(null); void run(pending);
  }
  async function more() {
    if (disabled || !cursor || local.pending) return; const original = cursor, epoch = sequence.current; setBusy(true);
    try { const raw = await api<unknown>(`v1/products/${product.id}/release-packages?project_id=${projectId}&history_cursor=${encodeURIComponent(original)}`); if (!alive.current || epoch !== sequence.current) return; if (!mpRecord(raw) || !Array.isArray(raw.items) || !raw.items.every(v => releaseHeader(v, projectId)) || !(raw.next_cursor === null || typeof raw.next_cursor === "string") || raw.next_cursor === original) throw new Error("没能加载更多发布包，请重试。"); const rows = raw.items; setItems(old => [...old, ...rows.filter(v => !old.some(a => a.id === v.id))]); setCursor(raw.next_cursor); } catch (error) { if (alive.current && epoch === sequence.current) failure(error); } finally { if (alive.current) setBusy(false); }
  }
  const shown = prepared?.inputs ?? material;
  return <section className={styles.panel} aria-label="发布包与决定">
    <header className={styles.row}><div><h2><Package size={20}/>发布包与决定</h2></div><Button variant="outline" disabled={disabled || !!material || !!prepared} onClick={() => void refresh()}><ArrowClockwise/>刷新</Button></header>
    {notice && <p role="status">{notice}</p>}{reading && <p>正在读取…</p>}{failed && !reading && !denied && <p role="alert">没能读取发布包，暂不能新建。请刷新重试。</p>}
    {!denied && !failed && !reading && <>
      {local.receipt && <p role="status">已保存{operationNames[local.receipt.operation]}。如需继续，请新建草稿。</p>}
      <div className={styles.row}><Button variant="outline" disabled={!editable} onClick={() => { edit({ ...local, operation: releaseOperations[0], selected: null }); setDetail(null); }}><Plus/>新建发布包</Button><label>已保存发布包<select disabled={!editable} value={local.selected?.id ?? ""} onChange={e => void selectPackage(e.target.value)}><option value="">选择发布包</option>{items.map(v => <option key={v.id} value={v.id}>{v.purpose ?? "未写用途"} · 第 {v.revision} 版 · {terminalState(v.applicability) ?? (v.applicability === "current" ? "有效" : v.applicability === "not_checked" ? "未检查" : "待重新确认")}</option>)}</select></label></div>
      {detail && <ReleasePackageReading detail={detail}/>}
      {editable && detail && <>
        {!terminalState(detail.applicability) && detail.current.version.id === detail.id &&
          <ReleaseDisposition key={detail.id} api={api} product={product} projectId={projectId} kind="release_package"
            id={detail.id} revision={detail.revision} label="发布包" onSaved={async () => { await refresh(); await onSaved(); }}/>}
        {detail.decisions.filter(d => !terminalState(d.applicability)).map(d => <ReleaseDisposition key={String(d.id)}
          api={api} product={product} projectId={projectId} kind="release_decision" id={String(d.id)}
          revision={Number(d.revision)} label={d.discipline === "engineering" ? "工程放行" : "制造放行"}
          onSaved={async () => { await refresh(); await onSaved(); }}/>)}
      </>}
      <fieldset className={styles.card} disabled={!editable}><legend>办理</legend><label>操作<select value={local.operation} onChange={e => chooseOperation(e.target.value as ReleaseOperation)}><option value={releaseOperations[0]}>保存发布包（不做放行决定）</option><option value={releaseOperations[1]} disabled={!detail}>工程决定</option><option value={releaseOperations[2]} disabled={!detail}>制造决定</option></select></label>{discipline && <p role="status">{!canDecide ? `缺少${names[discipline]}发布政策或依据，暂不能做决定。` : `${names[discipline]}检查：${assessment ? states[assessment.state] : "未知"}`}</p>}{discipline ? <>{draftObject ? <div className={styles.stack}>
        <label>用途<input value={typeof draftObject.purpose === "string" ? draftObject.purpose : ""} onChange={e => setField("purpose", e.target.value)}/></label>
        <DateTimeField key={draftKey} label="决定期限" optional emptyText="不设期限" value={typeof draftObject.expiry === "string" ? draftObject.expiry : null} onChange={value => setField("expiry", value)}/>
        <label>签署理由<textarea rows={4} value={typeof draftObject.reason === "string" ? draftObject.reason : ""} onChange={e => setField("reason", e.target.value)} placeholder="为什么可以放行，或放行附带哪些限制"/></label>
        <p className="subtle">放行范围、限制和来源沿用所选发布包。</p>
      </div> : <p role="alert">决定草稿读不出来，请在下方重新填写或换一个发布包。</p>}
      <details><summary>直接编辑发布材料（开发者）</summary><label>发布材料 JSON<textarea rows={12} spellCheck={false} value={rawDraft} onChange={e => edit({ ...local, drafts: { ...local.drafts, [draftKey]: e.target.value } })} placeholder="粘贴版本、范围、用途和来源"/></label>{draftError && <p role="alert">{draftError}</p>}<details><summary>填写说明</summary><p>发布包使用 project_id、subject_config（definition／engineering_configuration／manufacturing_configuration）、release_scope、purpose、sources、reason；可列制造发布、测试、试产、文档、问题／变更、例外和有原文的限制。新版本须填写 previous 的 ID 与版本。</p><p>决定使用所选 package、release_scope、purpose、limits、expiry、sources 和理由。来源须为资料的 ID、revision 与行位置 position（line:行号;quote_sha256:原文摘要）。数量、场地或范围未知时填 null。不要粘贴密钥或权限字段。</p></details></details></> : <>{filling || rawDraft ? <ReleasePackageForm api={api} productId={product.id} projectId={projectId} packages={items} disabled={!editable} draft={draftObject ?? blankAssemblyDraft(projectId)} onChange={next => edit({ ...local, drafts: { ...local.drafts, [draftKey]: releaseDraftText(next) } })}/> : <Button type="button" variant="outline" onClick={() => setFilling(true)}>填写发布包</Button>}<details><summary>直接编辑发布材料（开发者）</summary>{draftError && rawDraft && <p role="alert">{draftError}</p>}<label>发布材料 JSON<textarea rows={12} spellCheck={false} value={rawDraft} onChange={e => edit({ ...local, drafts: { ...local.drafts, [draftKey]: e.target.value } })} placeholder="粘贴版本、范围、用途和来源"/></label>{draftError && <p role="alert">{draftError}</p>}<details><summary>填写说明</summary><p>发布包使用 project_id、subject_config（definition／engineering_configuration／manufacturing_configuration）、release_scope、purpose、sources、reason；可列制造发布、测试、试产、文档、问题／变更、例外和有原文的限制。新版本须填写 previous 的 ID 与版本。</p><p>决定使用所选 package、release_scope、purpose、limits、expiry、sources 和理由。来源须为资料的 ID、revision 与行位置 position（line:行号;quote_sha256:原文摘要）。数量、场地或范围未知时填 null。不要粘贴密钥或权限字段。</p></details></details></>}</fieldset>
      {parsed && !local.pending && <section className={styles.card} aria-label="待提交内容"><h3>待提交内容</h3><FixedContent plan={parsed}/></section>}
      {local.pending ? <section className={styles.card}><p>{local.pending.stage === "execute" ? "上次提交没有确认结果。" : "有一次未完成的核对。"}</p><div className={styles.row}><Button disabled={disabled || !!material || !!prepared} onClick={() => void run(local.pending!)}>{local.pending.stage === "execute" ? "重新提交" : "继续核对"}</Button>{local.pending.stage !== "execute" && <Button variant="outline" disabled={disabled} onClick={() => { if (save({ ...local, pending: null })) { setMaterial(null); setPrepared(null); } }}>取消</Button>}</div></section> : <Button disabled={!editable || !parsed || !canDecide || !!local.receipt} onClick={start}>核对并提交</Button>}
      {cursor && <Button variant="outline" disabled={disabled || !!local.pending} onClick={() => void more()}>加载更多</Button>}
    </>}
    <dialog ref={dialog} className={styles.dialog} onCancel={() => { setMaterial(null); setPrepared(null); }}>{shown && <div className={styles.stack}><h3>{local.operation === releaseOperations[0] ? "确认保存发布包" : "确认签署决定"}</h3><ReleaseSummary assessments={shown.assessments} discipline={discipline}/><p className="subtle">{local.operation === releaseOperations[0] ? "保存后不能删除；要改时以它为前一版另存一版。" : "签署后不能撤回；情况变化时，基于同一发布包另签一版决定。"}</p><FixedContent plan={shown.candidate}/><ReleaseAssessmentReading assessments={shown.assessments}/>{mpRecord(shown.candidate.assessment) && <section className={styles.card}><h4>本次{names[shown.candidate.discipline as keyof typeof names]}范围检查：{states[shown.candidate.assessment.state as keyof typeof states] ?? "未知"}</h4>{Array.isArray(shown.candidate.assessment.checks) && shown.candidate.assessment.checks.map((v, i) => <Diagnostic key={i} value={v}/>)}</section>}{shown.diagnostics.map((v, i) => <Diagnostic key={i} value={v}/>)}{local.pending && local.operation !== releaseOperations[0] && !releaseAuthorityReady(shown.authority, local.pending.command, scope) && <div><p>无法确认你有签署权限，暂不能决定。</p>{Array.isArray(shown.authority.reason_codes) && shown.authority.reason_codes.map((v, i) => <Diagnostic key={i} value={v}/>)}</div>}<div className={styles.row}><Button disabled={disabled || (local.operation !== releaseOperations[0] && !prepared)} onClick={confirm}>{local.operation === releaseOperations[0] ? "保存发布包" : "签署决定"}</Button><Button variant="outline" disabled={busy} onClick={() => { setMaterial(null); setPrepared(null); }}>返回</Button></div></div>}</dialog>
  </section>;
}
