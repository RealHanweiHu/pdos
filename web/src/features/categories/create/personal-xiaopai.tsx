"use client";
import { useAnswerResume } from "@/features/xiaopai/use-answer-resume";
import { collapsedAnswerCitations, type AnswerExclusions } from "@/lib/answer-followup";
import { startVisibilityPoll } from "@/lib/visibility-poll";

import { RunFeedback } from "@/features/xiaopai/run-feedback";
import { RunContinuation } from "@/features/xiaopai/run-continuation";
import { DailyReplyStream } from "@/features/xiaopai/daily-reply-stream";
import { RunProcess } from "@/features/xiaopai/run-process";
import type { RunProcessData } from "@/lib/run-process";
import { RunReconciliation } from "@/features/xiaopai/run-reconciliation";
import { reconciliationNeeded } from "@/lib/run-reconciliation";
import { ResearchResult } from "@/features/xiaopai/research-result";
import { usePaiScroll, PaiScrollToBottom, loadedSkillFacts, PaiMessage, PaiResponse, PaiRunRecord, PaiDocumentCard, PaiGoal, PaiScope, PaiContextBar, PaiMobileWorkspaceSwitch, PaiHiddenResponse, PaiSteers, replyLookup, type PaiSteer } from "@/features/xiaopai/pai-conversation";
import { assertHiddenRun, type PaiHiddenRun, type PaiRunStatus } from "@/lib/pai-sessions";
import { PersonalPreferenceWelcome } from "@/features/settings/personal-preference-welcome";
import type { LoadedSkill } from "@/features/xiaopai/pai-conversation";
import { ConversationHistory } from "@/features/xiaopai/conversation-history";
import { RunAside } from "@/features/xiaopai/run-aside";
import { useHistoryRail } from "@/features/xiaopai/use-history-rail";
import type { PaiConversation } from "@/features/xiaopai/lib/pai-session-presentation";
import { SessionHistory } from "@/features/xiaopai/session-history";
import { SkillPicker } from "@/features/xiaopai/skill-picker";
import type { AgentSkill } from "@/lib/agent-skills";
import type { RequestedSkill } from "@/lib/run-start-intent";
import styles from "@/features/xiaopai/pai-conversation.module.css";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Plus } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { PaiComposer } from "@/features/xiaopai/composer";
import { clearPaiComposerDrafts, useSessionDraft } from "@/features/xiaopai/use-session-draft";
import { CategoryMetadataEditor } from "../category-metadata-editor";
import { CategoryCreateForm } from "./category-create-form";
import { QuestionCard, QuestionCardHeading, panelVisible } from "./clarification";
import cardStyles from "./question-card.module.css";
import type { Question } from "./clarification";
import { adoptedCategory, asCandidate, candidateCard, personalApi } from "./contracts";
import { browserApi } from "@/lib/browser-api";
import { PersonalRunMaterials } from "./personal-run-materials";
import { forgetOpen, openConversation, rememberOpen } from "./open-conversation";
import { PaiAnswers, type RunAnswer } from "@/features/xiaopai/run-answers";
import { WorkProductActions } from "@/features/xiaopai/work-product-actions";
import type { WorkProductRun } from "@/features/xiaopai/lib/work-products";
import { WorkProductEditor } from "@/features/xiaopai/work-product-editor";
import { useWorkProducts } from "@/features/xiaopai/use-work-products";
import { MemoryUsage } from "@/features/xiaopai/memory-usage";
import { MemoryCandidates } from "@/features/xiaopai/memory-candidates";
import { MemoryOffStart } from "@/features/xiaopai/memory-mode";
import { SessionDeleteConfirm } from "@/features/xiaopai/session-delete";
import { CarriedChips, PersonalAttachments, carriedReferences, type CarriedSource } from "@/features/xiaopai/personal-attachments";
import type { DroppedFile } from "@/features/xiaopai/file-upload";
import type { Api, CategoryAdopted, CategoryCandidate, CategoryConfirmationDraft, CreatedCategory } from "./contracts";

type PersonalSourceReceipt = { artifact_id: string; expected_revision: number; category_id: string; data_category: string };
type ReadableRun = { steers?: PaiSteer[] | null; answers?: RunAnswer[] | null; retained_research?: unknown; session_id: string; goal?: string; versions?: { reply_profile?: string; personal_sources?: PersonalSourceReceipt[]; category_revision?: { run_id: string; candidate_digest: string } }; conversation?: {previous_run_id:string|null;next_run_id:string|null}; process?: RunProcessData; reconciliation?: unknown; run_id: string; status: Exclude<PaiRunStatus, "hidden">; history_hidden?: false; cancel_epoch: number; reverted: boolean; error_code?: string; result?: { summary?: string; unfinished?: string[]; result?: Record<string, unknown> } };
type Run = ReadableRun | PaiHiddenRun;
type Event = { sequence: number; working_copy?: CategoryCandidate["working_copy"]; public_sources?: Record<string, unknown>[]; event: { type: string; key?: string; version?: string; questions?: Question[] } };
type EventPage = { items: Event[]; next_cursor: number; question_sequence?: number | null; status?: string; reverted?: boolean };
type Pending = { path: string; body: unknown; draftSessionId?: string };
const openingQuestion = "你想建立哪一类产品？";
const categoryGuidePrefix = "创建品类\n";
const researchedCategoryPrefix = "创建品类并调研竞品\n";
function displayGoal(goal?: string) {
  // Older conversations stored the previous button label on the first line.
  return goal?.replace(/^(?:引导创建品类|创建品类并调研竞品)\n/, categoryGuidePrefix);
}
const root = "v1/personal/agent-runs";
const labels: Record<string, string> = { queued: "已保存，等待执行", running: "正在执行", waiting_input: "等待你的答复", completed: "已完成", partial: "已有部分结果", cancelled: "已取消", failed: "执行未完成" };

