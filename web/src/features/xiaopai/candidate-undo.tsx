"use client";

/* D713 就地撤回：保存结果旁的“撤回这一项”。
   Only an operation with its own inverse command gets the button, and that command runs with
   its usual preview and one confirmation (T1). Checked 11-24 against the server registry:
   - 项目观察 (scope_note.observation.record) and 团队备忘 (scope_note.save, P250 / D816: also the
     one undo after 小Pai saved it on the person's own instruction) → scope_note.retire, action
     withdraw: the note is marked 不成立 and leaves everyone's 小Pai context; its versions and the
     reason stay.
   - 本人承接 / 开工 (work.task.accept / work.task.start, P250 / D816) → work.task.revise, action
     step_back: the assignee's own latest step is taken back and the task returns exactly to the
     step before it. Only while that step is still the task's newest version; it reads the
     project's current product revision first, since work commands carry it.
   - 项目问题/风险 (work.issue.record, P292: also the one undo after 小Pai recorded it on the
     person's own instruction) → work.issue.withdraw: the reporter takes back an issue nobody
     has followed up; it leaves the issue list and every count, the entry and reason stay.
   - the rest have no single-item undo. 外部等待/供方承诺 only close or revise (a business
     result, not an undo); task start/submit, sample readiness and 周报 have no inverse; 按运行撤回
     covers a run's own writes, not one confirmed item. Those say so instead of offering a button. */
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { CandidateReceipt, DomainCommand } from "@/lib/domain-candidate";
import type { WorkspaceTransport } from "@/lib/workspace-api";

export const UNDO_REASON = "保存后本人就地撤回";
const notes: Record<string, string> = {
  "work.external_wait.record": "外部等待登记后不能单条撤回；登记有误，请到项目的外部等待里修改或关闭。",
  "supply.commitment.record": "供方承诺登记后不能单条撤回；登记有误，请到供方承诺里修订或关闭。",
  "work.task.submit": "已提交评审，不能单条撤回。",
  "build.sample.readiness.record": "样件就绪不能单条撤回；情况变化时重新登记一次。",
  "work.status_update.create": "项目周报保存后不能撤回。",
  "research.snapshot.register": "公开网页快照是不可变的公开引用，登记后不能单条撤回；整次撤回运行时保留快照。",
};

const UNDOABLE = new Set(["scope_note.observation.record", "scope_note.save"]);

const ISSUE = "work.issue.record";

/** P292: the reporter's withdrawal of an issue they just recorded, or null when it is not one. */
export function issueUndoCommand(operation: string, receipt: CandidateReceipt, categoryId: string): DomainCommand | null {
  const projectId = receipt.result?.project_id;
  if (operation !== ISSUE || receipt.operation !== operation || receipt.subject_type !== "project_issue" || !receipt.subject_id
    || !receipt.product_id || typeof projectId !== "string" || receipt.subject_revision !== 1) return null;
  return {
    command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), category_id: categoryId, product_id: receipt.product_id,
    operation: "work.issue.withdraw", expected_revision: 1, source_read_set: [],
    payload: { project_id: projectId, issue: { id: receipt.subject_id, revision: 1 }, reason: UNDO_REASON },
  };
}

/** The inverse command for this saved item, or null when the operation has none. */
export function undoCommand(operation: string, receipt: CandidateReceipt, categoryId: string, productId: string | null): DomainCommand | null {
  if (!UNDOABLE.has(operation) || receipt.operation !== operation || receipt.subject_type !== "scope_note"
    || !receipt.subject_id || !Number.isSafeInteger(receipt.subject_revision) || (receipt.subject_revision ?? 0) < 1) return null;
  return {
    command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), category_id: categoryId, product_id: productId,
    operation: "scope_note.retire", expected_revision: 1, source_read_set: [],
    payload: { note: { id: receipt.subject_id, revision: receipt.subject_revision }, action: "withdraw", reason: UNDO_REASON },
  };
}
const TASK_STEPS = new Set(["work.task.accept", "work.task.start"]);
type TaskView = { product_revision?: unknown; tasks?: { id?: unknown; revision?: unknown }[] };

