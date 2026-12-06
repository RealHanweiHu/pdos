"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowClockwise, MagnifyingGlass } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { readSessionRuns } from "@/lib/pai-sessions";
import { browserApi } from "@/lib/browser-api";
import { categoryTransport } from "@/lib/category-transport";
import { readConversations, readUnifiedConversations, writePresentation, recoverPresentation } from "@/features/xiaopai/lib/pai-session-presentation";
import type { PaiConversationList, PaiConversation, PresentationAction, PresentationRequest } from "@/features/xiaopai/lib/pai-session-presentation";
import type { PaiRunHead, PaiSessionApi, PaiSessionRuns, PaiSessionScope } from "@/lib/pai-sessions";
import { SessionDeleteConfirm } from "./session-delete";
import styles from "./session-history.module.css";
import { goalTitle } from "@/lib/goal-title";
import { relativeTime } from "@/lib/notifications";

type Props = {
  api: PaiSessionApi; scope: { categoryId: string | null; proposalId?: string | null; projectId?: string | null }; principalId?: string;
  currentSessionId?: string | null; currentRunId?: string | null; refreshVersion?: number; disabled?: boolean;
  observedRun?: Pick<PaiRunHead, "run_id" | "status"> | null;
  unified?: boolean;
  onSelectConversation?: (item: PaiConversation) => void;
  onSelectRun: (runId: string, sessionId: string) => void; onClearSelection: (opening?: boolean) => void; onPermissionDenied?: () => void;
};
const labels: Record<string, string> = { queued: "等待执行", running: "执行中", waiting_input: "待答复", completed: "已完成", partial: "部分结果", failed: "未完成", cancelled: "已取消" };
const friendlyTime = (value: string) => new Date(value).toLocaleString("zh-CN", { year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
const message = (failure: unknown) => failure instanceof Error ? failure.message : "会话读取暂不可用。";

/** API identity is part of the read scope, including when a caller changes transport in place. */
function cleanGoal(value: string) {
  return value.replace(/^(?:创建品类|引导创建品类|创建品类并调研竞品)\n/, "");
}
function conversationTitle(item: PaiConversation) {
  const custom = item.presentation.title?.split("\n")[0].trim();
  if (custom) return custom;
  const baseGoal = item.first_goal || item.latest_run.goal;
  return goalTitle(cleanGoal(baseGoal), "新对话");
}
const lastActive = (item: PaiConversation) => item.latest_run.created_at ?? ("recorded_at" in item.latest_run ? item.latest_run.recorded_at : item.created_at);
/** 置顶 / 等你回复 / 今天 / 更早, keeping the server's order inside each group. */
function groupsOf(items: PaiConversation[], now: Date) {
  const today = new Date(now); today.setHours(0, 0, 0, 0);
  const groups: { label: string; items: PaiConversation[] }[] = [{ label: "置顶", items: [] }, { label: "等你回复", items: [] }, { label: "今天", items: [] }, { label: "更早", items: [] }];
  for (const item of items) groups[item.presentation.pinned ? 0 : item.latest_run.status === "waiting_input" ? 1 : Date.parse(lastActive(item)) >= today.getTime() ? 2 : 3].items.push(item);
  return groups.filter(group => group.items.length);
}
/** Only states worth a glance are named; a finished conversation shows its time alone. */
const noted: Record<string, string> = { queued: "等待执行", running: "执行中", waiting_input: "等你回复", failed: "未完成", partial: "部分结果" };

export function SessionHistory(props: Props) {
  const [binding, setBinding] = useState({ api: props.api, revision: 0 });
  if (binding.api !== props.api) { setBinding({ api: props.api, revision: binding.revision + 1 }); return null; }
  const modeKey = props.unified ? "unified" : `${props.scope.categoryId ?? "personal"}:${props.scope.proposalId ?? ""}:${props.scope.projectId ?? ""}`;
  return <HistoryIdentity key={`${binding.revision}:${props.principalId ?? "resolve"}:${modeKey}`} {...props} />;
}

function HistoryIdentity(props: Props) {
  const { api, principalId: knownPrincipalId, onClearSelection } = props;
  const [who, setWho] = useState<{ principalId?: string; error?: string }>({});
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (knownPrincipalId) return;
    let active = true;
    void api<{ principal_id: string }>("v1/session").then(value => {
      if (typeof value.principal_id !== "string") throw new Error("当前身份无法核对。");
      if (active) setWho({ principalId: value.principal_id });
    }).catch(failure => { if (active) { setWho({ error: message(failure) }); onClearSelection(); } });
    return () => { active = false; };
  }, [api, knownPrincipalId, attempt, onClearSelection]);
  const principalId = props.principalId ?? who.principalId;
  if (!principalId) return <div className={styles.history}><p role={who.error ? "alert" : "status"}>{who.error || "正在核对当前身份…"}</p>{who.error && <Button size="sm" variant="ghost" onClick={() => { setWho({}); setAttempt(value => value + 1); }}>重新核对身份</Button>}</div>;
  return <HistoryPages {...props} principalId={principalId} />;
}

