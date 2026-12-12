"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { DateTimeField } from "@/components/ui/date-time-field";
import { EvidenceChoice } from "@/features/builds/build-change-approvals";
import { type ExactSourceRef, type VersionRef, timeText } from "@/lib/d47-records";
import { makeCommand, previewCommand, submitPrepared, type PreparedCommand } from "@/lib/named-command";
import type { DefinitionSource } from "@/lib/product-view";
import type { ProjectApi } from "@/lib/project-plan-view";
import { NamedCommandReview } from "./named-command-review";

const states = { applied: "已申请", granted: "已获证", suspended: "暂停", expired: "已到期" };
type State = keyof typeof states;
type Draft = {
  market: string; scheme: string; issuing_body: string; certificate_number: string | null;
  state: State; valid_from: string | null; valid_until: string | null;
  configurations: VersionRef[]; reports: ExactSourceRef[];
};
type Certificate = Draft & VersionRef & {
  project_id: string; model_revision: number; effective_state: State;
  receipt_id: string; recorded_at: string;
};
type Options = {
  certificates: Certificate[]; activeProjects: { id: string; name: string }[]; product: VersionRef;
  configs: (VersionRef & { name: string; created_at?: string })[]; sources: DefinitionSource[];
};
const blank: Draft = { market: "", scheme: "", issuing_body: "", certificate_number: null,
  state: "applied", valid_from: null, valid_until: null, configurations: [], reports: [] };

export function ProjectCertificates({ api, productId, projectId, onSaved }: {
  api: ProjectApi; productId: string; projectId: string; onSaved: () => void;
}) {
  const [options, setOptions] = useState<Options | null>(null);
  const [error, setError] = useState(""), [attempt, retry] = useState(0);
  const [editing, setEditing] = useState<Certificate | "new" | null>(null);
  useEffect(() => {
    let active = true;
    const root = "v1/products/" + productId;
    Promise.all([
      api<{ items: Certificate[]; active_projects?: Options["activeProjects"] }>(root + "/certificates"),
      api<{ engineering: Options["configs"] }>(root + "/configurations"),
      api<{ product: VersionRef; sources: (DefinitionSource & { original_id: string | null })[] }>(root + "/workspace"),
    ]).then(([records, configs, workspace]) => {
      if (active) setOptions({ certificates: records.items, activeProjects: records.active_projects ?? [],
        product: workspace.product, configs: configs.engineering,
        sources: workspace.sources.filter(s => s.original_id && s.status === "active") });
    }).catch(e => { if (active) setError(e instanceof Error ? e.message : "证书读取失败。"); });
    return () => { active = false; };
  }, [api, productId, projectId, attempt]);

  if (error) return <p role="alert">{error} <Button onClick={() => { setError(""); retry(n => n + 1); }}>重试</Button></p>;
  if (!options) return <p role="status">正在读取证书…</p>;
  const configLabel = (r: VersionRef) => {
    const match = options.configs.find(c => c.id === r.id);
    if (!match) return "历史配置";
    return match.revision === r.revision ? match.name : `${match.name}（已更新）`;
  };
  const reportLabel = (r: ExactSourceRef) => {
    const source = options.sources.find(s => s.id === r.id);
    if (!source) return "已归档原件";
    return source.revision === r.revision ? source.title : `${source.title}（资料已更新）`;
  };
  const currentActive = options.activeProjects.some(p => p.id === projectId);
  return <section className="space-y-4" aria-label="市场证书">
    <div className="flex items-center justify-between"><h3>型号市场证书</h3>
      {!editing && currentActive && <Button onClick={() => setEditing("new")}>登记证书</Button>}</div>
    {!options.certificates.length && !editing && <p>本型号尚未登记市场证书。</p>}
    {options.certificates.map(c => <details key={c.id} className="rounded-lg border p-3">
      <summary>{c.market} · {c.scheme} · {c.certificate_number || "申请中"} · {states[c.effective_state]}</summary>
      <p>签发机构　{c.issuing_body}</p><p>有效期　{timeText(c.valid_from)} 至 {timeText(c.valid_until)}</p>
      <p>覆盖型号　{c.model_revision === options.product.revision ? "最新版" : "早期版本（型号已更新）"}</p>
      <p>覆盖配置　{c.configurations.map(configLabel).join("、")}</p>
      <p>检测报告　{c.reports.map(reportLabel).join("、") || "待补"}</p>
      <p className="text-sm text-muted-foreground">{c.revision > 1 ? "已更新 · " : ""}登记于 {timeText(c.recorded_at)}</p>
      {!editing && options.activeProjects.length > 0 && <Button variant="outline" onClick={() => setEditing(c)}>续登证书</Button>}
    </details>)}
    {editing && <CertificateForm key={editing === "new" ? "new" : editing.id} api={api}
      options={options} projectId={projectId} current={editing === "new" ? null : editing}
      close={() => setEditing(null)} saved={onSaved}/>}
  </section>;
}

