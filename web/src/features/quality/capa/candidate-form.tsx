"use client";

import { useId, useLayoutEffect, useRef, useState } from "react";
import { ClipboardText, LockKey } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import {
  candidateFormBasisKey, candidateLinkKey, candidateMappingKey, candidatePayload, candidateSourceKey,
  validCandidateMaterials, validCandidateScope,
  type CandidateFormPayload, type CandidateFormScope, type CandidateFormSelection, type CandidateMaterials,
} from "./candidate-form-contract";

export type CandidateFormProps = {
  scope: CandidateFormScope | null;
  materials?: CandidateMaterials;
  /** The host alone checks capability, current evaluation, privacy, pending and UNKNOWN state. */
  disabled?: boolean;
  busy?: boolean;
  disabledReason?: string;
  allowProductVisibility?: boolean;
  /** Current editable draft only. Never clear a prepared command/pending recovery on null. */
  onChange: (payload: CandidateFormPayload | null) => void;
  onSubmit: (payload: CandidateFormPayload) => void;
};
const emptyMaterials: CandidateMaterials = { links: [], mappings: [], sources: [] };
const wrap = "min-w-0 [overflow-wrap:anywhere]";
const inputClass = "min-h-11 w-full min-w-0 rounded-lg border bg-background px-3 py-2 text-sm";
const emptySelection: CandidateFormSelection = { links: [], mappings: [], sources: [], reason: "", visibility: "private" };
const toggled = (keys: readonly string[], key: string): string[] =>
  keys.includes(key) ? keys.filter(value => value !== key) : [...keys, key];

/** No transport, new command/key, preview, confirmation or qualification inference. */
export function CandidateForm({ scope, materials = emptyMaterials, disabled = true, busy = false,
  disabledReason, allowProductVisibility = false, onChange, onSubmit }: CandidateFormProps) {
  const scopeValid = validCandidateScope(scope);
  const materialsValid = scopeValid && validCandidateMaterials(scope, materials);
  const basis = scopeValid && materialsValid ? candidateFormBasisKey(scope, materials) : null;
  // Commit the event gate before invalidating the editable parent draft. A
  // discarded render does not mutate the committed scope or unlock old events.
  const unlocked = disabled === false && busy !== true;
  const live = useRef<{ basis: string | null; unlocked: boolean }>({ basis: null, unlocked: false });
  const notified = useRef<string | null | undefined>(undefined);
  useLayoutEffect(() => {
    live.current = { basis, unlocked };
    if (notified.current !== basis) { notified.current = basis; onChange(null); }
    return () => { live.current = { basis: null, unlocked: false }; };
  }, [basis, unlocked, onChange]);
  const change = (payload: CandidateFormPayload | null) => {
    if (basis !== null && live.current.basis === basis && live.current.unlocked) onChange(payload);
  };
  const submit = (payload: CandidateFormPayload) => {
    if (basis !== null && live.current.basis === basis && live.current.unlocked) onSubmit(payload);
  };

  if (!scopeValid) return <section className={`panel space-y-3 ${wrap}`} aria-label="复验材料">
    <h3 className="text-base font-semibold">复验材料</h3>
    <p className="text-sm">问题或整改资料暂不可用，请刷新。</p>
  </section>;
  if (!materialsValid) return <section className={`panel space-y-3 ${wrap}`} aria-label="复验材料">
    <h3 className="text-base font-semibold">复验材料</h3>
    <p role="alert" className="text-sm">可选项加载不完整，请刷新重试。</p>
  </section>;
  // Complete scope/material bytes key the local form. A new Current or choice
  // never silently inherits an old reason/selection. Parent commands remain untouched.
  return <CandidateFields key={basis} scope={scope} materials={materials} disabled={disabled}
    busy={busy} disabledReason={disabledReason} allowProductVisibility={allowProductVisibility}
    onChange={change} onSubmit={submit} />;
}

