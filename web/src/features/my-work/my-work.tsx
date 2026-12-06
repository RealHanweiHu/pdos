"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { ArrowClockwise, CalendarBlank, Rows, ListBullets } from "@phosphor-icons/react";
import { MonthCalendar, Swimlanes, type CalendarEvent, type Lane, type VizTone } from "@/components/ui/viz";
import { OverflowMenu } from "@/components/ui/overflow-menu";
import { Button } from "@/components/ui/button";
import { ExportButton } from "@/features/exports/export-button";
import { exportHref } from "@/features/exports/lib/export-download";
import {
  myOpenItems,
  readRunActivity,
  readWorkPortfolio,
  workPortfolioFromPage,
  type ActivityRun,
  type MyOpenItem,
  type WorkPortfolio,
} from "@/lib/portfolio-reads";
import { boardsReadKey, readPersonalBoards } from "@/features/my-work/lib/personal-boards";
import type { PaiContext } from "@/features/xiaopai/pai-rail";
import { clearBrowserReadCache, type browserApi } from "@/lib/browser-api";
import { useMyWorkPromises } from "./my-work-promises";
import { usePersonalProjectWork } from "@/features/my-work/lib/personal-project-work";
import { MyWorkList, type WorkGroup, type WorkListWording, type WorkReading } from "./my-work-list";
import { usePersonalAttention } from "@/features/my-work/lib/personal-attention";
import {
  responsibilityRows,
  commitmentRows,
  receivedRows,
  taskRow,
  sortWorkRows,
  workKindNames,
  type WorkRow,
} from "@/features/my-work/lib/my-work-items";
import { decideTarget, decisionTitle, listedRun, useRunDecisions } from "@/features/my-work/lib/run-decisions";
import { useMemoryReview } from "@/features/my-work/lib/memory-review";
import { RecentAccess } from "./recent-access";
import { MyWorkContinue } from "./my-work-continue";
import styles from "./my-work.module.css";
import { HandoverItems } from "./handover-items";
import { GettingStarted } from "./getting-started";
import { MyWorkOverviewPanel, paiRows } from "./my-work-overview";

// Keep 待我处理-only panels out of the default 总览 chunk.
const MemoryReview = dynamic(() => import("@/features/my-work/memory-review").then(m => m.MemoryReview));
const RunDecisions = dynamic(() => import("./run-decisions").then(m => m.RunDecisions));

type Api = typeof browserApi;
type TaskPeriod = "today" | "week" | "later";
type View = "overview" | "active" | "commitments" | "completed";

/** U12: the open tab is in the address (?area=work&tab=…), so a refresh or a shared link lands on it. 总览 is the bare address. */
export function workTab(search: string): View {
  const tab = new URLSearchParams(search).get("tab");
  return tab === "active" || tab === "commitments" || tab === "completed" ? tab : "overview";
}
export function workTabSearch(search: string, view: View): string {
  const params = new URLSearchParams(search);
  if (view === "overview") params.delete("tab"); else params.set("tab", view);
  // A link to one candidate belongs to 待我处理 only.
  if (view !== "active") { params.delete("decide"); params.delete("candidate"); }
  const text = params.toString();
  return text ? `?${text}` : "";
}
const wordings: Partial<Record<View, WorkListWording>> = {
  commitments: { unit: "承诺", reading: "正在读取承诺", emptyTitle: "没有在途的承诺", emptyHint: "你答应别人的交付、别人答应你的交付，都会出现在这里。" },
  completed: { unit: "已完成", reading: "正在读取已完成的任务", emptyTitle: "还没有已完成的任务", emptyHint: "你名下的任务完成后会列在这里。" },
};

