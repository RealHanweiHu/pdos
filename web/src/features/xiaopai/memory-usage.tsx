"use client";

import { useEffect, useState } from "react";
import styles from "./pai-conversation.module.css";

type Api = <T>(path: string, body?: unknown) => Promise<T>;
export type MemoryUsageValue = {
  version: "memory-usage/v1"; run_id: string; count: number; withheld: number; note: string;
  items: { run_id: string; session_id: string; as_of: string; goal: string; scope: { kind: string; title: string } }[];
  sessions: { session_id: string }[];
  notes?: { note_id: string; zone: string; deleted?: boolean; kind_label?: string; text?: string; changed_since?: boolean }[];
  /** P87 第 10 项：团队备忘与个人记忆分开列出。 */
  scope_notes?: { note_id: string; zone: string; kind_label: string; statement: string; anchor: { kind_label: string; title: string | null }; state: string; changed_since: boolean }[];
};
const ZONES: Record<string, string> = { constraints: "口径", aliases: "叫法", background: "背景", search: "检索到" };
function localDateLabel(value: string) {
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const d = new Date(value);
  return Number.isFinite(d.getTime())
    ? `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`
    : value.slice(0, 10);
}

/**
 * What the count is made of (P8): "记忆" means only the person's own memory notes, the ones
 * 设置 → 我的记忆 counts. An answer used to say "用到了 3 条记忆" for three past work records
 * while that page showed 0/50.
 */
export function usageSummary(usage: Pick<MemoryUsageValue, "items" | "sessions" | "notes" | "scope_notes">) {
  const parts = [
    [usage.notes?.length ?? 0, "条我的记忆"], [usage.items.length, "条以往工作记录"],
    [usage.sessions.length, "个其他会话的记录"], [usage.scope_notes?.length ?? 0, "条团队备忘"],
  ].filter(([count]) => count).map(([count, name]) => `${count} ${name}`);
  return parts.length ? `参考了 ${parts.join("、")}` : "";
}

/** What background one finished answer drew on (P85). Background only, never a source. */
export function MemoryUsage({ api, root, runId, status }: { api: Api; root: string; runId: string; status: string }) {
  const finished = status === "completed" || status === "partial";
  const [value, setValue] = useState<{ runId: string; usage: MemoryUsageValue | null } | null>(null);
  useEffect(() => {
    if (!finished) return;
    let live = true;
    void api<MemoryUsageValue>(`${root}/${runId}/memory-usage`).then(usage => {
      if (live) setValue({ runId, usage: usage?.version === "memory-usage/v1" && usage.run_id === runId ? usage : null });
    }).catch(() => { if (live) setValue({ runId, usage: null }); });
    return () => { live = false; };
  }, [api, root, runId, finished]);
  const usage = value?.runId === runId ? value.usage : null;
  if (!finished || !usage || usage.count < 1) return null;
  return <details className={styles.runDetails}>
    <summary>{usageSummary(usage) || `参考了 ${usage.count} 条以往记录`}</summary>
    <ul className="space-y-1 text-xs">
      {usage.items.map(item => <li key={item.run_id}><time dateTime={item.as_of}>{localDateLabel(item.as_of)}</time> · {item.scope.title} · {item.goal}</li>)}
      {(usage.notes ?? []).map(item => <li key={item.note_id}>{item.deleted ? "一条记忆条目（已删除，正文已清除）" : <>{ZONES[item.zone] ?? item.kind_label} · {item.text}{item.changed_since ? "（之后已修改）" : ""}</>}</li>)}
      {(usage.scope_notes ?? []).map(item => <li key={`team:${item.note_id}`}>团队备忘 · {item.kind_label} · {item.statement}{item.anchor.title ? `（${item.anchor.kind_label} ${item.anchor.title}）` : ""}{item.state !== "active" ? "（之后已停用或撤回）" : item.changed_since ? "（之后已修改）" : ""}</li>)}
      {usage.sessions.length > 0 && <li>读取了你另外 {usage.sessions.length} 个会话的记录</li>}
      {usage.withheld > 0 && <li>另有 {usage.withheld} 条当前不可读，已隐藏</li>}
    </ul>
    <p className={styles.lookupNote}>{usage.note}</p>
  </details>;
}
