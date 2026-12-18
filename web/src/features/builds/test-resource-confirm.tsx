"use client";
// The scheduled executor confirms the lab for one accepted request (business-flow review 12-16,
// gap 1). The server decides qualification, equipment conflicts and calibration validity; this
// form only collects what the executor states and the exact source lines it rests on.
import { useState } from "react";
import { CheckCircle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DateTimeField } from "@/components/ui/date-time-field";
import { SourceLinePicker } from "@/components/ui/source-line-picker";
import type { DefinitionSource } from "@/lib/product-view";
import { viewerTimeZone } from "@/lib/format-time";
import { launchError, type LaunchApi } from "@/features/builds/lib/build-launch-view";
import { blankResourceDraft, resourceConfirmation, resourceDecision, type ResourceDraft } from "@/features/builds/lib/test-resource-confirm";

type Props = {
  api: LaunchApi;
  productId: string;
  request: { request_id: string; revision: number };
  sources: DefinitionSource[];
  disabled: boolean;
  hasResources: boolean;
  onConfirmed: () => void | Promise<void>;
};

export function TestResourceConfirm({ api, productId, request, sources, disabled, hasResources, onConfirmed }: Props) {
  const [draft, setDraft] = useState<ResourceDraft>(() => blankResourceDraft(viewerTimeZone() ?? "Asia/Shanghai"));
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), [notice, setNotice] = useState("");
  // Retrying the same content keeps the same request key and run id, so a lost reply is not a second confirmation.
  const [attempt, setAttempt] = useState<{ key: string; runId: string } | null>(null);
  const edit = (patch: Partial<ResourceDraft>) => { setDraft(current => ({ ...current, ...patch })); setAttempt(null); setNotice(""); };
  async function submit() {
    if (busy) return;
    setError(""); setNotice("");
    const ids = attempt ?? { key: crypto.randomUUID(), runId: crypto.randomUUID() };
    let body: Record<string, unknown>;
    try { body = resourceConfirmation(request, draft, sources, ids.runId, ids.key, new Date()); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "请检查填写内容。"); return; }
    setAttempt(ids); setBusy(true);
    try {
      await api(`v1/products/${productId}/verification-launch/confirm-resources`, body);
      setDraft(blankResourceDraft(draft.zone)); setAttempt(null);
      setNotice("测试资源已确认，可在上方“测试资源”里选它新建测试计划。");
      await onConfirmed();
    } catch (failure) {
      setError(launchError(failure, false).message);
    } finally { setBusy(false); }
  }
  const locked = disabled || busy;
  return <details className="rounded-lg border border-border p-3" open={!hasResources}>
    <summary className="cursor-pointer font-medium">确认本次测试资源</summary>
    <form className="mt-3 space-y-3" onSubmit={event => { event.preventDefault(); void submit(); }}>
      <p className="subtle text-sm">由本次实际执行测试的人确认，须有本项目开测资质；设备时段冲突或校准失效时会被拒绝。每次确认对应一个新的测试运行，不会改动已有运行。</p>
      <fieldset disabled={locked} className="space-y-3">
        <label>设备编号<input required maxLength={100} value={draft.equipmentTag} onChange={event => edit({ equipmentTag: event.target.value })} placeholder="如 台架 TB-03"/></label>
        <div className="grid gap-3 sm:grid-cols-2">
          <DateTimeField label="开始时间" value={draft.start} zone={draft.zone} onChange={(start, zone) => edit({ start, zone })}/>
          <DateTimeField label="结束时间" value={draft.finish} zone={draft.zone} onChange={(finish, zone) => edit({ finish, zone })}/>
        </div>
        <SourceLinePicker label="设备验收或台账依据" single sources={sources} chosen={draft.equipment} onChange={equipment => edit({ equipment })} disabled={locked}/>
        <SourceLinePicker label="校准证书依据" single sources={sources} chosen={draft.calibration} onChange={calibration => edit({ calibration })} disabled={locked}/>
        <label>环境<textarea required maxLength={2000} value={draft.environment} onChange={event => edit({ environment: event.target.value })} placeholder="如 恒温 23±2℃，湿度 45–55%"/></label>
        <label>测试条件<textarea required maxLength={2000} value={draft.conditions} onChange={event => edit({ conditions: event.target.value })}/></label>
        <label>确认说明<textarea required maxLength={2000} value={draft.reason} onChange={event => edit({ reason: event.target.value })}/></label>
        <label className="flex items-start gap-2"><input type="checkbox" checked={draft.agreed} onChange={event => edit({ agreed: event.target.checked })}/><span>{resourceDecision}</span></label>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        {notice && <p role="status" className="flex items-center gap-2 text-sm"><CheckCircle/>{notice}</p>}
        <Button disabled={locked || !draft.agreed}>{busy ? "正在确认…" : attempt ? "重新提交" : "本人确认测试资源"}</Button>
      </fieldset>
    </form>
  </details>;
}