function HistoryPages({ api, scope, principalId, currentSessionId, currentRunId, observedRun, refreshVersion = 0, disabled, unified = false, onSelectConversation, onSelectRun, onClearSelection, onPermissionDenied }: Props & { principalId: string }) {
  const [q, setQ] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const composing = useRef(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [view, setView] = useState<"active" | "archived">("active");
  const [editor, setEditor] = useState<{ key: string; item: PaiConversation; title: string } | null>(null);
  const [operation, setOperation] = useState<{ request: PresentationRequest; itemScope?: PaiSessionScope; key: string; state: "sending" | "unknown" | "recovering"; error: string } | null>(null);
  const [operationError, setOperationError] = useState("");
  const [deleting, setDeleting] = useState<{ key: string; item: PaiConversation } | null>(null);
  const [deleted, setDeleted] = useState(false);
  const operationGeneration = useRef(0);
  const [list, setList] = useState<{ key: string; scopeKey: string; value: { items: PaiConversation[]; next_cursor: string | null } | null; error: string; loading: boolean }>({ key: "", scopeKey: "", value: null, error: "", loading: true });
  const [selectedSession, setSelectedSession] = useState<string | null>(null);
  const [runs, setRuns] = useState<{ key: string; value: PaiSessionRuns | null; error: string; loading: boolean }>({ key: "", value: null, error: "", loading: false });
  const generation = useRef(0), runGeneration = useRef(0);
  const readScope: PaiSessionScope = { principalId, categoryId: scope.categoryId, proposalId: scope.proposalId, projectId: scope.projectId };
  const queryText = typeof window === "undefined" ? q : debouncedQ;
  useEffect(() => {
    if (typeof window === "undefined" || composing.current) return;
    const timer = setTimeout(() => setDebouncedQ(q.trim() ? q : ""), q.trim() ? 250 : 0);
    return () => clearTimeout(timer);
  }, [q]);
  useEffect(() => {
    if (typeof document === "undefined") return;
    const dismiss = (event: PointerEvent) => {
      const container = rootRef.current;
      if (!container) return;
      container.querySelectorAll<HTMLDetailsElement>(`details.${styles.sessionMenu}[open]`).forEach(menu => {
        if (!(event.target instanceof Node) || !menu.contains(event.target)) menu.open = false;
      });
    };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, []);
  const scopeKey = JSON.stringify([principalId, unified ? "unified" : scope.categoryId, unified ? null : scope.proposalId ?? null, unified ? null : scope.projectId ?? null, queryText, view]);
  const listKey = JSON.stringify([principalId, unified ? "unified" : scope.categoryId, unified ? null : scope.proposalId ?? null, unified ? null : scope.projectId ?? null, queryText, view, refreshVersion, refresh]);
  const sameScope = list.scopeKey === scopeKey;
  const listCurrent = list.key === listKey ? list : sameScope ? { ...list, loading: !list.value } : { value: null, error: "", loading: true };
  const sessionId = list.key === listKey ? selectedSession : null;
  const runKey = `${listKey}:${sessionId ?? ""}`;
  const runsCurrent = runs.key === runKey ? runs : { value: null, error: "", loading: !!sessionId };
  const scopeRef = useRef({ api, listKey });
  useEffect(() => { scopeRef.current = { api, listKey }; });
  const loadList = useCallback(async (cursor?: string) => {
    const own = ++generation.current, key = listKey, skey = scopeKey;
    if (!cursor) { setEditor(null); setSelectedSession(null); runGeneration.current++; setRuns({ key: "", value: null, loading: false, error: "" }); }
    setList(old => ({ key, scopeKey: skey, value: (cursor && old.key === key) || (!cursor && old.scopeKey === skey) ? old.value : null, loading: true, error: "" }));
    try {
      if (unified) {
        const page = await readUnifiedConversations(browserApi, principalId, { q: queryText, view, pageSize: 40 });
        if (generation.current !== own || scopeRef.current.listKey !== key || scopeRef.current.api !== api) return;
        setList({ key, scopeKey: skey, loading: false, error: "", value: { items: page.items, next_cursor: null } });
        return;
      }
      const page: PaiConversationList = await readConversations(api, { principalId, categoryId: scope.categoryId, proposalId: scope.proposalId, projectId: scope.projectId }, { q: queryText, cursor, view });
      if (generation.current !== own || scopeRef.current.listKey !== key || scopeRef.current.api !== api) return;
      setList(old => {
        const prior = cursor && old.key === key ? old.value : null;
        if (prior && (prior.next_cursor !== cursor || page.next_cursor === cursor)) return { key, scopeKey: skey, value: null, loading: false, error: "分页位置已变化，请重新读取会话。" };
        return { key, scopeKey: skey, loading: false, error: "", value: prior ? { items: [...prior.items, ...page.items.filter(item => !prior.items.some(previous => previous.session_id === item.session_id))], next_cursor: page.next_cursor } : { items: page.items, next_cursor: page.next_cursor } };
      });
    } catch (failure) { if (generation.current === own && scopeRef.current.listKey === key) { setList({ key, scopeKey: skey, value: null, loading: false, error: message(failure) }); setSelectedSession(null); setRuns({ key: "", value: null, loading: false, error: "" }); runGeneration.current++; if ([401, 403].includes((failure as { status?: number }).status ?? 0) && onPermissionDenied) onPermissionDenied(); else onClearSelection(); } }
  }, [api, principalId, unified, scope.categoryId, scope.proposalId, scope.projectId, queryText, view, listKey, scopeKey, onClearSelection, onPermissionDenied]);
  useEffect(() => {
    let active = true;
    const listCounter = generation, runCounter = runGeneration, operationCounter = operationGeneration;
    void Promise.resolve().then(() => { if (active) return loadList(); });
    return () => { active = false; listCounter.current++; runCounter.current++; operationCounter.current++; };
  }, [loadList]);
  const loadRuns = async (id: string, cursor?: string, openLatest = false) => {
    const own = ++runGeneration.current, key = `${listKey}:${id}`;
    setRuns(old => ({ key, value: cursor && old.key === key ? old.value : null, loading: true, error: "" }));
    try {
      const page = await readSessionRuns(api, readScope, id, { cursor });
      if (runGeneration.current !== own || scopeRef.current.listKey !== listKey || scopeRef.current.api !== api) return;
      setRuns(old => {
        const prior = cursor && old.key === key ? old.value : null;
        if (prior && (prior.next_cursor !== cursor || page.next_cursor === cursor)) return { key, value: null, loading: false, error: "分页位置已变化，请重新读取本会话工作。" };
        return { key, loading: false, error: "", value: prior ? { ...page, items: [...prior.items, ...page.items.filter(item => !prior.items.some(previous => previous.run_id === item.run_id))] } : page };
      });
      if (openLatest && page.items[0]) onSelectRun(page.items[0].run_id, id);
    } catch (failure) { if (runGeneration.current === own && scopeRef.current.listKey === listKey) {
      setRuns({ key, value: null, loading: false, error: message(failure) });
      if ((failure as { status?: number }).status !== 503) {
        setList({ key: listKey, scopeKey, value: null, loading: false, error: `${message(failure)} 请刷新会话以重新核对可读范围。` });
        setSelectedSession(null);
      }
      if ([401, 403].includes((failure as { status?: number }).status ?? 0) && onPermissionDenied) onPermissionDenied(); else onClearSelection();
    } }
  };
  function clear(parent = false, opening = false) { setDeleted(false); setEditor(null); setDeleting(null); runGeneration.current++; setSelectedSession(null); setRuns({ key: "", value: null, loading: false, error: "" }); if (parent) onClearSelection(opening); }
  const visibleEditor = editor?.key === listKey ? editor : null;
  const visibleDeleting = deleting?.key === listKey ? deleting : null;
  function finishDeletion(item: PaiConversation) {
    // The open conversation is cleared only when it is the Session that was deleted.
    clear(currentSessionId === item.session_id || sessionId === item.session_id);
    setDeleted(true); setRefresh(value => value + 1);
  }
  const pending = operation && { ...operation, state: operation.key === listKey ? operation.state : "unknown" };
  async function manage(request: PresentationRequest, recovery = false, itemScope?: PaiSessionScope) {
    const own = ++operationGeneration.current, key = listKey;
    const targetScope = itemScope ?? readScope;
    const targetApi: PaiSessionApi = unified ? (targetScope.categoryId ? categoryTransport(targetScope.categoryId, browserApi) : browserApi) : api;
    setEditor(null); setOperationError("");
    setOperation({ request, itemScope: targetScope, key, state: recovery ? "recovering" : "sending", error: "" });
    try {
      if (recovery) await recoverPresentation(targetApi, targetScope, request); else await writePresentation(targetApi, targetScope, request);
      if (operationGeneration.current !== own || scopeRef.current.listKey !== key || scopeRef.current.api !== api) return;
      setOperation(null); clear(); setRefresh(value => value + 1);
    } catch (failure) {
      if (operationGeneration.current !== own || scopeRef.current.listKey !== key || scopeRef.current.api !== api) return;
      const status = (failure as { status?: number }).status;
      if (recovery || status === undefined || status >= 500) {
        setOperation({ request, itemScope: targetScope, key, state: "unknown", error: recovery && status === 404 ? "还没有查到保存结果；可以再查一次，或者点“再试一次”。" : message(failure) });
        if (status === 401 || status === 403) { clear(); setList({ key, scopeKey, value: null, loading: false, error: "当前会话范围须重新核对。" }); }
      } else {
        setOperation(null); clear(); setRefresh(value => value + 1);
        setOperationError(status === 409 ? "会话已发生变化，已重新读取；请核对后再操作。" : message(failure));
      }
    }
  }
  function startManagement(item: PaiConversation, action: PresentationAction, title?: string | null) {
    if (operation || disabled) return;
    const body = { expected_revision: item.presentation.revision, request_key: crypto.randomUUID(), action, ...(action === "rename" ? { title: title ?? null } : {}) };
    const itemScope: PaiSessionScope = unified
      ? { principalId, categoryId: item.scope.category_id, proposalId: item.scope.proposal_id, projectId: item.scope.project_id }
      : readScope;
    void manage({ sessionId: item.session_id, body }, false, itemScope);
  }
  const items = (listCurrent.value?.items ?? []).map(item => {
    const head = item.latest_run;
    if (!observedRun || observedRun.status === "hidden") return item;
    const matchesRun = head.run_id === observedRun.run_id;
    const matchesCurrentSession = Boolean(currentSessionId && item.session_id === currentSessionId && currentRunId === observedRun.run_id);
    if (!matchesRun && !matchesCurrentSession) return item;
    if ((head.status !== "queued" && head.status !== "running" && head.status !== "waiting_input")
        || head.status === observedRun.status) return item;
    return { ...item, latest_run: { ...head, run_id: observedRun.run_id, status: observedRun.status } };
  });
  const tooLong = [...q].length > 160;
  return <div ref={rootRef} className={styles.history} aria-label="持久会话记录">
    <label className={styles.search}><MagnifyingGlass size={13} aria-hidden="true" /><span className="sr-only">搜索会话名称、原目标或完整标识</span><input type="search" value={q} disabled={disabled} aria-invalid={tooLong} onCompositionStart={() => { composing.current = true; }} onCompositionEnd={event => { composing.current = false; setDebouncedQ(event.currentTarget.value); }} onChange={event => { clear(); setQ(event.target.value); }} placeholder="搜索会话" /></label>
    <div className={styles.tabs} role="group" aria-label="会话视图">{(["active", "archived"] as const).map(value => <Button key={value} size="sm" variant={view === value ? "secondary" : "ghost"} disabled={disabled} aria-pressed={view === value} onClick={() => { clear(); setView(value); }}>{value === "active" ? "最近" : "已归档"}</Button>)}</div>
    <div className={styles.heading}><Button size="sm" variant="ghost" disabled={disabled || listCurrent.loading} onClick={() => { clear(); setRefresh(value => value + 1); }} aria-label="刷新会话" title="刷新会话"><ArrowClockwise size={13}/></Button></div>
    {operationError && <p role="alert">{operationError}</p>}
    {deleted && <p role="status">会话已删除。</p>}
    {pending && <section className={styles.recovery} aria-label="核对原会话修改">
      <p role="status">{pending.state === "unknown" ? "没能确认会话修改是否成功。“刷新会话”只重新读取，不会再次提交。" : pending.state === "recovering" ? "正在查看是否已保存…" : "正在提交会话修改…"}</p>
      {pending.error && <p role="alert">{pending.error}</p>}
      <details className={styles.identifiers}><summary>操作编号</summary><p>{pending.request.body.request_key}</p></details>
      {pending.state === "unknown" && <div className={styles.actions}><Button size="sm" variant="secondary" disabled={disabled} onClick={() => void manage(pending.request, true, pending.itemScope)}>查看是否已保存</Button><Button size="sm" variant="outline" disabled={disabled} onClick={() => void manage(pending.request, false, pending.itemScope)}>再试一次</Button></div>}
    </section>}
    {tooLong && <p role="alert">搜索词最多 160 个字符。</p>}
    {listCurrent.loading && <p role="status">正在读取会话…</p>}
    {listCurrent.error && <p role="alert">{listCurrent.error}</p>}
    {!tooLong && groupsOf(items, new Date()).map(group => <section key={group.label} className={styles.group} aria-label={group.label}><p className={styles.groupLabel} aria-hidden="true">{group.label}</p>{group.items.map(item => {
      const sameBackingScope = !unified || ((item.scope.category_id ?? null) === (scope.categoryId ?? null) && (item.scope.project_id ?? null) === (scope.projectId ?? null));
      const deleteApi: PaiSessionApi = unified ? (item.scope.category_id ? categoryTransport(item.scope.category_id, browserApi) : browserApi) : api;
      const deleteCategoryId = unified ? item.scope.category_id : (scope.categoryId || null);
      return <div className={styles.sessionRecord} key={item.session_id} data-waiting={item.latest_run.status === "waiting_input" || undefined}><button className={styles.session} type="button" title={item.context_label ? `${conversationTitle(item)} · ${item.context_label}` : conversationTitle(item)} disabled={disabled} aria-pressed={sessionId === item.session_id || currentSessionId === item.session_id} onClick={() => {
        if (!sameBackingScope && onSelectConversation) { clear(); onSelectConversation(item); return; }
        clear(true, true); setSelectedSession(item.session_id); void loadRuns(item.session_id, undefined, true);
      }}>
      <strong>{item.presentation.pinned ? "· " : ""}{conversationTitle(item)}</strong>
      {item.latest_run.status === "hidden" && <span className={styles.meta}>原回答已隐藏</span>}

    </button>{item.latest_run.status !== "hidden" && <span className={styles.when} aria-hidden="true">{noted[item.latest_run.status] ? `${noted[item.latest_run.status]} · ` : ""}{relativeTime(lastActive(item), new Date())}</span>}<details className={styles.sessionMenu} onKeyDown={event => { if (event.key === "Escape" && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) { event.currentTarget.open = false; event.currentTarget.querySelector("summary")?.focus(); } }}><summary aria-label={`管理会话：${conversationTitle(item)}`}>···</summary><div className={styles.actions}>
      <Button size="sm" variant="ghost" disabled={disabled || !!operation || listCurrent.loading} onClick={event => { event?.currentTarget?.closest?.("details")?.removeAttribute("open"); setDeleting(null); setEditor({ key: listKey, item, title: item.presentation.title ?? "" }); }}>重命名</Button>
      <Button size="sm" variant="ghost" disabled={disabled || !!operation || listCurrent.loading} onClick={event => { event?.currentTarget?.closest?.("details")?.removeAttribute("open"); startManagement(item, item.presentation.pinned ? "unpin" : "pin"); }}>{item.presentation.pinned ? "取消置顶" : "置顶"}</Button>
      <Button size="sm" variant="ghost" disabled={disabled || !!operation || listCurrent.loading} onClick={event => { event?.currentTarget?.closest?.("details")?.removeAttribute("open"); startManagement(item, item.presentation.archived ? "restore" : "archive"); }}>{item.presentation.archived ? "恢复会话" : "归档"}</Button>
      <Button size="sm" variant="ghost" className={styles.danger} disabled={disabled || !!operation || listCurrent.loading} onClick={event => { event?.currentTarget?.closest?.("details")?.removeAttribute("open"); setEditor(null); setDeleted(false); setDeleting({ key: listKey, item }); }}>删除</Button>
    </div></details>{visibleDeleting?.item.session_id === item.session_id && <SessionDeleteConfirm api={deleteApi} categoryId={deleteCategoryId} sessionId={item.session_id} title={conversationTitle(item)} disabled={disabled || !!operation} onCancel={() => setDeleting(null)} onDeleted={() => finishDeletion(item)}/>}{visibleEditor?.item.session_id === item.session_id && <form className={styles.editor} onSubmit={event => { event.preventDefault(); if (visibleEditor.title.trim() && [...visibleEditor.title.trim()].length <= 160) startManagement(item, "rename", visibleEditor.title.trim()); }}>
      <label>会话名称<input aria-label="会话名称" value={visibleEditor.title} disabled={disabled || !!operation} onChange={event => setEditor({ ...visibleEditor, title: event.target.value })} /></label>
      <p className={styles.hint}>名称最多 160 个字符；恢复原目标会移除自定义名称。</p>
      <div className={styles.actions}><Button type="submit" size="sm" disabled={disabled || !!operation || !visibleEditor.title.trim() || [...visibleEditor.title.trim()].length > 160}>保存名称</Button><Button type="button" size="sm" variant="ghost" disabled={disabled || !!operation} onClick={() => startManagement(item, "rename", null)}>恢复原目标名称</Button><Button type="button" size="sm" variant="ghost" onClick={() => setEditor(null)}>取消</Button></div>
    </form>}</div>; })} </section>)}
    {!listCurrent.loading && !listCurrent.error && listCurrent.value?.items.length === 0 && <p className={styles.hint}>{q.trim() ? "当前范围没有匹配的可读会话。" : "聊过的内容会保留在这里。"}</p>}
    {listCurrent.value?.next_cursor && <Button size="sm" variant="ghost" disabled={disabled || listCurrent.loading} onClick={() => void loadList(listCurrent.value!.next_cursor!)}>加载更多会话</Button>}
    {sessionId && <details className={styles.runs} aria-label="所选会话的工作"><summary>会话记录</summary>
      <h3>会话中的工作</h3><details className={styles.identifiers}><summary>记录标识</summary><p>会话 {sessionId}</p>{runsCurrent.value && <p>原建立时间：{friendlyTime(runsCurrent.value.session.created_at)}</p>}</details><p className={styles.hint}>原目标保留；不可读的回答显示隐藏说明，继续对话按当前运行核对。</p>
      {runsCurrent.loading && <p role="status">正在读取会话工作…</p>}{runsCurrent.error && <p role="alert">{runsCurrent.error}</p>}
      {runsCurrent.error && <Button size="sm" variant="ghost" disabled={disabled} onClick={() => void loadRuns(sessionId)}>重新读取会话工作</Button>}
      {runsCurrent.value?.items.map(item => <div key={item.run_id} className={styles.runRecord}><button type="button" className={styles.run} disabled={disabled || runsCurrent.loading} aria-pressed={currentRunId === item.run_id} onClick={() => onSelectRun(item.run_id, sessionId)}><strong>{item.goal.split("\n")[0]}</strong><span className={styles.meta}>{item.status === "hidden" ? "原回答已隐藏" : labels[item.status]}{item.reverted ? " · 已撤回" : ""}</span>{item.status === "hidden" ? <span>记录时间：<time dateTime={item.recorded_at} title={item.recorded_at}>{friendlyTime(item.recorded_at)}</time></span> : <time dateTime={item.created_at} title={item.created_at}>{friendlyTime(item.created_at)}</time>}</button>{item.status === "hidden" ? <p className={styles.hint}>{item.hidden_message}</p> : <details className={styles.identifiers}><summary>运行记录标识</summary><p>运行 {item.run_id}</p><p>原建立时间：{friendlyTime(item.created_at)}</p>{item.continued_from_id && <p>续接自 {item.continued_from_id}</p>}</details>}</div>)}
      {runsCurrent.value && <p className={styles.hint}>已加载 {runsCurrent.value.items.length} / {runsCurrent.value.session.run_count} 项历史记录</p>}
      {runsCurrent.value?.next_cursor && <Button size="sm" variant="ghost" disabled={disabled || runsCurrent.loading} onClick={() => void loadRuns(sessionId, runsCurrent.value!.next_cursor!)}>加载更多会话工作</Button>}
    </details>}
  </div>;
}
