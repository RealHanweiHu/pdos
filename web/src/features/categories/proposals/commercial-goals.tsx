"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { ProposalPatch } from "@/lib/proposal-spec-editor";
import { framing } from "@/lib/proposal-brief";

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** Locale-stable YYYY-MM-DD input with native calendar picker fallback (avoids browser en-US mm/dd/yyyy). */
export function IsoDateInput({ value, onChange, name, required }: { value?: string; onChange?: (value: string) => void; name?: string; required?: boolean }) {
  const [inner, setInner] = useState(value ?? "");
  const current = value !== undefined ? value : inner;
  const picker = useRef<HTMLInputElement>(null);
  const update = (next: string) => {
    if (value === undefined) setInner(next);
    onChange?.(next);
  };
  return <span className="relative flex items-center">
    <input
      type="text"
      name={name}
      required={required}
      inputMode="numeric"
      maxLength={10}
      pattern="\d{4}-\d{2}-\d{2}"
      placeholder="YYYY-MM-DD（如 2026-12-31）"
      title="请使用 YYYY-MM-DD 格式，例如 2026-12-31"
      value={current}
      onChange={event => update(event.target.value)}
      className="w-full pr-8"
    />
    <input
      ref={picker}
      type="date"
      tabIndex={-1}
      aria-hidden="true"
      value={ISO_DATE.test(current) ? current : ""}
      onChange={event => update(event.target.value)}
      className="pointer-events-none absolute right-2 h-0 w-0 opacity-0"
    />
    <button
      type="button"
      aria-label="选择日期"
      title="打开日历选择"
      className="absolute right-2 inline-flex items-center justify-center text-muted-foreground hover:text-foreground"
      onClick={() => {
        const el = picker.current as (HTMLInputElement & { showPicker?: () => void }) | null;
        if (!el) return;
        if (typeof el.showPicker === "function") el.showPicker();
        else el.focus();
      }}
    >
      <svg width="14" height="14" viewBox="0 0 256 256" fill="currentColor" aria-hidden="true"><path d="M208,32H184V24a8,8,0,0,0-16,0v8H88V24a8,8,0,0,0-16,0v8H48A16,16,0,0,0,32,48V208a16,16,0,0,0,16,16H208a16,16,0,0,0,16-16V48A16,16,0,0,0,208,32ZM72,48v8a8,8,0,0,0,16,0V48h80v8a8,8,0,0,0,16,0V48h24V80H48V48ZM208,208H48V96H208V208Z"/></svg>
    </button>
  </span>;
}

const labels = { target_price: "目标售价", net_price: "到手净价", cost: "单件目标成本", tooling: "模具投入", volume: "预计销量" };
type Key = keyof typeof labels;
const keys = Object.keys(labels) as Key[];
/** P256: the two prices read differently for a customer order than for an own-brand product. */
function labelFor(key: Key, kind?: unknown) {
  const words = framing(kind);
  return key === "target_price" ? words.price : key === "net_price" ? words.netPrice : labels[key];
}
const netPriceHint = "每台实际收到的钱：自有品牌扣掉渠道分成和税，客户定制填给客户的不含税报价。毛利和模具回收按它算。";
export const emptyGoals = { currency: "CNY", target_price: "", net_price: "", cost: "", tooling: "", volume: "", launch: "" };
type Draft = typeof emptyGoals;
type Item = { item_id: string; version: number; kind: string; content: Record<string, unknown>; source_refs: unknown[] };

export function goalItems(draft: Draft) {
  const content: Record<string, unknown> = {};
  for (const field of keys) {
    if (!draft[field]) continue;
    if (!/^\d+(\.\d{1,4})?$/.test(draft[field])) throw new Error(`${labels[field]}须为非负数，最多四位小数。`);
    if (field === "volume" && !/^\d+$/.test(draft[field])) throw new Error("预计销量请填写整数。");
    content[field] = { amount: draft[field], ...(field === "volume" ? {} : { currency: draft.currency }) };
  }
  const items = [];
  if (Object.keys(content).length) items.push({ kind: "commercial_target", content });
  if (draft.launch) {
    const trimmed = draft.launch.trim();
    if (!ISO_DATE.test(trimmed)) throw new Error("计划上市日期请使用 YYYY-MM-DD 格式（如 2026-12-31）。");
    items.push({ kind: "section", content: { key: "launch_window", text: trimmed } });
  }
  return items;
}

