/* 对话内一次核对多项候选（D710）：同一运行的待确认候选逐项预览后一次保存。
   Each item keeps its own preview, token and command and is saved through the run's
   package endpoint (D77), so the server checks every item again and reports each outcome. */
import { boundCandidateCommand, candidateLabels, sameCandidateCommand, type CandidatePreview, type DomainCandidate, type DomainCommand } from "@/lib/domain-candidate";
import { editableMaterial } from "@/lib/category-materials";
import { proofClockCurrent } from "@/lib/proof-clock";
import { parsePackageResult, type PackageFailure, type PackagePreview, type PackageResult } from "@/features/my-work/lib/run-decisions";

export type BatchApi = <T>(path: string, body?: unknown) => Promise<T>;
type Ready = DomainCandidate & { command: DomainCommand };

/** Candidates with their own multi-step or editing entry stay on their own card.
    Progress-intake candidates (D687) join once that entry is committed. */
const SEPARATE_KINDS = ["work_followup", "verification_preparation", "progress_intake"];
const DOCUMENT_OPERATIONS = ["proposal.create", "proposal.item.patch"];
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const failureText = (failure: unknown) => {
  const text = (failure as Error)?.message;
  return text && !/^(Failed to fetch|Load failed)$/.test(text) ? text : "连接中断，请稍后重新核对。";
};

/** Pending candidates of this run that can be previewed and saved without another step. */
export function batchEligible(items: DomainCandidate[], categoryId: string, runId: string): Ready[] {
  return items.filter((item): item is Ready => {
    if (item.state !== "pending" || !item.command || SEPARATE_KINDS.includes(item.kind ?? "")) return false;
    if (DOCUMENT_OPERATIONS.includes(item.command.operation) || editableMaterial(item)) return false;
    return boundCandidateCommand(item.command, categoryId, runId, item.event_id, item.kind);
  });
}

export function batchLabel(item: Ready): string {
  const { operation, payload } = item.command;
  const name = candidateLabels[operation] ?? "候选";
  const title = payload.title ?? payload.name ?? payload.fact_summary ?? payload.question ?? item.summary?.title;
  return typeof title === "string" && title.trim() ? `${name} · ${title.trim()}` : name;
}

/** Each item is previewed on its own; one that cannot be previewed stays out of the batch. */
export async function previewBatch(api: BatchApi, categoryId: string, runId: string, items: Ready[]): Promise<{ previews: PackagePreview[]; failures: PackageFailure[] }> {
  const outcomes = await Promise.allSettled(items.map(async item => {
    const result = await api<CandidatePreview>("v1/commands/preview", item.command);
    const bound = record(result) && boundCandidateCommand(result.command, categoryId, runId, item.event_id, item.kind);
    if (!bound || !sameCandidateCommand(result.command, item.command) || !result.command.payload.confirmation_token || !record(result.review))
      throw new Error("预览与原候选不一致，请刷新后重新核对。");
    return { eventId: item.event_id, operation: item.command.operation, command: result.command, review: result.review, expiresAt: result.expires_at ?? null };
  }));
  const previews: PackagePreview[] = [], failures: PackageFailure[] = [];
  outcomes.forEach((outcome, index) => {
    if (outcome.status === "fulfilled") previews.push(outcome.value);
    else failures.push({ eventId: items[index].event_id, operation: items[index].command.operation, message: failureText(outcome.reason) });
  });
  return { previews, failures };
}

export const batchCurrent = (previews: PackagePreview[], now = Date.now()) => previews.length > 0 && previews.every(preview => proofClockCurrent("T1", preview.expiresAt, now));

export async function confirmBatch(api: BatchApi, runId: string, previews: PackagePreview[]): Promise<PackageResult> {
  if (!batchCurrent(previews)) throw new Error("本次核对已超过有效时间，请重新核对。");
  const value = await api<unknown>(`v1/agent-runs/${runId}/candidates/confirm`, {
    items: previews.map(preview => ({ event_id: preview.eventId, command: preview.command })),
  });
  return parsePackageResult(value, runId, previews);
}
