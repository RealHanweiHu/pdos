"use client";

import { useCallback, useRef, useState } from "react";

/** A 202 acknowledges an input; the durable Run can still expose its old interrupt. */
export function useAnswerResume() {
  const [pending, setPending] = useState<Record<string, string>>({});
  const current = useRef<Record<string, string>>({});
  const accepted = useCallback((runId: string, inputIdentity: string) => {
    const next = { ...current.current, [runId]: inputIdentity };
    current.current = next; setPending(next);
  }, []);
  const observe = useCallback((runId: string, status: string, reverted: boolean, inputIdentity: string | null) => {
    const original = current.current[runId];
    // Once the answer is recorded the server reports no pending question while the
    // run is still waiting_input, until the worker resumes it. That window is the
    // accepted answer taking effect, not a new state: keep waiting (and polling).
    if (!original || !reverted && status === "waiting_input" && (inputIdentity === null || original === inputIdentity)) return false;
    const next = { ...current.current }; delete next[runId];
    current.current = next; setPending(next); return true;
  }, []);
  const waiting = useCallback((runId: string) => !!current.current[runId], []);
  const clear = useCallback(() => { current.current = {}; setPending({}); }, []);
  return { pending, accepted, observe, waiting, clear };
}
