"use client";

import { useEffect, useState } from "react";
import type { WorkspaceTransport } from "@/lib/workspace-api";
import type { QualityHold } from "./skill-quality";

/** How often an open page reads the holds again (D416); also on returning to the window. */
export const HOLDS_REFRESH_MS = 60_000;

// Open holds on current qualifications (P110 Q4). Administrators only: anyone else
// is refused by the server and simply sees nothing.
export function useQualityHolds(api: WorkspaceTransport, enabled: boolean, epoch = 0) {
  const [holds, setHolds] = useState<QualityHold[] | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    const again = () => { if (typeof document === "undefined" || document.visibilityState === "visible") setTick(value => value + 1); };
    const timer = setInterval(again, HOLDS_REFRESH_MS);
    globalThis.window?.addEventListener?.("focus", again);
    globalThis.document?.addEventListener?.("visibilitychange", again);
    return () => { clearInterval(timer); globalThis.window?.removeEventListener?.("focus", again); globalThis.document?.removeEventListener?.("visibilitychange", again); };
  }, [enabled]);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    api<{ holds: QualityHold[] }>("v1/agent-skill-quality/holds").then(
      result => { if (alive) setHolds(result.holds); },
      () => { if (alive) setHolds(null); },
    );
    return () => { alive = false; };
  }, [api, enabled, epoch, tick]);
  return enabled ? holds : null;
}

/** “ · N 待复审” after a settings label, or nothing. */
export const holdsSuffix = (holds: QualityHold[] | null) => holds?.length ? ` · ${holds.length} 待复审` : "";
