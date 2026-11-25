"use client";

/* D713 就地撤回：保存结果旁的“撤回这一项”。
   Only an operation with its own inverse command gets the button, and that command runs with
   its usual preview and one confirmation (T1). Checked 11-24 against the server registry:
   - 项目观察 (scope_note.observation.record) → scope_note.retire, action withdraw: the note is
     marked 不成立 and leaves everyone's 小Pai context; its versions and the reason stay.
   - the rest have no single-item undo. 外部等待/供方承诺 only close or revise (a business
     result, not an undo); task start/submit, sample readiness and 周报 have no inverse; 按运行撤回
     covers a run's own writes, not one confirmed item. Those say so instead of offering a button. */
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { proofClockCurrent } from "@/lib/proof-clock";
import type { CandidatePreview, CandidateReceipt, DomainCommand } from "@/lib/domain-candidate";
import type { WorkspaceTransport } from "@/lib/workspace-api";

export const UNDO_REASON = "保存后本人就地撤回";
const notes: Record<string, string> = {
  "work.external_wait.record": "外部等待登记后不能单条撤回；登记有误，请到项目的外部等待里修改或关闭。",
  "supply.commitment.record": "供方承诺登记后不能单条撤回；登记有误，请到供方承诺里修订或关闭。",
  "work.task.start": "开工已生效，不能单条撤回。",
  "work.task.submit": "已提交评审，不能单条撤回。",
  "build.sample.readiness.record": "样件就绪不能单条撤回；情况变化时重新登记一次。",
  "work.status_update.create": "项目周报保存后不能撤回。",
};

/** The inverse command for this saved item, or null when the operation has none. */
export function undoCommand(operation: string, receipt: CandidateReceipt, categoryId: string, productId: string | null): DomainCommand | null {
  if (operation !== "scope_note.observation.record" || receipt.operation !== operation || receipt.subject_type !== "scope_note"
    || !receipt.subject_id || !Number.isSafeInteger(receipt.subject_revision) || (receipt.subject_revision ?? 0) < 1) return null;
  return {
    command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), category_id: categoryId, product_id: productId,
    operation: "scope_note.retire", expected_revision: 1, source_read_set: [],
    payload: { note: { id: receipt.subject_id, revision: receipt.subject_revision }, action: "withdraw", reason: UNDO_REASON },
  };
}
export const undoNote = (operation: string) => notes[operation] ?? "这一项不能单条撤回。";

const failureText = (failure: unknown) => {
  const message = (failure as Error)?.message;
  return message && !/^(Failed to fetch|Load failed)$/.test(message) ? message : "连接中断，撤回是否完成以刷新后为准；同一请求不会重复办理。";
};

type Props = { api: WorkspaceTransport; categoryId: string; operation: string; receipt: CandidateReceipt; disabled?: boolean; onUndone?: () => void };

export function CandidateUndo({ api, categoryId, operation, receipt, disabled, onUndone }: Props) {
  const [command] = useState(() => undoCommand(operation, receipt, categoryId, receipt.product_id ?? null));
  const [preview, setPreview] = useState<CandidatePreview | null>(null);
  const [done, setDone] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const lock = useRef(false);
  if (!command) return <p className="subtle text-xs" data-candidate-undo="unsupported">{undoNote(operation)}</p>;
  const inverse = command;
  async function attempt(action: () => Promise<void>) {
    if (lock.current || disabled) return;
    lock.current = true; setBusy(true); setError("");
    try { await action(); } catch (failure) { setError(failureText(failure)); } finally { lock.current = false; setBusy(false); }
  }
  const check = () => attempt(async () => {
    setPreview(await previewInverse());
  });
  async function previewInverse() {
    const value = await api<CandidatePreview>("v1/commands/preview", inverse);
    if (value?.command?.command_id !== inverse.command_id || value.command.operation !== inverse.operation || !value.command.payload?.confirmation_token || !value.review)
      throw new Error("撤回预览与这一项不一致，请刷新后再试。");
    return value;
  }
  const confirm = () => attempt(async () => {
    if (!preview) return;
    // An expired undo preview is checked again rather than asking the person to start over.
    const current = proofClockCurrent("T1", preview.expires_at) ? preview : await previewInverse();
    const result = await api<CandidateReceipt>("v1/commands", current.command);
    if (!result?.id || result.operation !== "scope_note.retire") throw new Error("撤回结果尚未核对，请刷新后查看。");
    setDone(true); setPreview(null); onUndone?.();
  });
  if (done) return <p role="status" className="text-sm" data-candidate-undo="done">已撤回这一项：标为不成立，不再带入小Pai 上下文，记录和原因保留。</p>;
  return <div className="space-y-2" data-candidate-undo={preview ? "preview" : "idle"}>
    {!preview && <Button size="sm" variant="ghost" disabled={disabled || busy} onClick={() => void check()}>撤回这一项</Button>}
    {preview && <div className="space-y-2 rounded-md border p-2 text-sm">
      <p>{typeof preview.review.effect === "string" ? preview.review.effect : "撤回这一项，记录和原因保留。"}</p>
      {typeof preview.review.statement === "string" && <blockquote className="break-words border-l-2 pl-2 text-muted-foreground">{preview.review.statement}</blockquote>}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="destructive" disabled={disabled || busy} onClick={() => void confirm()}>确认撤回</Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => setPreview(null)}>先不撤回</Button>
      </div>
    </div>}
    {error && <p role="alert" className="break-words text-sm">{error}</p>}
  </div>;
}