/** The step-back command for the person's own task accept/start, or null when it is not one. */
export function taskUndoCommand(operation: string, receipt: CandidateReceipt, categoryId: string, productRevision: number): DomainCommand | null {
  const taskId = receipt.result?.task_id, projectId = receipt.result?.project_id, revision = receipt.subject_revision;
  if (!TASK_STEPS.has(operation) || receipt.operation !== operation || receipt.subject_type !== "work_task" || !receipt.product_id
    || typeof taskId !== "string" || typeof projectId !== "string" || !Number.isSafeInteger(revision) || (revision ?? 0) < 2
    || !Number.isSafeInteger(productRevision) || productRevision < 1) return null;
  return {
    command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), category_id: categoryId, product_id: receipt.product_id,
    operation: "work.task.revise", expected_revision: productRevision, source_read_set: [],
    payload: { project_id: projectId, task: { id: taskId, revision }, action: "step_back", reason: UNDO_REASON },
  };
}

async function taskUndo(api: WorkspaceTransport, operation: string, receipt: CandidateReceipt, categoryId: string): Promise<DomainCommand> {
  const projectId = String(receipt.result?.project_id ?? "");
  const view = await api<TaskView>(`v1/categories/${categoryId}/products/${receipt.product_id}/project-work?project_id=${encodeURIComponent(projectId)}`);
  const current = view?.tasks?.find(task => task.id === receipt.result?.task_id);
  if (!current || current.revision !== receipt.subject_revision) throw new Error("这项任务之后已有新的办理，不能再撤回这一步；请到任务上调整。");
  const command = taskUndoCommand(operation, receipt, categoryId, Number(view?.product_revision));
  if (!command) throw new Error("任务资料未完整取得，请刷新后再试。");
  return command;
}

export const undoNote = (operation: string) => notes[operation] ?? "这一项不能单条撤回。";

/** D850: the 能否撤回 line of a confirmation, answered before anything is saved. */
export function undoAnswer(operation: string): string {
  if (UNDOABLE.has(operation)) return "可以。保存后旁边有“撤回这一项”，撤回后标为不成立，记录保留。";
  if (TASK_STEPS.has(operation)) return "可以。保存后可撤回这一步，任务回到办理之前；之后有了新的办理就不能再撤回。";
  if (operation === ISSUE) return "可以。登记后旁边有“撤回这一项”，有人跟进之前都可以撤回，撤回后不计入问题数，记录保留。";
  return undoNote(operation);
}

const failureText = (failure: unknown) => {
  const message = (failure as Error)?.message;
  return message && !/^(Failed to fetch|Load failed)$/.test(message) ? message : "连接中断，撤回是否完成以刷新后为准；同一请求不会重复办理。";
};

type Props = { api: WorkspaceTransport; categoryId: string; operation: string; receipt: CandidateReceipt; disabled?: boolean; onUndone?: () => void };

export function CandidateUndo({ api, categoryId, operation, receipt, disabled, onUndone }: Props) {
  const [command] = useState(() => undoCommand(operation, receipt, categoryId, receipt.product_id ?? null) ?? issueUndoCommand(operation, receipt, categoryId));
  const issue = command?.operation === "work.issue.withdraw";
  const taskStep = TASK_STEPS.has(operation) && receipt.operation === operation && receipt.subject_type === "work_task";
  const [done, setDone] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const lock = useRef(false);
  if (!command && !taskStep) return <p className="subtle text-xs" data-candidate-undo="unsupported">{undoNote(operation)}</p>;
  const undoNow = async () => {
    if (lock.current || disabled) return;
    lock.current = true; setBusy(true); setError("");
    try {
      // P241: one-click direct undo without redundant preview step.
      const inverse = command ?? await taskUndo(api, operation, receipt, categoryId);
      const result = await api<CandidateReceipt>("v1/commands", inverse);
      if (!result?.id || result.operation !== inverse.operation) throw new Error("撤回结果尚未核对，请刷新后查看。");
      setDone(true); onUndone?.();
    } catch (failure) { setError(failureText(failure)); } finally { lock.current = false; setBusy(false); }
  };
  if (done) return <p role="status" className="text-sm" data-candidate-undo="done">{taskStep ? "已撤回这一步：任务回到办理之前的状态，记录和原因保留。" : issue ? "已撤回这一项：从问题列表和问题数里去掉，登记和原因保留。" : "已撤回这一项：标为不成立，不再带入小Pai 上下文，记录和原因保留。"}</p>;
  return <div className="space-y-2" data-candidate-undo="idle">
    <Button size="sm" variant="ghost" disabled={disabled || busy} onClick={() => void undoNow()}>{busy ? "正在撤回…" : "撤回这一项"}</Button>
    {error && <p role="alert" className="break-words text-sm">{error}</p>}
  </div>;
}
