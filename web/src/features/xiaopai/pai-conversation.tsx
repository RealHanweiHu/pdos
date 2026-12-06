import { formatMoment } from "@/lib/format-time";
import { useCallback, useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { ArrowClockwise, ArrowDown, ArrowUpRight, Check, Copy, DotsThree, FileText, Folder, Info, Minus, SidebarSimple, Plus, Sparkle, Trash, X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { usedSkillName, type RunFailureView } from "@/lib/run-process";
import { ReplyText } from "./reply-text";
import { AnswerSources, type Answer } from "./answer-sources";
import type { WorkProductRun } from "./lib/work-products";
import styles from "./pai-conversation.module.css";

export type LoadedSkill = { key: string; version?: string };

/** Follow new replies, while immediately yielding when the user scrolls up to read earlier messages. */
export function usePaiScroll(panel: RefObject<HTMLElement | null>, turnKey?: string) {
  const follow = useRef(true);
  const lastHeight = useRef(0);
  const touchStartY = useRef<number | null>(null);
  const [showJump, setShowJump] = useState(false);
  useEffect(() => {
    if (typeof MutationObserver === "undefined") return;
    const thread = panel.current?.querySelector<HTMLDivElement>('[aria-label="小Pai 对话线程"]');
    if (!thread) return;
    lastHeight.current = thread.scrollHeight;
    const onWheel = (event: WheelEvent) => {
      if (event.deltaY < 0) follow.current = false;
    };
    const onTouchStart = (event: TouchEvent) => {
      touchStartY.current = event.touches[0]?.clientY ?? null;
    };
    const onTouchMove = (event: TouchEvent) => {
      const y = event.touches[0]?.clientY;
      if (touchStartY.current !== null && y !== undefined && y > touchStartY.current + 6) {
        follow.current = false;
      }
    };
    const scroll = () => {
      const distance = thread.scrollHeight - thread.clientHeight - thread.scrollTop;
      if (distance < 32) follow.current = true;
      else if (distance > 64) follow.current = false;
      setShowJump(distance > 120);
    };
    const observer = new MutationObserver(() => {
      const nextHeight = thread.scrollHeight;
      if (follow.current && nextHeight > lastHeight.current) {
        thread.scrollTop = nextHeight;
      }
      lastHeight.current = nextHeight;
    });
    observer.observe(thread, { childList: true, subtree: true, characterData: true });
    thread.addEventListener("scroll", scroll, { passive: true });
    thread.addEventListener("wheel", onWheel, { passive: true });
    thread.addEventListener("touchstart", onTouchStart, { passive: true });
    thread.addEventListener("touchmove", onTouchMove, { passive: true });
    return () => {
      observer.disconnect();
      thread.removeEventListener("scroll", scroll);
      thread.removeEventListener("wheel", onWheel);
      thread.removeEventListener("touchstart", onTouchStart);
      thread.removeEventListener("touchmove", onTouchMove);
    };
  }, [panel]);
  useEffect(() => {
    follow.current = true;
    if (typeof MutationObserver === "undefined") return;
    const thread = panel.current?.querySelector<HTMLDivElement>('[aria-label="小Pai 对话线程"]');
    if (thread) {
      thread.scrollTop = thread.scrollHeight;
      lastHeight.current = thread.scrollHeight;
    }
    void Promise.resolve().then(() => setShowJump(false));
  }, [panel, turnKey]);
  const jumpToBottom = useCallback(() => {
    const thread = panel.current?.querySelector<HTMLDivElement>('[aria-label="小Pai 对话线程"]');
    follow.current = true;
    setShowJump(false);
    if (thread) thread.scrollTo({ top: thread.scrollHeight, behavior: "smooth" });
  }, [panel]);
  return { showJump, jumpToBottom };
}

export function PaiScrollToBottom({ visible, onClick }: { visible: boolean; onClick: () => void }) {
  if (!visible) return null;
  return <button type="button" className={styles.scrollBottomBtn} onClick={onClick} aria-label="回到底部" title="回到底部"><ArrowDown size={14} aria-hidden="true" /><span>回到底部</span></button>;
}

/** Skill chips describe persisted load events, never a client-side capability grant. */
export function loadedSkillFacts(events: { event: { type: string; key?: string; version?: string } }[]): LoadedSkill[] {
  return [...new Map(events.flatMap(({ event }) => event.type === "skill_loaded" && event.key
    ? [[`${event.key}:${event.version ?? ""}`, { key: event.key, version: event.version }] as const] : [])).values()];
}

function bindScopeMenu(el: HTMLDetailsElement | null) {
  if (!el || typeof document === "undefined") return;
  const dismiss = (event: PointerEvent) => {
    if (!el.open) return;
    if (!(event.target instanceof Node) || !el.contains(event.target)) el.open = false;
  };
  document.addEventListener("pointerdown", dismiss);
  return () => document.removeEventListener("pointerdown", dismiss);
}

export function PaiScope({ scope, skills, hasRun, title, historyOpen, onHistoryToggle, asideOpen, onAsideToggle, onNewConversation, onBackground, onDeleteSession, onViewRecord, disabled, actions, context, children }: {
  actions?: ReactNode; children?: ReactNode;
  /** Design A: the conversation's scope sits beside its title instead of on a row of its own. */
  context?: ReactNode;
  asideOpen?: boolean;
  onAsideToggle?: () => void;
  onBackground?: () => void;
  onViewRecord?: () => void;
  /** P121 第 8 项: opens the delete confirmation for the conversation on screen. */
  onDeleteSession?: () => void;
  scope: string; skills: LoadedSkill[]; hasRun: boolean; title?: string; historyOpen?: boolean; onHistoryToggle?: () => void; onNewConversation?: () => void; disabled?: boolean;
}) {
  return <div className={styles.scopeBar}>
    {onHistoryToggle && <Button size="sm" variant="ghost" className={styles.historyToggle} aria-label={historyOpen ? "返回对话" : "工作记录"} title={historyOpen ? "返回对话" : "会话记录"} aria-expanded={!!historyOpen} onClick={onHistoryToggle}><SidebarSimple size={16} aria-hidden="true" /></Button>}
    <span className={styles.conversationTitle} title={title || "小Pai"}>{title?.split("\n")[0] || "小Pai"}</span>
    {context}
    <span className={styles.scopeSpacer} />
    {onAsideToggle && hasRun && <Button size="sm" variant="ghost" className={styles.toolbarButton} aria-label={asideOpen ? "收起运行详情" : "查看运行详情"} title={asideOpen ? "收起运行详情" : "运行详情"} aria-pressed={!!asideOpen} onClick={onAsideToggle}><Info size={16} aria-hidden="true" /></Button>}
    {onNewConversation && <Button size="sm" variant="ghost" className={styles.toolbarButton} aria-label="新建对话" title="新建对话" disabled={disabled} onClick={onNewConversation}><Plus size={16} aria-hidden="true" /></Button>}
    <details ref={bindScopeMenu} className={styles.conversationInfo} onKeyDown={event => { if (event.key === "Escape" && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) { event.currentTarget.open = false; event.currentTarget.querySelector("summary")?.focus(); } }}><summary aria-label="会话信息" title="更多"><DotsThree size={18} aria-hidden="true"/></summary><div>
      {onBackground && <button type="button" className={styles.backgroundAction} aria-label="后台继续" disabled={disabled} title="收起对话，继续在后台处理" onClick={event => { event.currentTarget.closest("details")?.removeAttribute("open"); onBackground(); }}><Minus size={15} aria-hidden="true"/>后台继续</button>}
      {onViewRecord && <button type="button" className={styles.backgroundAction} onClick={event => { event.currentTarget.closest("details")?.removeAttribute("open"); onViewRecord(); }}>查看运行记录</button>}
      <p>范围：{scope}</p>
      {hasRun && <><p>已使用的技能</p>{skills.map(skill => <span key={`${skill.key}:${skill.version ?? ""}`} className={styles.skillChip}><Check size={11} aria-hidden="true" />{usedSkillName(skill.key)}</span>)}{!skills.length && <p>尚无使用记录</p>}</>}
      {children}
      <PaiPolicy />
      {onDeleteSession && <button type="button" className={`${styles.backgroundAction} ${styles.deleteAction}`} disabled={disabled} title="删除这个会话" onClick={event => { event.currentTarget.closest("details")?.removeAttribute("open"); onDeleteSession(); }}><Trash size={15} aria-hidden="true"/>删除会话</button>}
    </div></details>{actions}
  </div>;
}

export function PaiMessage({ from, label, children }: { from: "user" | "pai"; label?: string; children: ReactNode }) {
  return <article className={`${styles.message}${from === "user" ? ` ${styles.user}` : ""}`} aria-label={label ?? (from === "user" ? "你委派的目标" : "小Pai 的实际结果")}>
    {from === "pai" && <p className={styles.who}><span className={styles.agentTag}><Sparkle size={14} aria-hidden="true" /><span className="sr-only">小Pai</span></span></p>}
    <div className={from === "user" ? styles.bubble : styles.messageBody}>{children}</div>
  </article>;
}

/** P180: what the person added while this run was working, as the server recorded it. */
export type PaiSteer = { id: string; text: string; created_at: string; state: "pending" | "applied" };

/**
 * Mid-run messages of one run. One 小Pai never read is shown only while the run still
 * works; after that the composer offers it as the next message instead.
 */
export function PaiSteers({ steers, working }: { steers?: PaiSteer[] | null; working: boolean }) {
  return <>{(steers ?? []).filter(item => item.state === "applied" || working).map(item =>
    <PaiMessage key={item.id} from="user" label="你在处理过程中补充的消息">
      <p className="whitespace-pre-wrap break-words text-sm">{item.text}</p>
      <p className={styles.steerNote}>{item.state === "applied" ? "处理中补充 · 小Pai已读到" : "处理中补充 · 小Pai下一步会读到"}</p>
    </PaiMessage>)}</>;
}

/** A presentation record has no original Run status, creation clock or actions. */
export function PaiHiddenResponse({ run }: { run: { hidden_message: string; recorded_at: string } }) {
  return <div role="status"><p className={styles.response}>{run.hidden_message}</p><p className="text-xs text-muted-foreground">记录时间：<time dateTime={run.recorded_at} title={run.recorded_at}>{formatMoment(run.recorded_at)}</time></p></div>;
}

type ResponseRun = {
  run_id?: string;
  status: string;
  reverted: boolean;
  error_code?: string | null;
  failure?: RunFailureView | null;
  result?: {
    summary?: string;
    unfinished?: string[];
    result?: { assistant?: Answer; findings_count?: number; context_incomplete?: boolean; missing?: unknown } | null;
  } | null;
};

/** Why a failed run stopped and what to do next: the server's words, not a pointer elsewhere. */
export function PaiRunFailure({ failure, runId, onRetry }: { failure: RunFailureView; runId?: string; onRetry?: () => void }) {
  const id = failure.run_id ?? runId;
  return <div className={styles.failure} role="status">
    <p className={styles.response}>这次没能完成回复：{failure.cause}</p>
    <p className={styles.failureNext}>{failure.next_step}</p>
    {failure.stage_label && <p className={styles.failureMeta}>停在“{failure.stage_label}”这一步</p>}
    {id && <p className={styles.failureMeta}>运行编号：<code>{id}</code></p>}
    {onRetry && failure.retry && <Button type="button" size="sm" variant="outline" onClick={onRetry}>再试一次</Button>}
  </div>;
}

function ReplyActions({ text, onRetry }: { text: string; onRetry?: () => void }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const copy = () => {
    const done = () => {
      setCopied(true);
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1500);
    };
    if (typeof navigator !== "undefined" && navigator.clipboard) {
      void navigator.clipboard.writeText(text).then(done).catch(() => {});
      return;
    }
    if (typeof document !== "undefined") {
      const el = document.createElement("textarea");
      el.value = text;
      el.style.position = "fixed";
      el.style.opacity = "0";
      document.body.appendChild(el);
      el.select();
      try { if (document.execCommand("copy")) done(); } catch { /* noop */ }
      document.body.removeChild(el);
    }
  };
  return <div className={styles.replyActions} aria-label="消息操作">
    <button type="button" className={styles.replyActionBtn} onClick={copy} aria-label={copied ? "已复制" : "复制回复"} title={copied ? "已复制" : "复制回复"}>
      {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
    </button>
    {onRetry && <button type="button" className={styles.replyActionBtn} onClick={onRetry} aria-label="重新提问" title="放回输入框重试">
      <ArrowClockwise size={14} aria-hidden="true" />
    </button>}
  </div>;
}

/** The conversation shows the answer; execution diagnostics stay in its disclosure. */
export function PaiResponse({ run, collapsedCitationIds, onRetry }: { run: ResponseRun; collapsedCitationIds?: string[]; onRetry?: () => void }) {
  const payload = run.result?.result;
  const contextStopped = run.status === "partial" && payload?.context_incomplete === true;
  const summary = run.reverted ? undefined : contextStopped
    ? run.result?.summary?.replace(/^context_incomplete[：:]\s*/, "") : run.result?.summary;
  const fallback = run.reverted ? "撤回已办理，实际结果与保留原因见运行记录。可以新建对话继续。"
    : run.error_code || run.status === "failed" ? "这次没能完成回复。具体原因可在运行记录中查看。"
    : run.status === "queued" ? "正在准备回复…"
    : run.status === "running" ? "正在处理…"
    : run.status === "waiting_input" ? "还需要你补充以下信息。"
    : run.status === "cancelled" ? "已停止。你可以继续补充想法。"
    : "这次回复没有返回正文，可以继续告诉我需要完善的内容。";
  const answer = payload?.assistant;
  // Older budget stops also stored their diagnostic field names as unfinished work.
  const diagnosticFields = new Set(contextStopped && Array.isArray(payload?.missing)
    ? payload.missing.map(item => item?.field) : []);
  const unfinished = run.reverted ? [] : [...new Set(run.result?.unfinished?.filter(item => item.trim() && !diagnosticFields.has(item)) ?? [])];
  const showEvidence = !run.reverted && ["completed", "partial"].includes(run.status);
  // An empty company search is only one part of a mixed result. Keep any other deliverable in front.
  const onlyEmptySearch = run.status === "partial" && !run.error_code && !run.reverted && answer?.kind === "general"
    && answer.lookup === "no_match" && answer.notice && !answer.project_basis && !answer.comparison && !answer.task_result
    && !payload?.findings_count && (!Array.isArray(answer.sources) || answer.sources.length === 0)
    && Object.keys(payload ?? {}).every(key => ["scope", "assistant", "findings_count", "searched_sources"].includes(key));
  if (run.status === "failed" && run.failure && !run.reverted && !summary) return <PaiRunFailure failure={run.failure} runId={run.run_id} onRetry={onRetry} />;
  if (onlyEmptySearch && summary && unfinished.length) return <>
    <p className={styles.response}>{answer.notice}</p>
    <p className={styles.replyPending}><strong>待完成</strong>{unfinished[0]}</p>
    <details className={styles.runDetails}><summary>查看完整回复</summary>
      <ReplyText>{summary}</ReplyText>
      {unfinished.length > 1 && <ul className="list-disc space-y-1 pl-4">{unfinished.slice(1).map(item => <li key={item}>{item}</li>)}</ul>}
      <AnswerSources answer={answer} collapsedCitationIds={collapsedCitationIds} showNotice={false} />
    </details>
    <ReplyActions text={summary} onRetry={onRetry} />
  </>;
  return <>
    {summary ? <ReplyText>{summary}</ReplyText>
      : <p className={styles.response} role={run.error_code || run.status === "failed" ? "status" : undefined}>{fallback}</p>}
    {showEvidence && <AnswerSources answer={answer} collapsedCitationIds={collapsedCitationIds}
      showNotice={answer?.lookup !== "incomplete" || answer.notice !== summary} />}
    {unfinished.length > 0 && <details className={styles.runDetails}><summary>待完成 · {unfinished.length} 项</summary><ul className="list-disc space-y-1 pl-4">{unfinished.map(item => <li key={item}>{item}</li>)}</ul></details>}
    {showEvidence && summary && <ReplyActions text={summary} onRetry={onRetry} />}
  </>;
}

export function replyLookup(run: WorkProductRun) {
  const assistant = run.result?.result?.assistant;
  if (assistant && typeof assistant === "object" && "lookup" in assistant && typeof assistant.lookup === "string") return assistant.lookup;
}

export function PaiRunRecord({ run, dialog, contextHref, actionsRef, children }: {
  run: WorkProductRun;
  dialog: RefObject<HTMLDialogElement | null>;
  contextHref?: string;
  actionsRef: (node: HTMLDivElement | null) => void;
  children: ReactNode;
}) {
  return <dialog ref={dialog} className={styles.recordDialog} aria-label="运行记录">
    <header><h2>运行记录</h2><Button size="sm" variant="ghost" aria-label="关闭运行记录" onClick={() => dialog.current?.close()}><X size={16} aria-hidden="true" /></Button></header>
    <div className={styles.recordDialogBody}>
      {!run.reverted && run.status === "completed" && replyLookup(run) === "not_run" && <p className={styles.lookupNote}>未查公司资料</p>}
      {!run.reverted && run.status === "failed" && run.failure && <PaiRunFailure failure={run.failure} runId={run.run_id} />}
      {contextHref && <a className="underline" href={contextHref}>查看关联页面</a>}
      {children}
      <div ref={actionsRef} />
    </div>
  </dialog>;
}

export function PaiMobileWorkspaceSwitch({ view, onClick }: { view: "chat" | "editor"; onClick: () => void }) {
  const label = view === "chat" ? "继续对话" : "返回编辑";
  return <Button type="button" size="sm" variant="ghost" className={styles.mobileWorkspaceSwitch} aria-label={label} title={label} onClick={onClick}>
    {view === "chat" ? <Sparkle size={14} aria-hidden="true" /> : <FileText size={14} aria-hidden="true" />}{label}
  </Button>;
}

export function PaiDocumentCard({ title, metadata, action, onOpen, disabled, children }: {
  title: string; metadata: string; action: string; onOpen: () => void; disabled?: boolean; children?: ReactNode;
}) {
  return <article className={styles.documentCard}>
    <button type="button" className={styles.documentOpen} aria-label={`${action}：${title}`} disabled={disabled} onClick={onOpen}>
      <span className={styles.documentIdentity}><FileText size={19} aria-hidden="true"/><span><strong>{title}</strong><small>{metadata}</small></span></span>
      <span className={styles.documentAction}>{action}<ArrowUpRight size={14} aria-hidden="true"/></span>
    </button>{children}
  </article>;
}

export function PaiPolicy() {
  return <details className={styles.policy}><summary>帮助：确认与签批规则</summary>
    <p>常规起草在授权内自动保存；小Pai 准备的草案需你确认一次才生效；立项、发布和放行始终由本人签批。</p>
  </details>;
}

/** Page context remains available without turning the chat bubble into a form dump. */
export function PaiGoal({ value }: { value: string }) {
  const marker = "\n\n当前页面资料（";
  const split = value.indexOf(marker);
  return <><p className="whitespace-pre-wrap break-words text-sm">{split < 0 ? value : value.slice(0,split)}</p>{split >= 0 && <details className="mt-2 text-xs text-muted-foreground"><summary className="cursor-pointer">附带的页面资料</summary><p className="mt-2 whitespace-pre-wrap break-words">{value.slice(split + 2)}</p></details>}</>;
}

/**
 * The conversation's scope as a pill beside the title. 仅你可见 is not shown: the run and session
 * reads carry no visibility fact yet, and the page does not infer one (P165).
 */
export function PaiContextBar({ scope, control }: { scope: string; control?: ReactNode }) {
  return <span className={styles.contextBar}><Folder size={12} aria-hidden="true"/><span title={scope}>{scope}</span>{control}</span>;
}

/** P9: questions 小Pai can answer from the person's own work, instead of generic prompts. */
export const welcomeExamples = ["我今天有哪些事要处理？", "我的项目现在到哪个阶段，有没有延期？", "帮我起草一份立项提案"];
export function PaiWelcome({ scope, onSuggest, extra }: { scope?: string; onSuggest: (text: string) => void; extra?: ReactNode }) {
  return <div className={styles.empty}><Sparkle size={22} aria-hidden="true"/><h1>{scope ? `处理${scope}` : "有什么想一起解决的？"}</h1><div className={styles.suggestions}>{(scope ? ["帮我梳理当前资料", "有哪些需要补充的内容", "帮我准备下一步工作"] : welcomeExamples).map(text => <button key={text} type="button" onClick={() => onSuggest(text)}>{text}<ArrowUpRight size={12}/></button>)}</div>{extra}</div>;
}
