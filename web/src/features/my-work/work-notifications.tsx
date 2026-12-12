"use client";

import { formatMoment } from "@/lib/format-time";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent as KeyEvent, type ReactNode } from "react";
import { Archive, ArrowLeft, ArrowSquareOut, At, Bell, CaretRight, Check, CheckCircle, Clock, EnvelopeSimple, Eye, FunnelSimple, Lightning, MagnifyingGlass, SealCheck, Sparkle, Tray, UserPlus } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { EmptyState, ListSkeleton } from "@/components/ui/list-states";
import type { browserApi } from "@/lib/browser-api";
import {
  headline, liveDelivery, notificationsPath, relativeTime, snoozeOptions, views,
  type LiveMode, type NotificationChannel, type NotificationCategory, type NotificationItem, type NotificationPage, type NotificationView,
} from "@/lib/notifications";
import { projectWorkspaceHref } from "@/lib/project-workspace-navigation";
import list from "./inbox.module.css";
import styles from "./work-notifications.module.css";

/**
 * A row from another feed (小Pai 待回复, 截止与跟进) shown inside this stream.
 * The owner keeps its own read/archive state; the stream only lays it out.
 */
export type StreamRow = {
  key: string;
  /** The filter chip it belongs to; rows without one show under 全部 only. */
  category?: NotificationCategory;
  source: string; icon: ReactNode;
  title: string; line?: string; project?: string;
  /** ISO time for the row; `when` overrides the relative label, `sortAt` the ordering. */
  at: string; when?: string; sortAt?: number;
  unread: boolean; archived?: boolean;
  /** Views (收件 / 已归档) the row appears in. */
  views: NotificationView[];
  search?: string;
  detail?: ReactNode;
  openLabel: string; href?: string | null; onOpen?: () => void;
  /** Marks the row read once it is looked at. */
  onSeen?: () => void;
  onToggleRead?: () => void; onArchive?: () => void;
  disabled?: boolean;
};
type Entry = StreamRow & { snooze?: "snooze" | "unsnooze"; snoozeTo?: (until: string) => void; unsnooze?: () => void; notification?: NotificationItem };

type Props = {
  channel?: NotificationChannel; digest?: boolean; api: typeof browserApi;
  onOpenTarget?: (href: string) => void; onUnread?: (count: number) => void;
  /** Leading control in the tool row (the inbox puts its segment switch here). */
  lead?: ReactNode;
  extra?: StreamRow[]; extraError?: string; onReadAllExtra?: (keys: string[]) => void;
  query?: string;
  empty?: { title: string; hint?: string; icon?: ReactNode };
};

export function targetHref(item: NotificationItem) {
  const product = item.project.product_id;
  if (!product) return null;
  if (item.reason === "proposal.approved") {
    return projectWorkspaceHref(item.project.category_id, product, item.project.id, "prep", "definition");
  }
  if (item.reason === "g0.open_item.assigned") {
    const base = projectWorkspaceHref(item.project.category_id, product, item.project.id, "tasks");
    const openItem = item.target?.subject_type === "open_item" ? item.target.subject_id : undefined;
    return openItem ? `${base}&openItem=${openItem}` : base;
  }
  if (item.reason === "change.self_approved") {
    return projectWorkspaceHref(item.project.category_id, product, item.project.id, "issues", "changes");
  }
  if (item.reason === "issue.reported") {
    return projectWorkspaceHref(item.project.category_id, product, item.project.id, "issues", "project-issues");
  }
  if (item.target?.view === "gates" || item.reason === "stage.condition.assigned") return projectWorkspaceHref(item.project.category_id, product, item.project.id, "gates");
  const view = item.subject_kind === "member_handover" ? "team" : item.target?.view === "tasks" || item.subject_kind === "work_task" ? "tasks" : "now";
  const href = projectWorkspaceHref(item.project.category_id, product, item.project.id, view);
  if (item.subject_kind === "work_task") return `${href}&task=${item.subject_id}`;
  if (item.target?.subject_type === "work_task" && item.target.subject_id) return `${href}&task=${item.target.subject_id}`;
  if (item.subject_kind === "thread" && item.thread_id) return `${href}&thread=${item.thread_id}`;
  return href;
}