function CertificateForm({ api, options, projectId, current, close, saved }: {
  api: ProjectApi; options: Options; projectId: string; current: Certificate | null;
  close: () => void; saved: () => void;
}) {
  const [filingProject, setFilingProject] = useState(
    options.activeProjects.some(p => p.id === projectId) ? projectId : ""
  );
  const [draft, update] = useState<Draft>(() => current ? {
    market: current.market, scheme: current.scheme, certificate_number: current.certificate_number,
    issuing_body: current.issuing_body, state: current.state, valid_from: current.valid_from,
    valid_until: current.valid_until, configurations: current.configurations, reports: current.reports,
  } : blank);
  const [pending, setPending] = useState<PreparedCommand | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const edit = (value: Partial<Draft>) => update(d => ({ ...d, ...value }));
  async function preview(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true); setError("");
    try {
      const payload = { ...draft, project_id: filingProject, certificate: current ? { id: current.id, revision: current.revision } : null };
      const reads = draft.reports.map(r => ({ artifact_id: r.id, expected_revision: r.revision }));
      setPending(await previewCommand(api, makeCommand(options.product, "certificate.record", payload, reads), "T1"));
    } catch (e) { setError(e instanceof Error ? e.message : "未能预览证书。"); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!pending || busy) return;
    setBusy(true); setError("");
    try { await submitPrepared(api, pending, "product_certificate"); saved(); }
    catch (e) { setError(e instanceof Error ? e.message : "证书未取得回执。"); }
    finally { setBusy(false); }
  }
  const labels = { market: "市场", scheme: "认证方案", issuing_body: "签发机构", certificate_number: "证书号" };
  return <div className="space-y-3"><form onSubmit={preview}>
    <fieldset disabled={busy || !!pending} className="space-y-4">
      {current && <label>续登项目<select required value={filingProject} onChange={e => setFilingProject(e.target.value)}>
        <option value="" disabled>请选择在办项目</option>
        {options.activeProjects.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select></label>}
      <div className="grid gap-3 sm:grid-cols-2">
        {(Object.keys(labels) as (keyof typeof labels)[]).map(k => <label key={k}>{labels[k]}
          <input required={k !== "certificate_number" || draft.state !== "applied"} maxLength={200}
            readOnly={!!current && (k === "market" || k === "scheme")} value={draft[k] ?? ""}
            onChange={e => edit({ [k]: e.target.value || (k === "certificate_number" ? null : "") })}/>
        </label>)}
        <label>状态<select value={draft.state} onChange={e => edit({ state: e.target.value as State })}>
          {Object.entries(states).map(([v, title]) => <option key={v} value={v}>{title}</option>)}
        </select></label>
        <DateTimeField label="有效期起" optional={draft.state === "applied"} value={draft.valid_from} onChange={v => edit({ valid_from: v })}/>
        <DateTimeField label="有效期至" optional={draft.state === "applied"} value={draft.valid_until} onChange={v => edit({ valid_until: v })}/>
      </div>
      <fieldset><legend>覆盖工程配置</legend>{options.configs.map(c => <label key={c.id} className="block">
        <input type="checkbox" checked={draft.configurations.some(r => r.id === c.id)}
          onChange={e => edit({ configurations: e.target.checked
            ? [...draft.configurations, { id: c.id, revision: c.revision }]
            : draft.configurations.filter(r => r.id !== c.id) })}/> {c.name}{c.created_at ? ` · ${timeText(c.created_at)}` : ""}
      </label>)}</fieldset>
      <EvidenceChoice label="检测报告原件" sources={options.sources} chosen={draft.reports}
        disabled={busy || !!pending} onChange={reports => edit({ reports })}/>
      <div className="flex gap-2"><Button type="submit">预览证书</Button><Button type="button" variant="ghost" onClick={close}>取消</Button></div>
    </fieldset>
  </form>{pending && <NamedCommandReview prepared={pending} busy={busy} onConfirm={confirm} onCancel={() => setPending(null)}>
    <p>办理项目　{options.activeProjects.find(p => p.id === filingProject)?.name}</p>
    <p>{draft.market} · {draft.scheme} · {states[draft.state]} · {draft.issuing_body}</p>
    <p>{draft.certificate_number}　{timeText(draft.valid_from)} 至 {timeText(draft.valid_until)}</p>
  </NamedCommandReview>}{error && <p role="alert">{error}</p>}</div>;
}
