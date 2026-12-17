"use client";
import { CaretRight, CheckCircle, Circle, SlidersHorizontal } from "@phosphor-icons/react";
import { useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { EmptyState, ListSkeleton } from "@/components/ui/list-states";
import {
  rowLate,
  workKindNames,
  type WorkKind,
  type WorkRow,
} from "@/features/my-work/lib/my-work-items";
import type { browserApi } from "@/lib/browser-api";
import { DuePromptReply } from "./due-prompt-reply";
import styles from "./my-work-list.module.css";

export type WorkReading = {
  name: string;
  loading: boolean;
  error: string;
  moreError?: string;
  more: boolean;
  busy?: boolean;
  retry: () => void;
  loadMore?: () => Promise<void>;
};
/** P35 groups for 待我处理; `extra` renders non-row items (e.g. 小Pai runs) inside a group. */
export type WorkGroup = {
  key: string;
  label: string;
  kinds: WorkKind[];
  /** `more`: nothing to list yet, but older records can still be read from the node. */
  extra?: (query: string) => { node: ReactNode; count: number; more?: boolean } | null;
};
/** What this list counts and what it says when empty; the default is the to-do wording (U9). */
export type WorkListWording = { unit: string; reading: string; emptyTitle: string; emptyHint: string };
const todoWording: WorkListWording = {
  unit: "需要关注", reading: "正在汇总待办", emptyTitle: "当前没有符合条件的工作",
  emptyHint: "新的任务、决定和验证分到你名下时会出现在这里。",
};
export function MyWorkList({
  api,
  rows,
  readings,
  groups,
  wording = todoWording,
  onOpenProject,
  onOpenRun,
  askAbout,
}: {
  api?: typeof browserApi;
  rows: WorkRow[];
  askAbout?: (row: WorkRow) => (() => void) | undefined;
  readings: WorkReading[];
  groups?: WorkGroup[];
  wording?: WorkListWording;
  onOpenProject: (categoryId: string, projectId: string) => void;
  onOpenRun: (runId: string, categoryId: string) => void;
}) {
  const [kind, setKind] = useState<WorkKind | "all">("all"),
    [period, setPeriod] = useState("all"),
    [query, setQuery] = useState("");
  const today = new Date(),
    day = (value: Date) =>
      `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, "0")}-${String(value.getDate()).padStart(2, "0")}`;
  const now = day(today);
  const end = new Date(today);
  end.setDate(today.getDate() + ((7 - today.getDay()) % 7));
  const filtered = rows.filter(
    (row) =>
      (kind === "all" || row.kind === kind) &&
      `${row.title} ${row.project}`
        .toLocaleLowerCase()
        .includes(query.trim().toLocaleLowerCase()) &&
      (period === "all" ||
        (period === "today"
          ? !!row.due && row.due <= now
          : period === "week"
            ? !!row.due && row.due > now && row.due <= day(end)
            : !row.due || row.due > day(end))),
  );
  const loading = readings.some((item) => item.loading);
  const incomplete = loading || readings.some((item) => item.error || item.more);
  // Undated items such as a 小Pai run follow the 稍后与未定 period, like undated rows.
  const extras = new Map(
    (groups ?? []).map((group) => [
      group.key,
      group.extra &&
      (kind === "all" || group.kinds.includes(kind as WorkKind)) &&
      (period === "all" || period === "later")
        ? group.extra(query.trim().toLocaleLowerCase())
        : null,
    ]),
  );
  const extraCount = [...extras.values()].reduce(
    (total, item) => total + (item?.count ?? 0),
    0,
  );
  const renderRow = (row: WorkRow) => {
    const ask = askAbout?.(row);
    return (
    <details key={row.id} className={styles.row}>
      <summary>
        <Circle size={14} className={styles.taskCircle} aria-hidden="true"/>
        <span className={styles.title} title={row.title}>
          {row.title}
        </span>
        <span className={styles.muted} title={row.project}>
          {row.project}
        </span>
        <span className={styles.state}>
          <small>{workKindNames[row.kind]}</small>
          {row.state}
        </span>
        <span
          className={styles.date}
          data-overdue={rowLate(row, today)}
          title={row.due ? `${row.dateKind} ${row.due}` : "尚未登记期限"}
        >
          {row.due ? `${row.dateKind} ${row.due.slice(5)}` : "—"}
        </span>
        <CaretRight size={12} aria-hidden="true"/>
      </summary>
      <div className={styles.detail}>
        <dl>
          {row.facts.map(([label, value], index) => (
            <div key={`${label}:${index}`}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        {"href" in row.target ? (
          <a href={row.target.href}>进入原工作</a>
        ) : (
          <Button
            size="xs"
            variant="outline"
            onClick={() => {
              const target = row.target;
              if ("runId" in target)
                onOpenRun(target.runId, target.categoryId);
              else if ("projectId" in target)
                onOpenProject(target.categoryId, target.projectId);
            }}
          >
            {"runId" in row.target ? "继续对话" : "进入项目办理"}
          </Button>
        )}
        {ask && <Button size="xs" variant="ghost" onClick={ask}>问小Pai</Button>}
        {row.duePrompt && api && row.categoryId && row.productId && row.projectId && (
          <DuePromptReply
            api={api}
            categoryId={row.categoryId}
            productId={row.productId}
            projectId={row.projectId}
            title={row.title}
            onOpenRun={onOpenRun}
            onFallbackAsk={ask}
          />
        )}
      </div>
    </details>
    );
  };
  const grouped = groups?.map((group) => ({
    group,
    rows: filtered.filter((row) => group.kinds.includes(row.kind)),
    extra: extras.get(group.key) ?? null,
  }));
  const ungrouped = groups
    ? filtered.filter((row) => !groups.some((group) => group.kinds.includes(row.kind)))
    : filtered;
  const shown = filtered.length + extraCount;
  const olderLeft = !!grouped?.some(({ extra }) => extra?.more);
  const countText = incomplete || (!shown && olderLeft)
    ? shown ? `已读到 ${shown} 项${wording.unit}` : loading ? wording.reading : "数量待确认"
    : `${shown} 项${wording.unit}`;
  return (
    <section className={styles.list} aria-label="责任与期限清单">
      <div className={styles.toolbar}><span>{countText}</span><details className={styles.filters}><summary aria-label="搜索与筛选我的工作" title="搜索与筛选"><SlidersHorizontal size={15}/></summary><div>
        <input
          type="search"
          aria-label="搜索我的工作"
          placeholder="搜索工作或项目"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <select
          aria-label="责任类型"
          value={kind}
          onChange={(event) => setKind(event.target.value as WorkKind | "all")}
        >
          <option value="all">全部类型</option>
          {(Object.entries(workKindNames) as [WorkKind, string][])
            .filter(([key]) => rows.some((row) => row.kind === key))
            .map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
        </select>
        <select
          aria-label="工作期限"
          value={period}
          onChange={(event) => setPeriod(event.target.value)}
        >
          <option value="all">全部期限</option>
          <option value="today">今日与逾期</option>
          <option value="week">本周剩余</option>
          <option value="later">稍后与未定</option>
        </select>
        </div></details>
      </div>
      {readings
        .filter((item) => item.error || item.moreError)
        .map((item) => (
          <div key={item.name} className={styles.notice} role="alert">
            {item.name}：{item.error || item.moreError}
            <Button
              size="xs"
              variant="ghost"
              onClick={item.error ? item.retry : () => void item.loadMore?.()}
            >
              重试
            </Button>
          </div>
        ))}
      {grouped?.map(({ group, rows: members, extra }) =>
        members.length || extra?.count || extra?.more ? (
          <section key={group.key} className={styles.group} aria-label={group.label}>
            <h3 className={styles.groupHeading}>{group.label}<span>{members.length + (extra?.count ?? 0) || ""}</span></h3>
            {extra?.node}
            {members.map(renderRow)}
          </section>
        ) : null,
      )}
      {ungrouped.map(renderRow)}
      {!shown && !olderLeft && (loading
        ? <ListSkeleton label="正在读取…" rows={3}/>
        : incomplete
          ? <p className={styles.notice} role="status">已加载记录中暂无匹配项；部分资料尚未取得。</p>
          : <EmptyState compact icon={<CheckCircle/>} title={query.trim() || kind !== "all" || period !== "all" ? "没有符合筛选条件的记录" : wording.emptyTitle} hint={query.trim() || kind !== "all" || period !== "all" ? "换一个关键词，或把类型和期限改回全部。" : wording.emptyHint}/>)}
      {readings.some((item) => item.more) && (
        <div className={styles.notice}>
          <Button
            variant="outline"
            size="xs"
            disabled={readings.some((item) => item.busy)}
            onClick={() =>
              void Promise.allSettled(
                readings
                  .filter((item) => item.more)
                  .map((item) => item.loadMore?.()),
              )
            }
          >
            加载更多工作
          </Button>
          <span>筛选作用于已加载记录</span>
        </div>
      )}
    </section>
  );
}
