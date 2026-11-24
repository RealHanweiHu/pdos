"use client";
// P149 “交给小Pai整理” in a discussion: pick the messages, register them as your own excerpt, and 小Pai
// prepares candidates you confirm in its run. The server decides every scope and write; this only composes.
import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { browserApi } from "@/lib/browser-api";
import { categoryTransport } from "@/lib/category-transport";
import { segments, type DiscussionMessage, type DiscussionScope, type ThreadView } from "@/lib/discussions";
import { discussionExcerpt, excerptable, handOverExcerpt, type RegisteredOriginal } from "@/lib/progress-intake";
import styles from "./discussion.module.css";

type Api = typeof browserApi;

/** Ticked when the picker opens: the latest few messages people wrote, which is usually the update at hand. */
export const DEFAULT_PICK = 10;
export function defaultPick(messages: DiscussionMessage[]) {
  return new Set([...messages].filter(excerptable).sort((a, b) => a.sequence - b.sequence).slice(-DEFAULT_PICK).map(message => message.id));
}

/** How the excerpt names where it came from: 项目讨论「…」 or 任务「…」的评论. */
export function excerptSubject(view: Pick<ThreadView, "thread" | "subject">) {
  if (view.subject) return `${view.subject.type_label}「${view.subject.title}」的评论`;
  return `项目讨论「${view.thread?.title ?? "未命名"}」`;
}

export function DiscussionIntakeBar({ api, scope, view, picked, onPick, onCancel, onOpenRun }: {
  api: Api; scope: DiscussionScope; view: ThreadView; picked: Set<string>;
  onPick: (next: Set<string>) => void; onCancel: () => void; onOpenRun: (runId: string) => void;
}) {
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const lock = useRef(false), registered = useRef<RegisteredOriginal | null>(null);
  const eligible = view.messages.filter(excerptable), chosen = eligible.filter(message => picked.has(message.id)), count = chosen.length;
  const submit = async () => {
    if (lock.current || !count) return;
    lock.current = true; setBusy(true); setError("");
    try {
      const subject = excerptSubject(view);
      const text = discussionExcerpt(subject, chosen, body => segments(body, view.people));
      const runId = await handOverExcerpt(categoryTransport(scope.categoryId, api), scope, subject, text, count, registered.current, original => { registered.current = original; });
      registered.current = null;
      onOpenRun(runId);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "暂时无法交给小Pai 整理。");
    } finally { lock.current = false; setBusy(false); }
  };
  const all = count === eligible.length;
  return <div className={styles.intakeBar} role="group" aria-label="交给小Pai整理">
    <p>勾选要整理的消息，已选 {count} 条。所选消息先作为你本人的项目资料登记，小Pai 拆出的候选都要你确认；别人说的事只记为观察，等他们本人确认。</p>
    {error && <p role="alert" className={styles.error}>{error}</p>}
    <div className={styles.row}>
      <Button size="xs" disabled={busy || !count} onClick={() => void submit()}>{busy ? "正在登记…" : `登记并交给小Pai（${count} 条）`}</Button>
      <Button size="xs" variant="ghost" disabled={busy} onClick={() => onPick(all ? new Set() : new Set(eligible.map(message => message.id)))}>{all ? "全不选" : "全选"}</Button>
      <Button size="xs" variant="ghost" disabled={busy} onClick={onCancel}>取消</Button>
    </div>
  </div>;
}
