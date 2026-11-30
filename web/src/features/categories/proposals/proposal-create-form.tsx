"use client";

import { CommercialFields, emptyGoals, goalItems } from "./commercial-goals";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { categoryTransport } from "@/lib/category-transport";
import type { WorkspaceTransport } from "@/lib/workspace-api";

// D53 (AT-45, F06): proposals can be created by hand, so the work goes on when 小Pai is unavailable.
type EntryKind = "new_product" | "customer_request";
const entryKinds: Record<EntryKind, string> = { new_product: "新品", customer_request: "客户需求" };
type Command = {
  command_id: string; idempotency_key: string; operation: "proposal.create"; product_id: null;
  expected_revision: number; source_read_set: []; payload: Record<string, unknown>; category_id: string;
};
type Preview = { command: Command; confirmation_token: string; expires_at: string | null };
type Receipt = { id: string; category_id: string; operation: string; subject_type: string; subject_id: string };
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

function sealedCommand(command: Command | null, categoryId: string): command is Command {
  return !!command && command.category_id === categoryId && command.operation === "proposal.create"
    && command.product_id === null && uuid.test(command.command_id) && uuid.test(command.idempotency_key)
    && Number.isSafeInteger(command.expected_revision) && command.expected_revision > 0
    && Array.isArray(command.source_read_set) && command.source_read_set.length === 0
    && typeof command.payload?.confirmation_token === "string" && !!command.payload.confirmation_token;
}

export function ProposalCreateForm({ categoryId, principalId, api, onCreated }: {
  categoryId: string; principalId: string; api: WorkspaceTransport; onCreated: (proposalId: string) => void;
}) {
  const storageKey = `pdos:proposal-create:v1:${principalId}:${categoryId}`;
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState<EntryKind>("new_product");
  const [goals, setGoals] = useState(emptyGoals);
  const [brief, setBrief] = useState("");
  const [pending, setPending] = useState<Command | null>(null);
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    void Promise.resolve().then(() => {
      if (!alive.current) return;
      try {
        const saved = sessionStorage.getItem(storageKey);
        if (saved !== null) {
          const command = JSON.parse(saved) as Command | null;
          if (!sealedCommand(command, categoryId)) throw new Error();
          setPending(command);
        }
        setReady(true);
      } catch { setError("上一次创建的暂存记录读不出来，请先到提案列表看看是否已经建好。"); }
    });
    return () => { alive.current = false; };
  }, [storageKey, categoryId]);
  const scoped = categoryTransport(categoryId, api);

  /**
   * PM6: one click. The person typed this form themselves and the draft is private to them, so there is
   * nothing to review on a second screen; the server still checks the request and issues its token first.
   */
  async function submit() {
    if (!ready || pending || lock.current || !title.trim()) return;
    lock.current = true; setBusy(true); setError("");
    let sealed: Command;
    try {
      const category = (await api<{ id: string; revision: number }[]>("v1/categories")).find(item => item.id === categoryId);
      if (!category || !Number.isInteger(category.revision)) throw new Error("当前品类不可见或版本未知，请刷新后重试。");
      const items = goalItems(goals);
      const command: Command = {
        command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), operation: "proposal.create",
        category_id: categoryId, product_id: null, expected_revision: category.revision, source_read_set: [],
        payload: { title: title.trim(), entry_kind: kind, brief: brief.trim(), ...(items.length ? { groups: { items } } : {}) },
      };
      const result = await scoped<Preview>("v1/commands/preview", command);
      if (!sealedCommand(result.command, categoryId) || result.command.command_id !== command.command_id
        || result.command.idempotency_key !== command.idempotency_key) {
        throw new Error("服务器没有确认这次创建，提案尚未创建，请重试。");
      }
      sealed = result.command;
    } catch (failure) {
      lock.current = false;
      if (alive.current) { setError(failure instanceof Error ? failure.message : "暂时无法创建，请重试。"); setBusy(false); }
      return;
    }
    lock.current = false;
    if (alive.current) await commit(sealed, false);
  }

  /** Sends the checked request; `kept` is true when it was already saved for a retry. */
  async function commit(command: Command, kept: boolean) {
    if (!ready || lock.current) return;
    if (!kept) {
      try { sessionStorage.setItem(storageKey, JSON.stringify(command)); }
      catch { setError("浏览器无法暂存这次创建，提案尚未创建。"); setBusy(false); return; }
      setPending(command);
    }
    lock.current = true; setBusy(true); setError("");
    try {
      const receipt = await scoped<Receipt>("v1/commands", command);
      if (!uuid.test(receipt.id) || receipt.category_id !== categoryId || receipt.operation !== command.operation
        || receipt.subject_type !== "proposal" || !uuid.test(receipt.subject_id)) {
        throw new Error("没能确认是否创建成功，请再试一次。");
      }
      sessionStorage.removeItem(storageKey);
      if (alive.current) setPending(null);
      if (alive.current) onCreated(receipt.subject_id);
    } catch (failure) {
      if (!alive.current) return;
      const failed = failure as Error & { status?: number };
      // A transport failure or missing session cannot disprove a previous commit.
      if ([400, 409, 422].includes(failed.status ?? 0)) {
        try { sessionStorage.removeItem(storageKey); setPending(null); }
        catch { /* Preserve the request when its recovery record cannot be cleared. */ }
      }
      setError(failed.message || "没能确认是否创建成功，请再试一次。");
    } finally { lock.current = false; if (alive.current) setBusy(false); }
  }

  return <section className="space-y-4" aria-label="手动创建提案">
    <h3 className="font-semibold">手动创建</h3>
    {!pending && <fieldset disabled={!ready || busy} className="space-y-3">
      <legend className="sr-only">提案基本信息</legend>
      <label className="block text-sm">提案标题<input required maxLength={200} value={title} onChange={event => setTitle(event.target.value)} /></label>
      <label className="block text-sm">来源<select value={kind} onChange={event => setKind(event.target.value as EntryKind)}>
        {(Object.keys(entryKinds) as EntryKind[]).map(value => <option key={value} value={value}>{entryKinds[value]}</option>)}
      </select></label>
      <p className="text-xs text-muted-foreground">派生提案需要先固定父型号，请从该型号的派生入口发起。</p>
      <label className="block text-sm">简述（可选）<textarea rows={3} maxLength={4000} value={brief} onChange={event => setBrief(event.target.value)} /></label>
      <CommercialFields draft={goals} change={setGoals}/>
    </fieldset>}
    {error && <p role="alert" className="break-words text-sm text-destructive">{error}</p>}
    {pending ? <div className="space-y-3">
      <p role="status" className="text-sm">{busy ? "正在创建…" : "没能确认是否创建成功。再试一次不会重复创建。"}</p>
      {!busy && <Button type="button" onClick={() => void commit(pending, true)}>再试一次</Button>}
    </div> : <div className="space-y-2">
      <Button type="button" disabled={!ready || busy || !title.trim()} onClick={() => void submit()}>{busy ? "正在创建…" : "创建提案"}</Button>
      <p className="text-sm text-muted-foreground">新提案默认只有你自己可见。方案、规格与来源可在提案页继续补充，也可以之后让小Pai 补全。</p>
    </div>}
  </section>;
}
