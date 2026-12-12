"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { SourceRead } from "@/lib/project-plan-view";

type Props = {
  api: <T>(path: string, body?: unknown) => Promise<T>;
  product: { id: string; revision: number };
  operation: "build.end" | "build.deviation.accept" | "test.run.void";
  label: string;
  payload: Record<string, unknown>;
  reads?: SourceRead[];
  onSaved: () => void | Promise<void>;
};

export function LifecycleDecision({ api, product, operation, label, payload, reads = [], onSaved }: Props) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const last = useRef<{ intent: string; command_id: string; idempotency_key: string } | null>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (busy || !reason.trim()) return;
    const value = { ...payload, reason: reason.trim() };
    const intent = JSON.stringify([product.id, product.revision, operation, value, reads]);
    if (last.current?.intent !== intent) {
      last.current = { intent, command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID() };
    }
    setBusy(true);
    try {
      const receipt = await api<{ id: string; operation: string }>("v1/commands", {
        command_id: last.current.command_id, idempotency_key: last.current.idempotency_key,
        product_id: product.id, expected_revision: product.revision, operation,
        source_read_set: reads, payload: value,
      });
      if (!receipt.id || receipt.operation !== operation) throw new Error("回执尚待核对，请重试。");
      setMessage("已保存，回执 " + receipt.id);
      await onSaved();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "未取得办理回执，请核对后重试。");
    } finally {
      setBusy(false);
    }
  }

  return <details className="rounded-lg border border-border p-3">
    <summary className="cursor-pointer font-medium">{label}</summary>
    <form className="mt-3 space-y-3" onSubmit={submit}>
      <label>办理理由<textarea required maxLength={2000} value={reason}
        disabled={busy} onChange={event => setReason(event.target.value)}/></label>
      <Button type="submit" disabled={busy || !reason.trim()}>确认{label}</Button>
      {message && <p role="status" className="text-sm">{message}</p>}
    </form>
  </details>;
}
