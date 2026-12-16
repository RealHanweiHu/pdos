"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { At, FileText, Paperclip, Plus } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { panelVisible, QuestionCard, type Question } from "@/features/categories/create/clarification";
import { PaiComposer } from "@/features/xiaopai/composer";
import { clearPaiComposerDrafts, useSessionDraft, writePaiComposerDraft } from "@/features/xiaopai/use-session-draft";
import type { WorkspaceTransport } from "@/lib/workspace-api";
import { startVisibilityPoll } from "@/lib/visibility-poll";
import { proofClockCurrent } from "@/lib/proof-clock";
import { RunWithdrawalResult, type WithdrawalResult } from "@/features/xiaopai/run-withdrawal-result";
import { RunFeedback } from "@/features/xiaopai/run-feedback";
import { RunContinuation } from "@/features/xiaopai/run-continuation";
import { DailyReplyStream } from "@/features/xiaopai/daily-reply-stream";
import { RunProcess } from "@/features/xiaopai/run-process";
import type { RunProcessData } from "@/lib/run-process";
import { RunReconciliation } from "@/features/xiaopai/run-reconciliation";
import { reconciliationNeeded } from "@/lib/run-reconciliation";
import { RunCandidates } from "@/features/xiaopai/run-candidates";
import { WorkFollowupAction } from "@/features/xiaopai/work-followup-action";
import { VerificationPreparationAction } from "@/features/xiaopai/verification-preparation-action";
import { PersonalSummaryRunResult } from "@/features/xiaopai/personal-summary-result";
import { ResearchResult } from "@/features/xiaopai/research-result";
import { restoreRunStart } from "@/lib/run-start-intent";
import { usePaiScroll, PaiScrollToBottom, loadedSkillFacts, PaiMessage, PaiResponse, PaiRunRecord, PaiGoal, PaiScope, PaiWelcome, PaiContextBar, PaiMobileWorkspaceSwitch, PaiHiddenResponse, PaiSteers, replyLookup, type PaiSteer } from "@/features/xiaopai/pai-conversation";
import { assertHiddenRun, type PaiHiddenRun, type PaiRunStatus } from "@/lib/pai-sessions";
import type { LoadedSkill } from "@/features/xiaopai/pai-conversation";
import { ConversationHistory } from "@/features/xiaopai/conversation-history";
import { RunAside } from "@/features/xiaopai/run-aside";
import { useHistoryRail } from "@/features/xiaopai/use-history-rail";
import { SessionHistory } from "@/features/xiaopai/session-history";
import { FileUpload, type DroppedFile, type UploadedSource } from "@/features/xiaopai/file-upload";
import { SkillPicker } from "@/features/xiaopai/skill-picker";
import { ProgressIntakeStart } from "@/features/xiaopai/progress-intake-start";
import { spokenIntakeStart, spokenIntakeText } from "@/lib/progress-intake";
import type { RequestedSkill } from "@/lib/run-start-intent";
import { RunSourceBindings, SourcePicker, sourcePickerScope } from "@/features/xiaopai/source-picker";
import { WorkProductActions } from "@/features/xiaopai/work-product-actions";
import type { WorkProductRun } from "@/features/xiaopai/lib/work-products";
import { WorkProductEditor } from "@/features/xiaopai/work-product-editor";
import { useWorkProducts } from "@/features/xiaopai/use-work-products";
import { browserApi } from "@/lib/browser-api";
import type { SourceSelection } from "@/features/xiaopai/source-picker";
import styles from "./pai-conversation.module.css";
import { useAnswerResume } from "./use-answer-resume";
import { collapsedAnswerCitations, type AnswerExclusions } from "@/lib/answer-followup";

type Source = { id: string; title: string; revision: number; status: string };
type ReadableRun = { steers?: PaiSteer[] | null; answers?: RunAnswer[] | null; versions?: { reply_profile?: string }; session_id: string; session_proposal_id?: string | null; goal?: string; conversation?: {previous_run_id:string|null;next_run_id:string|null}; process?: RunProcessData; reconciliation?: unknown; run_id: string; product_id: string | null; project_id?: string | null; proposal_id?: string | null; cancel_epoch: number; status: Exclude<PaiRunStatus, "hidden">; history_hidden?: false; error_code: string | null; reverted: boolean; revert_result?: WithdrawalResult | null; result: { summary?: string; unfinished?: string[]; result?: Record<string, unknown> } };
type Run = ReadableRun | PaiHiddenRun;
type Candidate = { command: Record<string, unknown> & { payload: { statement: string; quote: string; prepared_event_id: string } }; event_id: string };
type Event = { id?: string; sequence: number; event: { type: string; key?: string; version?: string; questions?: Question[]; status?: string; command?: Candidate["command"]; prepared_event_id?: string } };
type Pending = { path: string; body: unknown };
const labels: Record<string, string> = { queued: "已保存，等待执行", running: "正在执行", waiting_input: "等待你的答复", completed: "已完成", partial: "已形成部分结果", cancelled: "已取消后续执行", failed: "执行未完成" };

/** Runs and events are server facts. Reading or reopening this panel never starts inference. */
import { PaiProposalWorkspace } from "@/features/xiaopai/proposal-workspace";
import { PaiMaterialWorkspace } from "@/features/xiaopai/material-workspace";
import { clearMaterialJournals } from "@/lib/category-materials";
import type { DomainCandidate } from "@/lib/domain-candidate";
import type { MaterialContext } from "../categories/category-material-editor";
import { materialContextText, withMaterialContext } from "@/features/xiaopai/lib/pai-material-context";
import { defaultSearchPreferences, type SearchPreferences } from "@/lib/search-preferences";
import { SearchScope } from "@/features/xiaopai/search-scope";
import { MemoryUsage } from "@/features/xiaopai/memory-usage";
import { MemoryCandidates } from "@/features/xiaopai/memory-candidates";
import { MemoryOffStart } from "@/features/xiaopai/memory-mode";
import { SessionDeleteConfirm } from "@/features/xiaopai/session-delete";
import type { PaiConversation } from "@/features/xiaopai/lib/pai-session-presentation";
import { PaiAnswers, type RunAnswer } from "@/features/xiaopai/run-answers";
import { categoryOwner, fitsCategoryPage, forgetOpen, openConversation, rememberOpen } from "@/features/categories/create/open-conversation";

