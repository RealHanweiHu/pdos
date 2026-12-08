"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { qualitySource, qualitySourceKey, validQualitySource, type QualitySource } from "@/lib/build-quality-loop-view";
import { sourceLines, type DefinitionSource } from "@/lib/product-view";

/**
 * D850 M-4: the one way to cite an original — pick a document, then click the line. The
 * reference the server checks (document version, line number and the line's SHA-256) is
 * built here; the person never types a line number, an id or a digest.
 */
export const sourceLineNumber = (ref: QualitySource) => Number(ref.position.split(";")[0].slice(5));
export function sourceLineText(ref: QualitySource, sources: DefinitionSource[]): string | null {
  const row = sources.find(source => source.id === ref.id && source.revision === ref.revision);
  return row ? sourceLines(row.content)[sourceLineNumber(ref) - 1] ?? null : null;
}

/** A cited line as a reader sees it: document, line and the words on it. */
export function SourceQuote({ reference, sources }: { reference: unknown; sources: DefinitionSource[] }) {
  if (!validQualitySource(reference)) return <p className="text-xs text-muted-foreground">系统记录</p>;
  const row = sources.find(source => source.id === reference.id && source.revision === reference.revision), text = sourceLineText(reference, sources);
  return <blockquote className="min-w-0 space-y-0.5 border-l-2 border-primary pl-3 text-sm [overflow-wrap:anywhere]">
    <p className="text-xs text-muted-foreground">{row?.title ?? "资料（当前读不到）"} · 第 {sourceLineNumber(reference)} 行</p>
    <p className="whitespace-pre-wrap">{text ?? (row ? "这一行已不存在" : "资料不可读，请刷新。")}</p>
  </blockquote>;
}

/** The product's readable originals, for a picker on a page that does not read them already. */
export function useProductSources(api: <T>(path: string, body?: unknown) => Promise<T>, productId: string) {
  const [state, setState] = useState<{ sources: DefinitionSource[]; error: string; loading: boolean }>({ sources: [], error: "", loading: true });
  useEffect(() => {
    let live = true;
    api<{ sources?: unknown }>(`v1/products/${productId}/workspace`).then(value => {
      if (!live) return;
      const rows = Array.isArray(value?.sources) ? value.sources.filter((row): row is DefinitionSource => !!row && typeof row === "object" && typeof (row as DefinitionSource).id === "string" && typeof (row as DefinitionSource).content === "string") : null;
      setState(rows ? { sources: rows, error: "", loading: false } : { sources: [], error: "没能读取资料，暂不能引用原文。", loading: false });
    }, () => { if (live) setState({ sources: [], error: "没能读取资料，暂不能引用原文。", loading: false }); });
    return () => { live = false; };
  }, [api, productId]);
  return state;
}

const SHOWN = 300;

/**
 * The bottom half of a picker, without state: a document select and its lines to click.
 * `current` marks the line in use. A page that keeps the open document itself (and is tested by
 * reading its own element tree) calls this directly; others use SourceLineChooser.
 */
export function sourceLineList({ sources, openId, filter, onOpen, onFilter, current, onChoose, label = "资料", disabled = false, busy = false }: {
  sources: DefinitionSource[]; openId: string; filter: string; onOpen: (source: DefinitionSource | null) => void; onFilter: (text: string) => void;
  current?: { id: string; line: number } | null; onChoose: (source: DefinitionSource, line: number) => void; label?: string; disabled?: boolean; busy?: boolean;
}) {
  const active = sources.filter(row => row.status === "active"), selected = active.find(row => row.id === openId);
  const lines = selected ? sourceLines(selected.content).map((text, index) => ({ line: index + 1, text })).filter(row => row.text.trim() && (!filter.trim() || row.text.includes(filter.trim()))) : [];
  if (!active.length) return <p className="text-xs text-muted-foreground">这里还没有可引用的资料，先在资料页登记原件。</p>;
  return <div className="min-w-0 space-y-2">
    <div className="grid gap-2 sm:grid-cols-2">
      <label className="grid gap-1 text-sm">{label}<select disabled={disabled} value={openId} onChange={event => onOpen(active.find(row => row.id === event.target.value) ?? null)}><option value="">选择资料</option>{active.map(row => <option key={row.id} value={row.id}>{row.title}</option>)}</select></label>
      {selected && <label className="grid gap-1 text-sm">查找<input value={filter} placeholder="输入原文里的字" onChange={event => onFilter(event.target.value)}/></label>}
    </div>
    {selected && <ol className="max-h-64 overflow-y-auto rounded-md border border-border text-sm" aria-label={`${selected.title} 的内容`}>
      {lines.slice(0, SHOWN).map(row => { const on = current?.id === selected.id && current.line === row.line; return <li key={row.line}><button type="button" disabled={disabled || busy} aria-pressed={on} className={`grid w-full grid-cols-[3em_minmax(0,1fr)] gap-2 px-2 py-1 text-left hover:bg-muted disabled:opacity-60 ${on ? "bg-muted font-medium" : ""}`} onClick={() => onChoose(selected, row.line)}><span className="text-xs tabular-nums text-muted-foreground">{row.line}</span><span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{row.text}</span></button></li>; })}
      {!lines.length && <li className="px-2 py-1 text-xs text-muted-foreground">没有匹配的行。</li>}
      {lines.length > SHOWN && <li className="px-2 py-1 text-xs text-muted-foreground">还有 {lines.length - SHOWN} 行，请用查找缩小范围。</li>}
    </ol>}
  </div>;
}
/** The first line with words on it, for a page that chooses a line as soon as a document opens. */
export const firstSourceLine = (source: DefinitionSource) => sourceLines(source.content).findIndex(text => text.trim()) + 1;