function localDay(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

/** 今日含逾期，本周为今日之后至本周日；未定期限保留在稍后。 */
export function taskPeriod(dueDate: string | null, today: string): TaskPeriod {
  if (!dueDate) return "later";
  if (dueDate <= today) return "today";
  const end = new Date(`${today}T12:00:00`);
  end.setDate(end.getDate() + ((7 - end.getDay()) % 7));
  return dueDate <= localDay(end) ? "week" : "later";
}


export function MyWork({
  api,
  session,
  categories,
  onOpenRun,
  onOpenProject,
  onAskPai,
}: {
  api: Api;
  session: { name: string; principal_id: string };
  categories?: { id: string; name: string }[];
  onOpenRun: (runId: string, categoryId: string) => void;
  onOpenProject: (categoryId: string, projectId: string) => void;
  onAskPai: (context: PaiContext) => void;
}) {
  const [portfolioResult, setPortfolio] = useState<WorkPortfolio | null>(null);
  const [waitingState, setWaitingState] = useState<{ scope: string; api: Api; runs: ActivityRun[]; error: string } | null>(null);
  const [reload, setReload] = useState(0);
  const [readError, setError] = useState("");
  const [readIdentity, setReadIdentity] = useState<{
    scope: string;
    api: Api;
  } | null>(null);
  const [view, setViewState] = useState<View>(() => typeof window === "undefined" ? "overview" : workTab(window.location.search));
  const setView = (next: View) => {
    setViewState(next);
    if (typeof window === "undefined") return;
    const search = workTabSearch(window.location.search, next);
    if (search !== window.location.search) window.history.replaceState(null, "", search || window.location.pathname);
  };
  // 列表 / 日历 / 泳道 over the same rows; the choice is per browser, not shared state.
  const [layout, setLayoutState] = useState<"list" | "calendar" | "lanes">(() => {
    try { const saved = typeof window === "undefined" ? null : window.localStorage.getItem("pdos:my-work-layout"); return saved === "calendar" || saved === "lanes" ? saved : "list"; } catch { return "list"; }
  });
  const setLayout = (next: "list" | "calendar" | "lanes") => { setLayoutState(next); try { window.localStorage.setItem("pdos:my-work-layout", next); } catch { /* storage unavailable: keep in memory */ } };
  // B8 deep link: ?area=work&decide=<run>&candidate=<event> preselects one version.
  const [focus, setFocus] = useState<{ runId: string; eventId: string | null } | null>(null);
  useEffect(() => {
    const target = typeof window === "undefined" ? null : decideTarget(window.location.search);
    if (target) void Promise.resolve().then(() => { setFocus(target); setViewState("active"); });
    if (typeof window === "undefined") return;
    // Back and forward between two tabs of this page.
    const read = () => setViewState(decideTarget(window.location.search) ? "active" : workTab(window.location.search));
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, []);
  const scope = JSON.stringify([session.principal_id, reload]);
  const current = readIdentity?.scope === scope && readIdentity.api === api;
  const portfolio = current ? portfolioResult : null;
  const error = current ? readError : "";
  // Start the shared server boards read first so sibling hooks reuse the same in-flight snapshot.
  const runDecisions = useRunDecisions(api, session.principal_id, reload);
  const promises = useMyWorkPromises(api, session.principal_id, reload, view === "commitments");
  const taskWork = usePersonalProjectWork(
    api,
    session.principal_id,
    reload,
    "tasks",
  );
  const commitmentWork = usePersonalProjectWork(
    api,
    session.principal_id,
    reload,
    "commitments",
    view === "commitments",
  );
  const receivedWork = usePersonalProjectWork(
    api,
    session.principal_id,
    reload,
    "received",
    view === "commitments",
  );
  // 记忆 M3 (P88; D508): review items assigned to me and routes of my own corrections.
  // Only shown on the 待我处理 tab, so avoid querying on the default 总览 view.
  const memoryReview = useMemoryReview(api, session.principal_id, reload, view === "active");
  const decide = usePersonalAttention(
    api,
    session.principal_id,
    reload,
    "decide",
  );
  const receive = usePersonalAttention(
    api,
    session.principal_id,
    reload,
    "receive",
  );
  const verify = usePersonalAttention(
    api,
    session.principal_id,
    reload,
    "verify",
  );
  const external = usePersonalAttention(
    api,
    session.principal_id,
    reload,
    "external",
  );

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        let next: WorkPortfolio | null = null;
        try {
          const boards = await readPersonalBoards(api, session.principal_id, { key: boardsReadKey(reload) });
          next = workPortfolioFromPage(boards.work_portfolio);
        } catch { /* Fall back to the dedicated work-portfolio endpoint. */ }
        if (!next) next = await readWorkPortfolio(api);
        if (!active) return;
        setPortfolio(next);
        setError("");
        setReadIdentity({ scope, api });
      } catch (failure) {
        if (active) {
          setPortfolio(null);
          setError((failure as Error).message);
          setReadIdentity({ scope, api });
        }
      }
    })();
    return () => {
      active = false;
    };
  }, [api, scope, session.principal_id, reload]);

  const items: MyOpenItem[] = portfolio
    ? myOpenItems(portfolio, session.principal_id)
    : [];
  const askProjects = new Map(portfolio?.projects.filter(entry => entry.project.can_ask_pai).map(entry => [entry.project.id, entry]));
  const openProject = (categoryId: string, projectId: string) => onOpenProject(categoryId, projectId);
  const attention = [
    ...decide.items,
    ...receive.items,
    ...verify.items,
    ...external.items,
  ];
  const read = (
    name: string,
    state: Omit<typeof taskWork, "items">,
  ): WorkReading => ({
    name,
    loading: state.status === "loading",
    error: state.error,
    moreError: state.moreError,
    more: !!state.nextCursor,
    busy: state.loadingMore,
    retry: state.retry,
    loadMore: state.loadMore,
  });
  const rows =
    view === "active"
      ? responsibilityRows(attention, taskWork.items, items)
      : view === "commitments"
        // U9: both directions on one page, so the tab is never empty while the overview counts a promise.
        ? [...commitmentRows(commitmentWork.items, promises.items), ...receivedRows(receivedWork.items)]
        : sortWorkRows(
            taskWork.items
              .filter((item) => item.task.state === "completed")
              .map(taskRow),
          );
  const readings: WorkReading[] =
    view === "active"
      ? [
          read("待决定", decide),
          read("待接收", receive),
          read("待验证", verify),
          read("等外部", external),
          read("项目任务", taskWork),
          {
            name: "记忆复核",
            loading: memoryReview.status === "loading",
            error: memoryReview.error,
            more: false,
            retry: memoryReview.retry,
          },
          {
            name: "小Pai 运行",
            loading: runDecisions.status === "loading",
            error: runDecisions.error,
            more: false,
            retry: runDecisions.retry,
          },
          {
            name: "项目安排",
            loading: !current,
            error:
              error ||
              portfolio?.readErrors.map((item) => item.message).join("；") ||
              "",
            more: false,
            retry: () => setReload((value) => value + 1),
          },
        ]
      : view === "commitments"
        ? [
            read("给我的承诺", receivedWork),
            read("交付承诺", commitmentWork),
            {
              name: "开测承诺",
              loading: promises.totalRecords === null && !promises.error,
              error: promises.error,
              more: !!promises.nextCursor,
              busy: promises.loadingMore,
              retry: promises.refresh,
              loadMore: promises.loadMore,
            },
          ]
        : [read("已完成任务", taskWork)];
  const decisionRuns = runDecisions.page?.runs ?? [];
  const waitingCurrent = waitingState?.scope === scope && waitingState.api === api ? waitingState : null;
  const waitingRuns = waitingCurrent?.runs ?? [];
  useEffect(() => {
    let active = true;
    void (async () => {
      let rows: ActivityRun[] | null = null;
      try {
        const boards = await readPersonalBoards(api, session.principal_id, { key: boardsReadKey(reload) });
        const embedded = boards.waiting_runs as { items?: ActivityRun[]; next_cursor?: string | null } | undefined;
        if (embedded && Array.isArray(embedded.items) && embedded.next_cursor === null) rows = embedded.items;
      } catch { /* Fall back to the dedicated run-activity endpoint. */ }
      if (rows === null) rows = await readRunActivity(api, true);
      if (active) setWaitingState({ scope, api, runs: rows, error: "" });
    })().catch(() => {
      if (active) setWaitingState({ scope, api, runs: [], error: "等你回复的小Pai 对话暂不可读。" });
    });
    return () => { active = false; };
  }, [api, session.principal_id, reload, scope]);
  // P35 four groups (P75: coordination joins 要我决定), then the person's own tasks.
  const groups: WorkGroup[] | undefined =
    view === "active"
      ? [
          {
            key: "decide",
            label: "要我决定",
            kinds: ["decide"],
            extra: (query) => {
              const shown = decisionRuns.filter((item) =>
                `${decisionTitle(item)} ${item.goal} ${item.category?.name ?? "个人对话"}`
                  .toLocaleLowerCase()
                  .includes(query),
              );
              // D798: set-aside runs stay reachable here even when nothing else waits.
              const setAside = query ? [] : runDecisions.page?.set_aside_runs ?? [];
              return shown.length || setAside.length
                ? {
                    count: shown.filter(listedRun).length,
                    node: (
                      <RunDecisions
                        api={api}
                        runs={shown}
                        setAside={setAside}
                        setAsideCount={runDecisions.page?.set_aside_count}
                        agedDays={runDecisions.page?.aged_days}
                        focus={focus}
                        truncated={runDecisions.page?.truncated}
                        unavailable={runDecisions.page?.unavailable_runs}
                        onOpenRun={onOpenRun}
                        onChanged={() => setReload((value) => value + 1)}
                      />
                    ),
                  }
                : null;
            },
          },
          {
            key: "memory_review",
            label: "要我复核 · 记忆",
            kinds: [],
            extra: (query) => {
              const page = memoryReview.page;
              const match = (text: string) => text.toLocaleLowerCase().includes(query);
              const items = (page?.items ?? []).filter((item) => match(`${item.label} ${item.text ?? ""} ${item.object?.title ?? ""}`));
              const raised = (page?.raised ?? []).filter((item) => !item.parent_id && match(`${item.label} ${item.text ?? ""}`));
              const count = items.length + raised.filter((item) => item.status === "open" && item.kind === "fact").length;
              return items.length || raised.length
                ? {
                    count,
                    node: <MemoryReview api={api} items={items} raised={raised} onChanged={() => setReload((value) => value + 1)}/>,
                  }
                : null;
            },
          },
          { key: "receive", label: "要我接收", kinds: ["receive"] },
          { key: "verify", label: "要我验证", kinds: ["verify"] },
          { key: "external", label: "等外部回复", kinds: ["external"] },
          { key: "mine", label: "我的任务", kinds: ["task", "risk"] },
        ]
      : view === "commitments"
        ? [
            { key: "promised", label: "我答应别人的", kinds: ["commitment", "test"] },
            { key: "received", label: "别人答应我的", kinds: ["received"] },
          ]
        : undefined;

  const today = new Date(); today.setHours(0, 0, 0, 0);
  const workTone = (row: WorkRow): VizTone => {
    if (row.due && Date.parse(row.due) < today.getTime() && !["已验收", "已完成", "已履行"].includes(row.state)) return "danger";
    return row.kind === "decide" || row.kind === "pai" ? "primary" : row.kind === "external" ? "warning" : row.kind === "risk" ? "danger" : row.kind === "verify" || row.kind === "receive" || row.kind === "test" ? "info" : row.kind === "received" ? "success" : "neutral";
  };
  const listedDecisionRuns = decisionRuns.filter(listedRun);
  // P242: include waitingRuns in swimlanes/calendar so list, badge, swimlanes and inbox stay consistent.
  const visualRows = view === "active" ? [...rows, ...paiRows(listedDecisionRuns, waitingRuns)] : rows;
  const openRow = (row: WorkRow) => {
    const target = row.target;
    if ("href" in target) window.location.assign(target.href);
    else if ("runId" in target) onOpenRun(target.runId, target.categoryId);
    else openProject(target.categoryId, target.projectId);
  };
  const lanesFor = (list: WorkRow[]): Lane[] => {
    const byProject = new Map<string, WorkRow[]>();
    for (const row of list) byProject.set(row.project || "个人工作", [...(byProject.get(row.project || "个人工作") ?? []), row]);
    return [...byProject.entries()].map(([project, items]) => {
      const first = items.find(row => "projectId" in row.target);
      const target = first && "projectId" in first.target ? first.target : null;
      return { id: project, label: project, sub: `${items.length} 项`, onOpen: target ? () => openProject(target.categoryId, target.projectId) : undefined,
        items: items.map(row => ({ id: row.id, title: row.title, end: row.due, tone: workTone(row), meta: `${workKindNames[row.kind]} · ${row.state}`, onOpen: () => openRow(row) })) };
    });
  };

  return (
    <div className={styles.page}>
      <div className="workspace-page-heading">
        <div>
          <h1>我的工作</h1>
        </div><div className="workspace-page-actions"><Button size="icon-xs" variant="ghost" aria-label="刷新我的工作" title="刷新我的工作" onClick={() => { clearBrowserReadCache(); setPortfolio(null); setError(""); setReload(value => value + 1); }}><ArrowClockwise/></Button><OverflowMenu><ExportButton exportUrl={exportHref("my-work")} label="导出 Excel"/></OverflowMenu></div>
      </div>
      <GettingStarted api={api} principalId={session.principal_id} onAskPai={onAskPai}/>
      <HandoverItems api={api} principalId={session.principal_id}/>
      <RecentAccess api={api}/>
      <div className="workspace-toolbar"><nav className="workspace-view-tabs" aria-label="我的工作视图">
        {(
          [
            { id: "overview", label: "总览" },
            { id: "active", label: "待我处理" },
            { id: "commitments", label: "承诺" },
            { id: "completed", label: "已完成" },
          ] as const
        ).map((item) => (
          <button
            type="button"
            key={item.id}
            aria-pressed={view === item.id}
            onClick={() => setView(item.id)}
          >
            {item.label}
          </button>
        ))}
      </nav>{view !== "completed" && view !== "overview" && <div className="workspace-toolbar-controls"><div className="workspace-segmented" role="group" aria-label="显示方式">
        {([["list", "列表", <ListBullets key="i" size={14} aria-hidden="true"/>], ["calendar", "日历", <CalendarBlank key="i" size={14} aria-hidden="true"/>], ["lanes", "泳道", <Rows key="i" size={14} aria-hidden="true"/>]] as const).map(([id, label, icon]) => <button type="button" key={id} aria-pressed={layout === id} onClick={() => setLayout(id)}>{icon}{label}</button>)}
      </div></div>}</div>
      {error && (
        <p role="alert" className="workspace-read-error">
          {error}
        </p>
      )}
      {focus && runDecisions.status === "ready" && !decisionRuns.some((item) => item.run_id === focus.runId) && (
        <p role="status" className={styles.readNotice}>
          链接中的小Pai 运行已没有待你决定的候选或问题。
        </p>
      )}
      {portfolio?.readErrors.map((item) => (
        <p key={item.path} role="status" className={styles.readNotice}>
          {item.message}
        </p>
      ))}
      {view === "commitments" && <p className={styles.queueNote}>对谁 · 交付什么 · 何时兑现</p>}
      {view === "overview" ? <MyWorkOverviewPanel api={api} session={session} reload={reload} rows={responsibilityRows(attention, taskWork.items, items)} decisionRuns={listedDecisionRuns} waitingRuns={waitingRuns} waitingLoaded={waitingCurrent !== null} waitingError={waitingCurrent?.error ?? ""} categories={categories} pending={[decide, receive, verify, external, taskWork].some(state => state.status === "loading") || runDecisions.status === "loading"} problems={[decide, receive, verify, external, taskWork].flatMap(state => state.error ? [state.error] : [])} onOpen={openRow} onPick={group => setView(group === "promise" ? "commitments" : "active")} onCalendar={() => { setView("active"); setLayout("calendar"); }}/>
        : layout !== "list" && view !== "completed" ? (layout === "calendar"
        ? <MonthCalendar label="我的工作日历" events={visualRows.map((row): CalendarEvent => ({ id: row.id, date: row.due, title: row.title, tone: workTone(row), meta: `${workKindNames[row.kind]} · ${row.project}`, onOpen: () => openRow(row) }))}/>
        : visualRows.length ? <Swimlanes label="按项目的泳道" laneHeading="项目" lanes={lanesFor(visualRows)}/> : <p className={styles.queueNote}>{view === "commitments" ? "没有在途的承诺。" : "当前没有需要处理的工作。"}</p>) : <MyWorkList
        key={`${session.principal_id}:${view}`}
        api={api}
        rows={rows}
        readings={readings}
        groups={groups}
        wording={wordings[view]}
        onOpenProject={openProject}
        onOpenRun={onOpenRun}
        askAbout={row => {
          const id = "projectId" in row.target ? row.target.projectId : row.projectId;
          const entry = id && askProjects.get(id);
          if (!entry) return undefined;
          return () => onAskPai({
            categoryId: entry.category.id, categoryName: entry.category.name, productId: entry.product.id,
            projectId: entry.project.id, projectName: entry.project.name, sources: [],
            material: { kind: "work_item", title: row.title, id: row.id,
              request: { id: crypto.randomUUID(), prompt: `帮我看看「${row.title}」这项工作。` } },
          });
        }}
      />}
      {view === "active" && (
        <MyWorkContinue
          api={api}
          principalId={session.principal_id}
          reload={reload}
        />
      )}
    </div>
  );
}
