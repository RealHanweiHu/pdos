"use client";

import { formatDay, localHour, weekdayText } from "@/lib/format-time";
import { useEffect, useState, type ReactNode } from "react";
import { ArrowRight, FileText } from "@phosphor-icons/react";
import type { browserApi } from "@/lib/browser-api";
import { readRunActivity, type ActivityRun } from "@/lib/portfolio-reads";
import { commitmentRows, receivedRows, workKindNames, type WorkKind, type WorkRow } from "@/features/my-work/lib/my-work-items";
import { usePersonalProjectWork } from "@/features/my-work/lib/personal-project-work";
import { boardPlacement, usePersonalBoards, type BoardPlacement, type PersonalBoards } from "@/features/my-work/lib/personal-boards";
import { decisionTitle, runTitle, type RunDecision } from "@/features/my-work/lib/run-decisions";
import { useMyWorkPromises } from "./my-work-promises";
import { MyWorkContinue } from "./my-work-continue";
import styles from "./my-work-overview.module.css";

/**
 * 我的工作 · 总览: first the three boards 要我拍板 / 要我干活 / 等别人 (daily PM load, D670 batch),
 * then the earlier design C (four counts, this week, 继续 and 承诺) folded under 更多.
 * It only lays out rows the page already read; it fetches nothing and decides nothing.
 */

export type OverviewGroup = "attention" | "task" | "pai" | "promise";
export type ContinueItem = { id: string; title: string; meta: string; onOpen: () => void };

const groupOf: Record<WorkKind, OverviewGroup> = {
  decide: "attention", receive: "attention", verify: "attention", external: "attention", risk: "attention",
  task: "task", pai: "pai", commitment: "promise", received: "promise", test: "promise",
};
/** Daily boards: what waits on my call, what is mine to do, and what I wait on from others. */
export type Board = "decide" | "do" | "wait";
export const boardOf: Record<WorkKind, Board> = {
  decide: "decide", pai: "decide",
  receive: "do", task: "do", verify: "do", risk: "do", commitment: "do", test: "do",
  external: "wait", received: "wait",
};
const boards: { key: Board; title: string; note: string; empty: string; group: OverviewGroup }[] = [
  { key: "decide", title: "要我拍板", note: "审批与小Pai 草案", empty: "暂无待拍板事项", group: "attention" },
  { key: "do", title: "要我干活", note: "待承接、任务、验证与承诺", empty: "暂无待办任务", group: "task" },
  { key: "wait", title: "等别人", note: "外部回复与对方承诺", empty: "暂无等待事项", group: "promise" },
];
/** Rows per board, overdue and soonest first; rows without a date keep their order after them. */
export function boardRows(rows: WorkRow[], placement?: BoardPlacement | null) {
  const grouped: Record<Board, WorkRow[]> = { decide: [], do: [], wait: [] };
  for (const row of rows) {
    if (!placement) { grouped[boardOf[row.kind]].push(row); continue; }
    // P236: the server lists one row per responsibility; a row it left out is covered by another,
    // unless its queue was cut short on the server, where the page's own placement stands.
    const place = placement.placed.get(row.id);
    if (place) grouped[place.board].push(row.due || !place.due ? row : { ...row, due: place.due.length === 10 ? place.due : localDay(new Date(place.due)) });
    else if (placement.unsure.has(row.kind)) grouped[boardOf[row.kind]].push(row);
  }
  for (const list of Object.values(grouped)) list.sort((a, b) => a.due && b.due ? a.due.localeCompare(b.due) : a.due ? -1 : b.due ? 1 : 0);
  return grouped;
}
const weekNames = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

function localDay(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

/** Monday to Sunday of the week holding `now`; overdue rows sit on today so nothing slips off the strip. */
export function weekOf(rows: WorkRow[], now: Date) {
  const today = localDay(now), monday = new Date(now);
  monday.setHours(12, 0, 0, 0);
  monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7));
  const days = weekNames.map((name, index) => {
    const date = new Date(monday);
    date.setDate(monday.getDate() + index);
    const day = localDay(date);
    return { name, day, date: date.getDate(), today: day === today, rows: [] as { row: WorkRow; overdue: boolean }[] };
  });
  for (const row of rows) {
    if (!row.due) continue;
    const overdue = row.due < today, slot = days.find(item => item.day === (overdue ? today : row.due));
    slot?.rows.push({ row, overdue });
  }
  return days;
}