function CandidateFields({ scope, materials, disabled = true, busy = false, disabledReason,
  allowProductVisibility = false, onChange, onSubmit }: Omit<CandidateFormProps, "scope" | "materials"> & {
    scope: CandidateFormScope; materials: CandidateMaterials;
  }) {
  const id = useId();
  const [selection, setSelection] = useState<CandidateFormSelection>(emptySelection);
  const locked = disabled !== false || busy === true;
  const payload = candidatePayload(scope, materials, selection, allowProductVisibility);
  const sharingAllowed = allowProductVisibility === true && scope.visibility === "category" &&
    materials.links.filter(choice => selection.links.includes(candidateLinkKey(choice.ref))).every(choice => choice.visibility === "category") &&
    materials.mappings.filter(choice => selection.mappings.includes(candidateMappingKey(choice.mapping))).every(choice => choice.visibility === "category") &&
    materials.sources.filter(choice => selection.sources.includes(candidateSourceKey(choice.reference))).every(choice => choice.visibility === "category");
  function change(next: CandidateFormSelection) {
    if (locked) return;
    setSelection(next);
    onChange(candidatePayload(scope, materials, next, allowProductVisibility));
  }

  return <section className={`panel space-y-4 ${wrap}`} aria-label="复验材料" aria-busy={busy}>
    <div className="space-y-1">
      <h3 className="flex items-center gap-2 text-base font-semibold"><ClipboardText aria-hidden className="size-5 shrink-0" />复验材料</h3>
      <p className="subtle">把原失败和复验结果对应起来。保存不代表措施有效，也不会关闭问题。</p>
    </div>
    <div className={`rounded-lg border p-3 text-sm space-y-1 ${wrap}`}>
      <p>{scope.issue_label || "问题"} · 第 {scope.current_issue.revision} 版</p>
      <p>{scope.capa_label || "整改"}</p>
      {scope.origin_issue && <p>原失败记录第 {scope.origin_issue.revision} 版</p>}
    </div>
    {locked && <p role="status" className="flex items-start gap-2 rounded-lg border p-3 text-sm">
      <LockKey aria-hidden className="mt-0.5 size-4 shrink-0" />
      <span>{disabledReason || (busy ? "正在处理，暂不能修改。" : "暂不能填写。")}</span>
    </p>}
    <fieldset disabled={locked} className={`space-y-4 ${wrap}`}>
      <legend className="text-sm font-medium">选择材料</legend>
      <fieldset className={`space-y-2 ${wrap}`}>
        <legend className="mb-2 text-sm font-medium">整改（最多 20 条）</legend>
        {!materials.links.length && <p className="subtle">没有可选的整改。</p>}
        {materials.links.map(choice => {
          const key = candidateLinkKey(choice.ref);
          const selected = selection.links.includes(key);
          return <label key={key} className={`flex items-start gap-3 rounded-lg border p-3 text-sm ${wrap}`}>
            <input type="checkbox" className="mt-1 size-4 shrink-0 accent-primary" checked={selected}

              onChange={() => change({ ...selection, links: toggled(selection.links, key) })} />
            <span className={wrap}><span className="font-medium">{choice.label || "未命名整改"} · 第 1 版</span>
              <span className="mt-1 block text-muted-foreground">{choice.detail || "无说明"}</span></span>
          </label>;
        })}
      </fieldset>
      <fieldset className={`space-y-2 ${wrap}`}>
        <legend className="mb-2 text-sm font-medium">原失败与复验对应（最多 10000 项）</legend>
        {!materials.mappings.length && <p className="subtle">没有可选的复验对应。</p>}
        {materials.mappings.map(choice => {
          const key = candidateMappingKey(choice.mapping);
          const selected = selection.mappings.includes(key);
          return <div key={key} className={`rounded-lg border p-3 text-sm space-y-2 ${wrap}`}>
            <label className="flex items-start gap-3">
              <input type="checkbox" className="mt-1 size-4 shrink-0 accent-primary" checked={selected}

                onChange={() => change({ ...selection, mappings: toggled(selection.mappings, key) })} />
              <span className={`font-medium ${wrap}`}>{choice.label || "未命名对应"}</span>
            </label>
            <dl className="grid min-w-0 grid-cols-1 gap-1 sm:grid-cols-2">
              <div className={wrap}><dt className="text-muted-foreground">实测值</dt><dd>{choice.original_value ?? "未知"}</dd></div>
              <div className={wrap}><dt className="text-muted-foreground">工况</dt><dd>{choice.conditions ?? "未知"}</dd></div>
              <div className={wrap}><dt className="text-muted-foreground">时间</dt><dd className="font-mono">{choice.occurred_at ?? "未知"}</dd></div>
              <div className={wrap}><dt className="text-muted-foreground">时区</dt><dd>{choice.original_timezone ?? "未知"}</dd></div>
            </dl>
            <p className="subtle">测试第 {choice.mapping.run.revision} 版 · 样件第 {choice.mapping.sample_revision} 版 · 实际配置第 {choice.mapping.actual_configuration_revision} 版</p>
            {choice.detail && <p>{choice.detail}</p>}
            <details className="text-xs text-muted-foreground"><summary className="cursor-pointer py-2">编号与来源</summary>
              <p className={wrap}>原失败：{choice.mapping.failure_id}</p>
              <p className={wrap}>测试记录：{choice.mapping.run.id} · 样件：{choice.mapping.sample_id} · 测试项：{choice.mapping.item_id}</p>
              <p className={wrap}>实际配置：{choice.mapping.actual_configuration_id}</p>
              <p className={wrap}>测量：{choice.mapping.measurement_id ?? "未知"} · 计算结果：{choice.mapping.projection_id ?? "未知"}</p>
              {!choice.mapping.applicability_sources.length && <p>没有适用性来源。</p>}
              {choice.mapping.applicability_sources.map(ref => <p key={candidateSourceKey(ref)} className={`whitespace-pre-wrap ${wrap}`}>
                来源 {ref.artifact_id} · 第 {ref.expected_revision} 版 · 第 {ref.line} 行：{ref.quote}
              </p>)}
            </details>
          </div>;
        })}
      </fieldset>
      <fieldset className={`space-y-2 ${wrap}`}>
        <legend className="mb-2 text-sm font-medium">引用原文（最多 20 条）</legend>
        {!materials.sources.length && <p className="subtle">没有可选的原文。</p>}
        {materials.sources.map(choice => {
          const ref = choice.reference;
          const key = candidateSourceKey(ref);
          const selected = selection.sources.includes(key);
          return <label key={key} className={`flex items-start gap-3 rounded-lg border p-3 text-sm ${wrap}`}>
            <input type="checkbox" className="mt-1 size-4 shrink-0 accent-primary" checked={selected}

              onChange={() => change({ ...selection, sources: toggled(selection.sources, key) })} />
            <span className={wrap}><span className="font-medium">{choice.title || "未命名文件"} · 第 {ref.expected_revision} 版 · 第 {ref.line} 行</span>
              <span className={`mt-2 block whitespace-pre-wrap text-muted-foreground ${wrap}`}>{ref.quote}</span></span>
          </label>;
        })}
      </fieldset>
      <div className="space-y-2"><label htmlFor={`${id}-reason`} className="block text-sm font-medium">原因</label>
        <textarea id={`${id}-reason`} rows={3} className={inputClass} value={selection.reason}
          onChange={event => change({ ...selection, reason: event.target.value })} />
        <p className="subtle">1 至 2000 字。</p>
      </div>
      <div className="space-y-2"><label htmlFor={`${id}-visibility`} className="block text-sm font-medium">可见范围</label>
        <select id={`${id}-visibility`} className={inputClass} value={selection.visibility}
          onChange={event => change({ ...selection, visibility: event.target.value === "category" ? "category" : "private" })}>
          <option value="private">仅本人</option><option value="category" disabled={!sharingAllowed}>品类成员</option>
        </select>
        {selection.visibility === "category" && !sharingAllowed && <p role="alert" className="text-sm">所选材料不能共享，请改为仅本人。</p>}
      </div>
      <Button type="button" className="min-h-11 h-auto max-w-full whitespace-normal px-3 py-2 text-left [overflow-wrap:anywhere]"
        disabled={locked || payload === null} onClick={() => { if (!locked && payload) onSubmit(payload); }}>
        下一步
      </Button>
    </fieldset>
  </section>;
}
