"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { formatMoment } from "@/lib/format-time";
import { citableCommitments, commitmentRefs, parseShortages, shortageText } from "@/lib/build-kit-view";
import { checkBoard, followUpNames, quantityText, timeText, type CommitmentBoard, type CommitmentView } from "@/lib/supply-commitments";

/** P279 / D974: the owner's named kit confirmation, shown and recorded on the start page. */
export type KitConfirmation = {
  id: string; revision: number; build_revision: number; actor_id: string;
  shortages: { material: string; quantity?: string | null; unit?: string | null; note?: string | null }[];
  commitments: { commitment_id: string; revision: number }[];
  note: string | null; confirmed_at: string | null;
};
export type BuildKit = { current: KitConfirmation | null; current_for_revision: boolean; can_confirm: boolean };

type Props = {
  api: <T>(path: string, body?: unknown) => Promise<T>;
  product: { id: string; revision: number };
  build: { id: string; revision: number };
  kit?: BuildKit;
  onSaved: () => void | Promise<void>;
};

function commitmentText(item: CommitmentView): string {
  const when = item.body.promised_at ? `承诺 ${timeText(item.body.promised_at, item.body.original_timezone)}` : "未给承诺日期";
  return `${item.body.supplier_ref} · ${quantityText(item.body.quantity, item.body.unit)} · ${when}`;
}

function Current({ value, current, buildRevision, known }: { value: KitConfirmation; current: boolean; buildRevision: number; known: Map<string, CommitmentView> }) {
  const stale = value.build_revision !== buildRevision ? "已有的齐套确认属于旧版试制计划，须重新确认" : "原确认人已不再是本轮或项目负责人，须由现负责人重新确认";
  return <div className="space-y-2 text-sm">
    <p>{current ? `已具名确认齐套（第 ${value.revision} 版）` : stale}{value.confirmed_at ? ` · ${formatMoment(value.confirmed_at)}` : ""}</p>
    {value.shortages.length
      ? <ul className="list-disc pl-5">{value.shortages.map((row, index) => <li key={index}>{row.material}{row.quantity ? ` ${row.quantity}` : ""}{row.unit ? ` ${row.unit}` : ""}{row.note ? `（${row.note}）` : ""}</li>)}</ul>
      : <p className="subtle">确认时没有列出缺料。</p>}
    {value.commitments.length > 0 && <div className="text-sm"><p className="subtle">依据 {value.commitments.length} 条供方承诺：</p><ul className="list-disc pl-5">{value.commitments.map(ref => { const item = known.get(ref.commitment_id); return <li key={ref.commitment_id} className="[overflow-wrap:anywhere]">{item ? `${commitmentText(item)}（${item.body.text}）` : "当前读不到的承诺"}{item && item.revision !== ref.revision ? `（确认时为第 ${ref.revision} 版，现为第 ${item.revision} 版）` : ""}</li>; })}</ul></div>}
    {value.note && <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{value.note}</p>}
  </div>;
}