function Stat({ label, value, sub, tone, pending, onPick }: { label: string; value: number | null; sub: string; tone?: "primary"; pending?: boolean; onPick?: () => void }) {
  // A number that is not final is not shown: neither a zero nor a count that may still grow (D796).
  const unknown = value === null || pending && !value;
  const body = <>
    <span className={styles.statLabel}>{label}</span>
    <span className={styles.statValue} data-unknown={unknown || undefined}>{unknown ? "—" : value}</span>
    <span className={styles.statSub}>{unknown ? "正在读取…" : sub}</span>
  </>;
  return onPick
    ? <button type="button" className={styles.stat} data-tone={value ? tone : undefined} onClick={onPick}>{body}</button>
    : <div className={styles.stat} data-tone={value ? tone : undefined}>{body}</div>;
}

function Section({ title, note, more, children }: { title: string; note?: string; more?: { label: string; onClick: () => void }; children: ReactNode }) {
  return <section className={styles.section} aria-label={title}>
    <header className={styles.sectionHead}>
      <h2>{title}</h2>
      {note && <span>{note}</span>}
      {more && <button type="button" className={styles.more} onClick={more.onClick}>{more.label}<ArrowRight /></button>}
    </header>
    {children}
  </section>;
}

export function MyWorkOverview({ name, rows, promises, continueItems = [], continueSlot, pending = false, totals, problems = [], now = new Date(), onOpen, onPick, onCalendar, onAllContinue, onAdvancedToggle }: {
  name: string;
  /**
   * The server's counts (D794/D796), the same ones 小Pai reads. Omitted: count the rows given
   * (no server read in this view). Null: the counts are not known yet, so no number is shown
   * while rows are still arriving.
   */
  totals?: Pick<PersonalBoards, "counts" | "kinds" | "boards" | "truncated"> | null;
  /** Replaces the 继续提案 column with the page's own section (it hides itself when empty). */
  continueSlot?: ReactNode;
  /** Some reads are still running: counts may grow, so say so instead of claiming zero. */
  pending?: boolean;
  problems?: string[];
  /** What is mine to handle now (decide / receive / verify / tasks / 小Pai). */
  rows: WorkRow[];
  /** 我答应的 and 答应我的. */
  promises: WorkRow[];
  continueItems?: ContinueItem[];
  now?: Date;
  onOpen: (row: WorkRow) => void;
  onPick?: (group: OverviewGroup) => void;
  onCalendar?: () => void;
  onAllContinue?: () => void;
  onAdvancedToggle?: (open: boolean) => void;
}) {
  const today = localDay(now);
  // D799: the shared short form ("11月29日"); this page used to write "11-29".
  const shortDate = (day: string) => formatDay(day, { now });
  const all = [...rows, ...promises];
  const of = (...kinds: WorkKind[]) => all.filter(row => kinds.includes(row.kind));
  const decisions = of("decide", "pai"), tasks = of("task", "risk"), promised = all.filter(row => groupOf[row.kind] === "promise");
  const soonest = (list: WorkRow[]) => list.map(row => row.due).filter((due): due is string => !!due).sort()[0];
  const dueText = (list: WorkRow[], empty: string) => {
    const due = soonest(list);
    if (!due) return list.length ? "都没有期限" : empty;
    return due < today ? `最早一件已逾期（${shortDate(due)}）` : due === today ? "最早一件今天到期" : `最早一件 ${shortDate(due)} 到期`;
  };
  const late = promised.filter(row => row.due && row.due < today).length;
  const hour = localHour(now), greeting = hour < 5 ? "夜深了" : hour < 11 ? "早上好" : hour < 13 ? "中午好" : hour < 18 ? "下午好" : "晚上好";
  const days = weekOf(rows.concat(promises), now);
  const pick = (group: OverviewGroup) => onPick ? () => onPick(group) : undefined;
  const board = boardRows([...rows, ...promises], boardPlacement(totals));
  const boardCount = (key: Board, listed: number) => totals === undefined ? (pending && !listed ? null : listed) : totals ? totals.counts[key] : null;
  const kinds = totals?.kinds;
  const groupCount = (listed: number, sum: (kinds: PersonalBoards["kinds"]) => number) => totals === undefined ? listed : kinds ? sum(kinds) : null;
  const reading = totals === undefined ? pending : totals === null;

  return <div className={styles.page}>
    <p className={styles.greeting}>{formatDay(now, { now })}{weekdayText(now)} · {greeting}，{name}{reading ? <span role="status"> · 正在读取…</span> : null}</p>
    {problems.map(text => <p key={text} role="status" className={styles.problem}>{text}</p>)}

    <div className={styles.boards}>
      {boards.map(item => {
        const list = board[item.key], total = boardCount(item.key, list.length);
        return <section key={item.key} className={styles.board} aria-label={item.title} data-board={item.key}>
          <header className={styles.boardHead}>
            <h2>{item.title}</h2>
            <span className={styles.boardCount} data-unknown={total === null || undefined}>{total ?? "—"}</span>
            {onPick && (total ?? list.length) > 5 && <button type="button" className={styles.more} onClick={() => onPick(item.group)}>全部<ArrowRight /></button>}
          </header>
          <p className={styles.boardNote}>{item.note}</p>
          {list.length ? <ul className={styles.boardList}>
            {list.slice(0, 5).map(row => {
              const late = !!row.due && row.due < today;
              return <li key={row.id}><button type="button" className={styles.boardRow} onClick={() => onOpen(row)}>
                <span className={styles.boardTitle}>{row.title}</span>
                <span className={styles.boardMeta}>{workKindNames[row.kind]}{row.project ? ` · ${row.project}` : ""}{row.due ? <span data-late={late || undefined}> · {late ? "逾期 " : ""}{shortDate(row.due)}</span> : null}</span>
              </button></li>;
            })}
          </ul> : <p className={styles.empty}>{pending || total === null || total > 0 ? "正在读取…" : item.empty}</p>}
          {list.length > 0 && (total ?? list.length) > Math.min(list.length, 5) && <p className={styles.boardRest}>还有 {(total ?? list.length) - Math.min(list.length, 5)} 项</p>}
        </section>;
      })}
    </div>

    <details className={styles.advanced} onToggle={event => onAdvancedToggle?.(event.currentTarget.open)}>
      <summary>更多：分类计数、本周安排、继续提案与承诺</summary>
      <div className={styles.advancedBody}>
    <div className={styles.stats}>
      {/* U8: the same names, in the same order, as the groups of 待我处理; together they add up to the three boards. */}
      <Stat pending={pending} label="要我决定" value={groupCount(decisions.length, k => k.decide + k.pai)} sub={dueText(decisions, "没有等你决定的事")} tone="primary" onPick={pick("attention")} />
      <Stat pending={pending} label="要我接收" value={groupCount(of("receive").length, k => k.receive)} sub={dueText(of("receive"), "没有等你接收的成果")} tone="primary" onPick={pick("attention")} />
      <Stat pending={pending} label="要我验证" value={groupCount(of("verify").length, k => k.verify)} sub={dueText(of("verify"), "没有等你验证的事")} onPick={pick("attention")} />
      <Stat pending={pending} label="我的任务" value={groupCount(tasks.length, k => k.task + k.risk)} sub={tasks[0]?.title ?? "没有进行中的任务"} onPick={pick("task")} />
      <Stat pending={pending} label="等外部回复" value={groupCount(of("external").length, k => k.external)} sub={dueText(of("external"), "没有在等的外部回复")} onPick={pick("attention")} />
      <Stat pending={pending} label="承诺" value={groupCount(promised.length, k => k.commitment + k.received + k.test)} sub={late ? `${late} 项已过承诺日` : dueText(promised, "没有在途的承诺")} onPick={pick("promise")} />
    </div>

    <Section title="本周" note={`${shortDate(days[0].day)} 至 ${shortDate(days[6].day)}`} more={onCalendar && { label: "打开日历", onClick: onCalendar }}>
      <ol className={styles.week}>
        {days.map(day => <li key={day.day} className={styles.day} data-today={day.today || undefined} aria-label={`${day.name} ${shortDate(day.day)}${day.today ? "（今天）" : ""}`}>
          <span className={styles.dayHead}><span>{day.name}</span><span>{day.date}</span></span>
          {day.rows.slice(0, 3).map(({ row, overdue }) => <button key={row.id} type="button" className={styles.event} data-overdue={overdue || undefined} onClick={() => onOpen(row)}>
            <span className={styles.eventTitle}>{row.title}</span>
            <span className={styles.eventMeta}><span className={styles.dot} data-group={groupOf[row.kind]} />{overdue ? `逾期 · ${shortDate(row.due ?? today)}` : workKindNames[row.kind]}{row.project ? ` · ${row.project}` : ""}</span>
          </button>)}
          {day.rows.length > 3 && <span className={styles.moreDay}>还有 {day.rows.length - 3} 项</span>}
        </li>)}
      </ol>
    </Section>

    <div className={styles.columns}>
      {continueSlot !== undefined ? <div className={styles.slot}>{continueSlot}</div> : <Section title="继续提案" more={onAllContinue && { label: "全部提案", onClick: onAllContinue }}>
        {continueItems.length ? <ul className={styles.cards}>
          {continueItems.slice(0, 4).map(item => <li key={item.id}><button type="button" className={styles.card} onClick={item.onOpen}>
            <span className={styles.cardIcon} aria-hidden="true"><FileText /></span>
            <span className={styles.cardBody}><span>{item.title}</span><span>{item.meta}</span></span>
          </button></li>)}
        </ul> : <p className={styles.empty}>没有要继续的草稿提案。</p>}
      </Section>}
      <Section title="承诺" more={onPick && promised.length > 3 ? { label: "全部", onClick: () => onPick("promise") } : undefined}>
        {promised.length ? <ul className={styles.cards}>
          {promised.slice(0, 4).map(row => <li key={row.id}><button type="button" className={styles.promise} onClick={() => onOpen(row)}>
            <span className={styles.pill} data-kind={row.kind === "received" ? "theirs" : "mine"}>{row.kind === "received" ? "答应我" : "我答应"}</span>
            <span className={styles.promiseText}>{row.party ? `${row.party.replace(/^我 → |→ 我$/, "").trim()} · ` : ""}{row.title}</span>
            <span className={styles.promiseDue} data-late={!!row.due && row.due < today || undefined}>{row.due ? shortDate(row.due) : "未定"}</span>
          </button></li>)}
        </ul> : <p className={styles.empty}>{pending ? "正在读取承诺…" : "没有在途的承诺。"}</p>}
      </Section>
    </div>
      </div>
    </details>
  </div>;
}