export function SourceLineChooser({ sources, onChoose, busy = false }: { sources: DefinitionSource[]; onChoose: (source: DefinitionSource, line: number) => void; busy?: boolean }) {
  const [openId, setOpenId] = useState(""), [filter, setFilter] = useState("");
  return sourceLineList({ sources, openId, filter, busy, onChoose, onFilter: setFilter, onOpen: row => { setOpenId(row?.id ?? ""); setFilter(""); } });
}

export function SourceLinePicker({ label, sources, chosen, onChange, disabled = false, single = false, hint, empty = "还没有选择原文。" }: {
  label: string;
  sources: DefinitionSource[];
  chosen: QualitySource[];
  onChange: (next: QualitySource[]) => void;
  disabled?: boolean;
  /** One line only (a receipt, a contract): picking another replaces it. */
  single?: boolean;
  hint?: string;
  empty?: string;
}) {
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const alive = useRef(true), pick = useRef(0);
  const invalidate = useCallback(() => { pick.current++; }, []);
  useEffect(() => { alive.current = true; return () => { alive.current = false; invalidate(); }; }, [invalidate]);
  async function choose(source: DefinitionSource, line: number) {
    if (disabled || busy) return;
    const attempt = ++pick.current; setBusy(true); setError("");
    try {
      const ref = await qualitySource(source, line);
      if (!alive.current || attempt !== pick.current) return;
      onChange(single ? [ref] : chosen.some(row => qualitySourceKey(row) === qualitySourceKey(ref)) ? chosen : [...chosen, ref]);
    } catch (failure) { if (alive.current && attempt === pick.current) setError(failure instanceof Error ? failure.message : "请选择有内容的一整行。"); }
    finally { if (alive.current && attempt === pick.current) setBusy(false); }
  }
  return <fieldset className="min-w-0 space-y-2" disabled={disabled}>
    <legend className="text-sm font-medium">{label}</legend>
    {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    {chosen.length ? <ul className="space-y-2">{chosen.map(ref => <li key={qualitySourceKey(ref)} className="flex items-start gap-2"><div className="min-w-0 grow"><SourceQuote reference={ref} sources={sources}/></div><Button type="button" variant="ghost" size="icon-xs" aria-label="移除这一行" title="移除" onClick={() => onChange(chosen.filter(row => qualitySourceKey(row) !== qualitySourceKey(ref)))}><X/></Button></li>)}</ul>
      : <p className="text-xs text-muted-foreground">{empty}</p>}
    <details className="rounded-md border border-border p-2" open={!chosen.length || undefined}>
      <summary className="cursor-pointer text-sm">{chosen.length && !single ? "再选一行" : single && chosen.length ? "换一行" : "选择原文"}</summary>
      <div className="mt-2 space-y-2">
        <SourceLineChooser sources={sources} busy={busy} onChoose={(source, line) => void choose(source, line)}/>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      </div>
    </details>
  </fieldset>;
}

export type SourcedText = { text: string; sources: QualitySource[] };
/** Rows of “a sentence and the original lines it rests on”: limits, risk controls and the like. */
export function SourcedTextList({ label, rows, onChange, sources, disabled = false, placeholder, required = false }: {
  label: string; rows: SourcedText[]; onChange: (next: SourcedText[]) => void; sources: DefinitionSource[]; disabled?: boolean; placeholder?: string; required?: boolean;
}) {
  const shown = rows.length ? rows : required ? [{ text: "", sources: [] }] : [];
  const set = (index: number, row: SourcedText) => onChange(shown.map((value, at) => at === index ? row : value));
  return <fieldset className="min-w-0 space-y-2" disabled={disabled}>
    <legend className="text-sm font-medium">{label}{!required && <span className="text-xs text-muted-foreground">（选填）</span>}</legend>
    {shown.map((row, index) => <div key={index} className="space-y-2 rounded-md border border-border p-2">
      <div className="flex items-start gap-2"><textarea className="min-w-0 grow" rows={2} value={row.text} placeholder={placeholder} aria-label={`${label} ${index + 1}`} onChange={event => set(index, { ...row, text: event.target.value })}/>
        {(!required || shown.length > 1) && <Button type="button" variant="ghost" size="icon-xs" aria-label={`删除${label} ${index + 1}`} title="删除" onClick={() => onChange(shown.filter((_, at) => at !== index))}><X/></Button>}</div>
      <SourceLinePicker label="依据的原文" sources={sources} chosen={row.sources} onChange={next => set(index, { ...row, sources: next })} empty="每一条都要引用至少一行原文。"/>
    </div>)}
    <Button type="button" size="sm" variant="outline" onClick={() => onChange([...shown, { text: "", sources: [] }])}>添加{label}</Button>
  </fieldset>;
}
