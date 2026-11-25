"use client";
// D688 (P149): inline "fill from original or message" entry inside heavy Build forms.
import { useState } from "react";
import { Sparkle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import type { DefinitionSource } from "@/lib/product-view";

type Props = {
  label?: string;
  hint: string;
  sources?: DefinitionSource[];
  placeholder?: string;
  disabled?: boolean;
  onPrefillSource?: (source: DefinitionSource) => string[] | void;
  onPrefillText?: (text: string) => Promise<string[] | void> | string[] | void;
  onAskPai?: (prompt?: string) => void;
  paiPrompt?: (text: string, source?: DefinitionSource) => string;
};

export function BuildSmartPrefill({
  label = "从原件或消息预填",
  hint,
  sources = [],
  placeholder = "贴入供方、产线或实验室发来的原话（包含样件/物料、数量、时间等事实）…",
  disabled = false,
  onPrefillSource,
  onPrefillText,
  onAskPai,
  paiPrompt,
}: Props) {
  const activeSources = sources.filter(item => item.status === "active");
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<"text" | "source">(activeSources.length > 0 && !onPrefillText ? "source" : "text");
  const [selectedId, setSelectedId] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notes, setNotes] = useState<string[]>([]);

  const chosenSource = activeSources.find(item => item.id === selectedId);

  async function applyText() {
    if (!onPrefillText || busy || disabled) return;
    setBusy(true); setError(""); setNotes([]);
    try {
      const result = await onPrefillText(text);
      setNotes(Array.isArray(result) ? result : []);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "预填未完成，请核对原文后手动填写。");
    } finally {
      setBusy(false);
    }
  }

  function applySource() {
    if (!onPrefillSource || !chosenSource || busy || disabled) return;
    setError(""); setNotes([]);
    try {
      const result = onPrefillSource(chosenSource);
      setNotes(Array.isArray(result) ? result : []);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "未能从所选原件提取匹配字段。");
    }
  }

  if (!open) {
    return <div className="flex flex-wrap items-center gap-2">
      <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={() => setOpen(true)}>
        <Sparkle size={14} aria-hidden="true"/>{label}
      </Button>
      {onAskPai && <Button type="button" size="sm" variant="ghost" disabled={disabled} onClick={() => onAskPai(paiPrompt ? paiPrompt("", undefined) : undefined)}>
        交给小Pai多条整理
      </Button>}
    </div>;
  }

  return <section className="space-y-3 rounded-lg border border-border p-3 text-sm" aria-label={label}>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="flex items-center gap-1.5 font-medium"><Sparkle size={15} aria-hidden="true"/>{label}</p>
      <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => { setOpen(false); setError(""); }}>收起</Button>
    </div>
    <p className="subtle text-xs">{hint} 预填只改动下方表单草稿，不自动提交；未给出的数量或时间保持留空。</p>
    {onPrefillText && onPrefillSource && activeSources.length > 0 && (
      <nav className="workspace-view-tabs" aria-label="预填来源方式">
        <button type="button" aria-pressed={mode === "text"} disabled={busy} onClick={() => setMode("text")}>贴入一段消息</button>
        <button type="button" aria-pressed={mode === "source"} disabled={busy} onClick={() => setMode("source")}>选已保存原件（{activeSources.length}）</button>
      </nav>
    )}
    {mode === "source" && onPrefillSource ? (
      <div className="space-y-2">
        <label>已保存的有效原件
          <select value={selectedId} disabled={busy || disabled} onChange={event => setSelectedId(event.target.value)}>
            <option value="">选择一份资料</option>
            {activeSources.map(item => <option key={item.id} value={item.id}>{item.title} · v{item.revision}</option>)}
          </select>
        </label>
        <div className="flex flex-wrap gap-2">
          <Button type="button" size="sm" disabled={busy || disabled || !chosenSource} onClick={applySource}>从所选原件预填此表</Button>
          {onAskPai && <Button type="button" size="sm" variant="outline" disabled={busy || disabled} onClick={() => onAskPai(paiPrompt ? paiPrompt(text, chosenSource) : undefined)}>转交小Pai深度拆解</Button>}
        </div>
      </div>
    ) : (
      <div className="space-y-2">
        <label>贴入消息或纪要片段
          <textarea rows={3} maxLength={8000} value={text} disabled={busy || disabled} placeholder={placeholder} onChange={event => setText(event.target.value)}/>
        </label>
        <div className="flex flex-wrap gap-2">
          {onPrefillText && <Button type="button" size="sm" disabled={busy || disabled || !text.trim()} onClick={() => void applyText()}>{busy ? "正在登记原文并预填…" : "预填到下方表单"}</Button>}
          {onAskPai && <Button type="button" size="sm" variant="outline" disabled={busy || disabled} onClick={() => onAskPai(paiPrompt ? paiPrompt(text, undefined) : text.trim() || undefined)}>交给小Pai拆解（支持多条/文件）</Button>}
        </div>
      </div>
    )}
    {error && <p role="alert" className="text-xs text-destructive [overflow-wrap:anywhere]">{error}</p>}
    {notes.length > 0 && <ul role="status" className="space-y-1 rounded-md border border-border p-2 text-xs">
      {notes.map((note, idx) => <li key={idx}>{note}</li>)}
    </ul>}
  </section>;
}
