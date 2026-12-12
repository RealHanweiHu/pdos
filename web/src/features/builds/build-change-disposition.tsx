"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { NamedCommandReview } from "@/features/projects/named-command-review";
import { previewCommand, submitPrepared, type PreparedCommand } from "@/lib/named-command";
import { orderRecord, orderSame, type OrderApi, type OrderChange } from "./lib/build-change-orders-view";

const labels = {
  "change.request.withdraw": "撤回变更请求",
  "change.order.void": "作废变更单",
  "change.order.reassess": "退回重评影响",
  "change.verification.retry": "重新发起验证",
  "change.order.renew": "到期或新增复签要求后重新送审",
  "change.order.rescope": "缩小生效范围",
};
type Operation = keyof typeof labels;
type Props = {
  change: OrderChange; product: { id: string; revision: number }; api: OrderApi;
  disabled: boolean; onSaved: () => Promise<void>; onLock: (locked: boolean) => void;
};

function records(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? value.filter(orderRecord) : [];
}

function choices(change: OrderChange) {
  const orders = records(change.request.orders);
  const order = orders.at(-1);
  const recorded = orders.some(row => records(row.effectivity).length > 0);
  const verification = records(order?.verifications).at(-1)?.fact;
  const plan = order?.plan;
  const removed = order?.excluded_units;
  const items = records(orderRecord(plan) ? plan.items : []).flatMap(item => {
    if (typeof item.id !== "string" || !orderRecord(item.selection) || !Array.isArray(item.selection.units)) return [];
    const excluded = orderRecord(removed) ? removed[item.id] : [];
    const facts = records(order?.effectivity).filter(f => f.item_id === item.id);
    const units = item.selection.units.filter((u): u is string =>
      typeof u === "string" && !(Array.isArray(excluded) && excluded.includes(u)) &&
      !facts.some(f => Array.isArray(f.covered_units) && (!f.covered_units.length || f.covered_units.includes(u))));
    return units.length ? [{ id: item.id, label: orderRecord(item.intent) && typeof item.intent.description === "string" && item.intent.description.trim() ? item.intent.description : "计划项", units }] : [];
  });
  const operations: Operation[] = [];
  const renewedAfterAdoption = records(change.request.renewals).some(row => row.had_effectivity === true);
  if (order && ["approved", "review", "implementing", "verifying"].includes(change.status)) operations.push("change.order.renew");
  if (!order && !renewedAfterAdoption && ["draft", "analysis"].includes(change.status)) operations.push("change.request.withdraw");
  if (order && !records(order.implementations).length && !recorded && !renewedAfterAdoption && ["review", "approved", "implementing"].includes(change.status)) operations.push("change.order.void");
  if (order && !recorded && !records(order.implementations).length && !records(order.approvals).length && ["review", "approved"].includes(change.status)) operations.push("change.order.reassess");
  if (change.status === "verifying" && orderRecord(verification) && verification.result === "fail") operations.push("change.verification.retry");
  if (items.length && ["approved", "implementing"].includes(change.status)) operations.push("change.order.rescope");
  return { operations, items };
}

export function BuildChangeDisposition({ change, product, disabled, api, onLock, onSaved }: Props) {
  const { operations, items } = choices(change);
  const [operation, setOperation] = useState<Operation | "">("");
  const [itemId, setItem] = useState("");
  const [units, setUnits] = useState<string[]>([]);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [prepared, setPrepared] = useState<PreparedCommand | null>(null);
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; onLock(false); };
  }, [onLock]);
  const pending = useRef<{ signature: string; id: string } | null>(null);
  const item = items.find(entry => entry.id === itemId);
  const rescope = operation === "change.order.rescope";
  const signed = rescope || operation === "change.order.void";
  if (!operations.length) return null;

  async function save() {
    if (busy || disabled || !operation || !operations.includes(operation) || !reason.trim() || (rescope && !units.length)) return;
    const payload = { change_id: change.change_id, expected_change_revision: change.revision,
      visibility: change.visibility, reason: reason.trim(), ...(rescope ? { item_id: itemId, exclude_units: units } : {}) };
    const signature = JSON.stringify([product, operation, payload]);
    if (pending.current?.signature !== signature) pending.current = { signature, id: crypto.randomUUID() };
    const id = pending.current.id;
    setBusy(true);
    onLock(true);
    setNotice("");
    let keepLocked = !!prepared;
    try {
      const command = {
        product_id: product.id, expected_revision: product.revision, command_id: id,
        idempotency_key: id, operation, payload, source_read_set: [],
      };
      if (signed && !prepared) {
        const preview = await previewCommand(api, command, "T2");
        const { approval_token: token, ...reviewed } = preview.command.payload;
        if (!token || !orderSame(reviewed, payload) || !orderSame(preview.review.material, payload))
          throw new Error("处置范围或理由已变化，请重新核对。");
        if (!active.current) return;
        setPrepared(preview);
        keepLocked = true;
        return;
      }
      const receipt = prepared
        ? await submitPrepared(api, prepared, "change_request")
        : await api<unknown>("v1/commands", command);
      if (!orderRecord(receipt) || receipt.operation !== operation || receipt.product_id !== product.id ||
          receipt.subject_revision !== change.revision + 1 || !orderRecord(receipt.result) ||
          receipt.result.change_id !== change.change_id) throw new Error("未取得本次操作的回执，可再次提交核对。");
      if (!active.current) return;
      keepLocked = false;
      setPrepared(null);
      setNotice("已保存。");
      await onSaved();
    } catch (error) {
      if (active.current) setNotice(error instanceof Error ? error.message : "未取得结果，请核对当前版本后重试。");
    } finally {
      if (active.current) { setBusy(false); onLock(keepLocked); }
    }
  }

  return <fieldset disabled={disabled || busy} className="space-y-3 rounded-lg border border-border p-4">
    <legend className="px-1 font-medium">变更处置</legend>
    <fieldset disabled={!!prepared} className="space-y-3">
    <label className="block">操作<select value={operation} onChange={e => setOperation(e.target.value as Operation)}>
      <option value="">选择操作</option>{operations.map(op => <option key={op} value={op}>{labels[op]}</option>)}
    </select></label>
    {rescope && <><label>计划项<select value={itemId} onChange={e => { setItem(e.target.value); setUnits([]); }}>
      <option value="">选择计划项</option>{items.map(entry => <option key={entry.id} value={entry.id}>{entry.label}</option>)}
    </select></label>{item && <fieldset><legend>移出范围的对象或批次</legend>{item.units.map(unit =>
      <label key={unit} className="flex items-center gap-2"><input type="checkbox" checked={units.includes(unit)}
        onChange={e => setUnits(e.target.checked ? [...units, unit] : units.filter(u => u !== unit))}/>{unit}</label>)}</fieldset>}</>}
    {operation && <><label className="block">处置理由<textarea value={reason} maxLength={2000}
      onChange={e => setReason(e.target.value)}/></label><Button type="button" disabled={!reason.trim() || (rescope && !units.length)}
      onClick={() => void save()}>{signed ? "核对处置" : labels[operation]}</Button></>}
    </fieldset>
    {prepared && operation && <NamedCommandReview prepared={prepared} busy={busy || disabled}
      onCancel={() => { setPrepared(null); setNotice(""); onLock(false); }}
      onConfirm={() => void save()}>
      <p>{labels[operation]} · {String(change.request.title ?? "变更单")}</p>
      {rescope && <p>{item?.label} · {units.join("、")}</p>}
      <p>{reason.trim()}</p>
    </NamedCommandReview>}
    {notice && <p role="status">{notice}</p>}
  </fieldset>;
}