/**
 * 小Pai runs waiting on me, as rows the overview can count and open: those with candidates or
 * questions to decide, and those paused for my reply (the same runs the inbox lists). One row per run.
 */
export function paiRows(decisions: RunDecision[], waiting: ActivityRun[] = []): WorkRow[] {
  const rows = new Map<string, WorkRow>();
  const add = (id: string, title: string, project: string, categoryId: string, state: string) => {
    if (!rows.has(id)) rows.set(id, { id: `pai:${id}`, title, project, kind: "pai", state, due: null, dateKind: "", facts: [], target: { runId: id, categoryId } });
  };
  for (const run of decisions) add(run.run_id, decisionTitle(run), run.category?.name ?? "个人对话", run.category?.id ?? "", "等你决定");
  for (const run of waiting) add(run.run_id, runTitle(run.goal), run.categoryName || "个人对话", run.categoryId, "等你回复");
  return [...rows.values()];
}

/**
 * The page's mount point: it reads the promises the 待我处理 view does not load,
 * and borrows the page's own 继续提案 section. Everything else comes from the page.
 */
export function MyWorkOverviewPanel({ api, session, reload, rows, decisionRuns, waitingRuns, waitingLoaded, waitingError, categories, pending, problems, onOpen, onPick, onCalendar }: {
  api: typeof browserApi;
  session: { name: string; principal_id: string };
  reload: number;
  rows: WorkRow[];
  decisionRuns: RunDecision[];
  waitingRuns?: ActivityRun[];
  waitingLoaded?: boolean;
  waitingError?: string;
  categories?: { id: string; name: string }[];
  pending?: boolean;
  problems?: string[];
  onOpen: (row: WorkRow) => void;
  onPick?: (group: OverviewGroup) => void;
  onCalendar?: () => void;
}) {
  // Start the shared server boards read before sibling queue hooks so they reuse the same snapshot.
  const boards = usePersonalBoards(api, session.principal_id, reload);
  const mine = usePersonalProjectWork(api, session.principal_id, reload, "commitments");
  const theirs = usePersonalProjectWork(api, session.principal_id, reload, "received");
  const starts = useMyWorkPromises(api, session.principal_id, reload);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [waiting, setWaiting] = useState<{ key: string; runs: ActivityRun[]; error: string } | null>(null);
  const key = `${session.principal_id}:${reload}`;
  const externalWaiting = waitingRuns !== undefined;
  useEffect(() => {
    if (externalWaiting) return;
    let live = true;
    void readRunActivity(api, true).then(runs => { if (live) setWaiting({ key, runs, error: "" }); }, () => { if (live) setWaiting({ key, runs: [], error: "等你回复的小Pai 对话暂不可读。" }); });
    return () => { live = false; };
  }, [api, key, externalWaiting]);
  const paused = externalWaiting ? (waitingLoaded ? waitingRuns : null) : (waiting?.key === key ? waiting.runs : null);
  const loading = mine.status === "loading" || theirs.status === "loading" || (starts.totalRecords === null && !starts.error) || !paused;
  const pausedError = externalWaiting ? (waitingError ?? "") : (waiting?.key === key ? waiting.error : "");
  const failed = [mine.error, theirs.error, starts.error, pausedError].filter(Boolean);
  return <MyWorkOverview name={session.name} rows={[...rows, ...paiRows(decisionRuns, paused ?? [])]}
    promises={[...commitmentRows(mine.items, starts.items), ...receivedRows(theirs.items)]}
    pending={pending || loading} problems={[...(problems ?? []), ...failed, ...(boards.error ? [boards.error] : [])]}
    totals={boards.status === "failed" ? undefined : boards.page}
    onAdvancedToggle={open => { if (open) setAdvancedOpen(true); }}
    continueSlot={<MyWorkContinue api={api} principalId={session.principal_id} reload={reload} enabled={advancedOpen} categories={categories} />}
    onOpen={onOpen} onPick={onPick} onCalendar={onCalendar} />;
}
