"use client";

import { formatMoment } from "@/lib/format-time";
import { useState } from "react";
import { avatarStyle } from "@/components/ui/list-rows";
import { ArrowRight, ArrowClockwise, Clock, Sparkle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { ListSkeleton } from "@/components/ui/list-states";
import { activityRunStates, projectActivityHref, useProjectActivity, type ProjectActivityItem } from "@/features/projects/lib/project-activity";
import type { ProjectWorkApi, WorkScope } from "@/lib/project-work";
import styles from "./project-activity.module.css";

const when = (value: string) => formatMoment(value);
function Moment({ value }: { value: string }) { return <time dateTime={value}>{when(value)}</time>; }
function Activity({ item, scope, onOpenRun, compact = false }: { item: ProjectActivityItem; scope: WorkScope; onOpenRun?: (id: string) => void; compact?: boolean }) {
  const runEvent = item.record_kind === "run_event";
  const actor = item.actor.name ?? "未知成员";
  const detail = <>
    {item.subject.title && item.subject.title !== item.summary && <p className={styles.title}>{item.subject.title}</p>}
    <dl className={styles.facts}>
      <dt>操作人</dt><dd>{item.actor.kind === "ai" ? `小Pai（${actor}）` : actor}</dd>
      {item.requester.id !== item.actor.id && <><dt>发起人</dt><dd>{item.requester.name ?? "未知成员"}</dd></>}
      {runEvent && item.status !== null && <><dt>状态</dt><dd>{activityRunStates[item.status]}</dd></>}
      {item.occurred_at && item.occurred_at !== item.recorded_at && <><dt>发生时间</dt><dd><Moment value={item.occurred_at}/></dd></>}
      {item.next_steps && <><dt>下一步</dt><dd>{item.next_steps}</dd></>}
      {item.sources.length > 0 && <><dt>依据</dt><dd>{item.sources.length} 份资料</dd></>}
    </dl>
    {(item.link || (item.run_id && onOpenRun)) && <div className={styles.actions}>{item.link && <a href={projectActivityHref(scope, item.link.view)}>{item.link.label}<ArrowRight size={14} aria-hidden="true"/></a>}{item.run_id && onOpenRun && <Button variant="outline" onClick={() => onOpenRun(item.run_id!)}>查看小Pai对话</Button>}</div>}
  </>;
  if (compact) return <li className={styles.compactItem}><details>
    <summary className={styles.compactSummary}><span className={`${styles.actorMark} workspace-avatar`} data-ai={item.actor.kind === "ai" || undefined} aria-hidden="true" style={item.actor.kind === "ai" ? undefined : avatarStyle(actor)}>{item.actor.kind === "ai" ? <Sparkle size={13}/> : actor.slice(0, 1)}</span><span className={styles.compactText}><span className={styles.actorName}>{item.actor.kind === "ai" ? "小Pai" : actor}</span><span>{item.summary}</span></span><Moment value={item.recorded_at}/></summary>
    <div className={styles.expanded}>{detail}</div>
  </details></li>;
  return <li className={styles.item}>
    <div className={styles.line}><span className={styles.badge}>{item.actor.kind === "ai" ? <><Sparkle size={13} aria-hidden="true"/>小Pai</> : actor}</span><span className={styles.clock}><Clock size={13} aria-hidden="true"/><Moment value={item.recorded_at}/></span></div>
    <h3>{item.summary}</h3>{detail}
  </li>;
}
/** `limit` shows only the newest entries (the overview); the full, pageable feed opens in the side panel. */
export function ProjectActivity({ api, scope, readVersion = 0, onOpenRun, compact = false, limit }: { api: ProjectWorkApi; scope: WorkScope; readVersion?: number; onOpenRun?: (id: string) => void; compact?: boolean; limit?: number }) {
  const state = useProjectActivity(api, scope, readVersion);
  const [showAll, setShowAll] = useState(false);
  const rawItems = state.page?.items ?? [];
  const businessOnly = compact && !!limit ? rawItems.filter(item => item.record_kind !== "run_event") : rawItems;
  const sourceItems = compact && !!limit && businessOnly.length > 0 ? businessOnly : rawItems;
  const items = limit ? sourceItems.slice(0, limit) : sourceItems;
  const hasMore = !!state.page && !!limit && (rawItems.length > items.length || !!state.page.next_cursor);
  return <section className={`${styles.root} ${compact ? styles.compact : ""}`} aria-label="项目动态" aria-busy={state.status === "loading" || state.loadingMore}>
    <header className={styles.heading}><div><h2 className={compact ? "sr-only" : undefined}>项目动态</h2></div><Button size={compact ? "xs" : "default"} variant={compact ? "ghost" : "outline"} onClick={state.refresh}><ArrowClockwise size={14} aria-hidden="true"/>刷新动态</Button></header>
    {state.status === "loading" && <ListSkeleton label="正在读取项目动态…" rows={3}/>}
    {state.status === "error" && <p className={styles.error} role="alert">没能读取项目动态：{state.error}</p>}
    {state.status === "ready" && state.page && <>{state.page.items.length === 0 ? <p className={styles.notice}>还没有动态。</p> : <ol className={styles.list}>{items.map(item => <Activity key={item.id} item={item} scope={scope} onOpenRun={onOpenRun} compact={compact}/>)}</ol>}{hasMore && <button type="button" className={styles.showAll} onClick={() => setShowAll(true)}>查看全部动态<ArrowRight size={13} aria-hidden="true"/></button>}{!limit && state.moreError && <p className={styles.error} role="alert">加载更多失败：{state.moreError}</p>}{!limit && state.page.next_cursor && <div><Button size={compact ? "xs" : "default"} variant={compact ? "ghost" : "outline"} disabled={state.loadingMore} onClick={() => void state.loadMore()}>{state.loadingMore ? "正在加载…" : state.moreError ? "重试加载更多" : "加载更多动态"}</Button></div>}</>}
    {showAll && <DetailSheet title="项目动态" onClose={() => setShowAll(false)}><ProjectActivity compact api={api} scope={scope} readVersion={readVersion} onOpenRun={onOpenRun}/></DetailSheet>}
  </section>;
}
