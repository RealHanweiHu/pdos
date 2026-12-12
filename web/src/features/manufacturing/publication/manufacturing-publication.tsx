"use client";
import { DispositionNote, ReleaseDisposition, terminalState } from "../release-disposition";

import { useProfessionalSelection } from "@/features/projects/professional-target";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowClockwise, CheckCircle, SealCheck } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { mpReading, mpRecord, mpRevision, mpStatus, mpUuid, type MpVersion } from "@/features/manufacturing/preparation/manufacturing-preparation-contract";
import type { Project, ProjectList } from "@/lib/project-plan-view";
import { newPublicationCommand, publicationVersion, runPublicationRequest, validPublicationCommand, type PublicationApi, type PublicationPending, type PublicationPrepared, type PublicationReceipt, type PublicationVersion } from "./publication-contract";

type Props = { categoryId: string; projectId?: string; product: { id: string; revision: number }; principalId: string; api: PublicationApi; onSaved: () => void | Promise<void> };
type Local = { project: string; baseline: string; reason: string; previous: Pick<PublicationVersion, "id" | "revision"> | null; pending: PublicationPending | null; receipt: PublicationReceipt | null };
const blank = (project = ""): Local => ({ project, baseline: "", reason: "", previous: null, pending: null, receipt: null });

function Content({ body }: { body: Record<string, unknown> }) {
  const baseline = mpRecord(body.baseline_snapshot) ? body.baseline_snapshot : {};
  const process = mpRecord(body.process_snapshot) ? body.process_snapshot : {};
  const title = mpRecord(baseline.input) && typeof baseline.input.title === "string" ? baseline.input.title : "制造基线";
  const docs = Array.isArray(body.documents) ? body.documents : [];
  const declaration = mpRecord(body.declaration) ? body.declaration : {};
  return <div className="space-y-3 text-sm">{typeof declaration.reason === "string" && <p>发布说明：{declaration.reason}</p>}<dl className="grid gap-3 sm:grid-cols-2"><div><dt className="subtle">基线内容</dt><dd>{title}</dd></div><div><dt className="subtle">制造配置</dt><dd>{typeof process.name === "string" ? process.name : "名称未知"} · v{String(process.revision ?? "未知")}</dd></div><div><dt className="subtle">地点</dt><dd>{typeof process.site === "string" ? process.site : "未填写"}</dd></div><div><dt className="subtle">产线</dt><dd>{typeof process.line === "string" ? process.line : "未填写"}</dd></div></dl><details><summary>工序资料（{docs.length} 份）</summary><ul className="mt-3 space-y-2">{docs.map((raw, i) => { const d = mpRecord(raw) ? raw : {}, b = mpRecord(d.body) ? d.body : {}, p = mpRecord(b.input) ? b.input : {}; return <li key={i}>{String(d.operation_key ?? "工序")} · {d.kind === "work_instruction" ? "作业指导书" : "控制计划"} · {typeof p.title === "string" ? p.title : "资料"} v{String(d.revision ?? "未知")}</li>; })}</ul></details></div>;
}

