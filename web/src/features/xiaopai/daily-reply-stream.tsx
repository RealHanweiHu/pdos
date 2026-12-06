"use client";

import { useEffect, useRef, useState } from "react";
import { ReplyText } from "./reply-text";

// P7: text is formatted while it arrives, the same way as the finished answer, so no raw Markdown marks show.

export type ReplyStreamMode = "daily" | "live";

const PROCESS_REFRESH_TYPES = new Set([
  "model_started",
  "skill_loaded",
  "tool_started",
  "tool_finished",
  "working_state_updated",
  "needs_input",
  "run_state",
  "claim_candidate",
  "category_candidate",
  "domain_candidate",
  "snapshot_candidate",
  "verification_candidate",
]);

export function DailyReplyStream({
  runId,
  categoryId,
  mode = "daily",
  onEnd,
  onProcessEvent,
}: {
  runId: string;
  categoryId: string | null;
  mode?: ReplyStreamMode;
  /** Called immediately when the SSE stream reports terminal end so the parent settles without waiting for polling. */
  onEnd?: () => void;
  /** Called (throttled) when a non-delta process event arrives so tool steps update in real time. */
  onProcessEvent?: () => void;
}) {
  const [text, setText] = useState("");
  const [finishing, setFinishing] = useState(false);
  const callbacks = useRef({ onEnd, onProcessEvent });

  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const scope = categoryId ? `categories/${categoryId}` : "personal";
    const stream = new EventSource(`/api/v1/${scope}/agent-runs/${runId}/stream`);
    const deltaType = mode === "live" ? "answer_text_delta" : "daily_text_delta";
    let cursor = 0;
    let received = "";
    let lastProcessRefresh = 0;
    let processTimer: ReturnType<typeof setTimeout> | null = null;

    const triggerProcessRefresh = () => {
      const fn = callbacks.current.onProcessEvent;
      if (!fn) return;
      const now = Date.now();
      const elapsed = now - lastProcessRefresh;
      if (elapsed >= 500) {
        lastProcessRefresh = now;
        fn();
      } else if (!processTimer) {
        processTimer = setTimeout(() => {
          processTimer = null;
          lastProcessRefresh = Date.now();
          callbacks.current.onProcessEvent?.();
        }, 500 - elapsed);
      }
    };

    stream.addEventListener("ready", () => setText(received));
    stream.addEventListener("process", (frame: MessageEvent<string>) => {
      const sequence = Number(frame.lastEventId);
      if (sequence <= cursor) {
        if (mode === "live" && received) setText(received);
        return;
      }
      cursor = sequence;
      let event: { type?: unknown; text?: unknown; isolation?: unknown };
      try {
        event = JSON.parse(frame.data);
      } catch {
        return;
      }
      if ((event.type === "model_started" && mode === "live") ||
          (event.type === "model_resent" && (!event.isolation || event.isolation === "main"))) {
        received = "";
        setText("");
        setFinishing(false);
        // P249 (P0-6): still refresh process steps when a new model turn begins.
        if (event.type === "model_started") triggerProcessRefresh();
        return;
      }
      if (event.type === deltaType && typeof event.text === "string") {
        received += event.text;
        setText(received);
      } else {
        if (mode === "live" && received) setText(received);
        if (typeof event.type === "string" && PROCESS_REFRESH_TYPES.has(event.type)) {
          triggerProcessRefresh();
        }
      }
    });
    const discard = () => {
      received = "";
      stream.close();
      setText("");
      setFinishing(false);
    };
    stream.addEventListener("unavailable", () => {
      discard();
      callbacks.current.onEnd?.();
    });
    stream.addEventListener("end", (frame: MessageEvent<string>) => {
      let payload: { status?: string; reverted?: boolean } = {};
      try {
        payload = JSON.parse(frame.data || "{}");
      } catch {
        payload = {};
      }
      const hasEndHandler = Boolean(callbacks.current.onEnd);
      const keepUntilSettled =
        hasEndHandler &&
        !payload.reverted &&
        (payload.status === "completed" || payload.status === "partial");
      if (mode === "live") {
        if (keepUntilSettled && received) {
          stream.close();
          setFinishing(true);
        } else {
          discard();
        }
        callbacks.current.onEnd?.();
        return;
      }
      if (payload.status !== "completed" || payload.reverted) discard();
      else {
        stream.close();
        setFinishing(true);
      }
      callbacks.current.onEnd?.();
    });
    // Native reconnection sends Last-Event-ID. Hide the partial answer while disconnected
    // until the server's ready frame confirms access and restores buffered text (P249).
    stream.onerror = () => { setText(""); };
    return () => {
      if (processTimer) clearTimeout(processTimer);
      stream.close();
    };
  }, [categoryId, mode, runId]);
  useEffect(() => {
    callbacks.current = { onEnd, onProcessEvent };
  }, [onEnd, onProcessEvent]);
  if (!text) return null;
  if (mode === "live") {
    return (
      <div className="space-y-1.5" data-live-reply="streaming">
        <ReplyText>{text}</ReplyText>
        <p className="text-xs text-muted-foreground" role="status">
          {finishing ? "正在完成核对…" : "生成中，完成后核对引用与结果…"}
        </p>
      </div>
    );
  }
  return <ReplyText>{text}</ReplyText>;
}

export function LiveReplyStream({
  runId,
  categoryId,
  onEnd,
  onProcessEvent,
}: {
  runId: string;
  categoryId: string | null;
  onEnd?: () => void;
  onProcessEvent?: () => void;
}) {
  return (
    <DailyReplyStream
      runId={runId}
      categoryId={categoryId}
      mode="live"
      onEnd={onEnd}
      onProcessEvent={onProcessEvent}
    />
  );
}
