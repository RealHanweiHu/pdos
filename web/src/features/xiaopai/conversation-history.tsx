"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { PaiMessage, PaiResponse, PaiGoal, PaiHiddenResponse, PaiSteers, type PaiSteer } from "@/features/xiaopai/pai-conversation";
import { PaiAnswers, type RunAnswer } from "@/features/xiaopai/run-answers";
import { ResearchResult } from "./research-result";
import { RunProcess } from "./run-process";
import { MemoryUsage } from "./memory-usage";
import { MemoryCandidates } from "./memory-candidates";
import type { RunProcessData } from "@/lib/run-process";
import { assertHiddenRun, type PaiHiddenRun, type PaiSessionApi, type PaiRunStatus } from "@/lib/pai-sessions";

export type Message = PaiHiddenRun | ReadableMessage;
type ReadableMessage = {
  run_id: string;
  session_id: string;
  goal?: string;
  steers?: PaiSteer[] | null;
  answers?: RunAnswer[] | null;
  status: Exclude<PaiRunStatus, "hidden">;
  history_hidden?: false;
  error_code?: string | null;
  reverted: boolean;
  process?: RunProcessData;
  conversation?: { previous_run_id: string | null };
  result?: {
    summary?: string;
    unfinished?: string[];
    result?: Record<string, unknown>;
  };
};
type Props = {
  api: PaiSessionApi;
  root: string;
  sessionId: string;
  previousRunId: string | null;
  onUnavailable: () => void;
  renderMaterials?: (run: ReadableMessage) => ReactNode;
  renderProducts?: (run: ReadableMessage) => ReactNode;
};

/** Read earlier turns from the server-owned chain. Never infer, continue or adopt. */
export function ConversationHistory(props: Props) {
  return (
    <History
      key={`${props.root}:${props.sessionId}`}
      {...props}
    />
  );
}

function History({
  api,
  root,
  sessionId,
  previousRunId,
  onUnavailable,
  renderMaterials,
  renderProducts,
}: Props) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [cursor, setCursor] = useState(previousRunId);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const generation = useRef(0);
  const loadedRef = useRef<Message[]>([]);
  const cursorRef = useRef<string | null>(previousRunId);
  const callbacks = useRef({ onUnavailable });
  useEffect(() => {
    callbacks.current = { onUnavailable };
  }, [onUnavailable]);

  const load = useCallback(
    async (start: string | null, previous: Message[] = [], incremental = false) => {
      if (!start) {
        if (!incremental) {
          loadedRef.current = [];
          cursorRef.current = null;
          setMessages([]);
          setCursor(null);
        }
        return;
      }
      const own = ++generation.current;
      setLoading(true);
      setError("");
      try {
        const existingIndex = incremental ? new Map(previous.map((item, idx) => [item.run_id, idx])) : new Map<string, number>();
        const page: Message[] = [];
        const seen = new Set(incremental ? [] : previous.map((item) => item.run_id));
        let next: string | null = start;
        let spliced: Message[] | null = null;
        while (next && page.length < 10) {
          if (incremental && existingIndex.has(next)) {
            spliced = [...page, ...previous.slice(existingIndex.get(next)!)];
            break;
          }
          if (seen.has(next))
            throw new Error("会话记录衔接异常，请重新打开会话。");
          const value: Message = await api(`${root}/${next}`);
          if (generation.current !== own) return;
          if (value.status === "hidden") assertHiddenRun(value);
          if (
            value.run_id !== next ||
            value.session_id !== sessionId ||
            !value.conversation
          )
            throw new Error("历史消息与当前会话不一致，请重新打开。");
          seen.add(next);
          page.push(value);
          next = value.conversation.previous_run_id;
        }
        if (generation.current !== own) return;
        const combined = spliced ?? (incremental ? page : [...previous, ...page]);
        const nextCursor = spliced ? cursorRef.current : next;
        loadedRef.current = combined;
        cursorRef.current = nextCursor;
        setMessages(combined);
        setCursor(nextCursor);
      } catch (failure) {
        if (generation.current !== own) return;
        setError(
          failure instanceof Error
            ? failure.message
            : "历史消息读取失败，可重试。",
        );
        if (
          [401, 403, 404].includes((failure as { status?: number }).status ?? 0)
        ) {
          loadedRef.current = [];
          cursorRef.current = null;
          setMessages([]);
          setCursor(null);
          callbacks.current.onUnavailable();
        }
      } finally {
        if (generation.current === own) setLoading(false);
      }
    },
    [api, root, sessionId],
  );
  useEffect(() => {
    let live = true;
    const counter = generation;
    void Promise.resolve().then(() => {
      if (live) return load(previousRunId, loadedRef.current, loadedRef.current.length > 0);
    });
    return () => {
      live = false;
      counter.current++;
    };
  }, [load, previousRunId]);
  return (
    <>
      {cursor && (
        <Button
          size="sm"
          variant="ghost"
          disabled={loading}
          onClick={() => void load(cursor, messages, false)}
        >
          {loading ? "正在读取历史消息…" : "查看更早消息"}
        </Button>
      )}
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
      {[...messages].reverse().map((item) => (
        <div className="contents" key={item.run_id}>
          {item.goal && (
            <PaiMessage from="user">
              <PaiGoal value={item.goal}/>
            </PaiMessage>
          )}
          {item.status !== "hidden" && <PaiAnswers answers={item.answers} />}
          {item.status !== "hidden" && <PaiSteers steers={item.steers} working={false} />}
          <PaiMessage from="pai">
            {item.status === "hidden" ? <PaiHiddenResponse run={item} /> : <>
            {item.reverted && (
              <p className="text-xs text-muted-foreground">此轮撤回已办理</p>
            )}
            <RunProcess key={`progress:${item.run_id}`} value={item.process} api={api} root={root} presentation="conversation" onUnavailable={onUnavailable} />
            <PaiResponse run={item} />
            {!item.reverted && <MemoryUsage api={api} root={root} runId={item.run_id} status={item.status} />}
      {!item.reverted && <MemoryCandidates api={api} root={root} runId={item.run_id} status={item.status} />}
            <ResearchResult value={item.result?.result?.research} />
            {renderMaterials?.(item)}
            {renderProducts?.(item)}</>}
          </PaiMessage>
        </div>
      ))}
    </>
  );
}
