import type { ContinuationRequest } from "./run-continuation";

/** P180: a message added while a run was working, as the run record lists it. */
export type RunSteer = { id: string; text: string; created_at: string; state: "pending" | "applied" };

/** Messages the run ended without reading, oldest first. */
export function leftoverSteers(steers: RunSteer[] | null | undefined): RunSteer[] {
  return (steers ?? []).filter(item => item.state === "pending" && item.text.trim());
}

/**
 * The follow-up that carries unread mid-run messages. Its request key is the first
 * message's own id, so any page that offers the same messages starts the same run.
 */
export function steerFollowup(leftover: RunSteer[], runId: string): ContinuationRequest {
  return {
    goal: leftover.map(item => item.text.trim()).join("\n\n").slice(0, 8000),
    idempotency_key: leftover[0].id,
    continue_from_run_id: runId,
  };
}

const key = (runId: string) => `pdos:steer-offered:${runId}`;

/** Whether these unread messages were already put back in the box on this device. */
export function steerOffered(runId: string, ids: string): boolean {
  try { return localStorage.getItem(key(runId)) === ids; } catch { return false; }
}

export function rememberSteerOffered(runId: string, ids: string) {
  try { localStorage.setItem(key(runId), ids); } catch { /* Offered again next time. */ }
}
