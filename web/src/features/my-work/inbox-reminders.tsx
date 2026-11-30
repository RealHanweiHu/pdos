"use client";

import { formatDay } from "@/lib/format-time";
import { useEffect, useRef, useState } from "react";
import type { browserApi } from "@/lib/browser-api";
import { projectWorkspaceHref } from "@/lib/project-workspace-navigation";
import { inboxRoot, type InboxState } from "./lib/inbox";

export type Reminder = {
  id: string; kind: "task_date" | "commitment" | "external_check"; title: string;
  phase: "due_soon" | "overdue" | "check"; due_at: string; due_date: string | null;
  zone: string; recipient_name: string | null; project_name: string;
  category_id: string; product_id: string; project_id: string; task_id: string | null;
  reading_token: string;
};

export function describeReminder(row: Reminder) {
  if (row.kind === "external_check") return "外部事项到了跟进时间";
  const subject = row.kind === "task_date" ? "任务" : "承诺交付";
  return subject + (row.phase === "overdue" ? "已逾期" : "即将到期");
}

export function reminderDeadline(row: Reminder) {
  if (row.due_date) return row.due_date + "（北京时间，当日截止）";
  return new Date(row.due_at).toLocaleString("zh-CN", { timeZone: row.zone, dateStyle: "medium", timeStyle: "short" }) + " · " + row.zone;
}

/** Short date for the row's right edge: "已逾期", "11月24日 截止", "11月24日 跟进". */
export function reminderWhen(row: Reminder) {
  if (row.phase === "overdue") return "已逾期";
  // D799: the shared short form. A calendar date keeps its day; an instant is the day in the
  // reminder's own zone, as the full line of this row states.
  const day = row.due_date ? formatDay(row.due_date) : formatDay(row.due_at, { timeZone: row.zone });
  return `${day} ${row.kind === "external_check" ? "跟进" : "截止"}`;
}

export function reminderHref(row: Reminder) {
  const external = row.kind === "external_check";
  let href = projectWorkspaceHref(row.category_id, row.product_id, row.project_id, external ? "plan" : "tasks", external ? "commitments" : undefined);
  if (row.task_id) href += "&task=" + encodeURIComponent(row.task_id);
  else if (external) href += "&wait=" + encodeURIComponent(row.id);
  else href += "&openItem=" + encodeURIComponent(row.id);
  return href;
}

/**
 * Deadline and follow-up reminders (截止与跟进), read in full and refreshed every
 * minute while the page is visible. Re-reads whenever the inbox states change.
 */
export function useInboxReminders(api: typeof browserApi, states: InboxState[] | null, enabled: boolean) {
  const [items, setItems] = useState<Reminder[] | null>(null), [error, setError] = useState("");
  const request = useRef(0);
  useEffect(() => {
    if (!enabled || !states) return;
    let active = true;
    async function load() {
      const current = ++request.current;
      try {
        const rows = new Map<string, Reminder>(), seen = new Set<string>();
        let cursor: string | null = null;
        do {
          const page: { items: Reminder[]; next_cursor: string | null } = await api(
            inboxRoot + "/reminders?page_size=100" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""),
          );
          if (!active || current !== request.current) return;
          for (const row of page.items) rows.set(row.id, row);
          cursor = page.next_cursor;
          if (cursor && seen.has(cursor)) throw new Error("提醒列表读取中断，请刷新。");
          if (cursor) seen.add(cursor);
        } while (cursor);
        setItems([...rows.values()].sort((a, b) => Date.parse(a.due_at) - Date.parse(b.due_at)));
        setError("");
      } catch (e) {
        if (active && current === request.current) { setItems(null); setError(e instanceof Error ? e.message : "截止提醒暂不可读。"); }
      }
    }
    void load();
    const visible = typeof document !== "undefined";
    const refresh = () => { if (!visible || document.visibilityState === "visible") void load(); };
    const timer = setInterval(refresh, 60_000);
    if (visible) document.addEventListener("visibilitychange", refresh);
    return () => { active = false; clearInterval(timer); if (visible) document.removeEventListener("visibilitychange", refresh); };
  }, [api, states, enabled]);
  return { items, error };
}
