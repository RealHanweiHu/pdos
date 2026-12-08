"use client";

import { DateTimeField } from "@/components/ui/date-time-field";
import { SourceLinePicker, SourcedTextList, useProductSources } from "@/components/ui/source-line-picker";
import { formGaps, Gaps, qualitySources, sourcedRows } from "./release-package-form";

type Api = <T>(path: string, body?: unknown) => Promise<T>;

/**
 * D850 M-4: an exception decided or withdrawn field by field. The release package, its scope and
 * the checks are chosen above; here go the discipline, limits, risk controls, expiry, the
 * original lines it rests on and the reason. The draft stays the payload the server checks.
 */
export function ReleaseExceptionFields({ api, productId, deciding, draft, onChange, disabled = false }: {
  api: Api; productId: string; deciding: boolean; draft: Record<string, unknown>; onChange: (next: Record<string, unknown>) => void; disabled?: boolean;
}) {
  const { sources, error, loading } = useProductSources(api, productId);
  const set = (patch: Record<string, unknown>) => onChange({ ...draft, ...patch });
  if (loading) return <p role="status" className="text-sm">正在读取可引用的资料…</p>;
  return <fieldset className="min-w-0 space-y-4" disabled={disabled}>
    {error && <p role="alert">{error}</p>}
    {deciding && <>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1 text-sm">专业<select value={draft.discipline === "manufacturing" ? "manufacturing" : "engineering"} onChange={event => set({ discipline: event.target.value })}><option value="engineering">工程</option><option value="manufacturing">制造</option></select></label>
        <label className="grid gap-1 text-sm">用途<input value={typeof draft.purpose === "string" ? draft.purpose : ""} onChange={event => set({ purpose: event.target.value })}/></label>
      </div>
      <SourcedTextList label="限制" required rows={sourcedRows(draft.limits)} sources={sources} placeholder="这次例外只在什么条件下成立" onChange={rows => set({ limits: rows })}/>
      <SourcedTextList label="风险控制" required rows={sourcedRows(draft.risk_controls)} sources={sources} placeholder="用什么办法盯住这个风险" onChange={rows => set({ risk_controls: rows })}/>
      <DateTimeField label="例外期限" optional emptyText="不设期限" value={typeof draft.expiry === "string" ? draft.expiry : null} onChange={value => set({ expiry: value })}/>
    </>}
    <SourceLinePicker label={deciding ? "签署依据" : "撤回依据"} sources={sources} chosen={qualitySources(draft.sources)} onChange={next => set({ sources: next })} hint="至少引用一行原文。" empty="还没有依据。"/>
    <label className="grid gap-1 text-sm">{deciding ? "签署理由" : "撤回理由"}<textarea rows={3} value={typeof draft.reason === "string" ? draft.reason : ""} onChange={event => set({ reason: event.target.value })}/></label>
    <Gaps items={formGaps(deciding ? [
      [typeof draft.purpose === "string" && !!draft.purpose.trim(), "用途"], [Array.isArray(draft.check_keys) && draft.check_keys.length > 0, "针对的检查项"],
      [sourcedRows(draft.limits).length > 0 && sourcedRows(draft.limits).every(row => row.text.trim() && row.sources.length), "限制的内容和原文"],
      [sourcedRows(draft.risk_controls).length > 0 && sourcedRows(draft.risk_controls).every(row => row.text.trim() && row.sources.length), "风险控制的内容和原文"],
      [qualitySources(draft.sources).length > 0, "依据原文"], [typeof draft.reason === "string" && !!draft.reason.trim(), "理由"],
    ] : [[qualitySources(draft.sources).length > 0, "依据原文"], [typeof draft.reason === "string" && !!draft.reason.trim(), "理由"]])}/>
  </fieldset>;
}
