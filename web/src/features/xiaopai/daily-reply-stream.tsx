"use client";

import { useEffect, useState } from "react";

export type ReplyStreamMode = "daily" | "live";

export function DailyReplyStream({
  runId,
  categoryId,
  mode = "daily",
}: {
  runId: string;
  categoryId: string | null;
  mode?: ReplyStreamMode;
}) {
  const [text, setText] = useState("");
  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const scope = categoryId ? `categories/${categoryId}` : "personal";
    const stream = new EventSource(`/api/v1/${scope}/agent-runs/${runId}/stream`);
    const deltaType = mode === "live" ? "answer_text_delta" : "daily_text_delta";
    let cursor = 0;
    let received = "";
    stream.addEventListener("ready", () => setText(received));
    stream.addEventListener("process", (frame: MessageEvent<string>) => {
      const sequence = Number(frame.lastEventId);
      if (sequence <= cursor) {
        if (mode === "live" && received) setText(received);
        return;
      }
      cursor = sequence;
      let event: { type?: unknown; text?: unknown };
      try {
        event = JSON.parse(frame.data);
      } catch {
        return;
      }
      if (mode === "live" && (event.type === "model_started" || event.type === "model_resent")) {
        received = "";
        setText("");
        return;
      }
      if (event.type === deltaType && typeof event.text === "string") {
        received += event.text;
        setText(received);
      } else if (mode === "live" && received) {
        setText(received);
      }
    });
    const discard = () => { received = ""; stream.close(); setText(""); };
    stream.addEventListener("unavailable", discard);
    stream.addEventListener("end", (frame: MessageEvent<string>) => {
      if (mode === "live") {
        discard();
        return;
      }
      if (JSON.parse(frame.data).status !== "completed") discard();
      else stream.close();
    });
    // Native reconnection sends Last-Event-ID. Hide the partial answer until
    // a fresh event page confirms the run can still show a partial answer.
    stream.onerror = () => { setText(""); };
    return () => stream.close();
  }, [categoryId, mode, runId]);
  if (!text) return null;
  if (mode === "live") {
    return (
      <div className="space-y-1.5" data-live-reply="streaming">
        <p className="whitespace-pre-wrap">{text}</p>
        <p className="text-xs text-muted-foreground" role="status">
          生成中，完成后核对引用与结果…
        </p>
      </div>
    );
  }
  return <p className="whitespace-pre-wrap">{text}</p>;
}

export function LiveReplyStream({ runId, categoryId }: { runId: string; categoryId: string | null }) {
  return <DailyReplyStream runId={runId} categoryId={categoryId} mode="live" />;
}
