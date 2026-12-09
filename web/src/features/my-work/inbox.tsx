"use client";

import { formatMoment } from "@/lib/format-time";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import dynamic from "next/dynamic";
import {
  Archive,
  ArrowClockwise,
  ArrowLeft,
  CalendarBlank,
  ChatCircle,
  Check,
  EnvelopeSimple,
  HourglassMedium,
  Plus,
  Sparkle,
  MagnifyingGlass,
  X,
} from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { EmptyState, ListSkeleton } from "@/components/ui/list-states";
import { readRunActivity, type ActivityRun } from "@/lib/portfolio-reads";
import { peekPersonalBoards } from "@/features/my-work/lib/personal-boards";
import { decisionTitle, parseRunDecisions, runDecisionsPath, type RunDecision } from "@/features/my-work/lib/run-decisions-read";
import { runStatusText } from "@/lib/display-terms";
import type { browserApi } from "@/lib/browser-api";
import { relativeTime, type NotificationView } from "@/lib/notifications";
import {
  inboxRoot,
  isUnread,
  restoreInboxPending,
  visibleInbox,
  type InboxConversation,
  type InboxKind,
  type InboxPending,
  type InboxState,
  type MessagePage,
} from "@/features/my-work/lib/inbox";
import styles from "./inbox.module.css";
import { describeReminder, reminderDeadline, reminderHref, reminderWhen, useInboxReminders, type Reminder } from "./inbox-reminders";
import { WorkNotifications, type StreamRow } from "./work-notifications";

// Keep non-default 关注 feeds out of the initial Inbox bundle.
const DailySummaryCard = dynamic(() => import("./daily-summary-card").then(m => m.DailySummaryCard));
const PersonalSummaryInbox = dynamic(() => import("./personal-summary-inbox").then(m => m.PersonalSummaryInbox));
const InboxFollowing = dynamic(() => import("./inbox-following").then(m => m.InboxFollowing));

type Props = {
  api: typeof browserApi;
  principalId: string;
  onOpenRun: (id: string, categoryId: string) => void;
  onOpenProject?: (categoryId: string, id: string) => void;
  onOpenTarget?: (href: string) => void;
};
type Reading = {
  conversations: InboxConversation[];
  cursor: string | null;
  states: InboxState[];
  categories: { id: string; name: string }[];
};
type Group = "notify" | "messages" | "follow";
/** 通知 splits into what waits on me and everything else; 关注 has four quiet feeds. */
type Segment = "mine" | "other";
type FollowFeed = "projects" | "changes" | "summaries" | "digest";
const followFeeds: [FollowFeed, string][] = [["projects", "项目进展"], ["changes", "关注事项"], ["summaries", "工作摘要"], ["digest", "关注摘要"]];
const time = (value: string) =>
  formatMoment(value);