export function CommercialFields({ draft, change, showLaunch = true, kind }: { draft: Draft; change: (draft: Draft) => void; showLaunch?: boolean; kind?: unknown }) {
  return <fieldset className="grid gap-2 sm:grid-cols-2">
    <legend className="font-medium">商业目标</legend>
    <label>金额币种<select value={draft.currency} onChange={event => change({ ...draft, currency: event.target.value })}>
      {["CNY", "USD", "EUR", "GBP", "JPY", "CAD", "AUD"].map(code => <option key={code}>{code}</option>)}
    </select></label>
    {keys.map(key => <label key={key} title={key === "net_price" ? netPriceHint : undefined}>{labelFor(key, kind)}<input type="number" min="0" step={key === "volume" ? "1" : "0.0001"}
      value={draft[key]} onChange={event => change({ ...draft, [key]: event.target.value })}/></label>)}
    <p className="text-xs text-muted-foreground sm:col-span-2">{labelFor("net_price", kind)}：{netPriceHint}</p>
    {showLaunch && <label>计划上市日期<IsoDateInput value={draft.launch} onChange={next => change({ ...draft, launch: next })}/></label>}
  </fieldset>;
}

export function CommercialSummary({ content, kind }: { content: Record<string, unknown>; kind?: unknown }) {
  return <dl className="grid gap-1 sm:grid-cols-2">{keys.map(key => {
    const value = content[key] as { amount?: string | number | null; currency?: string | null } | undefined;
    return <div key={key}><dt>{labelFor(key, kind)}</dt><dd>{value?.amount == null ? "待填写" : [value.amount, value.currency].filter(v => v != null).join(" ")}</dd></div>;
  })}</dl>;
}

export function AddCommercialGoals({ hasLaunch, save, busy, kind }: { hasLaunch: boolean; save: (ops: ProposalPatch[]) => Promise<boolean>; busy: boolean; kind?: unknown }) {
  const [draft, setDraft] = useState(emptyGoals);
  const [error, setError] = useState("");
  return <details className="panel">
    <summary className="cursor-pointer text-sm font-medium">+ 添加商业目标{hasLaunch ? "" : "与上市日期"}</summary>
    <form className="mt-3 space-y-2" onSubmit={async event => {
      event.preventDefault();
      try {
        setError("");
        const ops = goalItems(draft).map(item => ({ ...item, op: "upsert" as const, source_refs: [] }));
        if (!ops.length) { setError("请至少填写一项目标。"); return; }
        if (await save(ops)) setDraft(emptyGoals);
      } catch (failure) { setError((failure as Error).message); }
    }}><CommercialFields draft={draft} change={setDraft} showLaunch={!hasLaunch} kind={kind}/>
      {error && <p role="alert">{error}</p>}
      <Button size="sm" variant="outline" disabled={busy}>保存商业目标</Button>
    </form>
  </details>;
}

export function EditCommercialGoals({ item, save, kind }: { item: Item; save: (ops: ProposalPatch[]) => Promise<boolean>; kind?: unknown }) {
  const [error, setError] = useState("");
  return <details><summary>修改商业目标</summary><form onSubmit={async event => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const content = { ...item.content };
    for (const key of keys) {
      const amount = fields.get(key);
      const before = content[key] as Record<string, unknown> | undefined;
      if (amount) content[key] = { ...before, amount, ...(key === "volume" ? {} : { currency: fields.get(key + "_currency") }) };
      else content[key] = null;
    }
    if (!await save([{ op: "upsert", item_id: item.item_id, base_version: item.version, kind: item.kind, content, source_refs: item.source_refs }])) setError("请核对保存结果后重试。");
  }}>{keys.map(key => {
    const v = item.content[key] as { amount?: string; currency?: string } | undefined;
    return <div key={key}><label title={key === "net_price" ? netPriceHint : undefined}>{labelFor(key, kind)}<input name={key} type="number" min="0" step={key === "volume" ? "1" : "0.0001"} defaultValue={v?.amount ?? ""}/></label>
      {key !== "volume" && <label>{labelFor(key, kind)}币种<input name={key + "_currency"} maxLength={3} required pattern="[A-Z]{3}" defaultValue={v?.currency ?? "CNY"}/></label>}</div>;
  })}<Button size="sm">保存修改</Button>{error && <p role="alert">{error}</p>}</form></details>;
}
