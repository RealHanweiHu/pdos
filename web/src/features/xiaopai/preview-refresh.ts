/* D715 预览过期无感重取。
   The 10-minute window stays (v1.1 §08.11), and the server still checks the object version,
   the payload digest and the preview on confirm. What changes is who notices the lapse: when a
   preview has expired by the time the person confirms (or the server says the confirmation
   lapsed), the page asks for a new preview once. If the server's review reads exactly as the
   one the person saw, the new token is used straight away; otherwise the differences are shown
   and the person confirms again. Nothing is saved on a changed review. */
import { proofClockCurrent } from "@/lib/proof-clock";
import { sameCandidateCommand, type DomainCommand } from "@/lib/domain-candidate";

export type SeenPreview = { command: DomainCommand; review: Record<string, unknown>; expires_at: string | null };
export type ReviewChange = { key: string; before: unknown; after: unknown };
type Api = <T>(path: string, body?: unknown) => Promise<T>;

const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
/** Keys the person never sees in a review (see candidate-review `display`). */
const INTERNAL = new Set(["confirmation_token", "prepared_by_run_id", "candidate_digest", "prepared_event_id"]);
function canonical(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonical);
  if (!record(value)) return value;
  return Object.fromEntries(Object.keys(value).filter(key => !INTERNAL.has(key)).sort().map(key => [key, canonical(value[key])]));
}
const text = (value: unknown) => JSON.stringify(canonical(value)) ?? "";

export const previewLapsed = (preview: { expires_at: string | null }, now = Date.now()) => !proofClockCurrent("T1", preview.expires_at, now);

/** The server refused because the confirmation is missing, consumed or past its window. */
export function confirmationLapsed(failure: unknown): boolean {
  const value = failure as { status?: number; code?: string };
  return value?.code === "CONFIRMATION_REQUIRED" && (value.status === undefined || value.status === 409);
}

/** Top-level review entries that read differently; empty when the two are the same, word for word. */
export function reviewChanges(seen: Record<string, unknown>, fresh: Record<string, unknown>): ReviewChange[] {
  const keys = [...new Set([...Object.keys(seen), ...Object.keys(fresh)])].filter(key => !INTERNAL.has(key)).sort();
  return keys.filter(key => text(seen[key]) !== text(fresh[key])).map(key => ({ key, before: seen[key], after: fresh[key] }));
}

/** One new preview of the same frozen command. `check` applies the caller's own binding rules. */
export async function refreshPreview(api: Api, seen: SeenPreview, check: (fresh: SeenPreview) => boolean = () => true): Promise<{ fresh: SeenPreview; changes: ReviewChange[] }> {
  const payload = { ...seen.command.payload }; delete payload.confirmation_token;
  const value = await api<SeenPreview>("v1/commands/preview", { ...seen.command, payload });
  if (!record(value) || !record(value.command) || !record(value.command.payload) || !record(value.review)
    || !value.command.payload.confirmation_token || !sameCandidateCommand(value.command, seen.command) || !check(value))
    throw new Error("重新核对的预览与原候选不一致，请刷新后重新核对。");
  const fresh = { command: value.command, review: value.review, expires_at: value.expires_at ?? null };
  return { fresh, changes: reviewChanges(seen.review, fresh.review) };
}