export function Inbox(props: Props) {
  return <ScopedInbox key={props.principalId} {...props} />;
}
function ScopedInbox({ api, principalId, onOpenRun, onOpenProject, onOpenTarget }: Props) {
  const [group, setGroup] = useState<Group>("notify"),
    [segment, setSegment] = useState<Segment>("mine"),
    [followFeed, setFollowFeed] = useState<FollowFeed>("projects"),
    [workUnread, setWorkUnread] = useState(0),
    [filter, setFilter] = useState<"all" | "unread" | "archived" | "followed">(
      "all",
    );
  const [query, setQuery] = useState("");
  const [waitingRuns, setWaitingRuns] = useState<ActivityRun[]>([]);
  // What each waiting run asks for, so its row reads “对象名 · N 项待确认” (D850 W-9); optional.
  const [runAsks, setRunAsks] = useState<Record<string, RunDecision>>({});
  const [data, setData] = useState<Reading | null>(null),
    [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const [selected, setSelected] = useState(""),
    [messages, setMessages] = useState<MessagePage | null>(null),
    [reply, setReply] = useState("");
  const [creating, setCreating] = useState(false),
    [category, setCategory] = useState(""),
    [title, setTitle] = useState(""),
    [body, setBody] = useState("");
  const [members, setMembers] = useState<{ id: string; name: string }[]>([]),
    [recipients, setRecipients] = useState<string[]>([]),
    [memberQuery, setMemberQuery] = useState("");
  const [pending, setPending] = useState<InboxPending | null>(null),
    [busy, setBusy] = useState(false),
    [ready, setReady] = useState(false);
  const alive = useRef(false),
    locked = useRef(false),
    selectedRef = useRef(selected),
    generation = useRef(0),
    readGeneration = useRef(0),
    dialog = useRef<HTMLDialogElement>(null);
  const drafts = useRef<Record<string,string>>({});
  const storageKey = `pdos:inbox:${principalId}:pending:v1`;
  const reminders = useInboxReminders(api, data?.states ?? null, group === "notify");
  const clearPrivate = useCallback(() => {
    setData(null);
    setSelected("");
    setWaitingRuns([]);
    setRunAsks({});
    selectedRef.current = "";
    setMessages(null);
    setMembers([]);
    setRecipients([]);
    setReply("");
    drafts.current = {};
    setTitle("");
    setBody("");
    setCreating(false);
    setPending(null);
    try {
      localStorage.removeItem(storageKey);
    } catch {
      /* Private values stay hidden. */
    }
  }, [storageKey]);
  const load = useCallback(async () => {
    const request = ++readGeneration.current;
    try {
      const [conversations, states, categories] =
        await Promise.all([
          api<{ items: InboxConversation[]; next_cursor: string | null }>(
            `${inboxRoot}/conversations`,
          ),
          api<{ items: InboxState[] }>(`${inboxRoot}/states`),
          api<Reading["categories"]>("v1/categories"),
        ]);
      if (!alive.current || request !== readGeneration.current) return;
      setData({
        conversations: conversations.items,
        cursor: conversations.next_cursor,
        states: states.items,
        categories,
      });
    } catch (failure) {
      if (alive.current && request === readGeneration.current) {
        setData(null);
        setMessages(null);
        setError((failure as Error).message);
        if (
          [401, 403, 404].includes(
            (failure as Error & { status?: number }).status ?? 0,
          )
        )
          clearPrivate();
      }
    }
  }, [api, clearPrivate]);
  // 小Pai runs waiting on me sit in 与我有关: start in parallel with load() and reuse an active boards snapshot when warm.
  useEffect(() => {
    if (group !== "notify") return;
    let active = true;
    void (async () => {
      try {
        let rows: ActivityRun[] | null = null;
        const boardsReq = peekPersonalBoards(api, principalId);
        if (boardsReq) {
          try {
            const boards = await boardsReq;
            const embedded = boards.waiting_runs as { items?: ActivityRun[]; next_cursor?: string | null } | undefined;
            if (embedded && Array.isArray(embedded.items) && embedded.next_cursor === null) {
              rows = embedded.items;
            }
          } catch { /* Fall back to dedicated run-activity read. */ }
        }
        if (rows === null) rows = await readRunActivity(api, true);
        if (active) setWaitingRuns(rows);
        if (rows.length) {
          try {
            let raw: unknown = null;
            if (boardsReq) raw = await boardsReq.then(boards => (boards as { run_decisions?: unknown }).run_decisions ?? null, () => null);
            const page = parseRunDecisions(raw ?? await api<unknown>(runDecisionsPath), principalId);
            if (active) setRunAsks(Object.fromEntries(page.runs.map(item => [item.run_id, item])));
          } catch { /* Rows keep their goal as the title. */ }
        }
      } catch (e) {
        if (active) { setWaitingRuns([]); setError((e as Error).message); }
      }
    })();
    return () => { active = false; };
  }, [api, principalId, group]);
  // Unread count for the 提及与工作 feed, read once on arrival; the feed itself stays live.
  useEffect(() => {
    let alive = true;
    api<{ unread: Record<string, number> }>("v1/personal/notifications?channel=work&page_size=1").then(value => { if (alive) setWorkUnread(Object.values(value.unread ?? {}).reduce((sum, count) => sum + count, 0)); }).catch(() => undefined);
    return () => { alive = false; };
  }, [api]);
  useEffect(() => {
    alive.current = true;
    const messageCounter = generation,
      readCounter = readGeneration;
    void Promise.resolve().then(() => {
      if (!alive.current) return;
      try {
        setPending(restoreInboxPending(localStorage.getItem(storageKey)));
        setReady(true);
      } catch {
        setError("无法保存原发送请求，请恢复本机存储后重试。");
      }
    });
    void Promise.resolve().then(load);
    return () => {
      alive.current = false;
      ++messageCounter.current;
      ++readCounter.current;
    };
  }, [load, storageKey]);
  useEffect(() => {
    if (creating && !dialog.current?.open) dialog.current?.showModal();
    if (!creating && dialog.current?.open) dialog.current.close();
  }, [creating]);
  useEffect(() => {
    let active = true;
    if (category)
      void api<{ items: { id: string; name: string }[] }>(
        `v1/categories/${category}/participants`,
      )
        .then((value) => {
          if (active)
            setMembers(value.items.filter((row) => row.id !== principalId));
        })
        .catch((failure) => {
          if (active) {
            setMembers([]);
            setError((failure as Error).message);
          }
        });
    return () => {
      active = false;
    };
  }, [api, category, principalId]);
  async function openConversation(id: string) {
    if (busy) return;
    const turn = ++generation.current;
    setSelected(id);
    selectedRef.current = id;
    setMessages(null);
    setReply(drafts.current[id] ?? "");
    setError("");
    try {
      const value = await api<MessagePage>(
        `${inboxRoot}/conversations/${id}/messages`,
      );
      if (
        alive.current &&
        generation.current === turn &&
        value.conversation_id === id
      ) {
        setMessages(value);
        const latest = value.items.at(-1)?.sequence;
        if (latest && isUnread(stateFor("conversation",id),String(latest))) changeState("conversation",id,String(latest),"read");
      }
    } catch (failure) {
      if (alive.current && generation.current === turn) {
        setError((failure as Error).message);
        if (
          [401, 403, 404].includes(
            (failure as Error & { status?: number }).status ?? 0,
          )
        )
          clearPrivate();
      }
    }
  }
  async function execute(command: InboxPending) {
    if (locked.current || !ready) return;
    locked.current = true;
    setBusy(true);
    setError("");
    let saved = false;
    try {
      localStorage.setItem(storageKey, JSON.stringify(command));
      setPending(command);
      const value = await api<Record<string, unknown>>(
        command.path,
        command.body,
      );
      saved = true;
      if (!alive.current) return;
      // Keep the same request if local cleanup fails; its replay is idempotent.
      localStorage.removeItem(storageKey);
      setPending(null);
      setNotice(command.kind === "state" ? "" : "消息已发送");
      if (command.kind === "create") {
        setCreating(false);
        setTitle("");
        setBody("");
        setRecipients([]);
        setGroup("messages");
        const id = String(value.conversation_id);
        setSelected(id);
        selectedRef.current = id;
        setMessages(null);
      }
      if (command.kind === "message") { setReply(""); delete drafts.current[selectedRef.current]; }
      await load();
      const id = selectedRef.current;
      if (id && command.kind !== "state") {
        const page = await api<MessagePage>(
          `${inboxRoot}/conversations/${id}/messages`,
        );
        if (alive.current && selectedRef.current === id) setMessages(page);
      }
    } catch (failure) {
      if (!alive.current) return;
      const status = (failure as Error & { status?: number }).status;
      if ([401, 403, 404].includes(status ?? 0)) clearPrivate();
      else if (status && status >= 400 && status < 500) {
        localStorage.removeItem(storageKey);
        setPending(null);
        await load();
      }
      setError((failure as Error).message);
      setNotice(
        saved
          ? "已保存，最新内容暂未读回。请刷新查看。"
          : status && status < 500
            ? "内容已保留，请核对后再发送。"
            : "没能确认结果。请点“再试一次”，不会重复发送。",
      );
    } finally {
      locked.current = false;
      if (alive.current) setBusy(false);
    }
  }
  function stateFor(kind: InboxKind, id: string) {
    return data?.states.find(
      (row) => row.kind === kind && row.target_id === id,
    );
  }
  function changeState(
    kind: InboxKind,
    id: string,
    token: string,
    action: "read" | "archive" | "follow",
  ) {
    if (pending || busy) return;
    const state = stateFor(kind, id),
      unread = isUnread(state, token);
    const archived = !!state?.archived && (kind !== "reminder" || !unread);
    void execute({
      kind: "state",
      path: `${inboxRoot}/states`,
      body: {
        kind,
        target_id: id,
        expected_revision: state?.revision ?? 0,
        observed_token: token,
        mark_read:
          action === "read" ? unread : action === "archive" ? true : !unread,
        archived:
          action === "archive" ? !archived : archived,
        followed:
          action === "follow" ? !state?.followed : (state?.followed ?? false),
        request_key: crypto.randomUUID(),
      },
    });
  }
  function actions(kind: InboxKind, id: string, token: string) {
    const state = stateFor(kind, id),
      unread = isUnread(state, token);
    const archived = !!state?.archived && (kind !== "reminder" || !unread);
    return (
      <div className={styles.actions}>
        <Button
          size="icon-xs"
          variant="ghost"
          disabled={busy || !!pending || !token}
          title={unread ? "标为已读" : "标为未读"}
          aria-label={unread ? "标为已读" : "标为未读"}
          onClick={() => changeState(kind, id, token, "read")}
        >
          {unread ? <Check /> : <EnvelopeSimple />}
        </Button>
        <Button
          size="icon-xs"
          variant="ghost"
          disabled={busy || !!pending || !token}
          title={archived ? "移回收件箱" : "归档"}
          aria-label={archived ? "移回收件箱" : "归档"}
          onClick={() => changeState(kind, id, token, "archive")}
        >
          <Archive />
        </Button>
      </div>
    );
  }
  const conversation = data?.conversations.find((row) => row.id === selected);
  const conversations =
    data?.conversations.filter((row) =>
      `${row.title} ${row.latest?.body ?? ""}`.toLocaleLowerCase().includes(query.toLocaleLowerCase()) && visibleInbox(
        stateFor("conversation", row.id),
        String(row.latest?.sequence ?? 0),
        filter,
      ),
    ) ?? [];
  async function markAllRead(items: {kind: InboxKind; id: string; token: string}[]) {
    if (locked.current || pending || !ready) return;
    locked.current = true; setBusy(true); setError("");

    try {
      for (const item of items) {
        const state = stateFor(item.kind, item.id);
        if (!item.token || !isUnread(state, item.token)) continue;
        const command: InboxPending = {
          kind: "state", path: inboxRoot + "/states",
          body: { kind: item.kind, target_id: item.id, expected_revision: state?.revision ?? 0,
            observed_token: item.token, mark_read: true, archived: item.kind !== "reminder" && !!state?.archived,
            followed: state?.followed ?? false, request_key: crypto.randomUUID() },
        };
        localStorage.setItem(storageKey, JSON.stringify(command)); setPending(command);
        await api(command.path, command.body);
        localStorage.removeItem(storageKey);
        if (!alive.current) return;
        setPending(null);
      }
      setNotice("当前列表已全部标为已读。");
      await load();
    } catch (e) {
      if (alive.current) {
        const { status, message } = e as Error & {status?: number};
        if (status && status >= 400 && status < 500) { localStorage.removeItem(storageKey); setPending(null); }
        setError(message); await load();
      }
    }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  }
  function openTab(next: Group) {
    setGroup(next); setQuery(""); setFilter("all"); setNotice("");
  }
  const disabled = busy || !!pending || !ready;

  // Rows lent to the notification stream by the inbox's own feeds (runs, reminders).
  // Their read/archive state stays on the inbox states; the stream only shows them.
  const lent = new Map<string, { kind: InboxKind; id: string; token: string }>();
  function lend(kind: InboxKind, id: string, token: string) {
    const state = stateFor(kind, id), unread = isUnread(state, token), key = `${kind}:${id}`;
    const views: NotificationView[] = [];
    if (visibleInbox(state, token, "all")) views.push("inbox");
    if (visibleInbox(state, token, "archived")) views.push("archived");
    lent.set(key, { kind, id, token });
    return {
      key, unread, views, disabled,
      archived: !!state?.archived && (kind !== "reminder" || !unread),
      onSeen: () => changeState(kind, id, token, "read"),
      onToggleRead: token ? () => changeState(kind, id, token, "read") : undefined,
      onArchive: token ? () => changeState(kind, id, token, "archive") : undefined,
    };
  }
  function dismissPending() {
    if (busy) return;
    try { localStorage.removeItem(storageKey); } catch { /* local storage may be unavailable */ }
    setPending(null);
    setError("");
    setNotice("已取消未确认操作的重试，收件箱已恢复可用。");
    void load();
  }
  const pendingActionLabel = (item: InboxPending): string => {
    if (item.kind === "create") {
      const chatTitle = typeof item.body.title === "string" && item.body.title.trim() ? `「${item.body.title.trim().slice(0, 20)}」` : "";
      return `发起聊天${chatTitle}`;
    }
    if (item.kind === "message") {
      const text = typeof item.body.body === "string" && item.body.body.trim() ? `「${item.body.body.trim().slice(0, 20)}」` : "";
      return `发送消息${text}`;
    }
    return item.body.archived === true ? "归档通知" : item.body.archived === false ? "恢复通知" : "标记已读";
  };
  const runRows: StreamRow[] = waitingRuns.map(run => {
    const cleanGoal = run.goal.split("\n\n当前页面资料（")[0].replace(/^(?:引导创建品类|创建品类并调研竞品|创建品类)\n/, "").trim();
    const firstLine = (cleanGoal.split("\n")[0] || "").trim();
    const genericPrompt = !firstLine || /^(?:重新试一下|重试|再试一次|继续|好的|确认|可以)$/.test(firstLine);
    const ask = runAsks[run.run_id], drafts = ask?.candidates.length ?? 0, questions = ask?.questions.length ?? 0;
    const title = ask?.subject?.title && drafts + questions ? decisionTitle(ask) : genericPrompt ? `${run.categoryName || "小Pai"} · 待确认草案` : firstLine;
    const line = drafts && questions ? `${questions} 个问题等你回复，${drafts} 项草案待确认` : questions ? `${questions} 个问题等你回复` : drafts ? `${drafts} 项草案待确认` : "等你回复或确认草案";
    return {
      ...lend("run", run.run_id, run.reading_token ?? ""),
      category: "agent", source: "小Pai", icon: <Sparkle />,
      title, line, project: run.categoryName || "个人工作", at: run.created_at, search: `${title} ${run.goal}`,
      detail: <>
        <p className={styles.prose}>{genericPrompt ? `小Pai 在「${run.categoryName || "个人对话"}」里生成了待确认内容，点下方按钮直接打开继续处理。` : cleanGoal}</p>
        <dl className={styles.facts}><dt>状态</dt><dd>{runStatusText(run.status)}</dd><dt>范围</dt><dd>{run.categoryName || "个人工作"}</dd><dt>发起</dt><dd>{time(run.created_at)}</dd></dl>
      </>,
      openLabel: "打开小Pai对话", onOpen: () => onOpenRun(run.run_id, run.categoryId),
    };
  });
  const [now] = useState(() => Date.now());
  const reminderRow = (row: Reminder): StreamRow => {
    const external = row.kind === "external_check";
    return {
      ...lend("reminder", row.id, row.reading_token),
      source: external ? "跟进" : "截止", icon: external ? <HourglassMedium /> : <CalendarBlank />,
      title: row.title, line: describeReminder(row), project: row.project_name,
      at: row.due_at, when: reminderWhen(row), sortAt: Math.min(Date.parse(row.due_at), now),
      search: [row.title, row.project_name, describeReminder(row), reminderDeadline(row), row.recipient_name].join(" "),
      detail: <>
        <p className={styles.lead}>{describeReminder(row)}</p>
        <p>{external ? "你负责跟进这项外部等待，下次内部检查时间" : "你负责这项任务，登记的截止日期"}：{reminderDeadline(row)}</p>
        <p className={styles.caption}>任务提前一个工作日提醒，按周一至周五估算，未扣节假日与停线。</p>
      </>,
      openLabel: external ? "查看外部等待" : "查看任务", href: reminderHref(row),
    };
  };
  // Overdue work is mine to act on; upcoming deadlines and follow-up times are for awareness.
  const reminderRows = (reminders.items ?? []).map(row => ({ row, view: reminderRow(row) }));
  const mineExtra = [...runRows, ...reminderRows.filter(item => item.row.phase === "overdue").map(item => item.view)];
  const otherExtra = reminderRows.filter(item => item.row.phase !== "overdue").map(item => item.view);
  const mineUnread = workUnread + mineExtra.filter(row => row.unread && row.views.includes("inbox")).length;
  const readLent = (keys: string[]) => void markAllRead(keys.flatMap(key => lent.get(key) ?? []));
  const segments: ReactNode = <div className="workspace-segmented" role="group" aria-label="通知分组">
    <button type="button" aria-pressed={segment === "mine"} onClick={() => setSegment("mine")}>与我有关{mineUnread > 0 ? <span className={styles.tabCount} title={`未读 ${mineUnread} 条`}>{mineUnread}</span> : null}</button>
    <button type="button" aria-pressed={segment === "other"} onClick={() => setSegment("other")}>其他</button>
  </div>;
  const follows: ReactNode = <div className="workspace-segmented" role="group" aria-label="关注内容">
    {followFeeds.map(([id, name]) => <button key={id} type="button" aria-pressed={followFeed === id} onClick={() => { setFollowFeed(id); setQuery(""); setFilter("all"); }}>{name}</button>)}
  </div>;
  const searchLabel = group === "messages" ? "搜索聊天" : group === "notify" ? "搜索通知" : followFeed === "projects" ? "搜索项目进展" : followFeed === "changes" ? "搜索关注事项" : "搜索摘要";
  const filtered = group === "messages" || (group === "follow" && followFeed === "summaries");
  return (
    <section className={styles.page}>
      <div className="workspace-page-heading">
        <div><h1>收件箱</h1></div>
        <div className={styles.actions}>
          <Button
            size="icon-xs"
            variant="ghost"
            aria-label="刷新收件箱"
            title="刷新收件箱"
            disabled={busy}
            onClick={() => {
              setError("");
              void load();
              if (selected) void openConversation(selected);
            }}
          >
            <ArrowClockwise />
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={disabled}
            onClick={() => {
              setCreating(true);
              setCategory(data?.categories[0]?.id ?? "");
            }}
          >
            <Plus />
            发起聊天
          </Button>
        </div>
      </div>
      <div className="workspace-toolbar">
        <nav className="workspace-view-tabs" aria-label="收件箱视图">
          <button aria-pressed={group === "notify"} onClick={() => group !== "notify" && openTab("notify")}>通知{mineUnread > 0 ? <span className={styles.tabCount}>{mineUnread}</span> : null}</button>
          <button aria-pressed={group === "messages"} onClick={() => openTab("messages")}>聊天</button>
          <button aria-pressed={group === "follow"} onClick={() => group !== "follow" && openTab("follow")}>关注</button>
        </nav>
        <div className="workspace-toolbar-controls">
          <label className="workspace-toolbar-search"><MagnifyingGlass size={14} aria-hidden="true"/><input type="search" aria-label={searchLabel} placeholder={searchLabel + "…"} value={query} onChange={event => setQuery(event.target.value)}/></label>
          {filtered && <select
            aria-label="筛选收件箱"
            value={filter}
            onChange={(event) => setFilter(event.target.value as typeof filter)}
          >
            <option value="all">收件箱</option>
            <option value="unread">未读</option>
            <option value="archived">已归档</option>
          </select>}
          {group === "messages" && conversations.length > 0 && <Button size="xs" variant="ghost" disabled={disabled} onClick={() => void markAllRead(conversations.map(row => ({ kind: "conversation", id: row.id, token: String(row.latest?.sequence ?? 0) })))}><Check/>全部已读</Button>}
        </div>
      </div>
      {error && (
        <p role="alert" className={styles.feedback}>
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className={styles.feedback}>
          {notice}
        </p>
      )}
      {pending && (
        <div className={styles.recovery}>
          <span>「{pendingActionLabel(pending)}」上次未确认结果</span>
          <Button
            size="xs"
            variant="outline"
            disabled={busy}
            onClick={() => void execute(pending)}
          >
            再试一次
          </Button>
          <Button
            size="xs"
            variant="ghost"
            disabled={busy}
            onClick={dismissPending}
          >
            放弃重试
          </Button>
        </div>
      )}
      {group === "notify" ? (
        segment === "mine"
          ? <WorkNotifications key="mine" api={api} channel="work" lead={segments} query={query} onOpenTarget={onOpenTarget} onUnread={setWorkUnread} extra={mineExtra} extraError={reminders.error} onReadAllExtra={readLent} empty={{ icon: <Check />, title: "暂时没有待处理消息", hint: "提及、任务分派和小Pai 待确认会出现在这里。" }}/>
          : <><DailySummaryCard api={api} principalId={principalId} onOpenRun={onOpenRun}/><WorkNotifications key="other" api={api} channel="automation" lead={segments} query={query} onOpenTarget={onOpenTarget} extra={otherExtra} extraError={reminders.error} onReadAllExtra={readLent} empty={{ icon: <CalendarBlank />, title: "暂时没有其他通知", hint: "规则提醒和临近截止日期会出现在这里。" }}/></>
      ) : group === "follow" && (followFeed === "changes" || followFeed === "digest") ? (
        <WorkNotifications key={followFeed} api={api} channel="following" digest={followFeed === "digest"} lead={follows} query={query} onOpenTarget={onOpenTarget}/>
      ) : !data ? (
        error ? (
          <div className={styles.empty}>
            <Button variant="outline" size="sm" onClick={() => void load()}>
              重新读取
            </Button>
          </div>
        ) : (
          <ListSkeleton label="正在读取收件箱…" rows={4}/>
        )
      ) : group === "follow" ? (
        <>
          <div className={styles.feedBar}>{follows}</div>
          {followFeed === "projects"
            ? <InboxFollowing api={api} states={data.states} query={query} disabled={disabled} onChange={(id,token,action) => changeState("project",id,token,action)} onOpenProject={onOpenProject}/>
            : <PersonalSummaryInbox api={api} principalId={principalId} states={data.states} query={query} filter={filter} disabled={disabled} onChange={(id,token,action) => changeState("run",id,token,action)}/>}
        </>
      ) : (
        <div className={styles.split} data-selected={!!selected}>
          <div className={styles.conversations}>
            {conversations.length > 0 && <ul className={styles.list} aria-label="会话">
              {conversations.map((row) => (
                <li
                  className={styles.item}
                  key={row.id}
                  data-selected={selected === row.id}
                  data-unread={isUnread(
                    stateFor("conversation", row.id),
                    String(row.latest?.sequence ?? 0),
                  )}
                >
                  <button
                    className={styles.row}
                    aria-label={row.title}
                    aria-current={selected === row.id || undefined}
                    onClick={() => void openConversation(row.id)}
                  >
                    <span className={styles.dot} aria-hidden="true"/>
                    <span className={styles.itemIcon} aria-hidden="true"><ChatCircle/></span>
                    <span className={styles.rowBody}>
                      <span className={styles.rowTop}><span className={styles.title}>{row.title}</span><time className={styles.when} dateTime={row.latest?.created_at ?? row.created_at}>{relativeTime(row.latest?.created_at ?? row.created_at, new Date())}</time></span>
                      <span className={styles.rowSub}><span>{row.latest ? `${row.latest.sender_name}：${row.latest.body}` : "尚无消息"}</span>{row.category_name && <span className={styles.project}>{row.category_name}</span>}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>}
            {!conversations.length && <EmptyState icon={query || filter !== "all" ? <MagnifyingGlass/> : <ChatCircle/>} title={query || filter !== "all" ? "没有匹配的会话" : "还没有聊天"} hint={query || filter !== "all" ? "换个关键词或筛选条件再看看。" : "与同事发起私聊或群聊，可以关联到项目。"} action={!(query || filter !== "all") && <Button size="sm" variant="outline" disabled={disabled} onClick={() => { setCreating(true); setCategory(data?.categories[0]?.id ?? ""); }}><Plus/>发起聊天</Button>}/>}
            {data.cursor && (
              <Button
                size="xs"
                variant="ghost"
                onClick={async () => {
                  try {
                    const page = await api<{
                      items: InboxConversation[];
                      next_cursor: string | null;
                    }>(`${inboxRoot}/conversations?cursor=${data.cursor}`);
                    if (alive.current)
                      setData((current) =>
                        current
                          ? {
                              ...current,
                              conversations: [
                                ...new Map(
                                  [...current.conversations, ...page.items].map(
                                    (row) => [row.id, row],
                                  ),
                                ).values(),
                              ],
                              cursor: page.next_cursor,
                            }
                          : null,
                      );
                  } catch (failure) {
                    setError((failure as Error).message);
                  }
                }}
              >
                更多会话
              </Button>
            )}
          </div>
          <div className={styles.detail}>
            {!conversation ? (
              <div className={styles.detailEmpty}><ChatCircle size={22}/><p>选择一个会话，继续交流</p></div>
            ) : (
              <>
                <header className={styles.detailHead}>
                  <div className={styles.detailBar}>
                    <Button
                      className={styles.back}
                      size="icon-xs"
                      variant="ghost"
                      aria-label="返回会话列表"
                      onClick={() => {
                        selectedRef.current = "";
                        setSelected("");
                        ++generation.current;
                      }}
                    >
                      <ArrowLeft />
                    </Button>
                    <p className={styles.detailMeta}>
                      <span className={styles.sourceTag}><ChatCircle/>聊天</span>
                      {conversation.category_name && <span>{conversation.category_name}</span>}
                    </p>
                    {actions(
                      "conversation",
                      conversation.id,
                      String(conversation.latest?.sequence ?? 0),
                    )}
                  </div>
                  <h2>{conversation.title}</h2>
                  {conversation.members.length > 0 && <p className={styles.detailSub}>{conversation.members
                    .map((person) => person.name)
                    .join("、")}</p>}
                </header>
                <div className={styles.messages} aria-label="消息记录">
                  {messages?.next_before && (
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={async () => {
                        const id = selected;
                        try {
                          const page = await api<MessagePage>(
                            `${inboxRoot}/conversations/${id}/messages?before=${messages.next_before}`,
                          );
                          if (alive.current && selectedRef.current === id)
                            setMessages((current) =>
                              current
                                ? {
                                    ...page,
                                    items: [...page.items, ...current.items],
                                  }
                                : page,
                            );
                        } catch (failure) {
                          setError((failure as Error).message);
                        }
                      }}
                    >
                      较早消息
                    </Button>
                  )}
                  {!messages ? (
                    <p className={styles.caption}>正在读取消息…</p>
                  ) : (
                    messages.items.map((message) => (
                      <article
                        key={message.id}
                        className={styles.message}
                        data-own={message.sender_id === principalId}
                      >
                        <header>
                          <strong>{message.sender_name}</strong>
                          <time dateTime={message.created_at}>
                            {time(message.created_at)}
                          </time>
                        </header>
                        <p>{message.body}</p>
                      </article>
                    ))
                  )}
                </div>
                <form
                  className={styles.composer}
                  onSubmit={(event) => {
                    event.preventDefault();
                    if (!disabled && reply.trim())
                      void execute({
                        kind: "message",
                        path: `${inboxRoot}/conversations/${selected}/messages`,
                        body: { body: reply, request_key: crypto.randomUUID() },
                      });
                  }}
                >
                  <textarea
                    aria-label="回复消息"
                    placeholder="回复…"
                    rows={2}
                    maxLength={8000}
                    disabled={disabled}
                    value={reply}
                    onChange={(event) => { setReply(event.target.value); drafts.current[selected] = event.target.value; }}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !event.nativeEvent.isComposing) {
                        event.preventDefault();
                        event.currentTarget.form?.requestSubmit();
                      }
                    }}
                  />
                  <Button size="xs" disabled={disabled || !reply.trim()} title="发送（⌘/Ctrl + Enter）">
                    发送
                  </Button>
                </form>
              </>
            )}
          </div>
        </div>
      )}
      <dialog
        ref={dialog}
        className={styles.dialog}
        onCancel={(event) => {
          if (disabled) event.preventDefault();
          else setCreating(false);
        }}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (!disabled && recipients.length)
              void execute({
                kind: "create",
                path: `${inboxRoot}/conversations`,
                body: {
                  category_id: category,
                  title,
                  body,
                  recipients,
                  request_key: crypto.randomUUID(),
                },
              });
          }}
        >
          <header>
            <h2>新消息</h2>
            <Button
              type="button"
              size="icon-xs"
              variant="ghost"
              aria-label="关闭新消息"
              disabled={disabled}
              onClick={() => setCreating(false)}
            >
              <X />
            </Button>
          </header>
          <label>
            所属品类
            <select
              value={category}
              disabled={disabled}
              onChange={(event) => {
                setCategory(event.target.value);
                setRecipients([]);
                setMembers([]);
              }}
            >
              {data?.categories.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            收件人
            <input
              placeholder="搜索成员"
              value={memberQuery}
              disabled={disabled}
              onChange={(event) => setMemberQuery(event.target.value)}
            />
          </label>
          <div className={styles.recipients}>
            {members
              .filter((row) =>
                row.name
                  .toLocaleLowerCase()
                  .includes(memberQuery.toLocaleLowerCase()),
              )
              .map((row) => (
                <label key={row.id}>
                  <input
                    type="checkbox"
                    checked={recipients.includes(row.id)}
                    disabled={
                      disabled ||
                      (!recipients.includes(row.id) && recipients.length >= 19)
                    }
                    onChange={(event) =>
                      setRecipients((current) =>
                        event.target.checked
                          ? [...current, row.id]
                          : current.filter((id) => id !== row.id),
                      )
                    }
                  />
                  {row.name}
                </label>
              ))}
            {!members.length && <p>当前没有可选择的其他成员</p>}
          </div>
          <label>
            标题
            <input
              required
              maxLength={160}
              value={title}
              disabled={disabled}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>
          <label>
            消息
            <textarea
              required
              rows={4}
              maxLength={8000}
              value={body}
              disabled={disabled}
              onChange={(event) => setBody(event.target.value)}
            />
          </label>
          <footer>
            <span>
              {recipients.length
                ? `已选 ${recipients.length} 位成员`
                : "仅所选成员可见"}
            </span>
            <Button
              size="sm"
              disabled={
                disabled || !title.trim() || !body.trim() || !recipients.length
              }
            >
              发送消息
            </Button>
          </footer>
        </form>
      </dialog>
    </section>
  );
}