export function ManufacturingPublication(props: Props) {
  return <PublicationPanel key={`${props.categoryId}:${props.principalId}:${props.product.id}:${props.projectId ?? ""}`} {...props}/>;
}
function PublicationPanel({ categoryId, projectId = "", product, principalId, api, onSaved }: Props) {
  const key = `pdos-manufacturing-publication-v1:${categoryId}:${principalId}:${product.id}:${projectId}`;
  const [local, setLocal] = useState<Local>(() => blank(projectId));
  const current = useRef(local), alive = useRef(false), request = useRef(0), locked = useRef(false);
  const [projects, setProjects] = useState<Project[]>([]), [baselines, setBaselines] = useState<MpVersion[]>([]), [versions, setVersions] = useState<PublicationVersion[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [preview, setPreview] = useState<PublicationPrepared | null>(null), [fixed, setFixed] = useState<PublicationVersion | null>(null);
  const [busy, setBusy] = useState(false), [reading, setReading] = useState(true), [notice, setNotice] = useState(""), [failed, setFailed] = useState(true), [denied, setDenied] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const save = useCallback((next: Local) => { try { localStorage.setItem(key, JSON.stringify(next)); } catch { setNotice("本机未能保存草稿，本次未提交。请检查浏览器存储后重试。"); throw new Error("本机未能保存草稿，不能继续提交。"); } current.current = next; setLocal(next); }, [key]);
  function saveFromEvent(next: Local) {
    try { save(next); return true; } catch { return false; }
  }
  const failure = useCallback((error: unknown) => {
    if ([401, 403].includes(mpStatus(error) ?? 0)) {
      let storageCleared = true;
      try { localStorage.removeItem(key); } catch { storageCleared = false; }
      current.current = blank(projectId); setLocal(current.current); setProjects([]); setBaselines([]); setVersions([]); setFixed(null); setPreview(null); setDenied(true);
      setNotice(storageCleared ? "你已无权访问，本页内容和本机草稿已清除。" : "你已无权访问，本页内容已清除；本机草稿未能清除，请手动清理浏览器存储。");
    } else setNotice(error instanceof Error ? error.message : "没能读取，请重试。");
  }, [key, projectId]);
  const refresh = useCallback(async () => {
    const epoch = ++request.current; setReading(true); setFailed(true);
    try {
      const context = await api<ProjectList>(projectId?`v1/products/${product.id}/projects/${projectId}`:`v1/products/${product.id}/projects`);
      if (!Array.isArray(context.items) || !context.items.every(p => mpUuid(p.id) && typeof p.name === "string")) throw new Error("没能读取项目，请重试。");
      const selection = current.current.project;
      let selected: MpVersion[] = [], published: PublicationVersion[] = [], nextCursor: string | null = null;
      if (selection) {
        const [raw, history] = await Promise.all([api<unknown>(`v1/products/${product.id}/manufacturing-preparations?project_id=${selection}`), api<unknown>(`v1/products/${product.id}/manufacturing-publications?project_id=${selection}`)]);
        const preparation = mpReading(raw, selection);
        if (!preparation || !mpRecord(history) || history.schema_version !== "pdos-manufacturing-publication-v1" || !Array.isArray(history.versions) || !history.versions.every(v => publicationVersion(v, selection))) throw new Error("没能读取基线或发布记录，请重试。");
        selected = preparation.versions.filter(v => v.kind === "manufacturing_baseline"); published = history.versions;
        if (!mpRecord(history.history_page) || !(history.history_page.next_cursor === null || typeof history.history_page.next_cursor === "string")) throw new Error("没能读取发布记录，请重试。");
        nextCursor = history.history_page.next_cursor;
      }
      if (!alive.current || epoch !== request.current) return;
      setProjects(context.items); setBaselines(selected); setVersions(published); setCursor(nextCursor); setFailed(false);
    } catch (error) { if (alive.current && epoch === request.current) failure(error); }
    finally { if (alive.current && epoch === request.current) setReading(false); }
  }, [api, product.id, projectId, failure]);
  useEffect(() => {
    alive.current = true;
    void Promise.resolve().then(async () => {
      if (!alive.current) return;
      try {
        const value: unknown = JSON.parse(localStorage.getItem(key) ?? "null");
        if (mpRecord(value)) {
          const previous = value.previous === undefined || value.previous === null ? null : mpRecord(value.previous) && mpUuid(value.previous.id) && mpRevision(value.previous.revision) ? { id: value.previous.id, revision: value.previous.revision } : undefined;
          if (previous !== undefined && typeof value.project === "string" && (!projectId || value.project === projectId) && typeof value.baseline === "string" && typeof value.reason === "string" && (value.pending === null || (mpRecord(value.pending) && ["inputs", "preview", "execute"].includes(String(value.pending.stage)) && validPublicationCommand(value.pending.command) && value.pending.command.category_id === categoryId && value.pending.command.product_id === product.id && value.pending.command.payload.project_id === value.project && value.pending.command.payload.baseline.id === value.baseline && value.pending.command.payload.reason === value.reason && value.pending.command.payload.previous_id === (previous?.id ?? null) && value.pending.command.payload.expected_previous_revision === (previous?.revision ?? null) && (value.pending.stage === "execute" ? !!value.pending.command.payload.approval_token : value.pending.command.payload.approval_token === undefined))) && (value.receipt === null || (mpRecord(value.receipt) && value.receipt.operation === "npi.manufacturing_baseline.publish" && value.receipt.subject_type === "manufacturing_publication" && mpUuid(value.receipt.id) && mpUuid(value.receipt.subject_id))) && !(value.pending && value.receipt)) save({ ...value, previous } as Local);
        }
      } catch { /* Unreadable or foreign-scope storage is not a valid request. */ }
      await refresh();
    });
    return () => { alive.current = false; request.current += 1; };
  }, [key, projectId, categoryId, product.id, refresh, save]);
  useEffect(() => { if (preview) dialog.current?.showModal(); else dialog.current?.close(); }, [preview]);
  async function run(waiting: PublicationPending) {
    if (locked.current || denied) return;
    locked.current = true; setBusy(true); setNotice("");
    try {
      const result = await runPublicationRequest(api, waiting, principalId, next => save({ ...current.current, pending: next }), () => alive.current);
      if (!result || !alive.current) return;
      if (result.stage === "preview") { setPreview(result.prepared); return; }
      save({ ...current.current, pending: null, receipt: result.receipt }); setPreview(null);
      setNotice("已发布。");
      await refresh(); await onSaved();
    } catch (error) { if (alive.current) { if (waiting.stage === "execute" && ![401, 403].includes(mpStatus(error) ?? 0)) setNotice("没能确认是否发布成功，请点“重新提交”核对。"); else failure(error); } }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  }
  function start() {
    const baseline = baselines.find(v => v.id === local.baseline);
    if (!baseline || baseline.project_id !== local.project || locked.current || denied || preview || failed || reading || local.pending || local.receipt || !local.reason.trim()) return;
    const previous = local.previous ? versions.find(v => v.id === local.previous!.id && v.revision === local.previous!.revision && v.project_id === local.project && v.is_current) ?? null : null;
    if (local.previous && !previous) { setNotice("所选的上一版已不是当前版本，请重新选择。"); return; }
    const command = newPublicationCommand(categoryId, product.id, product.revision, baseline, local.reason, previous);
    const next = { ...current.current, pending: { stage: "inputs" as const, command }, receipt: null }; if (!saveFromEvent(next)) return; void run(next.pending);
  }
  function continueFrom(version: PublicationVersion) {
    if (locked.current || denied || reading || failed || preview || current.current.pending || version.project_id !== current.current.project || !version.is_current || !versions.some(v => v.id === version.id && v.revision === version.revision && v.is_current && v.project_id === current.current.project)) return;
    const selected = current.current.baseline || baselines.find(v => v.id === version.baseline.id && v.revision === version.baseline.revision)?.id || "";
    if (!saveFromEvent({ ...current.current, previous: { id: version.id, revision: version.revision }, baseline: selected, receipt: null })) return;
    setFixed(null); setPreview(null); setNotice("");
  }
  function confirm() {
    if (!preview || local.pending?.stage !== "preview") return;
    const expires = preview.expires_at;
    if (expires !== null && Date.parse(expires) <= Date.now()) { setNotice("预览已过期，请取消后重新核对。"); setPreview(null); return; }
    const next = { ...current.current, pending: { stage: "execute" as const, command: preview.command } }; if (!saveFromEvent(next)) return; setPreview(null); void run(next.pending);
  }
  async function readFixed(version: PublicationVersion) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setFixed(null);
    try { const found = await api<unknown>(`v1/products/${product.id}/manufacturing-publications/${version.id}?revision=${version.revision}`); if (!alive.current) return; if (!publicationVersion(found, local.project) || found.id !== version.id || found.revision !== version.revision) throw new Error("读取到的版本不一致，请刷新。"); setFixed(found); }
    catch (error) { if (alive.current) failure(error); }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  }
  async function moreHistory() {
    if (!cursor || locked.current || denied) return;
    const project = current.current.project, originalCursor = cursor;
    locked.current = true; setBusy(true);
    try {
      const value = await api<unknown>(`v1/products/${product.id}/manufacturing-publications?project_id=${project}&history_cursor=${encodeURIComponent(originalCursor)}`);
      if (!alive.current || current.current.project !== project) return;
      if (!mpRecord(value) || !Array.isArray(value.versions) || !value.versions.every(v => publicationVersion(v, project)) || !mpRecord(value.history_page) || !(value.history_page.next_cursor === null || typeof value.history_page.next_cursor === "string") || value.history_page.next_cursor === originalCursor) throw new Error("没能加载更早的记录，请刷新后重试。");
      const additional = value.versions;
      setVersions(previous => [...previous, ...additional.filter(v => !previous.some(p => p.id === v.id))]);
      setCursor(value.history_page.next_cursor);
    } catch (error) { if (alive.current) failure(error); }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  }
  const disabled = busy || reading || denied;
  const previousUnavailable = !!local.previous && !local.pending && !local.receipt && !failed && !reading && !versions.some(v => v.id === local.previous!.id && v.revision === local.previous!.revision && v.project_id === local.project && v.is_current);
  useProfessionalSelection("publication",versions.map(row=>row.id),fixed?.id??"",disabled||failed||!!local.pending,id=>{const row=versions.find(row=>row.id===id);if(row)void readFixed(row);});
  return <section aria-label="制造基线发布" className="min-w-0 space-y-4 rounded-lg border border-border p-4 [overflow-wrap:anywhere]">
    <div className="flex flex-wrap items-start justify-between gap-3"><div><h2 className="flex items-center gap-2 text-lg font-semibold"><SealCheck size={20}/>制造基线发布</h2></div><Button variant="outline" size="sm" disabled={disabled} onClick={() => void refresh()}><ArrowClockwise/>刷新</Button></div>
    {notice && <p role="status" className="text-sm">{notice}</p>}
    {local.receipt && <p className="flex items-center gap-2 text-sm"><CheckCircle size={18}/>已发布 v{local.receipt.subject_revision}。</p>}
    <div className="grid gap-3 sm:grid-cols-2"><label className="space-y-2 text-sm"><span>项目</span><select value={local.project} disabled={disabled || !!local.pending || !!projectId} onChange={e => { if (!saveFromEvent(blank(e.target.value))) return; setFixed(null); void refresh(); }}><option value="">选择项目</option>{projects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label><label className="space-y-2 text-sm"><span>制造基线</span><select value={local.baseline} disabled={disabled || failed || !!local.pending} onChange={e => { if (!saveFromEvent({ ...local, baseline: e.target.value, receipt: null })) return; setFixed(null); }}><option value="">选择基线</option>{baselines.map(b => <option key={b.id} value={b.id}>{b.title} · v{b.revision}{b.is_current ? "" : "（历史版本）"}</option>)}</select></label></div>
    <label className="block space-y-2 text-sm"><span>发布说明</span><textarea value={local.reason} maxLength={2000} disabled={disabled || !!local.pending} onChange={e => { saveFromEvent({ ...local, reason: e.target.value, receipt: null }); }}/></label>
    {local.previous && (local.receipt ? <p className="text-sm">已基于 v{local.previous.revision} 发布 v{local.receipt.subject_revision}。</p> : <p className="text-sm">将基于 v{local.previous.revision} 发布 v{local.previous.revision + 1}。</p>)}
    {previousUnavailable && <p role="status" className="text-sm">所选的上一版已不是当前版本，请重新选择。</p>}
    {local.pending ? <div className="flex flex-wrap gap-2"><Button disabled={disabled} onClick={() => void run(local.pending!)}>{local.pending.stage === "execute" ? "重新提交" : "继续核对"}</Button>{local.pending.stage !== "execute" && <Button variant="outline" disabled={disabled} onClick={() => { if (saveFromEvent({ ...local, pending: null })) setPreview(null); }}>取消</Button>}</div> : <Button disabled={disabled || failed || !!local.receipt || previousUnavailable || !local.baseline || !local.reason.trim()} onClick={start}>核对并发布</Button>}
    {versions.length > 0 && <div className="space-y-2"><h3 className="font-medium">已发布版本</h3>{versions.map(v => <div key={v.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border p-3 text-sm"><span>发布 v{v.revision} · {v.is_current ? "当前版" : "历史版"} · {terminalState(v.source_status) ?? (v.source_status === "current" ? "依据有效" : "依据需重新确认")}</span><div className="flex flex-wrap gap-2">{v.is_current && <Button variant="outline" size="sm" disabled={disabled || failed || !!local.pending || !!preview} onClick={() => continueFrom(v)}>基于此版发布</Button>}<Button variant="outline" size="sm" disabled={disabled} onClick={() => void readFixed(v)}>查看内容</Button></div></div>)}</div>}
    {cursor && <Button variant="outline" disabled={disabled} onClick={() => void moreHistory()}>加载更早的记录</Button>}
    {fixed && <div className="space-y-3 rounded-lg border border-border p-3"><h3 className="font-medium">发布 v{fixed.revision}</h3><Content body={fixed.body}/><DispositionNote value={fixed.disposition}/>{fixed.is_current && !disabled && !local.pending && !preview && <ReleaseDisposition key={fixed.id} api={api} product={product} projectId={fixed.project_id} kind="manufacturing_publication" id={fixed.id} revision={fixed.revision} label="制造发布" onSaved={async () => { setFixed(null); await refresh(); await onSaved(); }}/>}{fixed.gaps.map((g, i) => <p className="text-sm" key={i}>{g.detail}</p>)}</div>}
    <dialog ref={dialog} className="w-[min(48rem,calc(100%-2rem))] max-h-[85vh] overflow-y-auto rounded-lg border border-border bg-background p-5 text-foreground shadow-xl" onCancel={() => setPreview(null)}>{preview && <div className="space-y-4"><h3 className="text-lg font-semibold">确认发布制造基线</h3>{preview.command.payload.previous_id && <p className="text-sm">基于 v{preview.command.payload.expected_previous_revision} 发布 v{preview.review.after.revision}。</p>}{notice && <p role="status" className="text-sm">{notice}</p>}<p className="text-sm">{preview.review.effect}</p><Content body={preview.review.after.body}/><div className="space-y-2">{preview.review.gaps.map((g, i) => <p key={i} className="text-sm">{g.detail}</p>)}</div><div className="flex flex-wrap gap-2"><Button disabled={busy} onClick={confirm}>确认发布</Button><Button variant="outline" disabled={busy} onClick={() => setPreview(null)}>返回</Button></div></div>}</dialog>
  </section>;
}
