"use client";

import { Button } from "@/components/ui/button";
import { SourceLinePicker, sourceLineText, useProductSources } from "@/components/ui/source-line-picker";
import { mpRecord } from "@/features/manufacturing/preparation/manufacturing-preparation-contract";
import { handoffContractOf, type HandoffContract } from "@/lib/external-handoffs";
import { formGaps, Gaps, qualitySources } from "./release-package-form";

type Api = <T>(path: string, body?: unknown) => Promise<T>;
const kindNames: Record<string, string> = { definition: "产品定义", engineering_configuration: "工程配置", process_revision: "制造工艺", part: "零件", bom_revision: "BOM 版本", artifact: "文件", work_instruction: "作业指导书", control_plan: "控制计划" };
const text = (value: unknown) => typeof value === "string" ? value : "";

/**
 * D850 M-4: a handoff authorised or a receipt recorded field by field. Number mappings and the
 * file list are not typed: they come from the handoff contract line cited among the sources,
 * which is also what the server compares them with.
 */
export function ExternalHandoffFields({ api, productId, authorizing, draft, onChange, disabled = false }: {
  api: Api; productId: string; authorizing: boolean; draft: Record<string, unknown>; onChange: (next: Record<string, unknown>) => void; disabled?: boolean;
}) {
  const { sources, error, loading } = useProductSources(api, productId);
  const set = (patch: Record<string, unknown>) => onChange({ ...draft, ...patch });
  if (loading) return <p role="status" className="text-sm">正在读取可引用的资料…</p>;
  if (!authorizing) {
    const chosen = mpRecord(draft.source) ? qualitySources([draft.source]) : [];
    return <fieldset className="min-w-0 space-y-4" disabled={disabled}>
      {error && <p role="alert">{error}</p>}
      <SourceLinePicker single label="回执原文" sources={sources} chosen={chosen} onChange={next => set({ source: next[0] ?? null })} hint="选外部系统回执里的那一行；发出方由系统核对。" empty="还没有选择回执。"/>
      <label className="grid gap-1 text-sm">说明<textarea rows={3} value={text(draft.reason)} placeholder="例如：ERP 已接收，编号对上" onChange={event => set({ reason: event.target.value })}/></label>
      <Gaps items={formGaps([[chosen.length > 0, "回执原文"], [!!text(draft.reason).trim(), "说明"]])}/>
    </fieldset>;
  }
  const chosen = qualitySources(draft.sources);
  const contract = chosen.map(ref => handoffContractOf(sourceLineText(ref, sources))).find((value): value is HandoffContract => value !== null) ?? null;
  const destination = mpRecord(draft.destination) ? draft.destination : {};
  const mappings = Array.isArray(draft.mappings) ? draft.mappings.filter(mpRecord) : [], files = Array.isArray(draft.manifest) ? draft.manifest.filter(mpRecord) : [];
  const applied = !!contract && JSON.stringify([contract.destination, contract.mappings, contract.files]) === JSON.stringify([destination, mappings, files]);
  return <fieldset className="min-w-0 space-y-4" disabled={disabled}>
    {error && <p role="alert">{error}</p>}
    <SourceLinePicker label="依据" sources={sources} chosen={chosen} onChange={next => set({ sources: next })} hint="已带入发布包的依据。再引用移交合同那一行，编号映射和文件清单就按合同填。" empty="还没有依据。"/>
    {contract ? <section className="space-y-2 rounded-md border border-border p-3 text-sm" aria-label="移交合同">
      <p className="font-medium">已引用移交合同：{`${contract.destination.system} · ${contract.destination.recipient_id}`}，编号映射 {contract.mappings.length} 条，文件 {contract.files.length} 个</p>
      {applied ? <p className="text-xs text-muted-foreground">收件方、编号映射和文件清单已按合同填写。</p> : <Button type="button" size="sm" variant="outline" onClick={() => set({ destination: contract.destination, mappings: contract.mappings, manifest: contract.files })}>按合同填写</Button>}
    </section> : <p className="text-xs text-muted-foreground">没有引用移交合同时，系统会标出“映射和文件清单不完整”，不能授权。</p>}
    <div className="grid gap-3 sm:grid-cols-3">
      <label className="grid gap-1 text-sm">外部系统<input value={text(destination.system)} onChange={event => set({ destination: { system: event.target.value, recipient_id: text(destination.recipient_id) } })}/></label>
      <label className="grid gap-1 text-sm">收件方<input value={text(destination.recipient_id)} onChange={event => set({ destination: { system: text(destination.system), recipient_id: event.target.value } })}/></label>
      <label className="grid gap-1 text-sm">外部编号<input value={text(draft.external_id)} placeholder="对方系统里的单号" onChange={event => set({ external_id: event.target.value })}/></label>
    </div>
    {mappings.length > 0 && <table className="w-full text-left text-sm"><caption className="text-left font-medium">编号映射</caption><thead><tr><th scope="col">对象</th><th scope="col">外部编号</th><th scope="col">外部版本</th></tr></thead><tbody>{mappings.map((row, index) => <tr key={index}><td>{kindNames[String(mpRecord(row.ref) ? row.ref.kind : "")] ?? "其他对象"}</td><td>{text(row.external_number)}</td><td>{text(row.external_version)}</td></tr>)}</tbody></table>}
    {files.length > 0 && <table className="w-full text-left text-sm"><caption className="text-left font-medium">文件清单</caption><thead><tr><th scope="col">文件</th><th scope="col">外部编号</th><th scope="col">外部版本</th></tr></thead><tbody>{files.map((row, index) => <tr key={index}><td>{text(row.logical_name)}</td><td>{text(row.external_number)}</td><td>{text(row.external_version)}</td></tr>)}</tbody></table>}
    <label className="grid gap-1 text-sm">谁能看<select value={draft.visibility === "category" ? "category" : "private"} onChange={event => set({ visibility: event.target.value })}><option value="private">仅本人</option><option value="category">品类授权成员</option></select></label>
    <label className="grid gap-1 text-sm">授权理由<textarea rows={3} value={text(draft.reason)} onChange={event => set({ reason: event.target.value })}/></label>
    <Gaps items={formGaps([[!!draft.engineering_decision && !!draft.manufacturing_decision, "工程和制造两项决定"], [!!text(destination.system).trim() && !!text(destination.recipient_id).trim(), "外部系统和收件方"], [!!text(draft.external_id).trim(), "外部编号"], [chosen.length > 0, "依据原文"], [!!text(draft.reason).trim(), "授权理由"]])}/>
  </fieldset>;
}
