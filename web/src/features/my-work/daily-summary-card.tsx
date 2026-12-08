"use client";

import { useEffect, useRef, useState } from "react";
import { CaretDown, CaretRight, SunHorizon } from "@phosphor-icons/react";
import type { browserApi } from "@/lib/browser-api";
import { dailySummaryPath, parseDailySummary, type DailySummary } from "@/lib/daily-summary";
import { formatDay, formatMoment } from "@/lib/format-time";
import { projectWorkspaceHref } from "@/lib/project-workspace-navigation";
import { PersonalSummaryResult } from "@/features/xiaopai/personal-summary-result";
import styles from "./daily-summary-card.module.css";

type Props = { api: typeof browserApi; principalId: string; onOpenRun: (id: string, categoryId: string) => void };

/** P252 item 5 / P265 (D824): read-only morning card; not a to-do, never a reminder. */
export function DailySummaryCard({ api, principalId, onOpenRun }: Props) {
  const [data, setData] = useState<DailySummary | null>(null), [error, setError] = useState(""), [open, setOpen] = useState(false);
  const request = useRef(0);
  useEffect(() => {
    let active = true; const current = ++request.current;
    void (async () => {
      try { const value = parseDailySummary(await api<unknown>(dailySummaryPath), principalId); if (active && current === request.current) { setData(value); setError(""); } }
      catch (failure) { if (active && current === request.current) setError(failure instanceof Error ? failure.message : "今日摘要暂不可读。"); }
    })();
    return () => { active = false; };
  }, [api, principalId]);
  if (error) return <p className={styles.error} role="alert">今日摘要：{error}</p>;
  if (!data || !data.ready) return null;
  const actions = data.summary?.groups.find(group => group.id === "action")?.items.length ?? 0;
  const waiting = data.summary?.groups.find(group => group.id === "waiting")?.items.length ?? 0;
  const counts = [`小Pai 替你办了 ${data.done_by_xiaopai.length}${data.done_more ? "+" : ""} 件`, `今天到期 ${data.due_today.length}${data.due_more ? "+" : ""} 项`, `要你处理 ${actions} 项`, `在等别人 ${waiting} 项`];
  return <section className={styles.card} aria-label="今日摘要">
    <button type="button" className={styles.head} aria-expanded={open} onClick={() => setOpen(value => !value)}>
      {open ? <CaretDown size={14} aria-hidden="true"/> : <CaretRight size={14} aria-hidden="true"/>}<SunHorizon size={16} aria-hidden="true"/>
      <strong>今日摘要 · {formatDay(data.day)}</strong><span className={styles.counts}>{counts.join(" · ")}</span>
    </button>
    {open && <div className={styles.body}>
      <p className={styles.note}>每个工作日早上 8 点起更新（工作日{data.calendar.basis_label}）。只供阅读，不算待办，也不会催你。</p>
      <h4>小Pai 替你办了什么</h4>
      {data.done_by_xiaopai.length === 0 ? <p className={styles.empty}>自上个工作日起，小Pai 没有替你写入什么。</p> : <ul className={styles.list}>{data.done_by_xiaopai.map(run => <li key={run.run_id}>
        <span className={styles.title}>{run.goal}</span><span className={styles.meta}>{formatMoment(run.at)} · 写入 {run.writes} 处{run.reverted ? " · 已撤回" : ""}</span>
        {run.category_id && <button type="button" className={styles.link} onClick={() => onOpenRun(run.run_id, run.category_id!)}>{run.reverted ? "查看" : "查看或撤回"}</button>}
      </li>)}</ul>}
      <h4>今天到期</h4>
      {data.due_today.length === 0 ? <p className={styles.empty}>今天没有到期的任务。</p> : <ul className={styles.list}>{data.due_today.map(task => <li key={task.task_id}>
        <a className={styles.title} href={projectWorkspaceHref(task.category_id, task.product_id, task.project_id, "tasks") + "&task=" + encodeURIComponent(task.task_id)}>{task.title}</a>
        <span className={styles.meta} data-overdue={task.overdue || undefined}>{task.project_name} · {task.overdue ? "已逾期" : "今天截止"}（{formatMoment(task.due_at)}）</span>
      </li>)}</ul>}
      {data.summary && <PersonalSummaryResult summary={data.summary}/>}
    </div>}
  </section>;
}
