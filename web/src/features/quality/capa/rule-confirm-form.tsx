"use client";
// Business-flow review 12-16, gap 2: with no verification rule, observation and independent review
// cannot start. A qualified quality professional fixes the rule here, from the current CAPA.
import { useState } from "react";
import { CheckCircle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DateTimeField } from "@/components/ui/date-time-field";
import { SourceLinePicker, useProductSources } from "@/components/ui/source-line-picker";
import type { FactBinding } from "./fact-workflow-contract";
import { blankRuleDraft, ruleConfirmation, type RuleDraft, type RuleSetup } from "./rule-confirm";

type Props = {
  api: <T>(path: string, body?: unknown) => Promise<T>;
  productId: string;
  binding: FactBinding;
  setup: RuleSetup;
  disabled: boolean;
  send: (path: string, body: unknown) => Promise<unknown>;
  onSaved: () => Promise<void>;
};

function failureText(failure: unknown): string {
  if (failure && typeof failure === "object") {
    const detail = (failure as { message?: unknown; detail?: unknown }).message ?? (failure as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) return detail;
  }
  return "没能保存验证规则，请刷新后重试。";
}

export function RuleConfirmForm({ api, productId, binding, setup, disabled, send, onSaved }: Props) {
  const { sources, error: sourceError } = useProductSources(api, productId);
  const [draft, setDraft] = useState<RuleDraft>(() => blankRuleDraft(setup));
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [attempt, setAttempt] = useState<string | null>(null);
  const edit = (patch: Partial<RuleDraft>) => { setDraft(current => ({ ...current, ...patch })); setAttempt(null); setNotice(""); };
  const allowed = setup.authority.authorized && setup.authority.qualified !== false && setup.policy_ready;
  const locked = disabled || busy || !allowed;
  async function submit() {
    if (busy) return;
    setError(""); setNotice("");
    const key = attempt ?? crypto.randomUUID();
    let body: Record<string, unknown>;
    try { body = ruleConfirmation(binding, setup, draft, key, new Date()); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "请检查填写内容。"); return; }
    setAttempt(key); setBusy(true);
    try {
      await send(`v1/products/${productId}/capa-facts/confirm-rule`, body);
      setAttempt(null); setNotice("验证规则已确认。现在可以按它记录观察。");
      await onSaved();
    } catch (failure) { setError(failureText(failure)); }
    finally { setBusy(false); }
  }
  return <section className="panel space-y-3" aria-label="确认验证规则">
    <h3 className="font-semibold">确认验证规则</h3>
    <p className="text-sm">整改完成后，先由有资格的品质人员定下怎么验证：用什么方法、按什么标准判定、观察哪些样件、观察多久。之后才能记录观察；有效与否仍由独立复核人另行判定，确认规则的人不能自己判定有效。</p>
    {!allowed && <p role="status" className="text-sm">{!setup.policy_ready ? "本品类还没有可用的整改验证政策，请品类负责人先在品类设置里确认。" : "你目前没有确认验证规则的品质职责或资格。"}{setup.missing.map(row => <span key={row.code} className="block subtle">{row.detail}</span>)}</p>}
    {sourceError && <p role="alert" className="text-sm">{sourceError}</p>}
    <form className="space-y-3" onSubmit={event => { event.preventDefault(); void submit(); }}>
      <fieldset disabled={locked} className="space-y-3">
        <fieldset className="space-y-1"><legend className="text-sm font-medium">观察对象</legend>
          {setup.targets.length ? setup.targets.map(target => <label key={target.key} className="flex items-center gap-2"><input type="checkbox" checked={draft.targetKeys.includes(target.key)} onChange={event => edit({ targetKeys: event.target.checked ? [...draft.targetKeys, target.key] : draft.targetKeys.filter(row => row !== target.key) })}/>{target.label}</label>)
            : <p className="subtle text-sm">问题里没有可观察的失败样件。</p>}
        </fieldset>
        <SourceLinePicker label="样件识别依据" sources={sources} chosen={draft.identity} onChange={identity => edit({ identity })} disabled={locked} hint="能认出所观察样件的原文行，如样件编号清单。"/>
        <SourceLinePicker label="检验方法" single sources={sources} chosen={draft.method} onChange={method => edit({ method })} disabled={locked}/>
        <SourceLinePicker label="判定标准" single sources={sources} chosen={draft.criterion} onChange={criterion => edit({ criterion })} disabled={locked}/>
        <SourceLinePicker label="抽样方法" single sources={sources} chosen={draft.samplingMethod} onChange={samplingMethod => edit({ samplingMethod })} disabled={locked}/>
        <SourceLinePicker label="验收标准" single sources={sources} chosen={draft.acceptance} onChange={acceptance => edit({ acceptance })} disabled={locked}/>
        <div className="grid gap-3 sm:grid-cols-2">
          <DateTimeField label="观察开始" value={draft.from} onChange={from => edit({ from })}/>
          <DateTimeField label="观察结束" value={draft.until} onChange={until => edit({ until })}/>
        </div>
        <DateTimeField label="规则有效至" value={draft.validUntil} onChange={validUntil => edit({ validUntil })}/>
        <label>至少观察记录数<input type="number" min={setup.minimum_records} step={1} value={draft.minimumRecords} onChange={event => edit({ minimumRecords: event.target.value })}/><span className="subtle text-xs">品类规定不少于 {setup.minimum_records} 条</span></label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={draft.runReview} onChange={event => edit({ runReview: event.target.checked })}/>观察须对应测试运行，并由复核人核对</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={draft.disposition} onChange={event => edit({ disposition: event.target.checked })}/>每条观察须写明处置</label>
        <label>确认说明<textarea required maxLength={2000} value={draft.reason} onChange={event => edit({ reason: event.target.value })}/></label>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        {notice && <p role="status" className="flex items-center gap-2 text-sm"><CheckCircle/>{notice}</p>}
        <Button disabled={locked || !setup.targets.length}>{busy ? "正在确认…" : attempt ? "重新提交" : "本人确认验证规则"}</Button>
      </fieldset>
    </form>
  </section>;
}
