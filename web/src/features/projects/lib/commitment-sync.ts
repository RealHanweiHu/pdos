/* D671：验收人同时是承诺接收人时，验收通过后一键同步确认承诺履行。
   The two stay separate domain facts: the task review is saved first with its own receipt, then
   each matching commitment gets its own `work.commitment.review` (inputs → preview → save) with
   its own receipt, exactly as the 承诺履行 panel would save it. Nothing is merged on the server;
   a commitment that cannot be confirmed is reported and left open for the panel. */
import type { ProjectWorkApi, WorkCheck, WorkCommitment, WorkScope, WorkSource, WorkTask } from "@/lib/project-work";
import { canReviewFulfillment, fulfillmentDraft, newFulfillmentCommand, readFulfillment, runFulfillmentRequest, type FulfillmentReceipt } from "./commitment-fulfillment";

export type ReviewForSync = { decision?: unknown; checks?: unknown; reason?: unknown; sources?: unknown };
type Check = Pick<WorkCheck, "key" | "decision" | "reason">;
const checksOf = (payload: ReviewForSync): Check[] => Array.isArray(payload.checks) ? payload.checks.filter((row): row is Check => !!row && typeof row === "object" && typeof (row as Check).key === "string") : [];

/** Current commitments on this task promised to me whose every outcome this acceptance accepts. */
export function syncableCommitments(commitments: WorkCommitment[], task: Pick<WorkTask, "id"> | null | undefined, principalId: string, payload: ReviewForSync) {
  if (!task || payload.decision !== "accepted") return [];
  const accepted = new Set(checksOf(payload).filter(row => row.decision === "accepted").map(row => row.key));
  return commitments.filter(row => row.task_id === task.id && row.status === "current" && row.recipient_id === principalId
    && row.outcome_keys.length > 0 && row.outcome_keys.every(key => accepted.has(key)));
}

export type SyncOutcome = { saved: FulfillmentReceipt[]; failed: { commitmentId: string; message: string }[] };

/** Saves one commitment review per matching commitment, after the task review was saved. */
export async function syncCommitmentFulfillment(api: ProjectWorkApi, scope: WorkScope, taskId: string, commitmentIds: string[], payload: ReviewForSync, active: () => boolean = () => true): Promise<SyncOutcome> {
  const outcome: SyncOutcome = { saved: [], failed: [] };
  if (!commitmentIds.length) return outcome;
  const view = await readFulfillment(api, scope);
  const checks = new Map(checksOf(payload).map(row => [row.key, row]));
  const reason = typeof payload.reason === "string" && payload.reason.trim() ? payload.reason.trim() : "随任务验收一并确认履行";
  const taskSources = Array.isArray(payload.sources) ? payload.sources as WorkSource[] : [];
  for (const id of commitmentIds) {
    if (!active()) break;
    const row = view.commitments.find(value => value.id === id && value.task.id === taskId);
    try {
      if (!row || !canReviewFulfillment(row, scope)) throw new Error("这条承诺现在不能由你核对（可能已续版、已确认或成果尚未提交）。");
      if (row.outcome_keys.some(key => row.submission?.results.find(result => result.key === key)?.status !== "present")) throw new Error("还有承诺成果没有提供，不能确认履行。");
      const draft = fulfillmentDraft(row, scope);
      const command = newFulfillmentCommand(scope, view.product_revision, {
        ...draft, decision: "accepted", reason,
        checks: row.outcome_keys.map(key => ({ key, decision: "accepted", reason: checks.get(key)?.reason?.trim() || reason })),
        sources: draft.sources.length ? draft.sources : structuredClone(taskSources),
      }, row);
      const previewed = await runFulfillmentRequest(api, { stage: "inputs", command }, scope, () => undefined, active);
      if (!previewed || previewed.stage !== "preview") throw new Error("没能生成承诺履行的确认。");
      const saved = await runFulfillmentRequest(api, { stage: "execute", command: previewed.prepared.command }, scope, () => undefined, active);
      if (!saved || saved.stage !== "saved") throw new Error("还不确定承诺履行是否保存成功。");
      outcome.saved.push(saved.receipt);
    } catch (failure) {
      outcome.failed.push({ commitmentId: id, message: (failure as Error).message || "承诺履行没有保存。" });
    }
  }
  return outcome;
}

export function syncNotice(outcome: SyncOutcome) {
  if (!outcome.failed.length) return outcome.saved.length ? `已验收，并同时确认了 ${outcome.saved.length} 项承诺履行；两者各有记录。` : "已验收。";
  const reasons = outcome.failed.map(item => item.message).join("；");
  return `已验收${outcome.saved.length ? `，${outcome.saved.length} 项承诺履行已同步确认` : ""}；${outcome.failed.length} 项承诺履行没有同步保存：${reasons} 可在“承诺履行”里单独核对。`;
}
