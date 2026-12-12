"use client";

import { useEffect, useState } from "react";
import { parsePersonalBoards, type BoardKey, type PersonalBoards } from "@/features/my-work/lib/personal-boards";
import { formatDay, formatMoment } from "@/lib/format-time";
import styles from "./quick-status.module.css";

type Api = <T>(path: string) => Promise<T>;
export type StatusProject = {
  id: string; name: string; stage: string | null; health: string | null; health_reason: string | null;
  next_gate: string | null; forecast_finish: string | null; status_update_missing?: boolean; open_items?: number;
};
export type QuickStatusValue = PersonalBoards & { projects?: StatusProject[]; unavailable_projects?: number };

export const quickStatusPath = "v1/personal/boards?projects=true";
const boardNames: [BoardKey, string][] = [["decide", "要我决定"], ["do", "要我干活"], ["wait", "等别人"]];
const SHOWN = 3;

/** One project in a line: stage, health with its reason, the next gate and the forecast. No estimate is added. */
export function projectLine(project: StatusProject, now?: Date): string {
  return [
    project.stage ? `${project.stage}阶段` : "还没有采用阶段框架",
    project.health ? `${project.health}${project.health_reason ? `（${project.health_reason}）` : ""}` : null,
    project.next_gate ? `下一门禁 ${project.next_gate}` : null,
    project.forecast_finish ? `预计完工 ${formatDay(project.forecast_finish, { now })}` : null,
    project.status_update_missing ? "本周还没有进展更新" : null,
  ].filter(Boolean).join(" · ");
}

const recentQuickStatus = new WeakMap<Api, Map<string, { at: number; epoch: number; value: QuickStatusValue }>>();
let quickStatusEpoch = 0;
if (typeof window !== "undefined") {
  window.addEventListener("pdos:read-cache-cleared", () => { quickStatusEpoch += 1; });
  window.addEventListener("pdos:read-cache-stale", () => { quickStatusEpoch += 1; });
}
const QUICK_STATUS_TTL_MS = 60_000;

function readCachedQuickStatus(api: Api, principalId: string): QuickStatusValue | null {
  const entry = recentQuickStatus.get(api)?.get(principalId);
  if (entry && entry.epoch === quickStatusEpoch && Date.now() - entry.at < QUICK_STATUS_TTL_MS) return entry.value;
  return null;
}

/**
 * D795 (P237): "我今天有哪些事要处理" and "我的项目到哪个阶段" answered at once from the same
 * read the 我的工作 page and 小Pai's my_work.read use. No model runs for this card; it is shown
 * before the person asks, and a failed read shows nothing rather than blocking the conversation.
 */
export function QuickStatus({ api, principalId, workHref = "/?area=work" }: { api: Api; principalId: string; workHref?: string }) {
  const key = principalId;
  const [reading, setReading] = useState<{ key: string; value: QuickStatusValue | null } | null>(() => {
    const cached = readCachedQuickStatus(api, principalId);
    return cached ? { key, value: cached } : null;
  });
  useEffect(() => {
    const cached = readCachedQuickStatus(api, principalId);
    if (cached) {
      return;
    }
    let live = true;
    const epoch = quickStatusEpoch;
    void api<unknown>(quickStatusPath).then(value => {
      const parsed = parsePersonalBoards(value, principalId) as QuickStatusValue;
      if (epoch === quickStatusEpoch) {
        let people = recentQuickStatus.get(api);
        if (!people) recentQuickStatus.set(api, people = new Map());
        people.set(principalId, { at: Date.now(), epoch, value: parsed });
      }
      if (live) setReading({ key, value: parsed });
    }).catch(() => { if (live) setReading({ key, value: null }); });
    return () => { live = false; };
  }, [api, key, principalId]);
  const cached = readCachedQuickStatus(api, principalId);
  const current = reading?.key === key ? reading : cached ? { key, value: cached } : null;
  if (!current) return <p className={styles.reading} role="status">正在读取你现在的事项…</p>;
  return current.value ? <QuickStatusCard value={current.value} workHref={workHref}/> : null;
}

export function QuickStatusCard({ value, workHref }: { value: QuickStatusValue; workHref: string }) {
  const now = new Date(value.as_of), counts = value.counts, projects = value.projects ?? [];
  const cut = value.truncated.length > 0;
  return <section className={styles.card} aria-label="现在的情况">
    <header><h2>现在的情况</h2><span>数据截至 {formatMoment(value.as_of, { now })}</span></header>
    <p className={styles.counts}>{boardNames.map(([board, name]) => <span key={board}><b>{counts[board]}</b>{name}</span>)}<span data-late={counts.late > 0 || undefined}><b>{counts.late}</b>已逾期</span></p>
    {boardNames.map(([board, name]) => { const rows = value.boards?.[board] ?? []; return rows.length > 0 && <div className={styles.group} key={board}>
      <h3>{name}</h3>
      <ul>{rows.slice(0, SHOWN).map(row => <li key={row.key}>{row.title}{row.project ? <small>{row.project}</small> : null}{row.due && <small data-late={row.late || undefined}>{row.late ? "已逾期 · " : ""}{formatDay(row.due, { now })}</small>}</li>)}</ul>
      {rows.length > SHOWN && <p className={styles.more}>另有 {rows.length - SHOWN} 项</p>}
    </div>; })}
    {projects.length > 0 && <div className={styles.group}><h3>我的项目</h3>
      <ul>{projects.slice(0, 5).map(project => <li key={project.id}>{project.name}<small>{projectLine(project, now)}</small></li>)}</ul>
      {projects.length > 5 && <p className={styles.more}>另有 {projects.length - 5} 个项目</p>}
    </div>}
    {(value.unavailable_projects ?? 0) > 0 && <p className={styles.more}>另有 {value.unavailable_projects} 个项目当前读不到。</p>}
    {cut && <p className={styles.more}>事项较多，这里的数字可能少于实际，以“我的工作”为准。</p>}
    <p className={styles.foot}><a href={workHref}>打开我的工作</a><span>需要分析、排序或建议，直接在下面问小Pai。</span></p>
  </section>;
}