/** Opening or refreshing this panel only reads durable runs and events. */
type Props = { categoryGuide?: boolean; fullPage?: boolean; unifiedHistory?: boolean; onSelectConversation?: (item: PaiConversation) => void; contextControl?: ReactNode; headerActions?: ReactNode; api?: Api; principalId?: string; onCreated: (category: CreatedCategory) => void; initialRunId?: string; initialPrompt?: { id: string; prompt: string }; onBackground?: () => void };
export function PersonalXiaopai(props: Props) {
  const api = props.api ?? personalApi;
  const [binding, setBinding] = useState({ api, revision: 0 });
  if (binding.api !== api) { setBinding({ api, revision: binding.revision + 1 }); return null; }
  return <PersonalIdentity key={`${binding.revision}:${props.principalId ?? "resolve"}`} {...props} api={api} />;
}
function PersonalIdentity(props: Props & { api: Api }) {
  const { api, principalId: knownPrincipalId } = props;
  const [identity, setIdentity] = useState<{ principalId?: string; error?: string }>({});
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (knownPrincipalId) return;
    let active = true;
    void api<{ principal_id: string }>("v1/session").then(value => {
      if (typeof value.principal_id !== "string" || !value.principal_id) throw new Error("当前身份无法核对。");
      if (active) setIdentity({ principalId: value.principal_id });
    }).catch(failure => { if (active) setIdentity({ error: failure instanceof Error ? failure.message : "当前身份读取暂不可用。" }); });
    return () => { active = false; };
  }, [api, knownPrincipalId, attempt]);
  const principalId = props.principalId ?? identity.principalId;
  if (!principalId) return <section className={styles.workspace} aria-label="个人小 Pai"><p role={identity.error ? "alert" : "status"}>{identity.error || "正在核对当前身份…"}</p><p>执行需要已配置的模型和运行授权。</p>{identity.error && <Button variant="outline" onClick={() => { setIdentity({}); setAttempt(value => value + 1); }}>重新核对身份</Button>}</section>;
  return <ScopedPersonalXiaopai key={principalId} {...props} principalId={principalId} />;
}
function ScopedPersonalXiaopai({ api, principalId, onCreated, initialRunId, initialPrompt, onBackground, categoryGuide, fullPage = false, unifiedHistory = false, onSelectConversation, contextControl, headerActions }: Props & { api: Api; principalId: string }) {
  const [answerExclusions, setAnswerExclusions] = useState<AnswerExclusions | null>(null);
  const materialDialog = useRef<HTMLDialogElement>(null);
  const [draftChatTarget, setDraftChatTarget] = useState<HTMLDivElement | null>(null);
  const savedDialog = useRef<HTMLDialogElement>(null);
  const [savedCategory, setSavedCategory] = useState<CreatedCategory | null>(null);
  const [mobileView, setMobileView] = useState<"chat" | "editor">("chat");
  const [material, setMaterial] = useState<{ runId: string; candidate: CategoryCandidate; sourceRun: Run } | null>(null);
  const [requestedSkills, setRequestedSkills] = useState<RequestedSkill[]>([]);
  const [memoryOff, setMemoryOff] = useState(false);
  const [turnOff, setTurnOff] = useState(false);
  const [deletingSession, setDeletingSession] = useState<string | null>(null);
  // D42/P91: registered sources this personal turn carries; the server rebinds each on send.
  const [carried, setCarried] = useState<CarriedSource[]>([]);
  const [attachOpen, setAttachOpen] = useState(false);
  const [dropped, setDropped] = useState<DroppedFile | null>(null);
  const dropFile = useCallback((file: File) => { setDropped({ file, nonce: Date.now() }); setAttachOpen(true); }, []);
  const removeCarried = useCallback((artifactId: string) => setCarried(old => old.filter(item => item.artifact_id !== artifactId)), []);
  // A new or another conversation starts without the previous composer's attachments.
  const resetAttachments = useCallback(() => { setCarried([]); setDropped(null); setAttachOpen(false); }, []);
  const [historyVersion, setHistoryVersion] = useState(0);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [guiding, setGuiding] = useState(Boolean(categoryGuide && !initialRunId));
  const [restoring, setRestoring] = useState(() => Boolean(initialRunId || !categoryGuide && openConversation(principalId)));
  const [switchingSession, setSwitchingSession] = useState(false);
  const [goal, setGoal] = useSessionDraft(principalId, guiding ? "category-guide" : "personal", sessionId);
  const prefilled = useRef("");
  useEffect(() => {
    if (!initialPrompt || initialPrompt.id === prefilled.current) return;
    prefilled.current = initialPrompt.id;
    // Prefill only; no model call starts until the user explicitly clicks Send.
    setGoal(initialPrompt.prompt);
  }, [initialPrompt, setGoal]);
  const [run, setRun] = useState<Run | null>(null);
  const [skills, setSkills] = useState<LoadedSkill[]>([]);
  const [guideSkill, setGuideSkill] = useState<RequestedSkill | null>(null);
  const [researchSkill, setResearchSkill] = useState<RequestedSkill | null>(null);
  const [researchFirst, setResearchFirst] = useState(true);
  const guidePrefix = researchFirst ? researchedCategoryPrefix : categoryGuidePrefix;
  const [guideError, setGuideError] = useState("");
  const [guideAttempt, setGuideAttempt] = useState(0);
  useEffect(() => {
    if (!guiding) return;
    let active = true;
    void api<{ items: AgentSkill[] }>("v1/personal/agent-skills").then(({ items }) => {
      if (!active) return;
      const research = items.find(item => item.skill_key === "public_research" && item.enabled && item.available);
      setResearchSkill(research?.skill_version && research.skill_digest
        ? { key: research.skill_key, version: research.skill_version, digest: research.skill_digest } : null);
      const skill = items.find(item => item.skill_key === "category_framing");
      if (skill?.enabled && skill.available && skill.skill_version && skill.skill_digest) {
        setGuideSkill({ key: skill.skill_key, version: skill.skill_version, digest: skill.skill_digest });
      } else {
        setGuideError("品类引导暂不可用，请工作区管理员检查「品类边界澄清」是否已启用，再重试。");
      }
    }).catch(() => { if (active) setGuideError("暂时无法读取品类引导，你可以保留回答并重试。"); });
    return () => { active = false; };
  }, [api, guiding, guideAttempt]);
  // D746: a fresh guide offers the creation this tab left unfinished, read back from the server.
  const [resumable, setResumable] = useState<{ runId: string; sessionId: string; title: string; status: string } | null>(null);
  useEffect(() => {
    const last = guiding && !initialRunId ? openConversation(principalId) : null;
    if (!last) return;
    let active = true;
    void api<Run>(`${root}/${last.runId}`).then(value => {
      if (!active || value.status === "hidden" || value.run_id !== last.runId || value.session_id !== last.sessionId
        || value.reverted || ["completed", "cancelled"].includes(value.status)) return;
      const goal = displayGoal(value.goal);
      if (!goal?.startsWith(categoryGuidePrefix)) return;
      const title = goal.slice(categoryGuidePrefix.length).split("\n")[0].trim();
      setResumable({ runId: value.run_id, sessionId: value.session_id, title: title.length > 40 ? `${title.slice(0, 40)}…` : title, status: value.status });
    }).catch(() => { /* Nothing is offered; the fresh guide still works. */ });
    return () => { active = false; };
  }, [api, principalId, guiding, initialRunId]);

  const materialRunId = material?.runId, activeRunId = run?.run_id, activeSessionId = run?.session_id;
  useEffect(() => {
    if (!materialRunId || !activeRunId || activeRunId === materialRunId) return;
    let live = true;
    void api<Run>(`${root}/${materialRunId}`).then(value => {
      if (value.run_id !== materialRunId || value.session_id !== activeSessionId) throw new Error("编辑资料与会话不一致。");
      if (value.status === "hidden") throw new Error("原回答所依据的资料已不可读。");
      if (live) setMaterial(previous => previous?.runId === value.run_id ? { ...previous, sourceRun: value } : previous);
    }).catch(() => { if (live) { setMaterial(null); materialDialog.current?.close(); setSavedCategory(null); savedDialog.current?.close(); } });
    return () => { live = false; };
  }, [api, materialRunId, activeRunId, activeSessionId]);
  const [historyOpen, setHistoryOpen, resetHistory] = useHistoryRail(fullPage);
  const [asideOpen, setAsideOpen] = useState(false);
  const [optimisticGoal, setOptimisticGoal] = useState("");
  const [sessionTitle, setSessionTitle] = useState<{ sid: string; title: string } | null>(null);
  const [backgroundRun, setBackgroundRun] = useState<string | null>(null);
  const [candidates, setCandidates] = useState<CategoryCandidate[]>([]);
  const [adoptions, setAdoptions] = useState<{ proof: CategoryAdopted; category: CreatedCategory }[]>([]);
  const [questionSet, setQuestionSet] = useState<{ id: string; sequence: number; questions: Question[] } | null>(null);
  const questions = questionSet?.questions ?? [];
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const { pending: resumingAnswers, accepted: resumeAccepted, observe: observeResume, waiting: resumeWaiting, clear: clearResumes } = useAnswerResume();
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [questionDialog, setQuestionDialog] = useState(false);
  const [openingCard, setOpeningCard] = useState(true);
  const [confirmationDrafts, setConfirmationDrafts] = useState<Record<string, CategoryConfirmationDraft>>({});
  const generation = useRef(0);
  const mounted = useRef(true);
  const lock = useRef(false);
  const request = useRef<Pending | null>(null);
  const panel = useRef<HTMLElement | null>(null);
  const scroll = usePaiScroll(panel, run?.run_id);
  const composer = useRef<HTMLTextAreaElement | null>(null);
  const answerAnchor = useRef<HTMLDivElement | null>(null);
  const questionIdentity = useRef<string | null>(null);
  const lastEvent = useRef(0);
  const seenInterrupts = useRef(new Set<string>());
  const background = useRef<string | null>(null);

  const selectedSession = useRef<string | null>(null);
  const current = useRef<string | null>(null);
  const eventCache = useRef<{ api: typeof api; principalId: string; runId: string; events: Event[]; cursor: number; questionSequence?: number | null } | null>(null);
  const clearSelection = useCallback((opening = false) => {
    setSwitchingSession(opening);
    if (!opening) setRestoring(false);
    setMobileView("chat"); setMaterial(null); materialDialog.current?.close(); setSavedCategory(null); savedDialog.current?.close();
    generation.current++; current.current = null; selectedSession.current = null; eventCache.current = null;
    background.current = null; setBackgroundRun(null); setSelectedRunId(null); setSessionId(null);
    setRun(null); setSkills([]); setCandidates([]); setAdoptions([]); setQuestionSet(null); setAnswers({});
    setQuestionDialog(false); questionIdentity.current = null;
    setOptimisticGoal(""); setSessionTitle(null);
  }, []);
  const sourceUnavailable = useCallback(() => {
    clearResumes(); clearPaiComposerDrafts(principalId); forgetOpen(principalId); setGoal(""); setCarried([]); setDropped(null); request.current = null; setPending(null);
    setConfirmationDrafts({}); clearSelection(); setBusy(false);
    setError("当前来源或运行范围无法核对，已清除旧资料；请重新读取。");
  }, [clearSelection, clearResumes, principalId, setGoal]);
  const workProducts = useWorkProducts(api, sourceUnavailable);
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
  useEffect(() => { const alive = mounted, counter = generation; alive.current = true; return () => { alive.current = false; counter.current++; }; }, []);

  const readRun = useCallback(async (id: string, mode: "restore" | "live" = "restore", expectedSessionId?: string) => {
    const expected = expectedSessionId ?? selectedSession.current;
    const keepCurrent = Boolean(
      current.current && current.current !== id && selectedSession.current
      && (!expectedSessionId || expectedSessionId === selectedSession.current),
    );
    if (current.current !== id && !keepCurrent) { setRun(null); setSkills([]); setCandidates([]); setAdoptions([]); setQuestionSet(null); setAnswers({}); setQuestionDialog(false); questionIdentity.current = null; }
    current.current = id; setSelectedRunId(id);
    const own = ++generation.current;
    try {
      const value = await api<Run>(`${root}/${id}`);
      if (generation.current !== own) return;
      if (value.run_id !== id || typeof value.session_id !== "string" || !value.session_id || expected && value.session_id !== expected) throw new Error("读取结果与所选个人会话或运行不一致，请重新选择。");
      if (value.status === "hidden") {
        assertHiddenRun(value);
        eventCache.current = null;
        selectedSession.current = value.session_id; setSessionId(value.session_id); setRun(value);
        setRestoring(false); setSwitchingSession(false);
        setSkills([]); setCandidates([]); setAdoptions([]); setQuestionSet(null); setAnswers({});
        setQuestionDialog(false); questionIdentity.current = null; clearResumes();
        setMaterial(null); materialDialog.current?.close(); setSavedCategory(null);
        savedDialog.current?.close(); background.current = null; setBackgroundRun(null);
        return value;
      }
      const cached = eventCache.current && eventCache.current.api === api && eventCache.current.principalId === principalId && eventCache.current.runId === id && eventCache.current.cursor > 0
        ? eventCache.current : null;
      const events: Event[] = cached ? [...cached.events] : [];
      const seenSequences = new Set(events.map(item => item.sequence));
      let after = cached ? cached.cursor : 0;
      let questionSequence: number | null | undefined = cached?.questionSequence;
      while (value.versions?.reply_profile !== "daily-text/v1") {
        if (generation.current !== own) return;
        const page = await api<EventPage>(`${root}/${id}/events?after=${after}&page_size=200`);
        if (generation.current !== own) return;
        if (page.question_sequence !== undefined) questionSequence = page.question_sequence;
        for (const item of page.items) {
          if (!seenSequences.has(item.sequence)) { seenSequences.add(item.sequence); events.push(item); }
        }
        const advanced = Math.max(after, page.next_cursor ?? 0, events.at(-1)?.sequence ?? 0);
        if (page.items.length < 200 || page.next_cursor <= after) { after = advanced; break; }
        after = page.next_cursor;
      }
      if (generation.current !== own) return;
      if (value.versions?.reply_profile !== "daily-text/v1") {
        eventCache.current = { api, principalId, runId: id, events, cursor: after, questionSequence };
      } else {
        eventCache.current = null;
      }
      lastEvent.current = events.at(-1)?.sequence ?? 0;
      selectedSession.current = value.session_id; setSessionId(value.session_id);
      setRun(value);
      setOptimisticGoal("");
      const firstTitle = displayGoal(value.goal);
      if (firstTitle) setSessionTitle(old => old && old.sid === value.session_id ? old : { sid: value.session_id, title: firstTitle });
      setRestoring(false); setSwitchingSession(false);
      rememberOpen(principalId, { runId: value.run_id, sessionId: value.session_id });
      setSkills(loadedSkillFacts(events));
      const allCandidates = events.flatMap(item => { const candidate = asCandidate(item.event, item.public_sources, item.working_copy); return candidate ? [candidate] : []; });
      const adopted = events.flatMap(item => {
        const proof = adoptedCategory(item.event, id);
        const candidate = proof && allCandidates.find(item => item.candidate_digest === proof.candidate_digest);
        return proof ? [{ proof, category: { id: proof.category_id, name: candidate?.input.name ?? "已创建品类",
          purpose: candidate?.input.purpose ?? "", receiptId: proof.receipt_id } }] : [];
      });
      setAdoptions(adopted);
      const available = value.reconciliation ? [] : allCandidates.filter(item => !adopted.some(adoption => adoption.proof.candidate_digest === item.candidate_digest));
      setCandidates(available);
      const revised = available.at(-1), original = value.versions?.category_revision;
      if (original && revised && !value.reverted && value.status === "waiting_input")
        setMaterial(open => open?.runId === original.run_id && open.candidate.candidate_digest === original.candidate_digest
          ? { runId: id, candidate: revised, sourceRun: value } : open);
      const latestInput = questionSequence === undefined
        ? events.findLast(item => ["needs_input", "category_candidate", "category_adopted"].includes(item.event.type))
        : events.find(item => item.sequence === questionSequence);
      const currentQuestions = value.status === "waiting_input" && !value.reverted && !reconciliationNeeded(value) && latestInput?.event.type === "needs_input"
        ? latestInput.event.questions ?? [] : [];
      const identity = currentQuestions.length && latestInput ? `${id}:${latestInput.sequence}` : null;
      if (resumeWaiting(id)) setError("");
      if (observeResume(id, value.status, value.reverted, identity)) setNotice("");
      if (identity !== questionIdentity.current) {
        setAnswers({});
        setQuestionDialog(!!identity && (mode === "live" || Boolean(displayGoal(value.goal)?.startsWith(categoryGuidePrefix)))
          && background.current !== id && !seenInterrupts.current.has(identity) && panelVisible(panel.current));
        questionIdentity.current = identity;
      }
      if (identity) seenInterrupts.current.add(identity);
      else setQuestionDialog(false);
      if (mode === "restore") for (const event of events) {
        if (event.event.type === "needs_input") seenInterrupts.current.add(`${id}:${event.sequence}`);
      }
      setQuestionSet(identity && latestInput ? { id: identity, sequence: latestInput.sequence, questions: currentQuestions } : null);
      return value;
    } catch (failure) { if (generation.current === own) { eventCache.current = null; setRestoring(false); setSwitchingSession(false); if ([401, 403].includes((failure as { status?: number }).status ?? 0)) sourceUnavailable(); setMaterial(null); materialDialog.current?.close(); setSavedCategory(null); savedDialog.current?.close(); setRun(null); setSkills([]); setCandidates([]); setAdoptions([]); setQuestionSet(null); setAnswers({}); setQuestionDialog(false); questionIdentity.current = null; throw failure; } }
  }, [api, principalId, sourceUnavailable, observeResume, resumeWaiting, clearResumes]);

  useEffect(() => {
    const hide = () => { if (document.visibilityState !== "visible") setQuestionDialog(false); };
    document.addEventListener("visibilitychange", hide);
    return () => document.removeEventListener("visibilitychange", hide);
  }, []);
  useEffect(() => {
    if (!initialRunId) return;
    let active = true;
    void Promise.resolve().then(() => {
      if (!active) return;
      clearSelection(true);
      return readRun(initialRunId).catch(failure => { if (active) setError(failure.message); }).finally(() => { if (active) { setRestoring(false); setSwitchingSession(false); } });
    });
    return () => { active = false; };
  }, [initialRunId, readRun, clearSelection]);
  // D747: a fresh everyday panel (another page area, reopened, the 小Pai page) reopens the
  // conversation this tab last had open, after the server confirms it is still readable.
  useEffect(() => {
    const last = !categoryGuide && !initialRunId ? openConversation(principalId) : null;
    if (!last) {
      if (!initialRunId) void Promise.resolve().then(() => setRestoring(false));
      return;
    }
    let active = true;
    void api<Run>(`${root}/${last.runId}`).then(value => {
      if (!active || current.current) return;  // The owner already opened something else.
      if (value.status === "hidden" || value.run_id !== last.runId || value.session_id !== last.sessionId) { forgetOpen(principalId); return; }
      selectedSession.current = last.sessionId;
      return readRun(last.runId, "restore", last.sessionId);
    }).catch(failure => { if ([403, 404].includes((failure as { status?: number }).status ?? 0)) forgetOpen(principalId); })
      .finally(() => { if (active) setRestoring(false); });
    return () => { active = false; };
  }, [api, principalId, categoryGuide, initialRunId, readRun]);
  const resumingRunId =selectedRunId && resumingAnswers[selectedRunId] ? selectedRunId : null;
  // "再试一次" on a failed reply puts its question back in the follow-up box.
  const [retry, setRetry] = useState<{ text: string; nonce: number; runId: string } | null>(null);
  const runGoal = displayGoal(run?.goal);
  const guideRun = run?.status !== "hidden" && Boolean(runGoal?.startsWith(categoryGuidePrefix));
  useEffect(() => {
    const id = run?.run_id ?? resumingRunId;
    if (!id || !resumingRunId && (!run || run.reverted || !["queued", "running"].includes(run.status) && !(guideRun && run.status === "waiting_input") && !reconciliationNeeded(run))) return;
    let reading = false;
    const poll = async () => {
      if (lock.current || reading || globalThis.document?.visibilityState === "hidden") return;
      reading = true;
      const own = generation.current;
      try {
        if (guideRun && run?.status === "waiting_input" && !resumingRunId) {
          const page = await api<EventPage>(`${root}/${id}/events?after=${lastEvent.current}&page_size=1`);
          if (own !== generation.current || current.current !== id) return;
          const identity = page.question_sequence ? `${id}:${page.question_sequence}` : null;
          if (!page.items.length && page.status === run.status && !page.reverted && identity === questionIdentity.current) return;
        }
        await readRun(id, "live");
      } catch (failure) {
        if (current.current !== id) return;
        if ([401, 403].includes((failure as { status?: number }).status ?? 0)) sourceUnavailable();
        else setError(failure instanceof Error ? failure.message : "暂时无法读取最新进展。");
      } finally { reading = false; }
    };
    return startVisibilityPoll(() => { void poll(); }, 3000);
  }, [run, resumingRunId, readRun, guideRun, api, sourceUnavailable]);

  async function read(action: () => Promise<unknown>, clearRun = false) {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    if (clearRun) { clearSelection(); resetHistory(); }
    try { await action(); }
    catch (failure) { if ([401, 403].includes((failure as { status?: number }).status ?? 0)) sourceUnavailable(); setError(failure instanceof Error ? failure.message : "读取暂不可用。"); setCandidates([]); setAdoptions([]); setQuestionSet(null); setQuestionDialog(false); }
    finally { lock.current = false; setBusy(false); }
  }
  async function send(value: Pending) {
    const answeredRunId = current.current && value.path === `${root}/${current.current}/answers` ? current.current : null;
    const answeredInput = answeredRunId ? questionIdentity.current : null;
    if (lock.current || answeredRunId && (!answeredInput || resumeWaiting(answeredRunId))) return;
    lock.current = true; generation.current++; setBusy(true); setError(""); setNotice("");
    request.current = value; setPending(value);
    setQuestionDialog(false);
    if (value.path === root && !value.draftSessionId) {
      clearSelection(true); resetHistory();
      const bodyGoal = (value.body as { goal?: unknown } | null)?.goal;
      if (typeof bodyGoal === "string" && bodyGoal.trim()) setOptimisticGoal(displayGoal(bodyGoal) ?? bodyGoal);
    }
    try {
      const result = await api<{ run_id: string; execution_state?: string; status?: string; answer_ref?: string }>(value.path, value.body);
      if (!mounted.current) return;
      if (answeredRunId) {
        if (result.run_id !== answeredRunId || result.status !== "resume_requested" || !result.answer_ref) throw new Error("没能确认答复是否已送达，请再试一次，不会重复发送。");
        resumeAccepted(answeredRunId, answeredInput!);
      }
      request.current = null; setPending(null);
      if (!answeredRunId) setAnswers({});
      setNotice(result.execution_state === "durable_runtime_unavailable"
        ? "运行已保存，持久执行服务暂不可用，尚未完成模型执行。" : "");
      if (answeredRunId) setNotice("答复已提交，正在等待继续执行；无需重复答复。");
      if (value.path === root) { setGoal(""); setGuiding(false); setRequestedSkills([]); setCarried([]); setDropped(null); setAttachOpen(false); }
      if (!answeredRunId && !value.draftSessionId && value.path === root) { setCandidates([]); setAdoptions([]); setQuestionSet(null); }
      await readRun(result.run_id, "live", value.draftSessionId);
      setHistoryVersion(value => value + 1);
    } catch (failure) {
      if (!mounted.current) return;
      const { status, code } = failure as { status?: number; code?: string };
      if (answeredRunId && status === 409 && code === "VERSION_CONFLICT") {
        request.current = null; setPending(null); setQuestionSet(null); questionIdentity.current = null;
        try { await readRun(answeredRunId, "live"); }
        catch (readFailure) { setError(readFailure instanceof Error ? readFailure.message : "暂时无法读取最新进展。"); }
      } else if (value.draftSessionId && status && [409, 422].includes(status)) {
        request.current = null; setPending(null);
        setError(failure instanceof Error ? failure.message : "请核对草案后重试。");
        if (current.current) await readRun(current.current, "restore", value.draftSessionId).catch(() => {});
      } else {
        setSwitchingSession(false);
        setOptimisticGoal("");
        if ([401, 403].includes(status ?? 0)) sourceUnavailable();
        setError(failure instanceof Error ? failure.message : "请求未完成。");
      }
    }
    finally { lock.current = false; setBusy(false); }
  }
  const answerProps = { questions, answers, disabled: busy || !!pending || !!resumingRunId,
    onAnswer: (id: string, value: string) => setAnswers(old => ({ ...old, [id]: value })),
    onSubmit: (values = answers) => {
      if (run && run.run_id === current.current && questionSet && questionSet.id === questionIdentity.current && !pending && !resumeWaiting(run.run_id)) {
        void send({ path: `${root}/${run.run_id}/answers`, body: { answers: values, question_sequence: questionSet.sequence, idempotency_key: crypto.randomUUID() } });
      }
    },
  };
  const guideStart = guiding && !run && !selectedRunId;
  const showOpeningCard = guideStart && openingCard && !pending;
  function resumeGuide() {
    if (!resumable) return;
    const { runId, sessionId: sid } = resumable;
    setResumable(null); setGuiding(false); clearSelection(true); resetAttachments(); selectedSession.current = sid; setSessionId(sid); resetHistory();
    void read(() => readRun(runId, "restore", sid));
  }
  function closeOpeningCard() {
    setOpeningCard(false);
    requestAnimationFrame(() => composer.current?.focus({ preventScroll: true }));
  }
  const materialRun = material?.runId === run?.run_id ? run : material?.sourceRun;
  const waitingForDraft = run?.status === "waiting_input" && !run.reverted && !questions.length && candidates.length > 0;
  const draftChatOpen = !!material && !!run && run.status !== "hidden" && !run.reverted &&
    materialRun && !materialRun.reverted && materialRun.status !== "hidden" && !run.conversation?.next_run_id &&
    !run.reconciliation && !resumingRunId && (waitingForDraft && material.runId === run.run_id &&
      candidates.some(candidate => candidate.candidate_digest === material.candidate.candidate_digest) ||
      ["completed", "partial", "failed", "cancelled"].includes(run.status));
  const waitingLabel = waitingForDraft ? "等待你确认草案" : run?.status === "waiting_input" && !run.error_code && (resumingRunId || guideRun && !questions.length) ? "正在继续处理…" : undefined;
  const headerTitle = (run && sessionTitle?.sid === run.session_id ? sessionTitle.title : runGoal) || optimisticGoal || undefined;
  const active = !!run && run.status !== "hidden" && !run.reverted && (["queued", "running"].includes(run.status) || resumingRunId === run.run_id);
  const settleLiveRun = useCallback(() => {
    const id = current.current;
    if (!id) return;
    if (lock.current) {
      setTimeout(() => {
        if (mounted.current && current.current === id && !lock.current) {
          void readRun(id, "live").catch(() => {});
        }
      }, 300);
      return;
    }
    void readRun(id, "live").catch(() => {});
  }, [readRun]);
  return <section ref={panel} className={styles.workspace} data-history-open={historyOpen} data-full-page={fullPage} data-mobile-view={mobileView} data-editor-open={!!(savedCategory || material || workProducts.openProduct)} aria-label="小Pai工作区">
    {workProducts.openProduct && <WorkProductEditor key={workProducts.openProduct.root_id} product={workProducts.openProduct} original={workProducts.original} open onClose={() => { workProducts.close(); setMobileView("chat"); }} onSaved={workProducts.saved} onReload={workProducts.reload} onUnavailable={sourceUnavailable} onMobileChat={() => setMobileView("chat")} api={api} />}

    <dialog ref={savedDialog} className="candidate-editor" aria-label="编辑已保存品类">{savedCategory && <><header className="candidate-editor-heading"><h3>{savedCategory.name}</h3><PaiMobileWorkspaceSwitch view="chat" onClick={() => setMobileView("chat")} /><Button size="sm" variant="ghost" onClick={() => { setMobileView("chat"); savedDialog.current?.close(); }}>收起材料</Button></header><div className="candidate-editor-body"><CategoryMetadataEditor key={savedCategory.id} categoryId={savedCategory.id} api={api} embedded/></div></>}</dialog>
    <dialog ref={materialDialog} className="candidate-editor" aria-label="品类材料编辑">{material && <><header className="candidate-editor-heading"><h3>{material.candidate.working_copy?.edits.name ?? material.candidate.input.name}</h3><PaiMobileWorkspaceSwitch view="chat" onClick={() => setMobileView("chat")} /><Button size="sm" variant="ghost" onClick={() => { setMobileView("chat"); setMaterial(null); materialDialog.current?.close(); }}>收起材料</Button></header><div className="candidate-editor-body"><CategoryCreateForm key={`${material.runId}:${material.candidate.candidate_digest}`} candidate={material.candidate} runId={material.runId} api={api} onCreated={onCreated}
      principalId={principalId} chat={draftChatOpen && draftChatTarget && run ? {
        target: draftChatTarget, value: goal, onChange: setGoal,
        onStop: waitingForDraft ? () => void send({ path: `${root}/${run.run_id}/cancel`, body: {} }) : undefined,
        onSend: async (message, edits, skills) => {
          await send({ path: root, draftSessionId: run.session_id, body: { goal: message,
            ...(waitingForDraft ? { session_id: run.session_id } : { continue_from_run_id: run.run_id }),
            category_revision: { run_id: material.runId, candidate_digest: material.candidate.candidate_digest, human_edits: edits },
            memory_turn_off: true, requested_skills: skills, idempotency_key: crypto.randomUUID() } });
        },
      } : undefined}
      onResearch={async (edits, skills) => {
        await send({ path: root, body: { goal: researchedCategoryPrefix + `沿用「${edits.name}」的当前草案和已明确的范围，补齐竞品后提交新版供核对。`,
          category_revision: { run_id: material.runId, candidate_digest: material.candidate.candidate_digest, human_edits: edits },
          sources: [], memory_off: true, requested_skills: skills, idempotency_key: crypto.randomUUID() } });
      }}
      draft={confirmationDrafts[`${material.runId}:${material.candidate.candidate_digest}`]} onDraftChange={draft => setConfirmationDrafts(old => {
        const key = `${material.runId}:${material.candidate.candidate_digest}`;
        if (draft) return { ...old, [key]: draft };
        const next = { ...old }; delete next[key]; return next;
      })}
      disabled={busy || !!pending || !materialRun || materialRun.reverted || materialRun.status === "hidden"}
      archived={!!materialRun && (["failed","cancelled"].includes(materialRun.status) || material.candidate.cancel_epoch !== materialRun.cancel_epoch)}
      onSavedEdits={copy => {
        eventCache.current = null;
        const revised = { ...material.candidate, working_copy: copy };
        setMaterial({ ...material, candidate: revised });
        setCandidates(old => old.map(c => c.candidate_digest === revised.candidate_digest ? revised : c));
      }} /></div></>}</dialog>
    <div className={styles.layout}>
      <aside className={styles.history} aria-label="小Pai会话列表">
        <div className={styles.historyHeading}><strong>会话</strong><button type="button" className={styles.historyBack} onClick={() => setHistoryOpen(false)}>返回对话</button></div>
        <Button variant="ghost" className={styles.newWork} disabled={busy || !!pending} onClick={() => { forgetOpen(principalId); setGuiding(false); clearSelection(); resetAttachments(); resetHistory(); composer.current?.focus(); }}><Plus size={14} aria-hidden="true" />新对话</Button>
        <SessionHistory unified={unifiedHistory} onSelectConversation={onSelectConversation} api={api} scope={{ categoryId: null }} principalId={principalId} currentSessionId={sessionId} currentRunId={selectedRunId} observedRun={run} refreshVersion={historyVersion} disabled={busy || !!pending} onClearSelection={clearSelection} onPermissionDenied={sourceUnavailable} onSelectRun={(id, sid) => { setGuiding(false); clearSelection(true); resetAttachments(); selectedSession.current = sid; setSessionId(sid); resetHistory(); void read(() => readRun(id, "restore", sid)); }} />
      </aside>
      <div className={styles.conversation}>
    <PaiScope context={guiding || guideRun ? <PaiContextBar scope="创建品类"/> : undefined} asideOpen={asideOpen} onAsideToggle={fullPage ? () => setAsideOpen(value => !value) : undefined} onViewRecord={run && run.status !== "hidden" && backgroundRun !== run.run_id ? () => recordDialog.current?.showModal() : undefined} onBackground={active ? () => { if (onBackground) onBackground(); else { background.current = run.run_id; setBackgroundRun(run.run_id); } setQuestionDialog(false); setNotice("已在后台继续，可从会话记录返回。"); } : undefined} onDeleteSession={run && run.status !== "hidden" ? () => setDeletingSession(run.session_id) : undefined} actions={headerActions} scope="小Pai 对话" skills={skills} hasRun={!!run && run.status !== "hidden"} title={headerTitle} disabled={busy || !!pending} onNewConversation={() => { forgetOpen(principalId); setGuiding(false); clearSelection(); resetAttachments(); setGoal(""); resetHistory(); composer.current?.focus(); }} historyOpen={historyOpen} onHistoryToggle={() => setHistoryOpen(value => !value)}>
      {!run ? !guiding && <SkillPicker api={api} resource="v1/personal/agent-skills" value={requestedSkills} onChange={setRequestedSkills} disabled={busy || !!pending}/> : run.status !== "hidden" && <div ref={setSessionOptionsTarget} />}
    </PaiScope>
        {(savedCategory || material || workProducts.openProduct) && <PaiMobileWorkspaceSwitch view="editor" onClick={() => setMobileView("editor")} />}
        {(error || notice || (run && deletingSession === run.session_id)) && <div className={styles.feedbackStrip}>
          {error && <div className={styles.feedbackBanner} data-kind="error"><p role="alert" className="text-sm text-destructive">{error}</p><button type="button" className={styles.feedbackDismiss} aria-label="关闭提示" onClick={() => setError("")}>×</button></div>}
          {notice && <div className={styles.feedbackBanner} data-kind="notice"><p role="status" className="text-xs">{notice}</p><button type="button" className={styles.feedbackDismiss} aria-label="关闭提示" onClick={() => setNotice("")}>×</button></div>}
          {run && deletingSession === run.session_id && <SessionDeleteConfirm api={api} categoryId={null} sessionId={run.session_id} title={headerTitle?.split("\n")[0] || "当前会话"} disabled={busy || !!pending} onCancel={() => setDeletingSession(null)} onDeleted={() => { forgetOpen(principalId, run.session_id); setDeletingSession(null); clearSelection(); setHistoryVersion(value => value + 1); setNotice("会话已删除。"); }}/>}
        </div>}
        <div className={styles.threadFrame}>
        <div className={styles.thread} aria-label="小Pai 对话线程">
          {pending && run?.status !== "hidden" && !busy && <div className="flex flex-wrap gap-2"><Button variant="outline" disabled={busy} onClick={() => { if (request.current) void send(request.current); }}>重试同一请求</Button><Button variant="ghost" disabled={busy} onClick={() => { request.current = null; setPending(null); setError(""); setNotice(""); }}>放弃重发</Button></div>}
          {!run && selectedRunId && !busy && <Button variant="outline" disabled={busy || !!pending} onClick={() => void read(() => readRun(selectedRunId))}>刷新实际结果</Button>}
          {!run && optimisticGoal && <><PaiMessage from="user"><PaiGoal value={optimisticGoal} /></PaiMessage><PaiMessage from="pai"><p className={styles.response} role="status">正在发送…</p></PaiMessage></>}
          {!run && !optimisticGoal && (restoring || switchingSession || (selectedRunId && busy)) && <p role="status" className="text-xs text-muted-foreground">正在载入对话…</p>}
          {(guideStart && (!showOpeningCard || !guideSkill || guideError) || guideRun && run && backgroundRun !== run.run_id) && <PaiMessage from="pai">
            {!showOpeningCard && <p>{openingQuestion}可以告诉我产品名称，或者举一个代表产品。</p>}
            {guideStart && !openingCard && <Button type="button" variant="outline" onClick={() => { setOpeningCard(true); composer.current?.focus(); }}>回答问题</Button>}
            {guiding && !guideSkill && !guideError && <p role="status" className="mt-2 text-xs text-muted-foreground">正在准备品类引导…</p>}
            {guiding && guideError && <div className="mt-3 space-y-2"><p role="status">{guideError}</p><Button size="sm" variant="outline" onClick={() => { setGuideError(""); setGuideAttempt(value => value + 1); }}>重试品类引导</Button></div>}
          </PaiMessage>}
          {!guiding && !run && !optimisticGoal && !selectedRunId && !restoring && !switchingSession && <PersonalPreferenceWelcome api={api === personalApi ? browserApi : api} principalId={principalId} onSuggest={value => { setGoal(value); composer.current?.focus(); }}/>}
          {run && backgroundRun === run.run_id && <div className="rounded-lg border p-3 text-sm"><p>正在后台处理 · {waitingLabel ?? labels[run.status] ?? "处理中"}</p><Button className="mt-2" size="sm" variant="outline" onClick={() => { background.current = null; setBackgroundRun(null); }}>返回当前对话</Button></div>}
    {run?.status === "hidden" && <><PaiMessage from="user"><PaiGoal value={run.goal}/></PaiMessage><PaiMessage from="pai"><PaiHiddenResponse run={run}/></PaiMessage></>}
    {run && run.status !== "hidden" && backgroundRun !== run.run_id && <>
      <ConversationHistory renderProducts={renderProducts} api={api} root={root} sessionId={run.session_id} previousRunId={run.conversation?.previous_run_id ?? null} onUnavailable={sourceUnavailable} renderMaterials={historyRun => <PersonalRunMaterials api={api} runId={historyRun.run_id} reverted={!!historyRun.reverted} stopped={["failed", "cancelled"].includes(historyRun.status)} onUnavailable={sourceUnavailable}
        onOpenCandidate={(runId, candidate) => { void read(async () => { const restored = await api<Run>(`${root}/${runId}`); if (restored.status === "hidden" || restored.run_id !== runId || restored.session_id !== run.session_id) { sourceUnavailable(); return; } setMobileView("editor"); setMaterial({ runId, candidate, sourceRun: restored }); requestAnimationFrame(() => materialDialog.current?.show()); }); }}
        onOpenCategory={(runId, proof, category) => { void read(async () => { const restored = await readRun(runId); if (!restored) return; setMobileView("editor"); setSavedCategory({ ...category, receiptId: proof.receipt_id }); requestAnimationFrame(() => savedDialog.current?.show()); }); }} />} />
      {runGoal && <PaiMessage from="user"><PaiGoal value={guideRun ? runGoal.slice(categoryGuidePrefix.length) : runGoal}/>{!!run.versions?.personal_sources?.length && <p className="mt-1 text-xs text-muted-foreground">携带 {run.versions.personal_sources.length} 份资料 · 来自 {new Set(run.versions.personal_sources.map(item => item.category_id)).size} 个品类</p>}</PaiMessage>}
      <PaiAnswers answers={run.answers}/>
      <PaiSteers steers={run.steers} working={!run.reverted && ["queued", "running"].includes(run.status)}/>
      <PaiMessage from="pai">
      {active && !run.result?.summary && !run.reconciliation && run.versions?.reply_profile === "daily-text/v1" && <DailyReplyStream key={`${run.run_id}:daily`} runId={run.run_id} categoryId={null} onEnd={settleLiveRun} />}
      <RunProcess key={`progress:${run.run_id}`} value={run.process} api={api} root={root} presentation="conversation" waitingLabel={waitingLabel} onUnavailable={sourceUnavailable} />
      {active && !run.result?.summary && !run.reconciliation && run.versions?.reply_profile !== "daily-text/v1" && <DailyReplyStream key={`${run.run_id}:live`} runId={run.run_id} categoryId={null} mode="live" onEnd={settleLiveRun} onProcessEvent={settleLiveRun} />}
      {!waitingLabel && (!active || !run.process || run.result?.summary) && <PaiResponse run={run} collapsedCitationIds={collapsedAnswerCitations(run.result?.result?.assistant, answerExclusions, run.run_id)} onRetry={runGoal ? () => setRetry({ text: guideRun ? runGoal.slice(categoryGuidePrefix.length) : runGoal, nonce: Date.now(), runId: run.run_id }) : undefined} />}
      {!run.reverted && <MemoryUsage api={api} root={root} runId={run.run_id} status={run.status} />}
      {!run.reverted && <MemoryCandidates api={api} root={root} runId={run.run_id} status={run.status} />}

      <RunReconciliation key={run.run_id} api={api} root={root} run={run} onSettled={async () => { await readRun(run.run_id); }} />

      <ResearchResult value={run.result?.result?.research ?? run.retained_research} />
      {run.status === "partial" && !run.reverted && !run.conversation?.next_run_id
        && run.result?.result?.category_draft_needs_sources === true
        && <Button type="button" variant="outline" disabled={busy || !!pending}
          onClick={() => setAttachOpen(true)}>选择起草所用资料</Button>}
      {questions.length > 0 && !resumingRunId && <div ref={answerAnchor} hidden={questionDialog}>
        <Button type="button" variant="outline" aria-haspopup="dialog" disabled={answerProps.disabled} onClick={() => setQuestionDialog(true)}>回答问题</Button>
      </div>}
      {renderProducts(run)}
      <PaiRunRecord run={run} dialog={recordDialog} actionsRef={setRecordActionsTarget} key={`details:${run.run_id}`}><div className={styles.recordDetails}><h3 className="text-xs font-semibold">{reconciliationNeeded(run) ? "原调用结果待核对" : resumingRunId === run.run_id ? "答复已提交，等待继续执行" : waitingLabel ?? labels[run.status] ?? "状态待核对"}{run.reverted ? " · 已撤回" : ""}</h3>{run.error_code && <p>错误代码：{run.error_code}</p>}
      <p className={styles.runId}>运行 {run.run_id}</p>
      {run.process && <RunProcess key={`process:${run.run_id}`} value={run.process} api={api} root={root} />}
      <RunFeedback key={`feedback:${run.run_id}`} api={api} root={root} runId={run.run_id} />
      <Button variant="outline" disabled={busy} onClick={() => void read(() => readRun(run.run_id))}>刷新实际结果</Button>
      </div></PaiRunRecord>
      </PaiMessage>
    </>}
    {run && backgroundRun !== run.run_id && adoptions.map(({ proof, category }) => <PaiDocumentCard key={proof.receipt_id} title={category.name} metadata="品类 · 已保存" action="返回编辑" onOpen={() => { setMobileView("editor"); setSavedCategory(category); requestAnimationFrame(() => savedDialog.current?.show()); }}><details className="px-3 pb-3 text-xs text-muted-foreground"><summary className="cursor-pointer">保存记录</summary><p>品类创建已完成，原候选已采用。</p><p className="break-all">创建记录编号：{proof.receipt_id}</p><p className="break-all">个人运行：{proof.run_id}</p><p className="break-all">候选摘要：{proof.candidate_digest}</p><p className="break-all">采用输入：{proof.input_ref}</p></details></PaiDocumentCard>)}
    {run && backgroundRun !== run.run_id && candidates.map(candidate => <PaiDocumentCard key={candidate.candidate_digest} title={candidate.working_copy?.edits.name ?? candidate.input.name} {...candidateCard(["failed", "cancelled"].includes(run.status), !!run.reverted)} onOpen={() => { setMobileView("editor"); setMaterial({ runId: run.run_id, candidate, sourceRun: run }); requestAnimationFrame(() => materialDialog.current?.show()); }} />)}
        </div>
        {scroll && <PaiScrollToBottom visible={scroll.showJump} onClick={scroll.jumpToBottom} />}
        </div>
        {run && backgroundRun !== run.run_id && questionSet && !resumingRunId && <QuestionCard key={questionSet.id}
          {...answerProps} open={questionDialog} onClose={() => {
            setQuestionDialog(false);
            requestAnimationFrame(() => answerAnchor.current?.querySelector("button")?.focus({ preventScroll: true }));
          }}/>}
        <div className={styles.composer}>
          {!draftChatOpen && candidates.length > 0 && !adoptions.length && run && !run.reverted && !["cancelled", "failed"].includes(run.status) && backgroundRun !== run.run_id && (
            <div className="sticky bottom-0 z-10 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-primary/40 bg-background/95 px-3 py-2.5 text-sm shadow-sm backdrop-blur" role="region" aria-label="请确认这条品类草案">
              <div className="min-w-0">
                <p className="font-medium truncate">请确认这条品类草案：「{candidates.at(-1)!.working_copy?.edits.name ?? candidates.at(-1)!.input.name}」</p>
              </div>
              <div className="flex items-center gap-2">
                {waitingForDraft && <Button size="sm" variant="ghost" disabled={busy || !!pending} onClick={() => void send({ path: `${root}/${run.run_id}/cancel`, body: {} })}>停止</Button>}
                <Button size="sm" onClick={() => { const latest = candidates.at(-1)!; setMobileView("editor"); setMaterial({ runId: run.run_id, candidate: latest, sourceRun: run }); requestAnimationFrame(() => materialDialog.current?.show()); }}>查看并确认</Button>
              </div>
            </div>
          )}
          {draftChatOpen && <div className={styles.chatContinuation} ref={setDraftChatTarget}/>}
          {!draftChatOpen && !(waitingForDraft && candidates.length > 0) && run && run.status !== "hidden" && <div className={styles.continuation}><RunContinuation prefill={retry?.runId === run.run_id ? retry : null} additionalSources={carriedReferences(carried)} sourceChips={<CarriedChips value={carried} onRemove={removeCarried} disabled={busy || !!pending}/>} onFileDrop={dropFile}
            sourceTools={<>{contextControl}<PersonalAttachments api={api} principalId={principalId} value={carried} onChange={setCarried} open={attachOpen} onOpenChange={setAttachOpen} dropped={dropped} disabled={busy || !!pending}/></>} waitingLabel={waitingLabel} onSteered={() => { void readRun(run.run_id, "live").catch(failure => setError(failure instanceof Error ? failure.message : "暂时无法读取最新进展。")); }} onStop={!run.reverted && ["queued", "running", "waiting_input"].includes(run.status) ? () => { void send({ path: `${root}/${run.run_id}/cancel`, body: {} }); } : undefined} presentation="composer" sessionOptionsTarget={sessionOptionsTarget} recordActionsTarget={recordActionsTarget} answerActions={!!run.result?.summary && !run.reconciliation && ["cited", "uncited", "no_match"].includes(replyLookup(run) ?? "")} onAnswerExclusions={setAnswerExclusions} disabled={busy || !!pending} key={`continue:${run.run_id}`} api={api} root={root} run={run} principalId={principalId} onUnavailable={sourceUnavailable} onOpen={async (id, sid) => { setCarried([]); setDropped(null); setAttachOpen(false); if (sid && sid !== selectedSession.current) { clearSelection(true); selectedSession.current = sid; setSessionId(sid); } await readRun(id, "live", sid ?? selectedSession.current ?? undefined); setHistoryVersion(value => value + 1); }} /></div>}
          {!run && <div className={showOpeningCard ? `${styles.chatContinuation} ${cardStyles.card} ${cardStyles.opening}` : styles.chatContinuation}
            role={showOpeningCard ? "dialog" : undefined} aria-label={showOpeningCard ? openingQuestion : undefined}
            onKeyDown={event => { if (showOpeningCard && event.key === "Escape" && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) { event.stopPropagation(); closeOpeningCard(); } }}>
            {showOpeningCard && <><QuestionCardHeading onClose={closeOpeningCard}/><h3 className={cardStyles.title}>{openingQuestion}</h3></>}
            {guideStart && resumable && <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground"><span>上次的品类创建：「{resumable.title}」· {labels[resumable.status] ?? "状态待核对"}</span>
              <Button type="button" size="sm" variant="outline" disabled={busy || !!pending} onClick={resumeGuide}>继续这个对话</Button></div>}
            {guiding && <label className="flex items-center gap-2 text-sm text-muted-foreground"><input type="checkbox" checked={researchFirst} disabled={busy || !!pending}
              onChange={event => setResearchFirst(event.target.checked)}/>创建前调研公开竞品</label>}
            {guiding && guideSkill && researchFirst && !researchSkill && <p role="status">公开调研技能尚不可用。可请管理员启用，或取消勾选后先起草。</p>}
            <PaiComposer placeholder={guiding ? "输入产品名称或例子…" : "想聊点什么？"} value={goal} onChange={setGoal}
            maxLength={guiding ? 8000 - guidePrefix.length : 8000} sendDisabled={guiding && (!guideSkill || (researchFirst && !researchSkill))}
            onSubmit={() => {
              if (guiding && (!guideSkill || (researchFirst && !researchSkill))) return;
              const selected = guiding && guideSkill ? [guideSkill, ...(researchFirst && researchSkill ? [researchSkill] : [])] : requestedSkills;
              void send({ path: root, body: { goal: guiding ? guidePrefix + goal.trim() : goal, idempotency_key: crypto.randomUUID(), sources: carriedReferences(carried), ...(selected.length ? { requested_skills: selected } : {}), ...(memoryOff ? { memory_off: true } : turnOff ? { memory_turn_off: true } : {}) } });
            }}
            disabled={busy || !!pending} inputRef={composer}
            attachments={<CarriedChips value={carried} onRemove={removeCarried} disabled={busy || !!pending}/>} onFileDrop={dropFile}
            tools={<>{!guiding && contextControl}<PersonalAttachments api={api} principalId={principalId} value={carried} onChange={setCarried} open={attachOpen} onOpenChange={setAttachOpen} dropped={dropped} disabled={busy || !!pending}/><MemoryOffStart checked={memoryOff} onChange={setMemoryOff} turnOff={turnOff} onTurnOffChange={setTurnOff} disabled={busy || !!pending}/></>} /></div>}
        </div>
      </div>
      {fullPage && asideOpen && run && run.status !== "hidden" && backgroundRun !== run.run_id && <RunAside process={run.process} skills={skills} onClose={() => setAsideOpen(false)} />}
    </div>
  </section>;
}