type Props = { fullPage?: boolean; contextControl?: ReactNode; headerActions?: ReactNode;
  unifiedHistory?: boolean;
  onSelectConversation?: (item: PaiConversation) => void;
  materialContext?: MaterialContext;
  api: WorkspaceTransport; productId: string; sources: Source[]; composeOpen: boolean; onComposeChange: (open: boolean) => void;
  initialRunId?: string; proposalId?: string; projectId?: string; projectName?: string;
  categoryId: string; categoryName?: string; proposalTitle?: string; principalId: string; onBackground?: () => void;
};
export function Xiaopai(props: Props) {
  const [binding, setBinding] = useState({ api: props.api, revision: 0 });
  if (binding.api !== props.api) { setBinding({ api: props.api, revision: binding.revision + 1 }); return null; }
  return <ScopedXiaopai key={`${binding.revision}:${props.principalId}:${props.categoryId}:${props.productId}:${props.proposalId ?? ""}:${props.projectId ?? ""}`} {...props} />;
}
function ScopedXiaopai({ api, productId, onComposeChange, initialRunId, categoryId, categoryName, principalId, proposalId, projectId, projectName, proposalTitle, onBackground, materialContext, fullPage = false, unifiedHistory = false, onSelectConversation, contextControl, headerActions }: Props) {
  const [answerExclusions, setAnswerExclusions] = useState<AnswerExclusions | null>(null);
  const draftScope = `${categoryId}:${productId}:${proposalId ?? ""}:${projectId ?? ""}`;
  const owner = categoryOwner(principalId, categoryId);
  const [carryMaterial, setCarryMaterial] = useState(true);
  const [memoryOff, setMemoryOff] = useState(false);
  const [turnOff, setTurnOff] = useState(false);
  const [deletingSession, setDeletingSession] = useState<string | null>(null);
  const [materialDenied, setMaterialDenied] = useState(false);
  const [materialDocuments, setMaterialDocuments] = useState<DomainCandidate[]>([]);
  const [editingMaterial, setEditingMaterial] = useState<string | null>(null);
  const [mobileView, setMobileView] = useState<"chat" | "editor">("chat");
  const [editorContexts, setEditorContexts] = useState<Record<string, MaterialContext | undefined>>({});
  const openMaterial = useCallback((candidate: DomainCandidate) => {
    setMaterialDocuments(old => old.some(doc => doc.event_id === candidate.event_id) ? old : [...old, candidate]);
    setEditingMaterial(candidate.event_id); setMobileView("editor");
  }, []);
  const updateEditorContext = useCallback((id: string, context: MaterialContext | undefined) => setEditorContexts(old => ({ ...old, [id]: context })), []);
  const [materialVersion, setMaterialVersion] = useState(0);
  const currentMaterial = editingMaterial ? editorContexts[editingMaterial] : materialContext;
  const pageMaterial = carryMaterial && !materialDenied ? materialContextText(currentMaterial) : "";
  const [requestedSkills, setRequestedSkills] = useState<RequestedSkill[]>([]);
  const [searchPreferences, setSearchPreferences] = useState<SearchPreferences>({ ...defaultSearchPreferences });
  const [useProduct, setUseProduct] = useState(false);
  const [selected, setSelected] = useState<SourceSelection | null>(null);
  // D55: a file dropped on the composer opens the upload panel; a confirmed upload joins this turn.
  const [attachOpen, setAttachOpen] = useState(false);
  const [dropped, setDropped] = useState<DroppedFile | null>(null);
  const [sourceReadVersion, setSourceReadVersion] = useState(0);
  const [historyVersion, setHistoryVersion] = useState(0);
  const [historyAllCategory, setHistoryAllCategory] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [restoring, setRestoring] = useState(() => Boolean(initialRunId || !materialContext?.request?.id && openConversation(owner)));
  const [switchingSession, setSwitchingSession] = useState(false);
  const [goal, setGoal] = useSessionDraft(principalId, draftScope, sessionId);
  const [run, setRun] = useState<Run | null>(null);
  const panel = useRef<HTMLElement | null>(null);
  const composer = useRef<HTMLTextAreaElement | null>(null);
  const scroll = usePaiScroll(panel, run?.run_id);
  const [skills, setSkills] = useState<LoadedSkill[]>([]);
  const [historyOpen, setHistoryOpen, resetHistory] = useHistoryRail(fullPage);
  const [asideOpen, setAsideOpen] = useState(false);
  const [optimisticGoal, setOptimisticGoal] = useState("");
  const [sessionTitle, setSessionTitle] = useState<{ sid: string; title: string } | null>(null);
  const [backgroundRun, setBackgroundRun] = useState<string | null>(null);
  const [questionSequence, setQuestionSequence] = useState<number | null>(null);
  const [questionClosed, setQuestionClosed] = useState(false);
  const reopenQuestion = useRef<HTMLButtonElement>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const { pending: resumingAnswers, accepted: resumeAccepted, observe: observeResume, waiting: resumeWaiting, clear: clearResumes } = useAnswerResume();
  const questionIdentity = useRef<string | null>(null);
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [eventSequence, setEventSequence] = useState(0);
  const [adoption, setAdoption] = useState<{ command: unknown; expires_at: string; review: { effect: string } } | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const [revert, setRevert] = useState<{ command: unknown; expires_at: string; review: { effect: string; receipts: { id: string; operation: string }[]; kept_public_snapshots?: WithdrawalResult["kept_public_snapshots"]; npi?: { tasks: unknown[]; stage_event_ids: string[]; withdraw_plan_id: string | null; retained: NonNullable<WithdrawalResult["retained_items"]> } } } | null>(null);
  const generation = useRef(0);
  const mounted = useRef(true);
  const writeLock = useRef(false);
  const spokenLock = useRef(false);
  const request = useRef<Pending | null>(null);
  const current = useRef<string | null>(null);
  const selectedSession = useRef<string | null>(null);
  const eventCache = useRef<{ api: typeof api; owner: string; runId: string; events: Event[]; cursor: number; pendingSequence?: number | null } | null>(null);
  const clearSelection = useCallback((opening = false) => {
    setSwitchingSession(opening);
    if (!opening) setRestoring(false);
    generation.current++; current.current = null; selectedSession.current = null; eventCache.current = null;
    setEditingMaterial(null); setMaterialDocuments([]); setEditorContexts({}); setMobileView("chat");
    setSessionId(null); setSelectedRunId(null); setRun(null); setSkills([]); setQuestions([]); setAnswers({}); questionIdentity.current = null;
    setCandidates([]); setAdoption(null); setRevert(null); setEventSequence(0); setBackgroundRun(null);
    setOptimisticGoal(""); setSessionTitle(null);
    setSearchPreferences({ ...defaultSearchPreferences });
  }, []);
  const sourceUnavailable = useCallback(() => { forgetOpen(categoryOwner(principalId, categoryId)); clearResumes(); clearPaiComposerDrafts(principalId); clearMaterialJournals(principalId, categoryId); setGoal(""); setMaterialDenied(true); setEditingMaterial(null); setMaterialDocuments([]); setEditorContexts({}); setSelected(null); setSourceReadVersion(version => version + 1); clearSelection(); setError("当前来源或运行范围无法核对，已清除旧资料；请重新读取。"); }, [clearSelection, clearResumes, principalId, categoryId, setGoal]);
  const workProducts = useWorkProducts(browserApi, sourceUnavailable);
  const [recordActionsTarget, setRecordActionsTarget] = useState<HTMLDivElement | null>(null);
  const [sessionOptionsTarget, setSessionOptionsTarget] = useState<HTMLDivElement | null>(null);
  const recordDialog = useRef<HTMLDialogElement | null>(null);
  const renderProducts = (answer: WorkProductRun) => <WorkProductActions run={answer} items={workProducts.items} busy={workProducts.busy} onOpen={product => { workProducts.open(product); setMobileView("editor"); }} />;

  const { load: loadWorkProducts, clear: clearWorkProducts } = workProducts;
  useEffect(() => {
    if (run?.session_id && run.status !== "hidden") void loadWorkProducts(run.session_id);
  }, [run?.session_id, run?.status, loadWorkProducts]);
  useEffect(() => {
    if (!run || run.status === "hidden") clearWorkProducts();
  }, [run, clearWorkProducts]);
  const materialRequest = useRef("");
  useEffect(() => {
    const request = materialContext?.request;
    if (!request || request.id === materialRequest.current) return;
    materialRequest.current = request.id;
    // A page action opens a fresh composer; no inference starts until Send.
    clearSelection(); writePaiComposerDraft(principalId, draftScope, null, request.prompt); onComposeChange(true);
  }, [materialContext?.request, clearSelection, onComposeChange, principalId, draftScope]);
  const startStorageKey = `pdos-next:run-start:${principalId}:${categoryId}:${proposalId ?? "category"}${projectId ? `:project:${projectId}` : ""}`;

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => {
      if (!active) return;
      try {
        const original = restoreRunStart(JSON.parse(localStorage.getItem(startStorageKey) ?? "null"), proposalId, projectId);
        if (original) { request.current = original; setPending(original); }
      } catch { /* Optional local recovery; server history remains authoritative. */ }
    });
    return () => { active = false; };
  }, [startStorageKey, proposalId, projectId]);

  useEffect(() => { const alive = mounted, counter = generation; alive.current = true; return () => { alive.current = false; counter.current++; }; }, []);
  const readRun = useCallback(async (id: string, expectedSessionId?: string, live = false) => {
    const expected = expectedSessionId ?? selectedSession.current;
    const keepCurrent = Boolean(
      current.current && current.current !== id && selectedSession.current
      && (!expectedSessionId || expectedSessionId === selectedSession.current),
    );
    if (current.current !== id && !keepCurrent) { questionIdentity.current = null; setRun(null); setSkills([]); setQuestions([]); setAnswers({}); setCandidates([]); setAdoption(null); setRevert(null); setEventSequence(0); }
    const own = ++generation.current;
    current.current = id; setSelectedRunId(id);
    try {
    const value = await api<Run>(`v1/agent-runs/${id}`);
    if (own !== generation.current) return;
    if (value.run_id !== id || typeof value.session_id !== "string" || !value.session_id || expected && value.session_id !== expected) throw new Error("读取结果与所选会话或运行不一致，请重新选择。 ");
    if (proposalId && value.proposal_id !== proposalId && (value.proposal_id !== null || value.session_proposal_id !== proposalId)) throw new Error("运行不属于当前立项书，请刷新本立项书的运行历史。");
    if (value.status === "hidden") {
      assertHiddenRun(value);
      eventCache.current = null;
      selectedSession.current = value.session_id; setSessionId(value.session_id); setRun(value); forgetOpen(owner, value.session_id);
      setRestoring(false); setSwitchingSession(false);
      setSkills([]); setQuestions([]); setAnswers({}); setCandidates([]); setAdoption(null);
      setRevert(null); setEventSequence(0); questionIdentity.current = null; clearResumes();
      setEditingMaterial(null); setMaterialDocuments([]); setEditorContexts({}); setSelected(null);
      setMaterialDenied(true); setBackgroundRun(null);
      return;
    }
    const cached = eventCache.current && eventCache.current.api === api && eventCache.current.owner === owner && eventCache.current.runId === id && eventCache.current.cursor > 0
      ? eventCache.current : null;
    const events: Event[] = cached ? [...cached.events] : [];
    const seenSequences = new Set(events.map(item => item.sequence));
    let pendingSequence: number | null | undefined = cached?.pendingSequence;
    let after = cached ? cached.cursor : 0;
    // Daily runs cannot load skills, prepare candidates or ask for input.
    while (value.versions?.reply_profile !== "daily-text/v1") {
      const page = await api<{ items: Event[]; next_cursor: number; question_sequence?: number | null }>(`v1/agent-runs/${id}/events?after=${after}&page_size=200`);
      if (own !== generation.current) return;
      for (const item of page.items) {
        if (!seenSequences.has(item.sequence)) { seenSequences.add(item.sequence); events.push(item); }
      }
      if (page.question_sequence !== undefined) pendingSequence = page.question_sequence;
      const advanced = Math.max(after, page.next_cursor ?? 0, events.at(-1)?.sequence ?? 0);
      if (page.items.length < 200 || page.next_cursor <= after) { after = advanced; break; }
      after = page.next_cursor;
    }
    if (own !== generation.current) return;
    if (value.versions?.reply_profile !== "daily-text/v1") {
      eventCache.current = { api, owner, runId: id, events, cursor: after, pendingSequence };
    } else {
      eventCache.current = null;
    }
    selectedSession.current = value.session_id; setSessionId(value.session_id);
    setRun(value);
    setOptimisticGoal("");
    if (value.goal) setSessionTitle(old => old && old.sid === value.session_id ? old : { sid: value.session_id, title: value.goal! });
    setRestoring(false); setSwitchingSession(false);
    rememberOpen(owner, { runId: value.run_id, sessionId: value.session_id });
    setSkills(loadedSkillFacts(events));
    setEventSequence(events.at(-1)?.sequence ?? 0);
    const adopted = new Set(events.filter(item => item.event.type === "claim_candidate_adopted").map(item => item.event.prepared_event_id));
    setCandidates(value.reconciliation ? [] : events.filter(item => item.event.type === "claim_candidate" && item.event.command && !adopted.has(item.event.command.payload.prepared_event_id)).map(item => ({ command: item.event.command!, event_id: item.event.command!.payload.prepared_event_id })));
    setAdoption(null);
    setRevert(null);
    setMaterialDenied(false);
    const latestInput = pendingSequence === undefined ? [...events].reverse().find(item => item.event.type === "needs_input")
      : events.find(item => item.sequence === pendingSequence && item.event.type === "needs_input");
    const currentQuestions = value.status === "waiting_input" && !value.reverted && !reconciliationNeeded(value) ? latestInput?.event.questions ?? [] : [];
    const identity = currentQuestions.length && latestInput ? `${id}:${latestInput.sequence}` : null;
    if (identity !== questionIdentity.current) {
      setAnswers({});
      setQuestionClosed(!live || !panelVisible(panel.current));
      questionIdentity.current = identity;
    }
    if (resumeWaiting(id)) setError("");
    if (observeResume(id, value.status, value.reverted, identity)) setNotice("");
    setQuestions(currentQuestions);
    setQuestionSequence(latestInput?.sequence ?? null);
    } catch (failure) { if (own === generation.current) { eventCache.current = null; setRestoring(false); setSwitchingSession(false); if ([401, 403].includes((failure as { status?: number }).status ?? 0)) sourceUnavailable(); setRun(null); setSkills([]); setQuestions([]); setAnswers({}); setCandidates([]); setAdoption(null); setRevert(null); setEventSequence(0); setSelected(null); if ((failure as { status?: number }).status !== 503) setSourceReadVersion(version => version + 1); throw failure; } }
  }, [api, owner, proposalId, sourceUnavailable, observeResume, resumeWaiting, clearResumes]);
  useEffect(() => {
    if (!initialRunId) return;
    let active = true;
    void Promise.resolve().then(() => { if (active) { clearSelection(true); return readRun(initialRunId).catch(failure => { if (active) setError(failure.message); }).finally(() => { if (active) { setRestoring(false); setSwitchingSession(false); } }); } });
    return () => { active = false; };
  }, [initialRunId, readRun, clearSelection]);
  // D747: a fresh category panel (another page of this category, a project, reopened) brings back the
  // conversation this tab last had open here, once the server confirms it is readable and fits the page.
  // A page action that opens a fresh composer, or a run the page asks for, comes first.
  const pageRequest = materialContext?.request?.id;
  useEffect(() => {
    const last = !initialRunId && !pageRequest ? openConversation(owner) : null;
    if (!last) {
      if (!initialRunId) void Promise.resolve().then(() => setRestoring(false));
      return;
    }
    let active = true;
    void api<Run>(`v1/agent-runs/${last.runId}`).then(value => {
      if (!active || current.current) return;  // The person already opened something else.
      if (value.status === "hidden" || value.run_id !== last.runId || value.session_id !== last.sessionId) { forgetOpen(owner, last.sessionId); return; }
      if (!fitsCategoryPage(value, { proposalId, projectId })) return;
      selectedSession.current = last.sessionId; setSessionId(last.sessionId);
      return readRun(last.runId, last.sessionId);
    }).catch(failure => { if ([403, 404].includes((failure as { status?: number }).status ?? 0)) forgetOpen(owner, last.sessionId); })
      .finally(() => { if (active) setRestoring(false); });
    return () => { active = false; };
  }, [api, owner, initialRunId, pageRequest, proposalId, projectId, readRun]);
  const resumingRunId = selectedRunId && resumingAnswers[selectedRunId] ? selectedRunId : null;
  useEffect(() => {
    const id = run?.run_id ?? resumingRunId;
    if (!id || !resumingRunId && (!run || run.reverted || !["queued", "running"].includes(run.status) && !reconciliationNeeded(run))) return;
    let reading = false;
    return startVisibilityPoll(() => {
      if (writeLock.current || reading) return;
      reading = true;
      void readRun(id, undefined, backgroundRun !== id).catch(failure => setError(failure.message)).finally(() => { reading = false; });
    }, 3000);
  }, [run, resumingRunId, readRun, backgroundRun]);

  async function send(value: Pending) {
    const answeredRunId = current.current && value.path === `v1/agent-runs/${current.current}/answers` ? current.current : null;
    const answeredInput = answeredRunId ? questionIdentity.current : null;
    if (writeLock.current || answeredRunId && (!answeredInput || resumeWaiting(answeredRunId))) return;
    writeLock.current = true;
    request.current = value; setPending(value); setBusy(true); setError(""); setNotice("");
    generation.current++;
    let accepted = false;
    if (value.path === "v1/agent-runs") {
      clearSelection(true);
      const bodyGoal = (value.body as { goal?: unknown } | null)?.goal;
      if (typeof bodyGoal === "string" && bodyGoal.trim()) setOptimisticGoal(bodyGoal);
      try { localStorage.setItem(startStorageKey, JSON.stringify(value)); } catch { /* In-memory original remains available. */ }
    }
    try {
      const result = await api<{ run_id: string; continued_from_id?: string | null; execution_state?: string; workflow_cancel_pending?: boolean; status?: string; answer_ref?: string }>(value.path, value.body);
      if (!mounted.current) return;
      if (value.path === "v1/agent-runs" && !result.run_id) throw new Error("没能确认提问是否已送达，请再试一次，不会重复发送。");
      const started = value.body as { continue_from_run_id?: string; verification_action?: unknown };
      if (value.path === "v1/agent-runs" && started.verification_action && result.continued_from_id !== started.continue_from_run_id) throw new Error("没能确认后续提问是否已送达，请再试一次，不会重复发送。");
      if (answeredRunId) {
        if (result.run_id !== answeredRunId || result.status !== "resume_requested" || !result.answer_ref) throw new Error("没能确认答复是否已送达，请再试一次，不会重复发送。");
        resumeAccepted(answeredRunId, answeredInput!);
      }
      accepted = true;
      request.current = null; setPending(null);
      if (value.path === "v1/agent-runs") { try { localStorage.removeItem(startStorageKey); } catch { /* Optional storage. */ } }
      setNotice(result.execution_state === "durable_runtime_unavailable" ? "运行已保存，持久执行服务暂不可用。恢复后会继续派送。" : result.workflow_cancel_pending ? "取消已记录，正在通知执行服务。" : "");
      if (value.path === "v1/agent-runs") { setGoal(""); setSelected(null); setRequestedSkills([]); setBackgroundRun(null); onComposeChange(false); }
      if (answeredRunId) setNotice("答复已提交，正在等待继续执行；无需重复答复。");
      else setAnswers({});
      await readRun(result.run_id ?? current.current!, undefined, true);
      setHistoryVersion(value => value + 1);
    } catch (failure) {
      if (!mounted.current) return;
      setSwitchingSession(false);
      setOptimisticGoal("");
      const status = (failure as { status?: number }).status;
      if (status === 401 || status === 403 || (value.path !== "v1/agent-runs" || accepted) && status === 404) sourceUnavailable();
      if (accepted && value.path === "v1/agent-runs") setNotice("新工作已保存，实际运行资料暂不可读；不会重新提交原委派。");
      if (!accepted && value.path === "v1/agent-runs" && status && status >= 400 && status < 500 && status !== 408 && status !== 429) {
        request.current = null; setPending(null); setSelected(null); setRequestedSkills([]); setSourceReadVersion(version => version + 1);
        if (status !== 401 && status !== 403) setNotice("原新工作请求已被明确拒绝，请重新核对范围并选择固定来源和技能后再发送。");
        try { localStorage.removeItem(startStorageKey); } catch { /* Rejected requests are never retried automatically. */ }
      }
      setError(failure instanceof Error ? failure.message : "服务暂不可用。");
      // A completed POST is not retried when only the subsequent read failed.
    } finally { writeLock.current = false; setBusy(false); }
  }
  async function read(action: () => Promise<unknown>) {
    if (writeLock.current) return;
    setBusy(true); setError("");
    try { await action(); } catch (failure) { setError((failure as Error).message); } finally { setBusy(false); }
  }

  const pendingStart = pending?.path === "v1/agent-runs" ? restoreRunStart(pending, proposalId, projectId) : null;
  const sourceScope = { principalId, categoryId, productId: !proposalId && productId && (projectId || useProduct) ? productId : null, proposalId: proposalId ?? null };
  const runSourceScope = run ? { principalId, categoryId, productId: run.product_id, proposalId: run.proposal_id ?? null } : sourceScope;
  const selectedSources = selected?.scope === sourcePickerScope(sourceScope) ? selected.items : [];
  const offerUploaded = (source: UploadedSource) => {
    const key = sourcePickerScope(sourceScope);
    setSelected(old => ({ scope: key, items: [...(old?.scope === key ? old.items : []).filter(item => item.artifact_id !== source.artifact_id), { artifact_id: source.artifact_id, expected_revision: source.expected_revision, title: source.title }] }));
  };
  const offerRunUploaded = (source: UploadedSource) => {
    const key = sourcePickerScope(runSourceScope);
    setSelected(old => ({ scope: key, items: [...(old?.scope === key ? old.items : []).filter(item => item.artifact_id !== source.artifact_id), { artifact_id: source.artifact_id, expected_revision: source.expected_revision, title: source.title }] }));
  };
  const removeSelected = (artifactId: string) => {
    setSelected(old => old ? { ...old, items: old.items.filter(item => item.artifact_id !== artifactId) } : null);
  };
  const continuationSelected = selected?.scope === sourcePickerScope(runSourceScope) ? selected.items : [];
  const continuationSources = continuationSelected.map(({ artifact_id, expected_revision }) => ({ artifact_id, expected_revision }));
  const renderSelectedChips = (items: typeof selectedSources) => items.length ? (
    <div className={styles.carried} aria-label="本次携带资料">
      {items.map(item => (
        <span key={item.artifact_id} title={item.title}>
          <FileText size={12} aria-hidden="true" />
          <span>{item.title}</span>
          <em>v{item.expected_revision}</em>
          <button type="button" aria-label={`移除 ${item.title}`} disabled={busy || !!pending} onClick={() => removeSelected(item.artifact_id)}>×</button>
        </span>
      ))}
    </div>
  ) : null;
  const categoryScope = categoryName || "当前品类";
  const requestScope = `${categoryScope}${projectId ? ` · ${projectName || "当前项目"}` : ""}${proposalId ? ` · ${proposalTitle || "当前立项书"}` : ""}`;
  const runScope = `${categoryScope}${run?.project_id ? ` · ${run.project_id === projectId ? projectName || "当前项目" : "关联项目"}` : ""}${run?.proposal_id ? ` · ${run.proposal_id === proposalId ? proposalTitle || "当前立项书" : "运行绑定立项书"}` : ""}${run?.product_id ? " · 运行绑定型号" : ""}`;
  const runContextHref = run?.proposal_id ? `/categories/${categoryId}/proposals/${run.proposal_id}` : run?.project_id ? `/?area=cockpit&category=${categoryId}&project=${run.project_id}` : `/?area=category&category=${categoryId}`;
  // "再试一次" on a failed reply puts its question back in the follow-up box.
  const [retry, setRetry] = useState<{ text: string; nonce: number; runId: string } | null>(null);
  const runGoal = run?.goal;
  const headerTitle = (run && sessionTitle?.sid === run.session_id ? sessionTitle.title : runGoal) || optimisticGoal || undefined;
  const active = !!run && run.status !== "hidden" && !run.reverted && (["queued", "running"].includes(run.status) || resumingRunId === run.run_id);
  const settleLiveRun = useCallback(() => {
    const id = current.current;
    if (!id) return;
    if (writeLock.current) {
      setTimeout(() => {
        if (mounted.current && current.current === id && !writeLock.current) {
          void readRun(id, undefined, backgroundRun !== id).catch(() => {});
        }
      }, 300);
      return;
    }
    void readRun(id, undefined, backgroundRun !== id).catch(() => {});
  }, [readRun, backgroundRun]);

  return <section ref={panel} className={styles.workspace} data-history-open={historyOpen} data-full-page={fullPage} data-mobile-view={mobileView} data-editor-open={!!(editingMaterial || workProducts.openProduct)} aria-label="小Pai工作区">
    {!materialDenied && materialDocuments.map(candidate => { const Editor = ["proposal.create", "proposal.item.patch"].includes(candidate.operation ?? "") ? PaiProposalWorkspace : PaiMaterialWorkspace; return <Editor key={candidate.event_id} candidate={candidate} categoryId={categoryId} principalId={principalId} open={editingMaterial === candidate.event_id} onClose={() => { setEditingMaterial(null); setMobileView("chat"); }} onMobileChat={() => setMobileView("chat")} onContextChange={updateEditorContext} onUnavailable={sourceUnavailable} onSaved={() => { setMaterialVersion(value => value + 1); window.dispatchEvent(new CustomEvent("pdos:category-material-saved", { detail: { categoryId } })); }} />; })}
    {workProducts.openProduct && <WorkProductEditor key={workProducts.openProduct.root_id} product={workProducts.openProduct} original={workProducts.original} open onClose={() => { workProducts.close(); setMobileView("chat"); }} onSaved={workProducts.saved} onReload={workProducts.reload} onUnavailable={sourceUnavailable} onMobileChat={() => setMobileView("chat")} />}

    <div className={styles.layout}>
      <aside className={styles.history} aria-label="小Pai会话列表">
        <div className={styles.historyHeading}><strong>会话</strong><button type="button" className={styles.historyBack} onClick={() => setHistoryOpen(false)}>返回对话</button></div>
        <Button variant="ghost" className={styles.newWork} disabled={busy || !!pending} onClick={() => { forgetOpen(owner); clearSelection(); onComposeChange(true); resetHistory(); composer.current?.focus(); }}><Plus size={14} aria-hidden="true" />新对话</Button>
        {!unifiedHistory && projectId && <div className="mb-2 flex gap-1 px-1" role="group" aria-label="会话范围">
          <Button type="button" size="xs" variant={!historyAllCategory ? "default" : "outline"} onClick={() => setHistoryAllCategory(false)}>本项目</Button>
          <Button type="button" size="xs" variant={historyAllCategory ? "default" : "outline"} onClick={() => setHistoryAllCategory(true)}>本品类全部</Button>
        </div>}
        <SessionHistory unified={unifiedHistory} onSelectConversation={onSelectConversation} api={api} scope={{ categoryId, proposalId, ...(projectId && !historyAllCategory ? { projectId } : {}) }} principalId={principalId} currentSessionId={sessionId} currentRunId={selectedRunId} observedRun={run} refreshVersion={historyVersion} disabled={busy || !!pending} onClearSelection={clearSelection} onPermissionDenied={sourceUnavailable} onSelectRun={(id, sid) => { clearSelection(true); selectedSession.current = sid; setSessionId(sid); resetHistory(); void read(() => readRun(id, sid)); }} />
      </aside>
      <div className={styles.conversation}>
    <PaiScope context={<PaiContextBar scope={requestScope} control={contextControl}/>} asideOpen={asideOpen} onAsideToggle={fullPage ? () => setAsideOpen(value => !value) : undefined} onViewRecord={run && run.status !== "hidden" && backgroundRun !== run.run_id ? () => recordDialog.current?.showModal() : undefined} onBackground={active ? () => { if (onBackground) onBackground(); else setBackgroundRun(run.run_id); setNotice("已在后台继续，可从会话记录返回。"); } : undefined} onDeleteSession={run && run.status !== "hidden" ? () => setDeletingSession(run.session_id) : undefined} actions={headerActions} scope={run ? runScope : requestScope} skills={skills} hasRun={!!run && run.status !== "hidden"} title={headerTitle} disabled={busy || !!pending} onNewConversation={() => { forgetOpen(owner); clearSelection(); setGoal(""); resetHistory(); setEditingMaterial(null); onComposeChange(true); composer.current?.focus(); }} historyOpen={historyOpen} onHistoryToggle={() => setHistoryOpen(value => !value)}>
      {!run ? <SkillPicker key={`skills:${sourceReadVersion}`} api={api} value={requestedSkills} onChange={setRequestedSkills} disabled={busy || !!pending}/> : run.status !== "hidden" && <div ref={setSessionOptionsTarget} />}
    </PaiScope>
        {(editingMaterial || workProducts.openProduct) && <PaiMobileWorkspaceSwitch view="editor" onClick={() => setMobileView("editor")} />}
        {(error || notice || (run && deletingSession === run.session_id)) && <div className={styles.feedbackStrip}>
          {error && <div className={styles.feedbackBanner} data-kind="error"><p role="alert" className="text-sm text-destructive">{error}</p><button type="button" className={styles.feedbackDismiss} aria-label="关闭提示" onClick={() => setError("")}>×</button></div>}
          {notice && <div className={styles.feedbackBanner} data-kind="notice"><p role="status" className="text-xs">{notice}</p><button type="button" className={styles.feedbackDismiss} aria-label="关闭提示" onClick={() => setNotice("")}>×</button></div>}
          {run && deletingSession === run.session_id && <SessionDeleteConfirm api={api} categoryId={categoryId} sessionId={run.session_id} title={headerTitle?.split("\n")[0] || "当前会话"} disabled={busy || !!pending} onCancel={() => setDeletingSession(null)} onDeleted={() => { forgetOpen(owner, run.session_id); setDeletingSession(null); clearSelection(); setHistoryVersion(value => value + 1); setNotice("会话已删除。"); }}/>}
        </div>}
        <div className={styles.threadFrame}>
        <div className={styles.thread} aria-label="小Pai 对话线程">
          {!!pendingStart?.body.requested_skills?.length && <p className="text-xs break-words">这次提问指定的技能：{pendingStart.body.requested_skills.map(skill => `${skill.key} · ${skill.version}`).join("；")}。重试时仍使用这些版本。</p>}
          {pending && run?.status !== "hidden" && !busy && <div className="rounded-lg border p-3 text-sm"><p>上一次提问还没有结果，你输入的内容先留着。</p>{pendingStart && <><p className="mt-2 text-xs">这次提问带了{(pendingStart.body.sources ?? []).length} 份资料；以下是这次提问发出时的范围，不是当前输入框的选择。</p><details className="mt-2 text-xs"><summary>这次提问的范围与资料</summary><p className="break-all">品类：{categoryId}</p><p className="break-all">原绑定型号：{pendingStart.body.product_id ?? pendingStart.body.verification_action?.selection.product_id ?? "未关联型号"}</p><p className="break-all">原绑定立项书：{pendingStart.body.proposal_id ?? "未关联立项书"}</p><p className="break-all">原绑定项目：{pendingStart.body.project_id ?? pendingStart.body.verification_action?.selection.project_id ?? "未关联项目"}</p>{(pendingStart.body.sources ?? []).map(source => <p className="break-all" key={source.artifact_id}>登记来源 {source.artifact_id} · 版本 {source.expected_revision}</p>)}</details></>}<div className="mt-3 flex flex-wrap gap-2"><Button variant="outline" disabled={busy} onClick={() => { if (request.current) void send(request.current); }}>再试一次</Button><Button variant="ghost" disabled={busy} onClick={() => { request.current = null; setPending(null); setError(""); setNotice(""); try { localStorage.removeItem(startStorageKey); } catch { /* Optional storage. */ } }}>放弃重发</Button></div></div>}
          {!run && selectedRunId && !busy && <Button variant="outline" disabled={busy || !!pending} onClick={() => void read(() => readRun(selectedRunId))}>核对所选运行</Button>}
          {!run && optimisticGoal && <><PaiMessage from="user"><PaiGoal value={optimisticGoal} /></PaiMessage><PaiMessage from="pai"><p className={styles.response} role="status">正在发送…</p></PaiMessage></>}
          {!run && !optimisticGoal && (restoring || switchingSession || (selectedRunId && busy)) && <p role="status" className="text-xs text-muted-foreground">正在载入对话…</p>}
          {!run && !optimisticGoal && !selectedRunId && !restoring && !switchingSession && <PaiWelcome scope={requestScope} onSuggest={value => { setGoal(value); onComposeChange(true); composer.current?.focus(); }}/>}
          {!run && !optimisticGoal && !selectedRunId && !restoring && !switchingSession && projectId && productId && !proposalId && <ProgressIntakeStart api={api} principalId={principalId} categoryId={categoryId} productId={productId} projectId={projectId} disabled={busy || !!pending} onStart={intent => { void send(intent); }}/>}
          {run && backgroundRun === run.run_id && <div className="rounded-lg border p-3 text-sm"><p>正在后台处理 · {labels[run.status] ?? "处理中"}</p><Button className="mt-2" size="sm" variant="outline" onClick={() => setBackgroundRun(null)}>返回当前对话</Button></div>}
    {run?.status === "hidden" && <><PaiMessage from="user"><PaiGoal value={run.goal}/></PaiMessage><PaiMessage from="pai"><PaiHiddenResponse run={run}/></PaiMessage></>}
    {run && run.status !== "hidden" && backgroundRun !== run.run_id && <div className="contents">
      <ConversationHistory renderProducts={renderProducts} api={api} root={"v1/agent-runs"} sessionId={run.session_id} previousRunId={run.conversation?.previous_run_id ?? null} renderMaterials={historyRun => <RunCandidates api={api} categoryName={categoryName} materialContexts={editorContexts} editingMaterial={editingMaterial} categoryId={categoryId} principalId={principalId} runId={historyRun.run_id} eventSequence={materialVersion} disabled={busy || !!pending} onUnavailable={sourceUnavailable} onEditMaterial={openMaterial} />} onUnavailable={sourceUnavailable} />
      {runGoal && <PaiMessage from="user"><PaiGoal value={runGoal}/></PaiMessage>}
      <PaiAnswers answers={run.answers}/>
      <PaiSteers steers={run.steers} working={active}/>
      <PaiMessage from="pai">
      {active && !run.result?.summary && !run.reconciliation && run.versions?.reply_profile === "daily-text/v1" && <DailyReplyStream key={`${run.run_id}:daily`} runId={run.run_id} categoryId={categoryId} onEnd={settleLiveRun} />}
      <RunProcess key={`progress:${run.run_id}`} value={run.process} api={api} root="v1/agent-runs" presentation="conversation" onUnavailable={sourceUnavailable} />
      {active && !run.result?.summary && !run.reconciliation && run.versions?.reply_profile !== "daily-text/v1" && <DailyReplyStream key={`${run.run_id}:live`} runId={run.run_id} categoryId={categoryId} mode="live" onEnd={settleLiveRun} onProcessEvent={settleLiveRun} />}
      {(!active || !run.process || run.result?.summary) && <PaiResponse run={run} collapsedCitationIds={collapsedAnswerCitations(run.result?.result?.assistant, answerExclusions, run.run_id)} onRetry={runGoal ? () => setRetry({ text: runGoal, nonce: Date.now(), runId: run.run_id }) : undefined} />}
      {!run.reverted && <MemoryUsage api={api} root="v1/agent-runs" runId={run.run_id} status={run.status} />}
      {!run.reverted && <MemoryCandidates api={api} root="v1/agent-runs" runId={run.run_id} status={run.status} />}
      {!run.reverted && ["completed", "partial"].includes(run.status) && <PersonalSummaryRunResult output={run.result} principalId={principalId}/>}

      <ResearchResult value={run.result?.result?.research} />
      {projectId && run.project_id === projectId && !run.reconciliation && <VerificationPreparationAction key={`verification:${run.run_id}`} api={api} categoryId={categoryId} run={run} disabled={busy || !!pending || !!run.conversation?.next_run_id} additionalSources={continuationSources} initialBuildId={typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("build") ?? undefined : undefined} onUnavailable={sourceUnavailable} onStart={value => { void send(value); }}/>}
      {projectId && run.project_id === projectId && !run.reconciliation && <WorkFollowupAction key={`work-followup:${run.run_id}`} api={api} categoryId={categoryId} principalId={principalId} run={run} disabled={busy || !!pending || !!run.conversation?.next_run_id} additionalSources={continuationSources} onUnavailable={sourceUnavailable} onStart={value => { void send(value); }}/> }
      <RunReconciliation key={run.run_id} api={api} root="v1/agent-runs" run={run} onSettled={() => readRun(run.run_id)} />
      {!run.reverted && run.status !== "cancelled" && candidates.map(candidate => <section key={candidate.event_id} className="rounded-lg border p-3 space-y-3"><h3 className="font-medium">待你确认的来源事实</h3><p>{candidate.command.payload.statement}</p><blockquote className="text-sm text-muted-foreground">{candidate.command.payload.quote}</blockquote><Button variant="outline" disabled={busy || !!pending} onClick={() => void read(async () => { setAdoption(await api("v1/commands/preview", candidate.command)); })}>核对并预览此事实</Button></section>)}
      {adoption && <section className="rounded-lg border p-3 space-y-3"><p>{adoption.review.effect}</p><Button disabled={busy || !!pending || !proofClockCurrent("T1", adoption.expires_at)} onClick={() => void send({ path: "v1/commands", body: adoption.command })}>确认登记此事实</Button></section>}
      {!run.reconciliation && <RunCandidates api={api} categoryName={categoryName} materialContexts={editorContexts} editingMaterial={editingMaterial} categoryId={categoryId} principalId={principalId} runId={run.run_id} eventSequence={eventSequence + materialVersion} disabled={busy || !!pending} onUnavailable={sourceUnavailable} onEditMaterial={openMaterial} />}
      {questions.length > 0 && questionClosed && !resumingRunId && <Button type="button" variant="outline" ref={reopenQuestion}
        aria-haspopup="dialog" onClick={() => setQuestionClosed(false)}>回答问题</Button>}


      {renderProducts(run)}
      <PaiRunRecord run={run} dialog={recordDialog} actionsRef={setRecordActionsTarget} key={`details:${run.run_id}`} contextHref={runContextHref}><div className={styles.recordDetails}><div className={styles.runHeader}><span>{run.reverted ? "撤回已办理" : reconciliationNeeded(run) ? "原调用结果待核对" : resumingRunId === run.run_id ? "答复已提交，等待继续执行" : labels[run.status] ?? "状态待核对"}</span><Button size="sm" variant="ghost" disabled={busy} onClick={() => void read(() => readRun(run.run_id))}>核对当前状态</Button></div>{run.error_code && <p>错误代码：{run.error_code}</p>}
      {!run.reverted && ["queued", "running", "waiting_input"].includes(run.status) && <details><summary className="cursor-pointer text-sm">取消此次运行</summary><p className="subtle my-3">停止后续动作，已经完成的结果和记录保留。</p><Button variant="outline" disabled={busy || !!pending} onClick={() => void send({ path: `v1/agent-runs/${run.run_id}/cancel`, body: {} })}>确认取消后续执行</Button></details>}
      <details className={styles.runDetails}><summary>引用资料</summary><p className={styles.runId}>运行 {run.run_id}</p><RunSourceBindings api={api} scope={{ principalId, categoryId, productId: run.product_id, proposalId: run.proposal_id ?? null }} runId={run.run_id} sessionId={run.session_id} onUnavailable={sourceUnavailable} /></details>
      <RunWithdrawalResult value={run.revert_result} />
      {run.process && <RunProcess key={`process:${run.run_id}`} value={run.process} api={api} root="v1/agent-runs" />}
      <RunFeedback key={`feedback:${run.run_id}`} api={api} root="v1/agent-runs" runId={run.run_id} />
      {run.result?.result && Object.keys(run.result.result).length > 0 && <details><summary className="cursor-pointer">查看实际结果与记录</summary><pre className="mt-3 max-h-80 overflow-auto whitespace-pre-wrap break-words text-sm">{JSON.stringify(run.result.result, null, 2)}</pre></details>}
      {!run.reverted && <details><summary className="cursor-pointer text-sm">按运行撤回生成结果</summary><p className="subtle my-3">先核对全部结果及后续引用，再一次确认撤回。</p><Button variant="outline" disabled={busy || !!pending} onClick={() => void read(async () => {
        setRevert(await api("v1/commands/preview", { command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), operation: "ai.run.revert", product_id: run.product_id, expected_revision: run.cancel_epoch + 1, source_read_set: [], payload: { run_id: run.run_id } }));
      })}>预览本次撤回</Button>{revert && <div className="mt-4 space-y-3"><p>{revert.review.effect}</p><p className="subtle">本次包含 {revert.review.receipts.length} 条结果记录。</p>{revert.review.npi && <><p>拟取消 {revert.review.npi.tasks.length} 个任务，撤回 {revert.review.npi.stage_event_ids.length} 项阶段设置{revert.review.npi.withdraw_plan_id ? "和当前生成计划" : ""}。</p><RunWithdrawalResult preview value={{ npi_changes: [], retained_items: revert.review.npi.retained }} /></>}{!revert.review.npi && <RunWithdrawalResult preview value={{ kept_public_snapshots: revert.review.kept_public_snapshots }} />}<Button disabled={busy || !!pending || !proofClockCurrent("T1", revert.expires_at)} onClick={() => void send({ path: "v1/commands", body: revert.command })}>确认本次撤回</Button></div>}</details>}
      </div></PaiRunRecord>
      </PaiMessage>
    </div>}
        </div>
        {scroll && <PaiScrollToBottom visible={scroll.showJump} onClick={scroll.jumpToBottom} />}
        </div>
        {run && run.status === "waiting_input" && backgroundRun !== run.run_id && questions.length > 0 && questionSequence != null && !resumingRunId &&
          <QuestionCard key={`${run.run_id}:${questionSequence}`} questions={questions} answers={answers} open={!questionClosed} disabled={busy || !!pending}
            onAnswer={(id, answer) => setAnswers(old => ({ ...old, [id]: answer }))}
            onSubmit={values => { if (questionIdentity.current === `${run.run_id}:${questionSequence}`) void send({
              path: `v1/agent-runs/${run.run_id}/answers`, body: { answers: values, question_sequence: questionSequence, idempotency_key: crypto.randomUUID() },
            }); }}
            onClose={() => { setQuestionClosed(true); requestAnimationFrame(() => reopenQuestion.current?.focus({ preventScroll: true })); }}/>}
        <div className={styles.composer}>
          {run && run.status !== "hidden" && <div className={styles.continuation}><RunContinuation prefill={retry?.runId === run.run_id ? retry : null} categoryId={categoryId} onSteered={() => { void readRun(run.run_id, undefined, true).catch(failure => setError(failure.message)); }} onStop={active ? () => { void send({ path: `v1/agent-runs/${run.run_id}/cancel`, body: {} }); } : undefined} presentation="composer" sessionOptionsTarget={sessionOptionsTarget} recordActionsTarget={recordActionsTarget} answerActions={!!run.result?.summary && !run.reconciliation && ["cited", "uncited", "no_match"].includes(replyLookup(run) ?? "")} onAnswerExclusions={setAnswerExclusions} contextControl={contextControl} disabled={busy || !!pending} key={`continue:${run.run_id}`} api={api} root="v1/agent-runs" run={run} additionalSources={continuationSources} sourceChips={renderSelectedChips(continuationSelected)} onFileDrop={file => { setDropped({ file, nonce: Date.now() }); setAttachOpen(true); }} sourceTools={<details className={styles.attachments} open={attachOpen} onToggle={event => setAttachOpen(event.currentTarget.open)}><summary aria-label="添加附件" title="添加附件"><Paperclip size={14} aria-hidden="true"/></summary><div><FileUpload api={api} scope={runSourceScope} disabled={busy || !!pending} dropped={dropped} onSourceReady={offerRunUploaded} /><SourcePicker key={`continuation-sources:${sourceReadVersion}`} api={api} scope={runSourceScope} value={selected} onChange={setSelected} disabled={busy || !!pending} /></div></details>} contextText={pageMaterial} contextLabel={currentMaterial && !materialDenied ? `${currentMaterial.title}${currentMaterial.version ? ` · v${currentMaterial.version}` : ""}` : undefined} principalId={principalId} onUnavailable={sourceUnavailable} onOpen={async (id, sid) => { if (sid && sid !== selectedSession.current) { clearSelection(true); selectedSession.current = sid; setSessionId(sid); } await readRun(id, sid ?? selectedSession.current ?? undefined, true); setHistoryVersion(value => value + 1); }} /></div>}
          {!run && <div className={styles.chatContinuation}><PaiComposer value={goal} onChange={setGoal} inputRef={composer} attachments={renderSelectedChips(selectedSources)} onSubmit={() => {
              // P250 ⑤: “进展：…” in a project conversation is the person's own account; it is
              // registered as their own original (本人口述) and handed to progress intake, no paste form.
              const spokenScope = projectId && categoryId && sourceScope.productId && !proposalId && !selectedSources.length
                ? { categoryId, productId: sourceScope.productId, projectId } : null;
              const spoken = spokenScope ? spokenIntakeText(goal) : null;
              if (spokenScope && spoken) {
                if (spokenLock.current) return;
                spokenLock.current = true; setBusy(true); setError("");
                void spokenIntakeStart(api, spokenScope, spoken)
                  .then(intent => { spokenLock.current = false; return send(intent); })
                  .catch(failure => { spokenLock.current = false; setBusy(false); setError(failure instanceof Error ? failure.message : "暂时无法整理这段进展。"); });
                return;
              }
              let submittedGoal: string; try { submittedGoal = withMaterialContext(goal, pageMaterial); } catch (failure) { setError((failure as Error).message); return; }
              void send({ path: "v1/agent-runs", body: { goal: submittedGoal, idempotency_key: crypto.randomUUID(), product_id: sourceScope.productId, ...(proposalId ? { proposal_id: proposalId } : {}), ...(projectId ? { project_id: projectId } : {}), ...(requestedSkills.length ? { requested_skills: requestedSkills } : {}), ...(projectId || proposalId ? { search_preferences: searchPreferences } : {}), ...(memoryOff ? { memory_off: true } : turnOff ? { memory_turn_off: true } : {}), sources: selectedSources.map(({ artifact_id, expected_revision }) => ({ artifact_id, expected_revision })) } });
            }} disabled={busy || !!pending} onFileDrop={file => { setDropped({ file, nonce: Date.now() }); setAttachOpen(true); }}
            background={(projectId || proposalId) && <SearchScope label={requestScope} kind={proposalId ? "proposal" : "project"} value={searchPreferences} onChange={setSearchPreferences} disabled={busy || !!pending}/>}
            tools={<>
              {productId && !proposalId && !projectId && <details className={styles.objectPicker}><summary><At size={13} aria-hidden="true" />对象</summary><div className={styles.objectOptions}><label><input type="checkbox" checked={useProduct} onChange={event => { setUseProduct(event.target.checked); setSelected(null); }} />关联当前型号</label></div></details>}
              <details className={styles.attachments} open={attachOpen} onToggle={event => setAttachOpen(event.currentTarget.open)}><summary aria-label="添加附件" title="添加附件"><Paperclip size={14} aria-hidden="true"/></summary><div><FileUpload api={api} scope={sourceScope} disabled={busy || !!pending} dropped={dropped} onSourceReady={offerUploaded} /><SourcePicker key={`sources:${sourceReadVersion}`} api={api} scope={sourceScope} value={selected} onChange={setSelected} disabled={busy || !!pending} /></div></details>
              <MemoryOffStart checked={memoryOff} onChange={setMemoryOff} turnOff={turnOff} onTurnOffChange={setTurnOff} disabled={busy || !!pending}/>
              {currentMaterial && !materialDenied && <details className={styles.materialCarry}><summary title={`页面资料：${currentMaterial.title}`}><FileText size={13}/>当前资料</summary><div><label className="mt-2 flex gap-2"><input type="checkbox" checked={carryMaterial} onChange={event => setCarryMaterial(event.target.checked)}/>携带当前资料与未保存编辑</label><p className="text-muted-foreground">只随你发送的下一条消息提供，版本与权限由服务器重新核对。</p></div></details>}
            </>} /></div>}
        </div>
      </div>
      {fullPage && asideOpen && run && run.status !== "hidden" && backgroundRun !== run.run_id && <RunAside process={run.process} skills={skills} onClose={() => setAsideOpen(false)} />}
    </div>
  </section>;
}
