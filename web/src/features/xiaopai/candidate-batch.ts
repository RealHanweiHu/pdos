/* 对话内一次核对多项候选（D710）：同一运行的待确认候选逐项预览后一次保存。
   Each item keeps its own preview, token and command and is saved through the run's
   package endpoint (D77), so the server checks every item again and reports each outcome. */
import { boundCandidateCommand, candidateLabels, sameCandidateCommand, type CandidatePreview, type DomainCandidate, type DomainCommand } from "@/lib/domain-candidate";
import { editableMaterial } from "@/lib/category-materials";
import { proofClockCurrent } from "@/lib/proof-clock";
import { PREVIEW_OPERATIONS, intakeCommand, intakeKind, intakeLabels, intakeSummary } from "@/lib/progress-intake";
import { parsePackageResult, type PackageFailure, type PackagePreview, type PackageResult, type PackageResultItem, type PackageStatus } from "@/features/my-work/lib/run-decisions";
import { refreshPreview, type ReviewChange } from "./preview-refresh";

export type BatchApi = <T>(path: string, body?: unknown) => Promise<T>;
type Ready = DomainCandidate & { command: DomainCommand };

/** Candidates with their own multi-step or editing entry stay on their own card. Progress-intake
    candidates (D687) join when they are confirmed after a preview (D648/D710: an observation-only
    report used to take one click per card); the ones recorded directly stay on their cards. */
const SEPARATE_KINDS = ["work_followup", "verification_preparation"];
const DOCUMENT_OPERATIONS = ["proposal.create", "proposal.item.patch"];
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const failureText = (failure: unknown) => {
  const text = (failure as Error)?.message;
  return text && !/^(Failed to fetch|Load failed)$/.test(text) ? text : "连接中断，请稍后重新核对。";
};
const previewIntake = (item: DomainCandidate) => intakeKind(item) && (PREVIEW_OPERATIONS as readonly string[]).includes(item.operation ?? "");

/** The frozen command still belongs to this run's candidate (an intake row has its own binding rules). */
function bound(item: DomainCandidate, command: unknown, categoryId: string, runId: string): command is DomainCommand {
  if (intakeKind(item)) return previewIntake(item) && intakeCommand({ ...item, command: command as DomainCommand }, categoryId);
  return boundCandidateCommand(command, categoryId, runId, item.event_id, item.kind);
}

/** Pending candidates of this run that can be previewed and saved without another step. */
export function batchEligible(items: DomainCandidate[], categoryId: string, runId: string): Ready[] {
  return items.filter((item): item is Ready => {
    if (item.state !== "pending" || !item.command || SEPARATE_KINDS.includes(item.kind ?? "")) return false;
    if (intakeKind(item)) return previewIntake(item) && bound(item, item.command, categoryId, runId);
    if (DOCUMENT_OPERATIONS.includes(item.command.operation) || editableMaterial(item)) return false;
    return bound(item, item.command, categoryId, runId);
  });
}

export function batchLabel(item: Ready): string {
  const { operation, payload } = item.command;
  if (intakeKind(item)) {
    const summary = intakeSummary(item.command);
    return `${intakeLabels[operation] ?? "进展候选"}${summary ? ` · ${summary}` : ""}`;
  }
  const name = candidateLabels[operation] ?? "候选";
  const title = payload.title ?? payload.name ?? payload.fact_summary ?? payload.question ?? item.summary?.title;
  return typeof title === "string" && title.trim() ? `${name} · ${title.trim()}` : name;
}

/** Each item is previewed on its own; one that cannot be previewed stays out of the batch. */
export async function previewBatch(api: BatchApi, categoryId: string, runId: string, items: Ready[]): Promise<{ previews: PackagePreview[]; failures: PackageFailure[] }> {
  const outcomes = await Promise.allSettled(items.map(async item => {
    const result = await api<CandidatePreview>("v1/commands/preview", item.command);
    if (!record(result) || !bound(item, result.command, categoryId, runId) || !sameCandidateCommand(result.command, item.command) || !result.command.payload.confirmation_token || !record(result.review))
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

/** D715: one new preview per item. An item reading exactly as before keeps its place with the new
    token; one that reads differently is returned with its changes so the person looks again. */
export async function refreshBatch(api: BatchApi, categoryId: string, runId: string, items: DomainCandidate[], previews: PackagePreview[]): Promise<{ previews: PackagePreview[]; changed: Record<string, ReviewChange[]>; failures: PackageFailure[] }> {
  const outcomes = await Promise.allSettled(previews.map(async preview => {
    const item = items.find(entry => entry.event_id === preview.eventId);
    if (!item) throw new Error("候选已不在本次运行里，请刷新后重新核对。");
    const { fresh, changes } = await refreshPreview(api, { command: preview.command, review: preview.review, expires_at: preview.expiresAt }, value => bound(item, value.command, categoryId, runId));
    return { preview: { ...preview, command: fresh.command, review: fresh.review, expiresAt: fresh.expires_at }, changes };
  }));
  const next: PackagePreview[] = [], changed: Record<string, ReviewChange[]> = {}, failures: PackageFailure[] = [];
  outcomes.forEach((outcome, index) => {
    if (outcome.status === "fulfilled") { next.push(outcome.value.preview); if (outcome.value.changes.length) changed[outcome.value.preview.eventId] = outcome.value.changes; }
    else failures.push({ eventId: previews[index].eventId, operation: previews[index].operation, message: failureText(outcome.reason) });
  });
  return { previews: next, changed, failures };
}

/** Items the server refused only because their confirmation lapsed between preview and save. */
export const lapsedItems = (result: PackageResult) => result.items.filter(entry => entry.status === "failed" && entry.error?.code === "CONFIRMATION_REQUIRED").map(entry => entry.event_id);

const STATUSES: PackageStatus[] = ["adopted", "refused", "failed", "unknown", "not_attempted"];
/** The first package's outcomes with the retried items replaced by their second outcome. */
export function mergeRetry(first: PackageResult, retry: PackageResult): PackageResult {
  const replaced = new Map(retry.items.map(entry => [entry.event_id, entry]));
  const items: PackageResultItem[] = first.items.map(entry => replaced.get(entry.event_id) ?? entry);
  return { ...first, items, ...Object.fromEntries(STATUSES.map(status => [status, items.filter(entry => entry.status === status).length])) } as PackageResult;
}

export async function confirmBatch(api: BatchApi, runId: string, previews: PackagePreview[]): Promise<PackageResult> {
  if (!batchCurrent(previews)) throw new Error("本次核对已超过有效时间，请重新核对。");
  const value = await api<unknown>(`v1/agent-runs/${runId}/candidates/confirm`, {
    items: previews.map(preview => ({ event_id: preview.eventId, command: preview.command })),
  });
  return parsePackageResult(value, runId, previews);
}