/** Short source names, shared by the row label and the filter chips. */
const shortLabels: Record<NotificationCategory, string> = { mention: "提及", assigned: "分派", decide: "待确认", agent: "小Pai", follow: "关注" };
const chips: { id: NotificationCategory | "all"; label: string }[] = [
  { id: "all", label: "全部" }, { id: "mention", label: "提及" }, { id: "assigned", label: "分派" }, { id: "decide", label: "待确认" }, { id: "agent", label: "小Pai" },
];
function sourceOf(item: NotificationItem, channel: NotificationChannel): { label: string; icon: ReactNode } {
  if (channel === "automation") return { label: "自动化", icon: <Lightning /> };
  if (channel === "following") return { label: "关注", icon: <Eye /> };
  const icon = item.category === "mention" ? <At /> : item.category === "assigned" ? <UserPlus /> : item.category === "decide" ? <SealCheck /> : item.category === "agent" ? <Sparkle /> : item.category === "follow" ? <Eye /> : <Bell />;
  return { label: shortLabels[item.category] ?? item.category_label, icon };
}
const fullTime = (value: string) => formatMoment(value);
const typing = "input, textarea, select, [contenteditable=''], [contenteditable='true'], [role='menu']";
const sortTime = (row: StreamRow) => row.sortAt ?? Date.parse(row.at);
/** 今天 / 昨天 / 11 月 22 日 — the list reads as a day-by-day log. */
function dayLabel(time: number, now: Date) {
  const day = new Date(time), start = new Date(day), today = new Date(now);
  start.setHours(0, 0, 0, 0); today.setHours(0, 0, 0, 0);
  const days = Math.round((today.getTime() - start.getTime()) / 86400000);
  if (days <= 0) return "今天";
  if (days === 1) return "昨天";
  return `${day.getFullYear() === now.getFullYear() ? "" : `${day.getFullYear()} 年 `}${day.getMonth() + 1} 月 ${day.getDate()} 日`;
}
/** Who the row is from: the first actor's initial, else the source icon. */
const tone = (row: StreamRow) => row.category === "agent" ? "pai" : row.category === "mention" ? "mention" : row.category ? "person" : "system";
function Avatar({ row, small }: { row: Entry; small?: boolean }) {
  const who = row.notification?.actors[0]?.trim();
  return <span className={list.avatar} data-tone={tone(row)} data-size={small ? "sm" : undefined} aria-hidden="true">{who ? who.slice(0, 1).toUpperCase() : row.icon}</span>;
}
/** "许晴 等 2 人 发表了评论 · 3 条", with the people in bold. */
function Byline({ row }: { row: Entry }) {
  const item = row.notification;
  if (!item) return <><strong>{row.source}</strong>{row.category === "agent" && row.line ? ` ${row.line}` : ""}</>;
  // D396: a rule-triggered mention says whose rule 小Pai acted on, not just "小Pai".
  const who = item.signature?.trim() || (item.actors.length === 0 ? "有人" : item.actors.length === 1 ? item.actors[0] : `${item.actors[0]} 等 ${item.actors.length} 人`);
  return <><strong>{who}</strong> {item.reason_label}{item.event_count > 1 ? ` · ${item.event_count} 条` : ""}</>;
}
/** Where 打开 leads, said plainly. */
function openLabelOf(item: NotificationItem) {
  if (item.reason === "proposal.approved") return "打开产品定义";
  if (item.reason === "g0.open_item.assigned") return "处理遗留事项";
  if (item.reason === "issue.reported") return "查看问题";
  if (item.reason === "definition.self_reviewed") return "查看规格自审";
  if (item.reason === "stage.condition.assigned") return "查看阶段门禁";
  if (item.subject_kind === "member_handover") return "查看交接";
  if (item.subject_kind === "work_task" || item.target?.subject_type === "work_task") return "打开任务";
  if (item.subject_kind === "thread" && item.thread_id) return "打开讨论";
  return "打开项目";
}
/** Arrow keys walk a small menu; Escape closes it. */
function menuKeys(event: KeyEvent<HTMLElement>, close: () => void) {
  if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); }
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const items = [...event.currentTarget.querySelectorAll<HTMLElement>("button")], at = items.indexOf(document.activeElement as HTMLElement);
    items[(at + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus();
  }
}

/**
 * One notification stream with a reading pane: 提及我 / 分派给我 / 要我确认或决定 /
 * 关注的变化 (§8), live over SSE with a 30 s fallback (D74), plus rows lent by other feeds.
 * J/K or ↑/↓ move, Enter opens, E toggles read, H snoozes, Esc closes the pane.
 */
