"use client";

import { useState } from "react";
import { ClipboardText } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { capaDraftTextPayload, capaTextDraft, capaTextEditable, type CapaTextDraft } from "@/features/builds/lib/capa-draft-text-view";
import type { QualityIssue } from "@/lib/build-quality-loop-view";

type Props = {
  issue: QualityIssue; disabled: boolean; names: Map<string, string>;
  onSave: (draft: CapaTextDraft, element: HTMLElement) => void;
};

export function CapaDraftTextRevision({ issue, disabled, names, onSave }: Props) {
  const [draft, setDraft] = useState(() => capaTextDraft(issue));
  if (!draft) return <p className="subtle">没能读取完整的 CAPA，暂不能修改。请刷新。</p>;
  const editable = !disabled && capaTextEditable(issue);
  let changed = false;
  try { capaDraftTextPayload(issue, draft); changed = true; } catch { /* Incomplete drafts remain editable; no submission. */ }
  return <details className="space-y-4">
    <summary className="cursor-pointer font-medium">修改 CAPA 措施内容</summary>
    <p className="subtle">只改措施内容，保存为问题的新版本；类型、责任人、假设和复核要求不变。</p>
    {!editable && <p className="subtle">当前不能修改：问题已有根因结论、完成记录或关联，或你没有权限。</p>}
    <fieldset disabled={!editable} className="space-y-3">
      <legend className="subtle mb-2">CAPA · 问题 v{draft.revision}</legend>
      {draft.actions.map((action, index) => <div key={action.id} className="space-y-2 rounded-lg border border-border p-3">
        <p className="subtle">措施 {index + 1} · {draft.fixedCapa.actions[index].kind === "corrective" ? "纠正" : "预防"} · {names.get(draft.fixedCapa.actions[index].executor_id) ?? "原责任人"}</p>
        <label className="block space-y-2 text-sm"><span>措施 {index + 1} 内容</span>
          <textarea maxLength={2000} value={action.text} onChange={event => {
            if (!editable) return;
            setDraft({ ...draft, actions: draft.actions.map((row, i) => i === index ? { ...row, text: event.target.value } : row) });
          }}/>
        </label>
      </div>)}
    </fieldset>
    <div className="space-y-3 rounded-lg border border-border p-3">
      <p className="font-medium text-sm">假设与复核要求（不变）</p>
      {draft.fixedCapa.hypotheses.map((hypothesis, index) => <p key={index} className="whitespace-pre-wrap text-sm">假设 {index + 1}：{String(hypothesis.text)}</p>)}
      <dl className="space-y-2 text-sm">
        <div><dt className="subtle">验证方法</dt><dd className="whitespace-pre-wrap">{draft.fixedCapa.requirement.method}</dd></div>
        <div><dt className="subtle">验收要求</dt><dd className="whitespace-pre-wrap">{draft.fixedCapa.requirement.acceptance}</dd></div>
        <div><dt className="subtle">观察截止</dt><dd>{draft.fixedCapa.requirement.observation_until}</dd></div>
      </dl>
    </div>
    <Button disabled={!editable || !changed} onClick={event => { if (editable && changed) onSave(draft, event.currentTarget); }}><ClipboardText/>保存修改</Button>
  </details>;
}
