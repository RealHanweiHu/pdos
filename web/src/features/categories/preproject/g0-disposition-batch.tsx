"use client";

import type { ReactNode } from "react";

/* P251 / D819: G0 leftovers arrive prefilled by the server (a task, the question's owner or
   the project owner, its own date or two weeks out). The reviewer confirms them as one batch
   and opens the list only to change a row. */

type Disposition = { subject_type: string; subject_id: string; title: string };
export type TargetPriceChoice = {
  item_id: string;
  target_price: { amount?: number | string | null; currency?: string | null; basis?: string | null; includes_tax?: boolean | null };
};

const basisNames: Record<string, string> = { retail: "零售价", promo: "促销价", unknown: "口径未注明" };

export function targetPriceLabel(price: TargetPriceChoice["target_price"]) {
  const amount = price.amount == null ? "金额未填" : `${price.amount}${price.currency ? ` ${price.currency}` : ""}`;
  const tax = price.includes_tax == null ? "" : price.includes_tax ? " · 含税" : " · 不含税";
  return `${amount} · ${basisNames[String(price.basis ?? "unknown")] ?? "口径未注明"}${tax}`;
}

export function dispositionSummary(count: number) {
  return `立项遗留 ${count} 项，已按默认预填：项目任务、负责人、期限。确认决定即一并登记，只改需要改的。`;
}

export function DispositionBatch<T extends Disposition>({ items, children }: { items: T[]; children: (item: T) => ReactNode }) {
  if (!items.length) return null;
  return <details className="rounded-md border p-3">
    <summary className="cursor-pointer text-sm">{dispositionSummary(items.length)}</summary>
    <div className="mt-3 space-y-2">{items.map(item => children(item))}</div>
  </details>;
}

export function TargetPricePicker({ choices, value, onChange }: { choices: TargetPriceChoice[]; value: string; onChange: (value: string) => void }) {
  if (choices.length < 2) return null;
  return <label className="block text-sm">目标价口径（立项书里有 {choices.length} 个不同的目标价，选定一个记入决定）
    <select required value={value} onChange={event => onChange(event.target.value)}>
      <option value="">选择目标价</option>
      {choices.map(choice => <option key={choice.item_id} value={choice.item_id}>{targetPriceLabel(choice.target_price)}</option>)}
    </select>
  </label>;
}