export function WorkNotifications({ api, onOpenTarget, onUnread, channel = "work", digest = false, lead, extra = [], extraError, onReadAllExtra, query = "", empty }: Props) {
  const [view, setView] = useState<NotificationView>(digest ? "digest" : "inbox"), [category, setCategory] = useState<NotificationCategory | "all">("all");
  const [page, setPage] = useState<NotificationPage | null>(null), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<LiveMode>("connecting"), [snoozing, setSnoozing] = useState<string | null>(null), [filtering, setFiltering] = useState(false);
  const [selected, setSelected] = useState("");
  const generation = useRef(0), reloadRef = useRef<() => void>(() => undefined), listRef = useRef<HTMLDivElement>(null);
  const load = useCallback(async () => {
    const mine = ++generation.current;
    try {
      const value = await api<NotificationPage>(notificationsPath(view, category, null, channel));
      if (mine !== generation.current) return;
      setPage(value); setError(""); onUnread?.(Object.values(value.unread).reduce((sum, count) => sum + count, 0));
    } catch (failure) { if (mine === generation.current) { setPage(null); setError(failure instanceof Error ? failure.message : "通知暂不可读。"); } }
  }, [api, view, category, onUnread, channel]);
  useEffect(() => { reloadRef.current = () => void load(); void Promise.resolve().then(load); }, [load]);
  useEffect(() => {
    if (typeof window === "undefined" || typeof EventSource === "undefined") return;
    const delivery = liveDelivery({ threads: () => [], onMode: setMode, onChange: () => reloadRef.current(), open: url => new EventSource(url) as never, poll: path => api(path) });
    return () => delivery.stop();
  }, [api]);
  const change = async (action: string, ids: string[], extraBody: Record<string, unknown> = {}) => {
    setBusy(true);
    try { await api("v1/personal/notifications/state", { notification_ids: ids, action, channel, ...extraBody }); setSnoozing(null); await load(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "未保存，请重试。"); }
    finally { setBusy(false); }
  };

  const now = new Date();
  const fromItem = (item: NotificationItem): Entry => {
    const source = sourceOf(item, channel), href = targetHref(item);
    return {
      key: `n:${item.id}`, notification: item, category: item.category, source: source.label, icon: source.icon,
      title: item.title, line: headline(item), project: item.project.name, at: item.last_at,
      unread: !item.read, archived: item.archived, views: [view], openLabel: openLabelOf(item), href,
      onSeen: () => void change("read", [item.id]),
      onToggleRead: item.archived ? undefined : () => void change(item.read ? "unread" : "read", [item.id]),
      onArchive: () => void change(item.archived ? "restore" : "archive", [item.id]),
      disabled: busy,
      snooze: view === "archived" || view === "digest" ? undefined : view === "snoozed" ? "unsnooze" : "snooze",
      snoozeTo: until => void change("snooze", [item.id], { snooze_until: until }),
      unsnooze: () => void change("unsnooze", [item.id]),
      detail: <NotificationDetail item={item} view={view} />,
    };
  };
  const needle = query.trim().toLocaleLowerCase();
  const rows: Entry[] = page ? [
    ...page.items.map(fromItem),
    ...extra.filter(row => row.views.includes(view) && (category === "all" || row.category === category)),
  ].filter(row => !needle || (row.search ?? [row.title, row.line, row.project, row.source].join(" ")).toLocaleLowerCase().includes(needle))
    .sort((a, b) => sortTime(b) - sortTime(a)) : [];
  const chosen = rows.find(row => row.key === selected);
  const chipCount = (id: NotificationCategory) => (page?.unread[id] ?? 0) + extra.filter(row => row.category === id && row.unread && row.views.includes("inbox")).length;

  function openEntry(row: Entry) {
    if (row.unread) row.onSeen?.();
    if (row.href) { if (onOpenTarget) onOpenTarget(row.href); else window.location.assign(row.href); }
    else row.onOpen?.();
  }
  function focusRow(key: string) {
    requestAnimationFrame(() => listRef.current?.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"] > button`)?.focus());
  }
  /** After a row leaves the current view, keep the reader on its neighbour. */
  function leave(row: Entry) {
    if (row.key !== selected) return;
    const index = rows.findIndex(item => item.key === row.key), next = rows[index + 1] ?? rows[index - 1];
    setSelected(next?.key ?? "");
  }
  const archive = (row: Entry) => { leave(row); row.onArchive?.(); };
  const snoozeTo = (row: Entry, until: string) => { leave(row); row.snoozeTo?.(until); };

  // Keyboard map; reads the latest rows through a ref so the listener stays mounted once.
  const latest = useRef({ rows, chosen, openEntry, focusRow, archive });
  useEffect(() => { latest.current = { rows, chosen, openEntry, focusRow, archive }; });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target instanceof HTMLElement ? event.target : null;
      if (target?.closest(typing) || document.querySelector("dialog[open]")) return;
      const { rows: current, chosen: row } = latest.current;
      const idle = !target || target === document.body, inList = !!target && !!listRef.current?.contains(target);
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
      const step = key === "j" || (key === "ArrowDown" && (idle || inList)) ? 1 : key === "k" || (key === "ArrowUp" && (idle || inList)) ? -1 : 0;
      if (step) {
        if (!current.length) return;
        event.preventDefault();
        const index = row ? current.findIndex(item => item.key === row.key) : -1;
        const next = current[index < 0 ? (step > 0 ? 0 : current.length - 1) : Math.min(current.length - 1, Math.max(0, index + step))];
        setSelected(next.key); latest.current.focusRow(next.key);
      } else if (key === "Enter" && row && (idle || (inList && target?.matches("[data-key] > button")))) {
        event.preventDefault(); latest.current.openEntry(row);
      } else if (key === "e" && row?.onToggleRead && !row.disabled) {
        event.preventDefault(); row.onToggleRead();
      } else if (key === "h" && row?.snooze === "snooze" && !row.disabled) {
        event.preventDefault(); setSnoozing(`detail:${row.key}`);
      } else if (key === "y" && row?.onArchive && !row.disabled) {
        event.preventDefault(); latest.current.archive(row);
      } else if (key === "Escape" && row && (idle || inList)) {
        event.preventDefault(); setSelected(""); latest.current.focusRow(row.key);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    if (snoozing) document.querySelector<HTMLElement>(`[data-snooze-menu="${CSS.escape(snoozing)}"] button`)?.focus();
  }, [snoozing]);
  useEffect(() => {
    if (filtering) document.querySelector<HTMLElement>("[data-filter-menu] [aria-checked='true']")?.focus();
  }, [filtering]);

  function actions(row: Entry, place: "row" | "detail", focusable: boolean) {
    const tab = focusable ? 0 : -1, menu = `${place}:${row.key}`, disabled = !!row.disabled || busy;
    // The reading pane spells the actions out; rows keep icons only.
    const size = place === "detail" ? "xs" : "icon-xs", text = (value: string) => place === "detail" ? <span className={list.actionText}>{value}</span> : null;
    return <>
      {row.onToggleRead && <Button size={size} variant="ghost" tabIndex={tab} disabled={disabled} aria-label={row.unread ? "标为已读" : "标为未读"} title={(row.unread ? "标为已读" : "标为未读") + "（E）"} onClick={() => row.onToggleRead?.()}>{row.unread ? <Check /> : <EnvelopeSimple />}{text(row.unread ? "已读" : "未读")}</Button>}
      {row.snooze === "unsnooze" && <Button size={size} variant="ghost" tabIndex={tab} disabled={disabled} aria-label="取消稍后提醒" title="取消稍后提醒" onClick={() => row.unsnooze?.()}><Clock weight="fill" />{text("取消提醒")}</Button>}
      {row.snooze === "snooze" && <span className={styles.snooze} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setSnoozing(value => value === menu ? null : value); }}>
        <Button size={size} variant="ghost" tabIndex={tab} disabled={disabled} aria-label="稍后提醒" title="稍后提醒（H）" aria-haspopup="menu" aria-expanded={snoozing === menu} onClick={() => setSnoozing(value => value === menu ? null : menu)}><Clock />{text("稍后提醒")}</Button>
        {snoozing === menu && <span className={styles.menu} role="menu" aria-label="稍后提醒" data-snooze-menu={menu} onKeyDown={event => menuKeys(event, () => { setSnoozing(null); if (place === "row") focusRow(row.key); })}>
          {snoozeOptions(now).map(option => <button key={option.id} type="button" role="menuitem" disabled={disabled} onClick={() => snoozeTo(row, option.until)}>{option.label}</button>)}
        </span>}
      </span>}
      {row.onArchive && <Button size={size} variant="ghost" tabIndex={tab} disabled={disabled} aria-label={row.archived ? "移回收件箱" : "归档"} title={row.archived ? "移回收件箱" : "归档（Y）"} onClick={() => archive(row)}><Archive />{text(row.archived ? "移回" : "归档")}</Button>}
    </>;
  }
  function openButton(row: Entry) {
    if (row.href) return <Button size="sm" asChild><a href={row.href} onClick={event => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) { if (row.unread) row.onSeen?.(); return; }
      event.preventDefault(); openEntry(row);
    }}>{row.openLabel}<ArrowSquareOut /></a></Button>;
    if (row.onOpen) return <Button size="sm" onClick={() => openEntry(row)}>{row.openLabel}</Button>;
    return null;
  }

  const title = channel === "work" ? "提及与工作" : channel === "automation" ? "其他通知" : digest ? "未读关注摘要" : "关注事项的变化";
  const emptyState = needle ? { icon: <MagnifyingGlass />, title: "没有匹配的通知", hint: "换个关键词再看看。" }
    : view === "snoozed" ? { icon: <Clock />, title: "没有稍后提醒的通知", hint: "按 H 或点时钟，把通知推迟到合适的时间。" }
    : view === "archived" ? { icon: <Archive />, title: "没有已归档的通知" }
    : view === "digest" ? { icon: <Tray />, title: "每日摘要里没有未读的关注变化" }
    : empty ?? (channel === "work"
      ? { icon: <CheckCircle />, title: "没有需要你处理的事。", hint: "提及你、分派给你、要你确认或验收的消息会出现在这里。" }
      : channel === "automation"
        ? { icon: <Tray />, title: "暂时没有其他通知。", hint: "任务到期、承诺提醒和外部等待通知会出现在这里。" }
        : { icon: <Tray />, title: "目前没有关注事项的变化。", hint: "你参与或关注的项目和事项有新进展时会出现在这里。" });
  const unreadRows = rows.filter(row => row.unread);
  const readAll = () => {
    const notices = unreadRows.flatMap(row => row.notification ? [row.notification.id] : []);
    if (needle) { if (notices.length) void change("read", notices); }
    else void change("read_all", [], category === "all" ? {} : { category });
    const lent = unreadRows.filter(row => !row.notification).map(row => row.key);
    if (lent.length) onReadAllExtra?.(lent);
  };
  const active = chosen?.key ?? rows[0]?.key;
  // Rows are newest first, so a day's rows are already together.
  const days: { label: string; rows: Entry[] }[] = [];
  for (const row of rows) {
    const label = dayLabel(sortTime(row), now), last = days[days.length - 1];
    if (last?.label === label) last.rows.push(row); else days.push({ label, rows: [row] });
  }
  // One quiet filter in place of the chip row and the view select.
  const kinds = channel === "work" ? chips : [];
  const shown = views.filter(item => item.id !== "digest");
  const filterText = [category !== "all" ? chips.find(item => item.id === category)?.label : "", view !== "inbox" ? shown.find(item => item.id === view)?.label : ""].filter(Boolean).join(" · ");
  const pick = (next: () => void) => { next(); setSelected(""); setFiltering(false); };
  return <section className={styles.page} aria-label={title}>
    <div className={styles.tools}>
      {lead}
      <span className={styles.spacer} />
      {mode !== "live" && <small className={styles.live} data-mode={mode} title="断线时改为每 30 秒刷新，恢复后补齐遗漏">{mode === "polling" ? "每 30 秒刷新" : "连接中"}</small>}
      {view === "inbox" && <Button size="xs" variant="ghost" disabled={busy || !unreadRows.length} onClick={readAll}><Check />全部已读</Button>}
      {!digest && <span className={styles.snooze} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFiltering(false); }}>
        <Button size="xs" variant="ghost" className={styles.filter} data-active={!!filterText} aria-label={filterText ? `筛选通知：${filterText}` : "筛选通知"} aria-haspopup="menu" aria-expanded={filtering} onClick={() => setFiltering(value => !value)}><FunnelSimple />{filterText || "筛选"}</Button>
        {filtering && <span className={styles.menu} role="menu" aria-label="筛选通知" data-filter-menu="" onKeyDown={event => menuKeys(event, () => setFiltering(false))}>
          {kinds.length > 0 && <span className={styles.menuLabel}>类型</span>}
          {kinds.map(item => <button key={item.id} type="button" role="menuitemradio" aria-checked={category === item.id} onClick={() => pick(() => setCategory(item.id))}>
            <span>{item.label}</span>{item.id !== "all" && chipCount(item.id) ? <span className={styles.count}>{chipCount(item.id)}</span> : null}
          </button>)}
          <span className={styles.menuLabel}>显示</span>
          {shown.map(item => <button key={item.id} type="button" role="menuitemradio" aria-checked={view === item.id} onClick={() => pick(() => setView(item.id))}><span>{item.label}</span></button>)}
        </span>}
      </span>}
    </div>
    {error && <p role="alert" className={styles.error}>{error}</p>}
    {extraError && <p role="alert" className={styles.error}>{extraError}</p>}
    {!page ? <ListSkeleton label="正在读取通知…" rows={4} /> : !rows.length ? <div className={styles.emptyPanel}><EmptyState icon={emptyState.icon} title={emptyState.title} hint={emptyState.hint} /></div> :
      <div className={list.split} data-selected={!!chosen}>
        <div className={`${list.conversations} ${list.noteList}`} ref={listRef}>
          {days.map(day => <div key={day.label} role="group" aria-label={day.label}>
            <p className={list.day} aria-hidden="true">{day.label}</p>
            <ul className={list.list} aria-label={`${title} · ${day.label}`}>
              {day.rows.map(row => <li key={row.key} data-key={row.key} className={list.item} data-selected={row.key === chosen?.key} data-unread={row.unread}>
                <button type="button" className={`${list.row} ${list.noteRow}`} tabIndex={row.key === active ? 0 : -1} aria-current={row.key === chosen?.key || undefined}
                  aria-label={`${row.source}：${row.title}${row.unread ? "（未读）" : ""}`}
                  onClick={() => { setSelected(row.key); if (row.unread) row.onSeen?.(); }}
                  onDoubleClick={() => openEntry(row)}>
                  <span className={list.dot} aria-hidden="true" />
                  <Avatar row={row} />
                  <span className={list.rowBody}>
                    <span className={list.rowTop}><span className={list.title}>{row.title}</span><time className={list.when} dateTime={row.at}>{row.when ?? relativeTime(row.at, now)}</time></span>
                    {row.line && <span className={list.summary}>{row.line}</span>}
                    <span className={list.tag} data-tone={tone(row)}>{[row.source, row.project].filter(Boolean).join(" · ")}</span>
                  </span>
                </button>
                <div className={list.rowActions}>{actions(row, "row", row.key === active)}</div>
              </li>)}
            </ul>
          </div>)}
          <p className={list.keyHints} aria-hidden="true"><span><kbd>J</kbd><kbd>K</kbd> 移动</span><span><kbd>Enter</kbd> 打开</span><span><kbd>E</kbd> 已读</span><span><kbd>H</kbd> 稍后提醒</span><span><kbd>Y</kbd> 归档</span></p>
        </div>
        <section className={list.detail} aria-label="通知内容">{chosen ? <>
          <header className={list.noteBar}>
            <Button className={list.back} size="icon-xs" variant="ghost" aria-label="返回通知列表" onClick={() => { setSelected(""); focusRow(chosen.key); }}><ArrowLeft /></Button>
            <p className={list.crumbs}>{chosen.project && <><span>{chosen.project}</span><CaretRight aria-hidden="true" /></>}<span className={list.crumbSource}>{chosen.icon}{chosen.source}</span></p>
            <div className={list.detailActions}>{actions(chosen, "detail", true)}</div>
          </header>
          <div className={list.reading}>
            <article className={list.readingInner}>
              <div>
                <h2 className={list.noteTitle}>{chosen.title}</h2>
                <p className={list.byline}><Avatar row={chosen} small /><span><Byline row={chosen} /><span className={list.bylineTime}> · <time dateTime={chosen.at} title={fullTime(chosen.at)}>{chosen.when ?? fullTime(chosen.at)}</time></span></span></p>
              </div>
              {chosen.detail}
              {(chosen.href || chosen.onOpen) && <div className={list.noteActions}>{openButton(chosen)}</div>}
            </article>
          </div>
        </> : <div className={list.detailEmpty}><Tray size={22} /><p>选择一条通知查看详情</p></div>}</section>
      </div>}
  </section>;
}

/** What the title and byline leave out: the quoted text, and when a merged or snoozed row began or returns. */
function NotificationDetail({ item, view }: { item: NotificationItem; view: NotificationView }) {
  const merged = item.event_count > 1, until = view === "snoozed" ? item.snoozed_until : null;
  return <>
    {item.snippet && <blockquote className={list.quote}>{item.snippet}</blockquote>}
    {(merged || until) && <dl className={list.facts}>
      {merged && <><dt>合并</dt><dd>{item.event_count} 条</dd><dt>首次</dt><dd>{fullTime(item.first_at)}</dd></>}
      {until && <><dt>提醒</dt><dd>{fullTime(until)}</dd></>}
    </dl>}
  </>;
}
