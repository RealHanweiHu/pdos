"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import type { ProposalPatch } from "@/lib/proposal-spec-editor";

const labels = { target_price: "目标售价", cost: "单件目标成本", tooling: "模具投入", volume: "预计销量" };
type Key = keyof typeof labels;
const keys = Object.keys(labels) as Key[];
export const emptyGoals = { currency: "CNY", target_price: "", cost: "", tooling: "", volume: "", launch: "" };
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
  if (draft.launch) items.push({ kind: "section", content: { key: "launch_window", text: draft.launch } });
  return items;
}

export function CommercialFields({ draft, change, showLaunch = true }: { draft: Draft; change: (draft: Draft) => void; showLaunch?: boolean }) {
  return <fieldset className="grid gap-2 sm:grid-cols-2">
    <legend className="font-medium">商业目标</legend>
    <label>金额币种<select value={draft.currency} onChange={event => change({ ...draft, currency: event.target.value })}>
      {["CNY", "USD", "EUR", "GBP", "JPY", "CAD", "AUD"].map(code => <option key={code}>{code}</option>)}
    </select></label>
    {keys.map(key => <label key={key}>{labels[key]}<input type="number" min="0" step={key === "volume" ? "1" : "0.0001"}
      value={draft[key]} onChange={event => change({ ...draft, [key]: event.target.value })}/></label>)}
    {showLaunch && <label>计划上市日期<input type="date" value={draft.launch} onChange={event => change({ ...draft, launch: event.target.value })}/></label>}
  </fieldset>;
}

export function CommercialSummary({ content }: { content: Record<string, unknown> }) {
  return <dl className="grid gap-1 sm:grid-cols-2">{keys.map(key => {
    const value = content[key] as { amount?: string | number | null; currency?: string | null } | undefined;
    return <div key={key}><dt>{labels[key]}</dt><dd>{value?.amount == null ? "待填写" : [value.amount, value.currency].filter(v => v != null).join(" ")}</dd></div>;
  })}</dl>;
}

export function AddCommercialGoals({ hasLaunch, save, busy }: { hasLaunch: boolean; save: (ops: ProposalPatch[]) => Promise<boolean>; busy: boolean }) {
  const [draft, setDraft] = useState(emptyGoals);
  const [error, setError] = useState("");
  return <form className="panel space-y-2" onSubmit={async event => {
    event.preventDefault();
    try {
      setError("");
      const ops = goalItems(draft).map(item => ({ ...item, op: "upsert" as const, source_refs: [] }));
      if (!ops.length) { setError("请至少填写一项目标。"); return; }
      if (await save(ops)) setDraft(emptyGoals);
    } catch (failure) { setError((failure as Error).message); }
  }}><CommercialFields draft={draft} change={setDraft} showLaunch={!hasLaunch}/>
    {error && <p role="alert">{error}</p>}
    <Button size="sm" disabled={busy}>保存商业目标</Button>
  </form>;
}

export function EditCommercialGoals({ item, save }: { item: Item; save: (ops: ProposalPatch[]) => Promise<boolean> }) {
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
    return <div key={key}><label>{labels[key]}<input name={key} type="number" min="0" step={key === "volume" ? "1" : "0.0001"} defaultValue={v?.amount ?? ""}/></label>
      {key !== "volume" && <label>{labels[key]}币种<input name={key + "_currency"} maxLength={3} required pattern="[A-Z]{3}" defaultValue={v?.currency ?? "CNY"}/></label>}</div>;
  })}<Button size="sm">保存修改</Button>{error && <p role="alert">{error}</p>}</form></details>;
}
