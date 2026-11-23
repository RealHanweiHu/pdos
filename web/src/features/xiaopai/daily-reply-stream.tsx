"use client";

import { useEffect, useState } from "react";

export function DailyReplyStream({ runId, categoryId }: { runId: string; categoryId: string | null }) {
  const [text, setText] = useState("");
  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const scope = categoryId ? `categories/${categoryId}` : "personal";
    const stream = new EventSource(`/api/v1/${scope}/agent-runs/${runId}/stream`);
    let cursor = 0;
    let received = "";
    stream.addEventListener("ready", () => setText(received));
    stream.addEventListener("process", (frame: MessageEvent<string>) => {
      const sequence = Number(frame.lastEventId);
      if (sequence <= cursor) return;
      cursor = sequence;
      const event = JSON.parse(frame.data);
      if (event.type === "daily_text_delta" && typeof event.text === "string") {
        received += event.text;
        setText(received);
      }
    });
    const discard = () => { received = ""; stream.close(); setText(""); };
    stream.addEventListener("unavailable", discard);
    stream.addEventListener("end", (frame: MessageEvent<string>) => {
      if (JSON.parse(frame.data).status !== "completed") discard();
      else stream.close();
    });
    // Native reconnection sends Last-Event-ID. Hide the partial answer until
    // a fresh event page confirms the run can still show a partial answer.
    stream.onerror = () => { setText(""); };
    return () => stream.close();
  }, [categoryId, runId]);
  return text ? <p className="whitespace-pre-wrap">{text}</p> : null;
}