export function BuildKitConfirm({ api, product, build, kit, onSaved }: Props) {
  const current = kit?.current ?? null;
  const [shortages, setShortages] = useState(() => current ? shortageText(current.shortages) : "");
  const [note, setNote] = useState(() => current?.note ?? "");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [board, setBoard] = useState<CommitmentView[] | null>(null);
  const [boardFailed, setBoardFailed] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(() => new Set((current?.commitments ?? []).map(ref => ref.commitment_id)));
  const last = useRef<{ intent: string; command_id: string; idempotency_key: string } | null>(null);
  const citable = citableCommitments(board ?? [], build.id);
  const known = new Map((board ?? []).map(item => [item.commitment_id, item]));

  // D974 walk: re-confirming starts from what is confirmed now, so nothing listed is dropped by
  // accident; the form is re-seeded only when a new confirmation version arrives.
  const seed = current ? `${current.id}:${current.revision}` : "";
  const [seeded, setSeeded] = useState(seed);
  if (seeded !== seed) {
    setSeeded(seed);
    setShortages(current ? shortageText(current.shortages) : "");
    setNote(current?.note ?? "");
    setPicked(new Set((current?.commitments ?? []).map(ref => ref.commitment_id)));
  }

  useEffect(() => {
    let alive = true;
    api<CommitmentBoard>(`v1/products/${product.id}/builds/${build.id}/supply-commitments`)
      .then(value => { checkBoard(value, build.id); if (alive) { setBoard(value.commitments); setBoardFailed(false); } })
      .catch(() => { if (alive) setBoardFailed(true); });
    return () => { alive = false; };
  }, [api, product.id, build.id, build.revision, current?.id, current?.revision]);

  function toggle(id: string) {
    setPicked(previous => { const next = new Set(previous); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (busy) return;
    const payload = {
      build_id: build.id, expected_build_revision: build.revision,
      previous_confirmation_id: current?.id ?? null, expected_previous_revision: current?.revision ?? 0,
      shortages: parseShortages(shortages), commitments: commitmentRefs(picked, citable), note: note.trim() || null,
    };
    const intent = JSON.stringify([product.id, product.revision, payload]);
    if (last.current?.intent !== intent) last.current = { intent, command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID() };
    setBusy(true);
    try {
      const receipt = await api<{ id: string; operation: string }>("v1/commands", {
        command_id: last.current.command_id, idempotency_key: last.current.idempotency_key,
        product_id: product.id, expected_revision: product.revision, operation: "build.kit.confirm",
        source_read_set: [], payload,
      });
      if (!receipt.id || receipt.operation !== "build.kit.confirm") throw new Error("回执尚待核对，请重试。");
      setMessage("齐套确认已保存。");
      await onSaved();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "未取得办理回执，请核对后重试。");
    } finally {
      setBusy(false);
    }
  }

  return <section className="space-y-3 rounded-lg border border-border p-3" aria-label="齐套确认">
    <h4 className="font-semibold">齐套确认</h4>
    <p className="subtle text-sm">试点不在系统里核算库存，开工也不预占物料和设备。开工前由本轮负责人或项目负责人具名确认齐套，列出仍缺的物料；可勾选所依据的供方承诺，承诺的登记与跟进在供应页。</p>
    {current ? <Current value={current} current={!!kit?.current_for_revision} buildRevision={build.revision} known={known}/> : <p className="text-sm">还没有确认齐套，确认后才能开工。</p>}
    {kit?.can_confirm && <form className="space-y-3" onSubmit={submit}>
      <label className="block text-sm">仍缺的物料（每行一项，可写“物料 数量 单位”；不缺可留空）<textarea maxLength={20000} rows={3} value={shortages} disabled={busy} onChange={event => setShortages(event.target.value)}/></label>
      <fieldset className="space-y-1 text-sm" disabled={busy}><legend className="mb-1 text-[13px] font-medium">所依据的供方承诺（选填）</legend>
        {boardFailed ? <p className="subtle">供方承诺暂时读不到；可不勾选直接确认，或稍后刷新。</p>
          : board === null ? <p className="subtle">正在读取本轮供方承诺…</p>
          : citable.length ? citable.map(item => <label key={item.commitment_id} className="flex items-start gap-2 font-normal"><input type="checkbox" className="mt-1" checked={picked.has(item.commitment_id)} onChange={() => toggle(item.commitment_id)}/><span className="[overflow-wrap:anywhere]">{commitmentText(item)}{item.follow_up.status === "check_due" ? ` · ${followUpNames.check_due}` : ""}<small className="subtle block">{item.body.text}</small></span></label>)
          : <p className="subtle">本轮还没有跟进中的供方承诺，可在供应页登记。</p>}
      </fieldset>
      <label className="block text-sm">说明（选填，例如何时到货、缺料怎么补）<textarea maxLength={2000} rows={2} value={note} disabled={busy} onChange={event => setNote(event.target.value)}/></label>
      <Button type="submit" disabled={busy}>{current ? "重新确认齐套" : "具名确认齐套"}</Button>
    </form>}
    {message && <p role="status" className="text-sm">{message}</p>}
  </section>;
}
