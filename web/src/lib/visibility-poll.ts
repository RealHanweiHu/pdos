/**
 * Run a periodic poll only while the tab is visible, and trigger one catch-up poll when the tab
 * returns from hidden to visible. Uses global timers and document so isolated tests can stub them.
 */
type VisibilityDocument = {
  visibilityState?: string;
  addEventListener?: (type: string, listener: () => void) => void;
  removeEventListener?: (type: string, listener: () => void) => void;
};

export function startVisibilityPoll(
  poll: () => void,
  intervalMs: number,
  options: { doc?: VisibilityDocument | null; refreshOnVisible?: boolean } = {},
): () => void {
  const doc = options.doc !== undefined ? options.doc : (globalThis.document as VisibilityDocument | undefined) ?? null;
  const hidden = () => doc?.visibilityState === "hidden";
  let wasHidden = hidden();
  const tick = () => {
    if (hidden()) {
      wasHidden = true;
      return;
    }
    poll();
  };
  const onVisibilityChange = () => {
    if (hidden()) {
      wasHidden = true;
      return;
    }
    if (wasHidden && options.refreshOnVisible !== false) {
      wasHidden = false;
      poll();
    }
  };
  const timer = globalThis.setInterval(tick, intervalMs);
  doc?.addEventListener?.("visibilitychange", onVisibilityChange);
  return () => {
    globalThis.clearInterval(timer);
    doc?.removeEventListener?.("visibilitychange", onVisibilityChange);
  };
}
