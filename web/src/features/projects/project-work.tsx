"use client";

import { formatDay, formatMoment } from "@/lib/format-time";
import { Fragment, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowClockwise, ArrowsLeftRight, CalendarBlank, CaretDown, CaretRight, CaretUp, CheckCircle, Circle, CircleHalf, ClipboardText, Columns, DotsThree, List, MagnifyingGlass, Notebook, PencilSimpleLine, Plus, Rows, Sparkle, X, XCircle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { ListSkeleton } from "@/components/ui/list-states";
import { OnboardingHint } from "@/features/my-work/getting-started";
import { MonthCalendar, Swimlanes, type CalendarEvent, type Lane, type VizTone } from "@/components/ui/viz";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { Person } from "@/components/ui/list-rows";
import { OverflowMenu } from "@/components/ui/overflow-menu";
import { useCreateIntent } from "@/features/shell/use-create-intent";
import { blankWorkLocal, mergeWorkOutcomes, newWorkCommand, ownTask, readStatusDraft, statusDraftPrompt, parseWorkPayload, parseWorkSources, readProjectWork, restoreWorkLocal, runProjectWorkRequest, taskActions, workOperationNames, workPreviewCurrent, workStorageKey, workG0Ref, type ProjectWorkApi, type ProjectWorkView, type WithdrawnStatus, type WorkCheck, type WorkDraft, type WorkG0OpenItem, type WorkLocal, type WorkReceipt, type WorkCommand, type WorkOperation, type WorkOutcome, type WorkPayload, type WorkPending, type WorkPrepared, type WorkResult, type WorkScope, type WorkTask, type WorkSchedule, type WorkSource } from "@/lib/project-work";
import { planTaskStage, type Project, type ProjectList } from "@/lib/project-plan-view";
import { ProjectCoordination } from "./project-coordination";
import { WorkSourcePicker } from "./work-source-picker";
import { TaskChanges } from "./task-changes";
import { ExternalWaits } from "./external-waits";
import { ExportButton } from "@/features/exports/export-button";
import type { browserApi } from "@/lib/browser-api";
import { ObjectComments, type ActivityEvent } from "./discussion-thread";
import { projectWorkspaceHref } from "@/lib/project-workspace-navigation";
import { exportHref } from "@/features/exports/lib/export-download";
import { DisplayMenu, FilterChip, FilterMenu, SaveViewMenu, ViewMenu } from "./task-view/controls";
import { ToolbarMenu } from "./task-view/toolbar-menu";
import menuStyles from "./task-view/task-view.module.css";
import { defaultTaskView, emptyFilters, filterLabels, newViewId, readSavedViews, sameTaskView, savedViewsKey, suggestViewName, viewLimitReached, writeSavedViews, type FilterField, type SavedTaskView, type TaskDisplay, type TaskFilterKey, type TaskViewState } from "./task-view/model";
import { TaskStateIcon } from "./task-view/state-icon";
import { WithdrawReport } from "./weekly-report";
import { mayWithdraw } from "./lib/weekly-report";
import styles from "./project-work.module.css";

type Props = WorkScope & { onCloseEditor?: () => void; autoDraft?: boolean; view?: "all" | "tasks" | "plan" | "updates"; planSection?: "resources" | "commitments"; api: ProjectWorkApi; productRevision: number; onRefresh?: () => void | Promise<void>; readVersion?: number; onOpenRun?: (runId: string) => void; onAskPai?: (prompt?: string) => void };
// P253 step 2: people see 待开始 / 进行中 / 待验收 / 已完成 (and 受阻 from an open external wait).
const states: Record<WorkTask["state"], string> = { proposed: "待开始", assigned: "待开始", accepted: "待开始", in_progress: "进行中", submitted: "待验收", completed: "已完成", cancelled: "已取消" };
// The state a person sees: before start is one "待开始", an open blocking external wait shows as "受阻".
const viewState = (row: WorkTask) => row.blocked && !["submitted", "completed", "cancelled"].includes(row.state) ? "blocked" : ["proposed", "accepted"].includes(row.state) ? "assigned" : row.state;
const viewStates: Record<string, string> = { assigned: "待开始", blocked: "受阻", in_progress: "进行中", submitted: "待验收", completed: "已完成", cancelled: "已取消" };
const stateLabel = (row: WorkTask) => viewStates[viewState(row)];
const print = (v: unknown) => v == null || v === "" ? "未知" : String(v);
const json = (v: unknown) => JSON.stringify(v, null, 2);
const array = <T,>(raw: string | undefined, fallback: T[]): T[] => { try { const value = JSON.parse(raw ?? ""); return Array.isArray(value) ? value : fallback; } catch { return fallback; } };
const zone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
// Times are picked in the viewer's own clock and stored as an exact instant plus that zone.
const pad = (n: number) => String(n).padStart(2, "0");
function localDateTimeInput(d: Date) { return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`; }
function localNow() { return localDateTimeInput(new Date()); }
function localInstant(value: string | undefined) { return value && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?$/.test(value) ? new Date(value).toISOString() : value; }
// Dates read in words: "10月20日" this year, with the year otherwise; instants as "10/20 14:30".
// D799: every date and time on this page goes through the shared formatter (viewer's zone).
const dayLabel = (value: string | null | undefined, withYear = false) => value ? formatDay(value, { form: withYear ? "long" : "short", empty: value.slice(0, 10) }) : "";
const shortTime = (value: string) => formatMoment(value, { empty: value });
// P253: a task's due date is entered as a calendar day and stored as 18:00 that day, local time.
// D894: a task's due day is read and set in the task clock's zone (Asia/Shanghai, D443),
// never the browser's own; Shanghai keeps +08:00 all year.
const dueDayFormat = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit" });
const dueDay = (value?: string | null) => { if (!value) return ""; const at = new Date(value); return Number.isFinite(at.getTime()) ? dueDayFormat.format(at) : ""; };
// Whole seconds, as the server returns it, so the page's own inputs check matches exactly.
const dueInstant = (day?: string) => day && /^\d{4}-\d{2}-\d{2}$/.test(day) ? new Date(`${day}T18:00:00+08:00`).toISOString().replace(/\.\d{3}Z$/, "Z") : null;
// P258 / D858: a task's place in the plan, edited in working hours and stored in minutes.
const hours = (minutes?: number) => minutes == null ? "" : String(minutes / 60);
const scheduleDraft = (value?: WorkSchedule | null): WorkDraft => ({ schDeps: json(value?.depends_on ?? []), schMin: hours(value?.duration_min_minutes), schMax: hours(value?.duration_max_minutes), schBasis: value?.estimate_source ?? "", schNotBefore: dueDay(value?.not_before), schStage: value?.stage_key ?? "", schDiscipline: value?.discipline ?? "", schRole: value?.role ?? "" });
function draftSchedule(d: WorkDraft): WorkSchedule | null {
  const minutes = (text?: string) => text && text.trim() !== "" && Number.isFinite(Number(text)) ? Math.round(Number(text) * 60) : undefined;
  const day = d.schNotBefore && /^\d{4}-\d{2}-\d{2}$/.test(d.schNotBefore) ? new Date(`${d.schNotBefore}T09:00:00`).toISOString().replace(/\.\d{3}Z$/, "Z") : undefined;
  const value: WorkSchedule = { discipline: d.schDiscipline?.trim() || undefined, depends_on: array<string>(d.schDeps, []), duration_min_minutes: minutes(d.schMin), duration_max_minutes: minutes(d.schMax), estimate_source: d.schBasis?.trim() || undefined, not_before: day, stage_key: d.schStage || undefined, role: d.schRole || undefined };
  if (!value.depends_on?.length) delete value.depends_on;
  for (const key of Object.keys(value) as (keyof WorkSchedule)[]) if (value[key] === undefined) delete value[key];
  return Object.keys(value).length ? value : null;
}
const sameSchedule = (left: WorkSchedule | null | undefined, right: WorkSchedule | null | undefined) => { const norm = (v?: WorkSchedule | null) => JSON.stringify(Object.fromEntries(Object.entries(v ?? {}).sort(([a], [b]) => a.localeCompare(b)))); return norm(left) === norm(right); };
// D879: the server's overdue rule (`effective_due.OVERDUE_STATES`): a task assigned, accepted or
// in progress whose own due instant has passed. A proposed or handed-in task, a plan item and a
// G0 arranged day are not overdue, as on 我的工作 and for 小Pai.
const OVERDUE_STATES = ["assigned", "accepted", "in_progress"];
const overdue = (value: string | null | undefined, state: string) => { if (!value || !OVERDUE_STATES.includes(state) || !value.includes("T")) return false; const at = Date.parse(value); return Number.isFinite(at) && at < Date.now(); };
const resultWords: Record<string, string> = { present: "已提供", partial: "部分提供", missing: "尚缺" };
const checkWords: Record<string, string> = { accepted: "验收通过", rejected: "不满足", unknown: "待核实" };
type SidePanel = "changes" | "updates";
const panelTitles: Record<SidePanel, string> = { changes: "改派与合并", updates: "周报记录" };
const timeLabel = (value: string) => formatMoment(value, { form: "long", empty: value });
// After a return the earlier submission is the starting point, so only the gaps need filling.
function draftFor(task?: WorkTask, operation?: WorkOperation): WorkDraft {
  const inheritSources = operation !== "work.task.assign" && operation !== "work.task.review" && operation !== "work.status_update.create";
  return { ...scheduleDraft(task?.schedule), mergeFrom:"[]", splitInto:"[]", action:"edit", dueDate: dueDay(task?.due_at), title: task?.title ?? "", goal: task?.goal ?? "", outcomes: json(task?.outcomes ?? [{ key: "outcome-1", text: "", required: true }]), sources: json(inheritSources ? (task?.sources ?? []) : []), reason: "", assignee: task?.assignee_id ?? "", recipient: task?.recipient_id && task.recipient_id !== task.assignee_id ? task.recipient_id : "", outcomeKeys: json(task?.outcomes.map(row => row.key) ?? []), promisedAt: "", timezone: zone(), actualAt: localNow(), replaces: "", decision: "", results: json(task?.outcomes.map(row => { const earlier = task.submission?.results.find(value => value.key === row.key); return earlier ? { key: row.key, text: earlier.text, status: earlier.status, sources: earlier.sources ?? [] } : { key: row.key, text: "", status: "present", sources: [] }; }) ?? []), checks: json(task?.outcomes.map(row => ({ key: row.key, decision: "accepted", reason: "" })) ?? []), factSummary: "", nextSteps: "", taskRefs: "[]", planTask: "", g0OpenItem: task?.g0_open_item ? json(task.g0_open_item) : "" };
}
function draftPayload(local: WorkLocal, task: WorkTask | undefined, scope: WorkScope): WorkPayload {
  const d = local.draft, g0 = d.g0OpenItem ? JSON.parse(d.g0OpenItem) : null;
  const fallbackReason = local.operation === "work.task.assign"
    ? "项目负责人分派任务"
    : local.operation === "work.task.review" && d.decision === "returned"
      ? ""
      : "页面办理";
  const base = { project_id: scope.projectId, sources: parseWorkSources(d.sources ?? "[]", false), reason: (d.reason ?? "").trim() || fallbackReason }, target = task ? { id: task.id, revision: task.revision } : null;
  let payload: Record<string, unknown>;
  switch (local.operation) {
    case "work.task.create": payload = { ...base, title: d.title, goal: d.goal, outcomes: JSON.parse(d.outcomes ?? "[]"), plan_task: d.planTask ? JSON.parse(d.planTask) : null, ...(d.npiTemplate ? { npi_template: JSON.parse(d.npiTemplate) } : {}), g0_open_item: g0, ...(dueInstant(d.dueDate) ? { due_at: dueInstant(d.dueDate) } : {}), ...(draftSchedule(d) ? { schedule: draftSchedule(d) } : {}) }; break;
    case "work.task.revise": payload = {...base, task:target, action:d.action ?? "edit", ...(d.action === "merge" ? {merge_from:JSON.parse(d.mergeFrom ?? "[]"),...(array<unknown>(d.outcomeLinks,[]).length?{outcome_links:JSON.parse(d.outcomeLinks!)}:{})} : {}), ...(d.action === "split" ? {split_into:JSON.parse(d.splitInto ?? "[]")} : {}), ...(["cancel","split","replace_sources"].includes(d.action ?? "edit") ? {} : {title:d.title,goal:d.goal,outcomes:JSON.parse(d.outcomes ?? "[]")}), ...((d.action ?? "edit") === "edit" && dueInstant(d.dueDate) && d.dueDate !== dueDay(task?.due_at) ? { due_at: dueInstant(d.dueDate) } : {}), ...((d.action ?? "edit") === "edit" && draftSchedule(d) && !sameSchedule(draftSchedule(d), task?.schedule) ? { schedule: draftSchedule(d) } : {})}; break;
    case "work.task.assign": payload = { ...base, task: target, assignee_id: d.assignee, recipient_id: d.recipient || d.assignee, ...(dueInstant(d.dueDate) && d.dueDate !== dueDay(task?.due_at) ? { due_at: dueInstant(d.dueDate) } : {}) }; break;
    case "work.task.accept": payload = { ...base, task: target }; break;
    case "work.task.start": payload = { ...base, task: target, actual_at: localInstant(d.actualAt), original_timezone: d.timezone, calendar_id: null }; break;
    // A provided or partial result without its own sources cites the materials chosen above; only the
    // advanced field can narrow it. Nobody should have to hand-write source JSON to submit work.
    case "work.task.submit": payload = { ...base, task: target, actual_at: localInstant(d.actualAt), original_timezone: d.timezone, calendar_id: null,
      results: (JSON.parse(d.results ?? "[]") as WorkResult[]).map(row => row.status !== "missing" && !row.sources?.length ? { ...row, sources: base.sources } : row) }; break;
    case "work.task.review": payload = { ...base, task: target, decision: d.decision, actual_at: localInstant(d.actualAt), original_timezone: d.timezone, calendar_id: null, checks: (JSON.parse(d.checks ?? "[]") as WorkCheck[]).map(row => ({ ...row, reason: row.reason.trim() || "页面办理" })) }; break;
    case "work.status_update.create": payload = { ...base, fact_summary: d.factSummary, next_steps: d.nextSteps, task_refs: JSON.parse(d.taskRefs ?? "[]") }; break;
  }
  return parseWorkPayload(payload, local.operation, scope, task);
}

export function ProjectWork(props: Props) { return <ScopedProjectWork key={JSON.stringify([props.principalId, props.categoryId, props.productId, props.projectId])} {...props}/>; }

function ScopedProjectWork({ api, categoryId, productId, projectId, principalId, productRevision, onRefresh, onCloseEditor, autoDraft = false, readVersion = 0, view = "all", planSection, onOpenRun, onAskPai }: Props) {
  const scope = { categoryId, productId, projectId, principalId }, storageKey = workStorageKey(scope) + (view === "updates" ? ":status-update" : "");
  const [editorOpen, setEditorOpen] = useState(view === "updates");
  // A notification may open one task with its comments (`?task=`), within this project only.
  const [foldedStages, setFoldedStages] = useState<Record<string, boolean>>({});
  const [showEmptyStages, setShowEmptyStages] = useState(false);
  const [inspectedId, setInspectedId] = useState<string | null>(() => typeof window === "undefined" || view !== "tasks" ? null : new URLSearchParams(window.location.search).get("task"));
  const inspectTask = useCallback((id: string | null) => {
    setInspectedId(id);
    if (view !== "tasks" || typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    if (id) params.set("task", id); else params.delete("task");
    const next = `?${params.toString()}`;
    if (next !== window.location.search) window.history.replaceState(null, "", next);
  }, [view]);
  useEffect(() => {
    if (view !== "tasks" || typeof window === "undefined") return;
    const sync = () => setInspectedId(new URLSearchParams(window.location.search).get("task"));
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, [view]);
  const [query, setQuery] = useState("");
  // Secondary project records (reassignment, risks, fulfillment, weekly updates) open from 更多 in their own sheet.
  const [panel, setPanel] = useState<SidePanel | null>(null);
  // A save made in this visit shows one line under the toolbar that fades; the receipt itself stays recorded.
  const [flash, setFlash] = useState("");
  const [layout, setLayout] = useState<"list" | "board" | "calendar" | "timeline">("list");
  const [timelineBy, setTimelineBy] = useState<"stage" | "discipline" | "assignee">("stage");
  // Filters and display options; a saved view is a named copy of both, kept per person and project in this browser.
  const [taskView, setTaskView] = useState<TaskViewState>(defaultTaskView);
  const { phase: phaseFilter, source: sourceFilter, owner: ownerFilter, state: stateFilter } = taskView.filters;
  const [activeViewId, setActiveViewId] = useState("");
  const [savedViews, setSavedViews] = useState<{ views: SavedTaskView[]; ok: boolean } | null>(null);
  const viewsKey = savedViewsKey({ principalId, categoryId, projectId }), allViewsTab = useRef<HTMLButtonElement>(null);
  const [planRead, setPlanRead] = useState<{ api: ProjectWorkApi; version: number; attempt: number; project: Project | null; error: string } | null>(null);
  const [local, setLocal] = useState<WorkLocal>(() => ({ ...blankWorkLocal(scope), draft: draftFor() }));
  const localRef = useRef(local), epoch = useRef(0), alive = useRef(false), lock = useRef(false);
  // U14 (D808): an executor chosen while creating the task. Creating and assigning stay two
  // named commands; this only carries the choice across so the person is not sent to find the
  // new task and pick 分派 again.
  const assignNext = useRef<{ commandId: string; assignee: string; recipient: string } | null>(null);
  const [hydrated, setHydrated] = useState(false), [storageOk, setStorageOk] = useState(false), [busy, setBusy] = useState(false), [denied, setDenied] = useState(false);
  const [attempt, setAttempt] = useState(0), [notice, setNotice] = useState(""), [error, setError] = useState(""), [prepared, setPrepared] = useState<WorkPrepared | null>(null);
  const [reading, setReading] = useState<{ api: ProjectWorkApi; attempt: number; version: number; data: ProjectWorkView | null; error: string } | null>(null);
  const refreshAll = () => { setAttempt(value => value + 1); void onRefresh?.(); };
  const plan = planRead?.api === api && planRead.version === readVersion && planRead.attempt === attempt ? planRead : null;
  const data = reading?.api === api && reading.attempt === attempt && reading.version === readVersion ? reading.data : null;
  const [linkedItem] = useState(() => typeof window === "undefined" ? null : new URLSearchParams(window.location.search).get("openItem"));
  const hasLinkedItem = !!linkedItem && !!data?.g0_open_items?.some(item => item.id === linkedItem);
  useEffect(() => {
    if (!hasLinkedItem) return;
    const card = document.getElementById("openItem-" + linkedItem);
    const details = card?.closest("details");
    if (details) details.open = true;
    card?.focus();
  }, [hasLinkedItem, linkedItem]);
  const readError = reading?.api === api && reading.attempt === attempt && reading.version === readVersion ? reading.error : "";
  const task = data?.tasks.find(row => row.id === local.taskId), currentMember = data?.members.find(row => row.id === principalId), canWrite = currentMember?.can_write === true;
  const editable = hydrated && storageOk && !!data && !denied && !busy && !local.pending && !prepared && canWrite;
  let draftG0: unknown = null; try { draftG0 = local.draft.g0OpenItem ? JSON.parse(local.draft.g0OpenItem) : null; } catch { draftG0 = null; }
  // P258: G0 risks are followed up in the project issue list; only G0 待办 stay here.
  const g0Tasks = data?.g0_open_items?.filter(item => item.kind === "task") ?? [];
  const currentG0 = workG0Ref(draftG0) ? data?.g0_open_items?.find(item => item.id === draftG0.id && item.decision_id === draftG0.decision_id) : undefined;
  const existingG0Task = currentG0 ? currentG0.task ?? data?.tasks.find(item => item.g0_open_item?.id === currentG0.id && item.g0_open_item.decision_id === currentG0.decision_id) : null;
  const createG0Ready = !local.draft.g0OpenItem || (!!currentG0 && !existingG0Task);
  const mayAct = local.operation === "work.task.create" ? canWrite && createG0Ready : local.operation === "work.status_update.create" ? canWrite && (data?.can_publish_status ?? principalId === data?.project.owner_id) : !!task && taskActions(task, principalId, data?.project.owner_id ?? "").includes(local.operation);

  function persist(next: WorkLocal) { localStorage.setItem(storageKey, JSON.stringify(next)); localRef.current = next; setLocal(next); setStorageOk(true); }
  function saveEvent(next: WorkLocal) { try { persist(next); return true; } catch { setStorageOk(false); setNotice("草稿没能保存在本机，已暂停提交。请检查浏览器存储后重试。"); return false; } }
  const [drafting, setDrafting] = useState(false), [draftAsk, setDraftAsk] = useState(false), [draftNote, setDraftNote] = useState("");
  // D812 (P239): fill the weekly update from recorded facts. Nothing is saved; the owner edits and confirms as before.
  async function draftStatus(replace: boolean) {
    const current = localRef.current.draft;
    if (!replace && ((current.factSummary ?? "").trim() || (current.nextSteps ?? "").trim())) { setDraftAsk(true); return; }
    setDraftAsk(false); setDrafting(true); setError("");
    try {
      const value = await readStatusDraft(api, scope);
      if (!alive.current || localRef.current.operation !== "work.status_update.create") return;
      // Reference each named task at the revision this page holds, so the confirmation reads the same version.
      const held = new Map((data?.tasks ?? []).map(row => [row.id, row.revision]));
      const refs = value.task_refs.filter(ref => held.has(ref.id)).map(ref => ({ id: ref.id, revision: held.get(ref.id)! }));
      const draft = localRef.current.draft, keepSources = (() => { try { return (JSON.parse(draft.sources ?? "[]") as unknown[]).length > 0; } catch { return false; } })();
      saveEvent({ ...localRef.current, receipt: null, completed: null, draft: { ...draft, factSummary: value.fact_summary, nextSteps: value.next_steps, taskRefs: JSON.stringify(refs), ...(keepSources || !value.sources.length ? {} : { sources: JSON.stringify(value.sources) }) } });
      setDraftNote(`已按${formatDay(value.since)}以来登记的事实起草，引用 ${refs.length} 项任务。${value.basis}`);
    } catch (failure) { if (alive.current) setError(failure instanceof Error ? failure.message : "没能按当前事实起草，请稍后再试或手写。"); }
    finally { if (alive.current) setDrafting(false); }
  }
  // P252: opened from “本周项目周报”, fill the empty editor from recorded facts once; a kept draft is left alone.
  const autoDrafted = useRef(false);
  useEffect(() => {
    if (!autoDraft || autoDrafted.current || !editable || local.operation !== "work.status_update.create") return;
    autoDrafted.current = true;
    if ((local.draft.factSummary ?? "").trim() || (local.draft.nextSteps ?? "").trim()) return;
    void draftStatus(false);
    // Runs once (guarded by the ref); draftStatus reads its inputs from refs at call time.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoDraft, editable, local.operation, local.draft.factSummary, local.draft.nextSteps]);
  function change(field: string, value: string) { saveEvent({ ...localRef.current, receipt: null, completed: null, draft: { ...localRef.current.draft, [field]: value, ...(field === "action" && ["replace_sources", "cancel"].includes(value) ? { sources: "[]" } : {}) } }); }
  const clearPrivate = useCallback((message: string) => { let removed = true; try { localStorage.removeItem(storageKey); } catch { removed = false; } const empty = { ...blankWorkLocal({ categoryId, productId, projectId, principalId }), draft: draftFor() }; localRef.current = empty; setLocal(empty); setPrepared(null); setDenied(true); setNotice(removed ? "你已无权访问这个项目，本机草稿已清除。" : "你已无权访问这个项目，本机草稿已隐藏。"); setError(message); }, [storageKey, categoryId, productId, projectId, principalId]);
  useEffect(() => {
    const generation = ++epoch.current; alive.current = true; lock.current = false;
    void Promise.resolve().then(() => { if (!alive.current || generation !== epoch.current) return; try { const raw = localStorage.getItem(storageKey), saved = raw ? restoreWorkLocal(JSON.parse(raw), { categoryId, productId, projectId, principalId }) : null; const value = saved ?? { ...blankWorkLocal({ categoryId, productId, projectId, principalId }), draft: draftFor(), ...(view === "updates" ? { operation: "work.status_update.create" as const } : {}) }; localRef.current = value; setLocal(value); setStorageOk(true); setHydrated(true); setBusy(false); setPrepared(null); if (saved?.pending) setNotice("已恢复上次未完成的提交，请确认后再提交。"); } catch { setStorageOk(false); setHydrated(true); setNotice("没能读取本机草稿，已暂停提交。"); } });
    return () => { alive.current = false; epoch.current = generation + 1; lock.current = false; };
  }, [api, storageKey, categoryId, productId, projectId, principalId, view]);
  useEffect(() => { let active = true; void readProjectWork(api, { categoryId, productId, projectId, principalId }).then(value => { if (active) { setReading({ api, attempt, version: readVersion, data: value, error: "" }); setDenied(false); } }).catch(failure => { if (active) { setReading({ api, attempt, version: readVersion, data: null, error: (failure as Error).message }); if ([401, 403].includes((failure as Error & { status?: number }).status ?? 0)) clearPrivate((failure as Error).message); } }); return () => { active = false; }; }, [api, categoryId, productId, projectId, principalId, attempt, readVersion, clearPrivate]);

  useEffect(() => {
    let active = true;
    void api<ProjectList>(`v1/categories/${categoryId}/products/${productId}/projects/${projectId}`).then(value => {
      if (value.items.length !== 1 || value.items[0].id !== projectId) throw new Error("计划任务没能完整读取。");
      if (active) setPlanRead({ api, version: readVersion, attempt, project: value.items[0], error: "" });
    }).catch(failure => { if (active) setPlanRead({ api, version: readVersion, attempt, project: null, error: (failure as Error).message }); });
    return () => { active = false; };
  }, [api, categoryId, productId, projectId, readVersion, attempt]);
  // Saved views load after mount (the server has no browser storage); a failed read leaves only “全部任务”.
  useEffect(() => { let active = true; void Promise.resolve().then(() => { if (active) setSavedViews(readSavedViews(viewsKey)); }); return () => { active = false; }; }, [viewsKey]);

  // D895: a save that lands after the page moved on (remounted, new scope read) must not
  // leave its execute step behind as “还不确定是否已保存”. Only that same command is cleared.
  function settleElsewhere(receipt: WorkReceipt, command: WorkCommand) {
    const settled = (value: WorkLocal | null): WorkLocal | null => value?.pending?.stage === "execute" && value.pending.command.command_id === command.command_id ? { ...value, pending: null, receipt, completed: command } : null;
    try {
      const mine = alive.current ? settled(localRef.current) : null;
      if (mine) { persist(mine); return; }
      const raw = localStorage.getItem(storageKey), stored = raw ? settled(JSON.parse(raw) as WorkLocal) : null;
      if (stored) localStorage.setItem(storageKey, JSON.stringify(stored));
    } catch { /* the explicit retry still replays the same idempotent command */ }
  }
  async function run(pending: WorkPending, autoConfirm = false) {
    if (lock.current || !alive.current || !storageOk || denied) return;
    lock.current = true; setBusy(true); setError(""); const generation = epoch.current, active = () => alive.current && generation === epoch.current;
    let follow: { taskId: string; assignee: string; recipient: string } | null = null;
    try {
      const result = await runProjectWorkRequest(api, pending, scope, step => { if (!active()) return; persist({ ...localRef.current, pending: step, receipt: null, completed: null }); }, active, autoConfirm, (receipt, command) => { if (!active()) settleElsewhere(receipt, command); });
      if (!active() || !result) return;
      if (result.stage === "preview") { setPrepared(result.prepared); setNotice("请确认后保存。"); }
      else { persist({ ...localRef.current, pending: null, receipt: result.receipt, completed: result.command }); setPrepared(null); setNotice(`已完成：${workOperationNames[result.receipt.operation]}`); setFlash(`${result.receipt.operation}:${result.receipt.id}`);
        if (view === "tasks" || view === "updates") setEditorOpen(false);
        const chosen = assignNext.current; assignNext.current = null;
        if (chosen && chosen.commandId === result.command.command_id && result.receipt.operation === "work.task.create") follow = { taskId: result.receipt.subject_id, assignee: chosen.assignee, recipient: chosen.recipient };
        setAttempt(value => value + 1); try { await onRefresh?.(); } catch { if (active()) setNotice("已保存，列表稍后刷新，请勿重复提交。"); } }
    } catch (failure) {
      if (active()) {
        const e = failure as Error & { status?: number };
        const isSourceOrRuleError = e.status === 403 && /来源|原件|证据|引用|角色|任务|私有/.test(e.message);
        if (e.status === 401 || (e.status === 403 && !isSourceOrRuleError)) {
          clearPrivate(e.message);
        } else {
          if (pending.stage !== "execute" && localRef.current.pending?.stage !== "execute") {
            saveEvent({ ...localRef.current, pending: null });
          }
          setError(e.message);
          setNotice(pending.stage === "execute" || localRef.current.pending?.stage === "execute" ? "还不确定是否保存成功，请重试这次提交。" : "未能保存，已保留填写内容，请检查提示后重试。");
        }
      }
    }
    finally { if (active()) { lock.current = false; setBusy(false); } }
    if (follow && active()) await assignCreated(follow, active);
  }
  /** Prepare 分派 for the task just created; completes in one step cleanly. */
  async function assignCreated(follow: { taskId: string; assignee: string; recipient: string }, active: () => boolean) {
    try {
      const fresh = await readProjectWork(api, { categoryId, productId, projectId, principalId });
      if (!active()) return;
      const created = fresh.tasks.find(row => row.id === follow.taskId);
      if (!created) throw new Error("刚创建的任务还没有读回");
      const nextLocal: WorkLocal = { ...localRef.current, operation: "work.task.assign", taskId: created.id, draft: { ...draftFor(created, "work.task.assign"), assignee: follow.assignee, recipient: follow.recipient, reason: "创建任务时一并分派" }, receipt: null, completed: null };
      const command = newWorkCommand(scope, fresh.product_revision ?? productRevision, "work.task.assign", draftPayload(nextLocal, created, scope), created);
      const pending: WorkPending = { stage: "inputs", command };
      if (saveEvent({ ...nextLocal, pending })) await run(pending, true);
    } catch (failure) { if (active()) setNotice(`任务已创建，分派还没有准备好：${(failure as Error).message}。可以在这条任务上选“分派”继续。`); }
  }
  function quickAct(operation: "work.task.start" | "work.task.accept", selected: WorkTask) {
    if (!editable || !taskActions(selected, principalId, data?.project.owner_id ?? "").includes(operation)) return;
    try {
      const quickDraft = draftFor(selected);
      if (operation === "work.task.start") {
        quickDraft.actualAt = localNow();
        quickDraft.timezone = zone();
        quickDraft.reason = "本人开始任务";
      } else {
        quickDraft.reason = "本人接受任务";
      }
      const nextLocal: WorkLocal = { ...localRef.current, operation, taskId: selected.id, draft: quickDraft, receipt: null, completed: null };
      const command = newWorkCommand(scope, data?.product_revision ?? productRevision, operation, draftPayload(nextLocal, selected, scope), selected);
      const pending: WorkPending = { stage: "inputs", command };
      if (saveEvent({ ...nextLocal, pending })) void run(pending, true);
    } catch (failure) {
      setError((failure as Error).message);
    }
  }
  function start() {
    if (!editable || !mayAct) return;
    if (local.operation === "work.task.review" && !["accepted", "returned"].includes(local.draft.decision ?? "")) { setError("请先选择本次决定：验收通过或退回修改。"); return; }
    if (local.operation === "work.task.review" && local.draft.decision === "returned" && !(local.draft.reason ?? "").trim()) { setError("退回修改须填写具体退回理由。"); return; }
    try {
      const payload = draftPayload(local, task, scope);
      const command = newWorkCommand(scope, data?.product_revision ?? productRevision, local.operation, payload, task), pending: WorkPending = { stage: "inputs", command };
      assignNext.current = local.operation === "work.task.create" && local.draft.assignee ? { commandId: command.command_id, assignee: local.draft.assignee, recipient: local.draft.recipient || local.draft.assignee } : null;
      const needsExplicitPreview = local.operation === "work.task.revise" && ["cancel", "split", "merge", "replace_sources"].includes(local.draft.action ?? "");
      if (saveEvent({ ...localRef.current, pending, receipt: null, completed: null })) void run(pending, !needsExplicitPreview);
    } catch (failure) { setError((failure as Error).message); }
  }
  function confirm() { if (!prepared || busy || !workPreviewCurrent(prepared)) { setError("确认已过期，请重新确认。"); return; } const pending: WorkPending = { stage: "execute", command: prepared.command };
 if (saveEvent({ ...localRef.current, pending, receipt: null, completed: null })) { setPrepared(null); void run(pending); } }
  function select(operation: WorkOperation, selected?: WorkTask) { if (busy || local.pending || prepared || !storageOk) return; setEditorOpen(true);
    const selectedDraft = draftFor(selected, operation);
    saveEvent({ ...localRef.current, operation, taskId: selected?.id ?? "", draft: selectedDraft, receipt: null, completed: null }); setError(""); requestAnimationFrame(()=>document.querySelector<HTMLElement>('[aria-label="任务办理表单"]')?.scrollIntoView({block:"start",behavior:"smooth"})); }
  function continueG0(item: WorkG0OpenItem) {
    if (!editable || item.task || data?.tasks.some(row => row.g0_open_item?.id === item.id && row.g0_open_item.decision_id === item.decision_id)) return;
    setEditorOpen(true);
    const draft = { ...draftFor(), title: item.title, goal: item.note || item.title, g0OpenItem: json({ id: item.id, decision_id: item.decision_id }) };
    saveEvent({ ...localRef.current, operation: "work.task.create", taskId: "", draft, receipt: null, completed: null }); setError("");
  }
  function chooseG0Task(item: WorkG0OpenItem) {
    const selected = data?.tasks.find(row => row.id === item.task?.id || (row.g0_open_item?.id === item.id && row.g0_open_item.decision_id === item.decision_id));
    if (selected) select(taskActions(selected, principalId, data?.project.owner_id ?? "")[0] ?? "work.task.assign", selected);
  }
  // ⌘K 的“新建任务”只打开这里同一个新建表单；保存仍由本人在表单中操作。办理中或无写入资格时丢弃该意图。
  useCreateIntent("task", view !== "tasks" ? "pending" : editable ? "ready" : !hydrated || (!data && !readError && !denied) ? "pending" : "unavailable", () => select("work.task.create"));
  const members = data?.members ?? [], name = (identity: string | null) => identity ? members.find(row => row.id === identity)?.name ?? identity : "尚未指定";
  // P245: 人工分派不按角色硬阻断；只标出建议角色并禁止分派给未加入团队的人。
  const assignRole = task ? data?.task_roles?.[task.id] : undefined;
  const assignees = members.filter(v => v.can_write).map(v => ({
    ...v,
    blocked: v.team_roles === null ? "未加入团队" : "",
    roleHint: !assignRole || !v.team_roles ? "" : v.team_roles.includes(assignRole.key) ? `担任${assignRole.name}` : "",
  })).sort((a, b) => Number(!!a.blocked) - Number(!!b.blocked) || Number(!!b.roleHint) - Number(!!a.roleHint));
  // 计划任务和立项固定事项自带来源，分派时不用再登记依据。
  const assignHasBasis = local.operation === "work.task.assign" && !!task && (!!task.checked_plan_source || !!task.g0_open_item);
  const d = local.draft, itemOutcomes = array<WorkOutcome>(d.outcomes, []), resultRows = array<WorkResult>(d.results, []), checkRows = array<WorkCheck>(d.checks, []), taskRefs = array<{ id: string; revision: number }>(d.taskRefs, []);
  const updateResult = (index: number, changes: Partial<WorkResult>) => change("results", json(resultRows.map((row, i) => i === index ? { ...row, ...changes } : row)));
  const updateCheck = (index: number, changes: Partial<WorkCheck>) => change("checks", json(checkRows.map((row, i) => i === index ? { ...row, ...changes } : row)));

  function selectMergeTask(identity:string, selected:boolean) {
    if (!task || !data || !editable) return;
    const personTask=data.tasks.find(row=>row.id===identity);
    if (!personTask) return;
    const refs=array<{id:string;revision:number}>(d.mergeFrom,[]).filter(ref=>ref.id!==identity);
    if(selected) refs.push({id:personTask.id,revision:personTask.revision});
    const chosen=[task,...data.tasks.filter(row=>refs.some(ref=>ref.id===row.id))];
    const merged=mergeWorkOutcomes(chosen);
    const sources=new Map<string,WorkSource>();
    for(const row of chosen) for(const ref of row.sources) sources.set(json(ref),ref);
    saveEvent({...localRef.current,draft:{...localRef.current.draft,mergeFrom:json(refs),
      outcomes:json(merged.outcomes),outcomeLinks:json(merged.links),sources:json([...sources.values()])},receipt:null,completed:null});
  }

  const matches = (title: string) => title.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());
  const taskSource = (row: WorkTask) => row.npi_template ? "npi" : row.plan_task ? "plan" : row.g0_open_item ? "g0" : "extra";
  const sourceNames: Record<string, string> = { npi: "NPI 任务", plan: "计划任务", g0: "立项评审待办", extra: "额外任务" };
  const sourceLabel = (row: WorkTask) => sourceNames[taskSource(row)];
  const currentPlanTasks = plan?.project?.tasks ?? [];
  const linkedPlan = (row: WorkTask) => currentPlanTasks.find(planned => row.plan_task && (planned.lineage_ids ?? [planned.id]).includes(row.plan_task.id));
  const linkedPlanStages = (row: WorkTask) => {
    const inspected = new Set<string>();
    const remaining = [row];
    const keys = new Set<string>();
    while (remaining.length) {
      const item = remaining.pop()!;
      if (inspected.has(item.id)) continue;
      inspected.add(item.id);
      // PJ6: the task's own stage. `stage_keys` also lists every later stage that depends on it.
      const linked = linkedPlan(item);
      if (linked && planTaskStage(linked.forecast)) keys.add(planTaskStage(linked.forecast));
      for (const ref of item.merged_from ?? []) {
        const source = data?.tasks.find(task => task.id === ref.id);
        if (source) remaining.push(source);
      }
    }
    return [...keys];
  };
  const matchesStage = (keys: string[]) => !phaseFilter || keys.includes(phaseFilter);
  const visibleTasks = (data?.tasks ?? []).filter(row => matchesStage([row.npi_template?.phase_id ?? "", ...linkedPlanStages(row)]) && matches(row.title) && (!ownerFilter || (ownerFilter === "unassigned" ? !row.assignee_id : row.assignee_id === ownerFilter)) && (!stateFilter || viewState(row) === (["proposed", "accepted"].includes(stateFilter) ? "assigned" : stateFilter)) && (!sourceFilter || taskSource(row) === sourceFilter));
  const planTasks = currentPlanTasks.filter(row => matchesStage([planTaskStage(row.forecast)]) && !data?.tasks.some(task => task.plan_task && (row.lineage_ids ?? [row.id]).includes(task.plan_task.id)) && matches(row.forecast.title) && (!ownerFilter || ownerFilter === "unassigned") && (!stateFilter || stateFilter === "assigned") && (!sourceFilter || "plan" === sourceFilter));
  const taskDates = (row: WorkTask) => {
    const g0 = data?.g0_open_items?.find(item => item.id === row.g0_open_item?.id);
    // P253: the task's own due date.
    return row.due_at ? {value:row.due_at,kind:"截止"} : g0?.due_date ? {value:g0.due_date,kind:"安排"} : null;
  };
  // The confirmation states the facts being signed in words; the raw payload stays one click away.
  const previewFacts = (payload: Record<string, unknown>): [string, string][] => {
    const rows: [string, string][] = [];
    if (typeof payload.assignee_id === "string") rows.push(["执行人", name(payload.assignee_id)]);
    if (typeof payload.recipient_id === "string") rows.push(["验收人", payload.recipient_id === payload.assignee_id ? "不需要验收" : name(payload.recipient_id)]);
    if (typeof payload.actual_at === "string") rows.push(["实际发生时间", timeLabel(payload.actual_at)]);
    if (typeof payload.decision === "string") rows.push(["本次决定", payload.decision === "accepted" ? "验收通过" : "退回修改"]);
    // What is actually being handed over or judged, per outcome, by its name.
    const outcome = (key: unknown) => task?.outcomes.find(value => value.key === key)?.text || String(key);
    if (Array.isArray(payload.results)) for (const value of payload.results as { key: string; text: string; status: string }[]) rows.push([`成果：${outcome(value.key)}`, `${({ present: "已提供", partial: "部分提供", missing: "尚缺" } as Record<string, string>)[value.status] ?? value.status} · ${value.text}`]);
    if (Array.isArray(payload.checks)) for (const value of payload.checks as { key: string; decision: string; reason: string }[]) rows.push([`核对：${outcome(value.key)}`, `${({ accepted: "满足并接收", rejected: "不满足", unknown: "待核实" } as Record<string, string>)[value.decision] ?? value.decision}${value.reason ? ` · ${value.reason}` : ""}`]);
    if (Array.isArray(payload.sources)) rows.push(["引用资料", `${payload.sources.length} 处`]);
    if (typeof payload.reason === "string" && payload.reason) rows.push(["说明", payload.reason]);
    return rows;
  };
  const phases = new Map<string, string>(
    (data?.tasks ?? []).flatMap(row => row.npi_template ? [[row.npi_template.phase_id, row.npi_template.phase_name]] : []),
  );
  for (const stage of plan?.project?.governance?.stages ?? []) phases.set(stage.key, stage.name);
  const currentStage = plan?.project?.governance?.current_stage;
  // NPI framework order: the adopted stage template first, then template phases by their framework code.
  const frameworkStages = (plan?.project?.governance?.stages ?? []).map(stage => stage.key);
  const templatePhases = [...new Map((data?.tasks ?? []).flatMap(row => row.npi_template ? [[row.npi_template.phase_id, row.npi_template.phase_code] as const] : [])).entries()]
    .sort(([, a], [, b]) => a.localeCompare(b, "zh-CN", { numeric: true })).map(([key]) => key);
  const phaseOrder = [...new Set([...frameworkStages, ...templatePhases, ...phases.keys()])];
  const planTaskStageNames = (keys?: string[]) => keys?.map(key => phases.get(key) ?? key).join("、") || "—";
  function continuePlan(row: Project["tasks"][number]) {
    const revision = plan?.project?.plan?.revision;
    if (!editable || !revision || local.pending || prepared) return;
    const goal = row.forecast.deliverable ?? row.forecast.title;
    const outcomes = (row.forecast.outcome_keys?.length ? row.forecast.outcome_keys : ["deliverable"])
      .map(key => ({key, text: goal, required: true}));
    setEditorOpen(true);
    saveEvent({...localRef.current, operation: "work.task.create", taskId: "", draft: {
      ...draftFor(), title: row.forecast.title, goal, outcomes: json(outcomes),
      planTask: json({id: row.id, revision}),
      // P258 / D858: a plan task is assigned in one step, carrying the plan's finish as its due date.
      dueDate: dueDay(row.forecast.latest_finish), assignee: row.forecast.resolved_assignee_id ?? "",
    }, receipt: null, completed: null});
    setError("");
  }
  const lanes = [{ key: "pending", label: "待开始", states: ["proposed", "assigned", "accepted"] }, { key: "active", label: "进行中", states: ["in_progress"] }, { key: "review", label: "待验收", states: ["submitted"] }, { key: "done", label: "已完成与取消", states: ["completed", "cancelled"] }];
  const showEditor = editorOpen;
  const inspected = data?.tasks.find(row => row.id === inspectedId);
  const phaseText = (row: WorkTask) => { const text = row.npi_template?.phase_name ?? planTaskStageNames(linkedPlanStages(row)); return text === "—" ? "" : text; };
  const taskTitle = (identity: string) => data?.tasks.find(task => task.id === identity)?.title ?? "另一项任务";
  const openTask = (identity: string) => <Button key={identity} variant="link" size="sm" className={styles.inlineLink} onClick={() => inspectTask(identity)}>{taskTitle(identity)}</Button>;
  const dateCell = (value: string | null | undefined, kind: string, state: string) => { const late = overdue(value, state); return <span className={styles.propDate} data-overdue={late || undefined} title={value ? `${kind} ${dayLabel(value, true)}${late ? " · 已逾期" : ""}` : undefined}>{dayLabel(value)}</span>; };
  const historyWords = (entry: WorkTask["history"][number]) => entry.action === "create" ? "创建了任务" : entry.action === "assign" ? "分派了任务" : entry.action === "accept" ? "接受了任务" : entry.action === "start" ? "开始了任务" : entry.action === "submit" ? (entry.state === "completed" ? "完成了任务" : "提交了成果，等验收") : entry.action === "review" ? (entry.state === "completed" ? "验收通过" : "退回修改") : entry.state === "cancelled" ? "取消了任务" : entry.action === "revise" ? "修改了任务" : "更新了任务";
  const eventRow = (icon: ReactNode, who: string | null, text: ReactNode, at: string, extra?: ReactNode) => <><div className={styles.eventLine}><span className={styles.eventIcon}>{icon}</span><span className={styles.eventText}>{who && <strong>{who}</strong>}{text}</span><time dateTime={at} title={timeLabel(at)}>{shortTime(at)}</time></div>{extra && <div className={styles.eventExtra}>{extra}</div>}</>;
  // One time-ordered record per thing that happened to the task: its own history, and what was handed over and judged.
  const activityEvents = (row: WorkTask): ActivityEvent[] => {
    if (!data) return [];
    const outcomeText = (key: string) => row.outcomes.find(outcome => outcome.key === key)?.text || key;
    const latest = (match: (entry: WorkTask["history"][number]) => boolean) => [...row.history].reverse().find(match)?.id;
    const submitId = latest(entry => entry.action === "submit"), reviewId = latest(entry => entry.action === "review"), cancelId = latest(entry => entry.state === "cancelled");
    const submission = row.submission && <ul className={styles.eventList}>{row.submission.results.map(value => <li key={value.key}>{outcomeText(value.key)}：{resultWords[value.status] ?? value.status}{value.text ? ` · ${value.text}` : ""}</li>)}</ul>;
    const review = row.review && <ul className={styles.eventList}>{row.review.checks.map(value => <li key={value.key}>{outcomeText(value.key)}：{checkWords[value.decision] ?? value.decision}{value.reason ? ` · ${value.reason}` : ""}</li>)}</ul>;
    const cancel = row.cancellation && <p>{row.cancellation.reason}</p>;
    const meaningfulReason = (reason?: string) => reason && reason.trim() && reason.trim() !== "页面办理" ? reason.trim() : "";
    const events: ActivityEvent[] = row.history.map(entry => {
      const note = meaningfulReason(entry.reason);
      const extra = entry.id === submitId ? <>{note && <p>{note}</p>}{submission}</>
        : entry.id === reviewId ? <>{note && <p>{note}</p>}{review}</>
        : entry.id === cancelId ? cancel
        : note ? <p>{note}</p> : undefined;
      return { id: `history:${entry.id}`, at: entry.created_at, node: eventRow(<TaskStateIcon state={entry.state} label={states[entry.state as WorkTask["state"]] ?? entry.state} size={12}/>, name(entry.actor_id), historyWords(entry), entry.created_at, extra) };
    });
    if (row.submission && !submitId) events.push({ id: "submission", at: row.submission.at, node: eventRow(<TaskStateIcon state={ownTask(row) ? "completed" : "submitted"} label={ownTask(row) ? "已完成" : "待验收"} size={12}/>, row.assignee_id ? name(row.assignee_id) : null, ownTask(row) ? "完成了任务" : "提交了成果", row.submission.at, submission) });
    if (row.review && !reviewId) events.push({ id: "review", at: row.review.at, node: eventRow(<TaskStateIcon state={row.review.decision === "accepted" ? "completed" : "in_progress"} label={row.review.decision === "accepted" ? "已验收" : "退回修改"} size={12}/>, name(row.review.actor_id), row.review.decision === "accepted" ? "验收通过" : "退回修改", row.review.at, review) });
    if (row.cancellation && !cancelId) events.push({ id: "cancellation", at: row.cancellation.recorded_at, node: eventRow(<TaskStateIcon state="cancelled" label="已取消" size={12}/>, name(row.cancellation.actor_id), "取消了任务", row.cancellation.recorded_at, cancel) });
    return events;
  };
  // Without the comment thread (inline rows) the same records show on their own; older ones fold.
  const inlineFeed = (events: ActivityEvent[]) => {
    const sorted = [...events].sort((a, b) => (Date.parse(a.at) || 0) - (Date.parse(b.at) || 0)), older = sorted.length > 4 ? sorted.slice(0, -3) : [], recent = sorted.slice(older.length);
    const item = (event: ActivityEvent) => <li key={event.id} className={styles.feedEvent}>{event.node}</li>;
    return <ol className={styles.feed}>{older.length > 0 && <li><details className={styles.feedEarlier}><summary>更早的 {older.length} 条</summary><ol className={styles.feed}>{older.map(item)}</ol></details></li>}{recent.map(item)}{!sorted.length && <li className={styles.feedEvent}><span className={styles.note}>还没有记录。</span></li>}</ol>;
  };
  const outcomeMark = (tone: string) => tone === "done" ? <CheckCircle size={16} weight="fill" aria-hidden="true"/> : tone === "rejected" ? <XCircle size={16} weight="fill" aria-hidden="true"/> : tone === "provided" ? <CheckCircle size={16} aria-hidden="true"/> : tone === "partial" ? <CircleHalf size={16} weight="fill" aria-hidden="true"/> : <Circle size={16} aria-hidden="true"/>;
  const person = (identity: string | null) => identity ? <Person name={name(identity)}/> : <span className={styles.unset}>未指定</span>;
  /** The task as one page: what it is, who and when, what it must hand over, and what has happened. */
  const taskDetail = (row: WorkTask, mode: "sheet" | "inline" = "inline", nav?: ReactNode) => {
    if (!data) return null;
    const actions = taskActions(row, principalId, data.project.owner_id), primary = actions.filter(operation => operation !== "work.task.revise"), secondary = actions.filter(operation => operation === "work.task.revise");
    const label = (operation: WorkOperation) => operation === "work.task.submit" ? (ownTask(row) ? "完成任务" : "提交验收") : workOperationNames[operation];
    const act = (operation: WorkOperation) => () => { inspectTask(null); select(operation, row); };
    const calendar = row.time_basis && [row.time_basis.calendar?.calendar_name ?? row.time_basis.calendar?.label ?? row.time_basis.calendar?.basis_label ?? "按工作日估算", row.time_basis.calendar?.shift_basis, row.time_basis.forecast_at ? `预测于 ${timeLabel(row.time_basis.forecast_at)}` : "计划应用时计算"].filter(Boolean).join(" · ");
    const related = [
      ...(row.split_from?.length ? [<Fragment key="split-from">拆分自 {row.split_from.map(ref => openTask(ref.id))}</Fragment>] : []),
      ...(row.merged_from?.length ? [<Fragment key="merged-from">合并自 {row.merged_from.map(ref => openTask(ref.id))}</Fragment>] : []),
      ...(row.cancellation?.split_into?.length ? [<Fragment key="split-into">拆分为 {row.cancellation.split_into.map(ref => openTask(ref.id))}</Fragment>] : []),
      ...(row.cancellation?.superseded_by ? [<Fragment key="superseded">并入 {openTask(row.cancellation.superseded_by.id)}</Fragment>] : []),
    ];
    const phase = phaseText(row);
    return <div className={styles.detail} data-mode={mode}>
      {mode === "sheet" && <><div className={styles.detailBar} id="task-detail-top"><span className={styles.detailCrumb}><TaskStateIcon state={viewState(row)} label={stateLabel(row)}/>{stateLabel(row)}<span aria-hidden="true">·</span>{sourceLabel(row)}</span>{nav}</div>
        <h2 className={styles.detailTitle}>{row.title}</h2></>}
      {actions.length > 0 && <div className={styles.detailActions}>
        {mode === "sheet" && (actions.includes("work.task.submit") || actions.includes("work.task.review")) && <p className={styles.actionNote}>{actions.includes("work.task.review") ? "验收只确认这项任务做完了，不等于专业批准或正式发布。" : ownTask(row) ? "完成后任务即为已完成；不等于专业批准或正式发布。" : "提交后由验收人验收。任务验收不等于专业批准或正式发布。"}</p>}
        {(() => {
          const hasQuickStart = actions.includes("work.task.start");
          const hasQuickAccept = actions.includes("work.task.accept");
          const headAction = mode === "sheet" && !hasQuickStart && !hasQuickAccept ? primary[0] : undefined;
          const sheetOverflow = mode === "sheet"
            ? [...primary.filter(op => op !== headAction && !(hasQuickStart && op === "work.task.start") && !(hasQuickAccept && op === "work.task.accept")), ...secondary]
            : [];
          return <>
            {hasQuickStart && <Button type="button" size="sm" disabled={!editable} onClick={() => quickAct("work.task.start", row)}>开始</Button>}
            {hasQuickAccept && <Button type="button" size="sm" variant={hasQuickStart ? "outline" : "default"} disabled={!editable} onClick={() => quickAct("work.task.accept", row)}>一键承接</Button>}
            {mode === "sheet"
              ? (headAction && <Button type="button" size="sm" variant="default" key={headAction} disabled={!editable} onClick={act(headAction)}>{label(headAction)}</Button>)
              : actions.map(operation => <Button type="button" size="sm" variant="outline" key={operation} disabled={!editable} onClick={act(operation)}>{label(operation)}</Button>)}
            {onAskPai && !["completed", "cancelled"].includes(row.state) && <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => {
              inspectTask(null);
              onAskPai(`请围绕当前任务「${row.title}」（task_id=${row.id}, revision=${row.revision}，目标：${row.goal}，需交付成果：${row.outcomes.map(o => o.text || o.key).join("、")}）协助拆解具体执行检查项、核对已登记原件证据并准备交付初稿。`);
            }}><Sparkle aria-hidden="true"/>委托小Pai准备</Button>}
            {mode === "sheet" && sheetOverflow.length > 0 && <OverflowMenu label="更多任务操作">{sheetOverflow.map(operation => <Button type="button" size="sm" variant="ghost" key={operation} disabled={!editable} onClick={act(operation)}><PencilSimpleLine aria-hidden="true"/>{label(operation)}</Button>)}</OverflowMenu>}
          </>;
        })()}
      </div>}
      {row.goal && <p className={styles.description}>{row.goal}</p>}
      {row.cancellation && <p className={styles.callout}>已取消{row.cancellation.reason ? `：${row.cancellation.reason}` : ""}</p>}
      {row.owner_change && <p className={styles.callout}>项目负责人（{name(data.project.owner_id)}）直接调整了这项任务，有不同意见可直接留言沟通。</p>}
      <dl className={styles.props}>
        <div><dt>状态</dt><dd><TaskStateIcon state={viewState(row)} label={stateLabel(row)}/>{stateLabel(row)}{row.blocked && <span className={styles.warn} title={row.blocked.title ?? undefined}>等外部：{row.blocked.title ?? "外部事项"}</span>}</dd></div>
        <div><dt>执行人</dt><dd>{person(row.assignee_id)}</dd></div>
        <div><dt>验收人</dt><dd>{row.recipient_id && row.recipient_id === row.assignee_id ? <span className={styles.unset}>不需要验收</span> : person(row.recipient_id)}{row.review?.on_behalf_of && <span className={styles.unset}>由 {name(row.review.actor_id)} 代为验收</span>}</dd></div>
        <div><dt>截止</dt><dd>{row.due_at ? <><span data-overdue={overdue(row.due_at, row.state) || undefined} className={styles.dateValue}>{dayLabel(row.due_at, true)}</span>{row.time_basis?.forecast_finish && Date.parse(row.time_basis.forecast_finish) > Date.parse(row.due_at) && <span className={styles.warn}>预测更晚</span>}</> : <span className={styles.unset}>未设</span>}</dd></div>
        {row.schedule && <><div><dt>前置任务</dt><dd>{row.schedule.depends_on?.length ? row.schedule.depends_on.map(id => data?.tasks.find(other => other.id === id)?.title ?? "不可读的任务").join("、") : <span className={styles.unset}>无</span>}</dd></div>
        <div><dt>工期</dt><dd>{row.schedule.duration_min_minutes != null || row.schedule.duration_max_minutes != null ? `${hours(row.schedule.duration_min_minutes) || "?"}–${hours(row.schedule.duration_max_minutes) || "?"} 工作小时` : <span className={styles.unset}>未知</span>}</dd></div>
        {row.schedule.stage_key && <div><dt>阶段</dt><dd>{phases.get(row.schedule.stage_key) ?? row.schedule.stage_key}</dd></div>}</>}
        {(() => {
          const assignNote = [...row.history].reverse().find(h => h.action === "assign" && h.reason && h.reason.trim() && !["页面办理", "项目负责人分派任务"].includes(h.reason.trim()))?.reason?.trim();
          const submitNote = [...row.history].reverse().find(h => h.action === "submit" && h.reason && h.reason.trim() && h.reason.trim() !== "页面办理")?.reason?.trim();
          return <>
            {assignNote && <div className={styles.wide}><dt>分派说明</dt><dd>{assignNote}</dd></div>}
            {(submitNote || row.sources.length > 0) && <div className={styles.wide}><dt>提交说明与依据</dt><dd>{submitNote && <span>{submitNote}</span>}{submitNote && row.sources.length > 0 && " · "}{row.sources.length > 0 && <span>已引用 {row.sources.length} 处登记依据（{row.sources.map(src => `v${src.revision} ${src.position.split(";")[0]}`).join("、")}）</span>}</dd></div>}
          </>;
        })()}
        {mode === "inline" ? <>
          <div><dt>负责人</dt><dd>{person(row.owner_id)}</dd></div>
          <div><dt>来源</dt><dd title={row.authorship ? (row.authorship.confirmed_by ? "小Pai 起草，项目负责人已确认" : "小Pai 创建") : undefined}>{sourceLabel(row)}{row.authorship && <span className={styles.unset}>{row.authorship.confirmed_by ? " · 小Pai 起草" : " · 小Pai 创建"}</span>}</dd></div>
          <div><dt>阶段</dt><dd>{phase || <span className={styles.unset}>未关联</span>}</dd></div>
          {row.time_basis?.baseline_finish || row.time_basis?.forecast_finish || row.due_at || row.actual_start ? <>
            <div><dt>基线</dt><dd>{row.time_basis?.baseline_finish ? dayLabel(row.time_basis.baseline_finish, true) : <span className={styles.unset}>{row.time_basis ? "无" : "未知"}</span>}</dd></div>
            {row.time_basis?.planned_start && <div><dt>计划开始</dt><dd title={calendar || undefined}>{dayLabel(row.time_basis.planned_start, true)}</dd></div>}
            <div><dt>预测</dt><dd title={calendar || undefined}>{row.time_basis?.forecast_finish ? dayLabel(row.time_basis.forecast_finish, true) : <span className={styles.unset}>未知</span>}{row.time_basis?.critical && <span className={styles.warn}>关键路径</span>}</dd></div>
            <div><dt>实际开始</dt><dd>{row.actual_start ? <span title={`${timeLabel(row.actual_start.at)}（${row.actual_start.original_timezone}）`}>{dayLabel(row.actual_start.at, true)}</span> : <span className={styles.unset}>未登记</span>}</dd></div>
          </> : <div className={styles.wide}><dt>排期</dt><dd>暂无可见日期 · <a href={projectWorkspaceHref(categoryId, productId, projectId, "tasks", "plan")}>查看项目计划</a></dd></div>}
          <div className={styles.wide}><dt>关联计划任务</dt><dd>{row.plan_task ? linkedPlan(row)?.forecast.title ?? "已关联" : <span className={styles.unset}>未关联</span>}</dd></div>
        </> : <details className={styles.wide}><summary className="cursor-pointer text-xs text-muted-foreground">更多任务属性（负责人、来源、阶段与排期基线）</summary><dl className={`${styles.props} mt-2`}>
          <div><dt>负责人</dt><dd>{person(row.owner_id)}</dd></div>
          <div><dt>来源</dt><dd title={row.authorship ? (row.authorship.confirmed_by ? "小Pai 起草，项目负责人已确认" : "小Pai 创建") : undefined}>{sourceLabel(row)}{row.authorship && <span className={styles.unset}>{row.authorship.confirmed_by ? " · 小Pai 起草" : " · 小Pai 创建"}</span>}</dd></div>
          <div><dt>阶段</dt><dd>{phase || <span className={styles.unset}>未关联</span>}</dd></div>
          {row.time_basis?.baseline_finish && <div><dt>基线</dt><dd>{dayLabel(row.time_basis.baseline_finish, true)}</dd></div>}
          {row.time_basis?.forecast_finish && <div><dt>预测</dt><dd title={calendar || undefined}>{dayLabel(row.time_basis.forecast_finish, true)}</dd></div>}
          {row.actual_start && <div><dt>实际开始</dt><dd><span title={`${timeLabel(row.actual_start.at)}（${row.actual_start.original_timezone}）`}>{dayLabel(row.actual_start.at, true)}</span></dd></div>}
          <div className={styles.wide}><dt>关联计划任务</dt><dd>{row.plan_task ? linkedPlan(row)?.forecast.title ?? "已关联" : <span className={styles.unset}>未关联</span>} · <a href={projectWorkspaceHref(categoryId, productId, projectId, "tasks", "plan")}>查看项目计划</a></dd></div>
        </dl></details>}
        {related.length > 0 && <div className={styles.wide}><dt>关联任务</dt><dd className={styles.related}>{related}</dd></div>}
      </dl>
      <section className={styles.detailSection} aria-label="成果"><h3>成果<span>{row.outcomes.length}</span></h3><ul className={styles.outcomeList}>{row.outcomes.map(value => {
        const result = row.submission?.results.find(item => item.key === value.key), check = row.review?.checks.find(item => item.key === value.key);
        const tone = check?.decision === "accepted" ? "done" : check?.decision === "rejected" ? "rejected" : result?.status === "present" ? "provided" : result?.status === "partial" ? "partial" : "open";
        const status = check ? checkWords[check.decision] ?? check.decision : result ? resultWords[result.status] ?? result.status : "未提交";
        return <li key={value.key} data-tone={tone}><span className={styles.outcomeMark}>{outcomeMark(tone)}</span><div><p>{value.text || value.key}<span className={styles.unset}>{value.required ? "必需" : "可选"}</span></p>{result?.text && <p className={styles.outcomeNote}>{result.text}</p>}{check?.reason && <p className={styles.outcomeNote}>核对：{check.reason}</p>}</div><span className={styles.outcomeStatus}>{status}</span></li>;
      })}</ul></section>
      {mode === "inline" && <section className={styles.detailSection} aria-label="活动"><h3>活动</h3>{inlineFeed(activityEvents(row))}</section>}
    </div>;
  };
  const planRowDetail = (row: Project["tasks"][number]) => <div className={styles.taskDetail}>
    <p className={styles.description}>{row.forecast.deliverable ?? "来自项目计划"}</p>
    <div className={styles.detailActions}><Button type="button" size="sm" variant="outline" disabled={!editable} onClick={() => continuePlan(row)}>分派任务</Button></div>
    <dl className={styles.props}>
      <div><dt>计划开始</dt><dd>{row.forecast.earliest_start ? dayLabel(row.forecast.earliest_start, true) : <span className={styles.unset}>未知</span>}</dd></div>
      <div><dt>计划完成</dt><dd>{row.forecast.latest_finish ? dayLabel(row.forecast.latest_finish, true) : <span className={styles.unset}>未知</span>}</dd></div>
      {row.forecast.role && <div><dt>负责角色</dt><dd>{row.forecast.role}</dd></div>}
      <div><dt>估时依据</dt><dd>{print(row.forecast.estimate_source)}</dd></div>
      <div className={styles.wide}><dt>依赖</dt><dd>{row.forecast.depends_on.map(identity => currentPlanTasks.find(planned => planned.id === identity)?.forecast.title ?? "另一项计划任务").join("、") || "无"}</dd></div>
    </dl>
  </div>;
  const taskRowContent = (row: WorkTask) => <><TaskStateIcon state={viewState(row)} label={stateLabel(row)}/><span className={styles.taskTitle}>{row.title}</span><span className={styles.rowMeta}><span className={styles.propSource}>{sourceLabel(row)}</span><span className={styles.propPhase} title={phaseText(row) || undefined}>{phaseText(row)}</span><span className={styles.propOwner}><Person name={row.assignee_id ? name(row.assignee_id) : null}/></span>{dateCell(taskDates(row)?.value, `${taskDates(row)?.kind ?? ""}日期`, row.state)}</span></>;
  const rowNodes = data ? [
          ...planTasks.map(row => <details className={styles.taskRow} key={row.id}><summary className={styles.taskSummary}><TaskStateIcon state="proposed" label="待开始"/><span className={styles.taskTitle}>{row.forecast.title}</span><span className={styles.rowMeta}><span className={styles.propSource}>计划任务</span><span className={styles.propPhase}>{planTaskStageNames(planTaskStage(row.forecast) ? [planTaskStage(row.forecast)] : []).replace(/^—$/, "")}</span><span className={styles.propOwner} title={row.forecast.resolved_assignee_id ? `建议 ${name(row.forecast.resolved_assignee_id)}` : "待指定"}><Person name={row.forecast.resolved_assignee_id ? name(row.forecast.resolved_assignee_id) : null}/></span>{dateCell(row.forecast.latest_finish, "计划完成", "proposed")}</span></summary>{planRowDetail(row)}</details>),
          ...visibleTasks.map(row => view === "tasks" ? <button type="button" className={`${styles.taskRow} ${styles.taskSummary} ${styles.taskButton}`} key={row.id} onClick={() => inspectTask(row.id)} aria-label={`查看任务：${row.title}，${states[row.state]}`} aria-current={row.id === inspectedId || undefined}>{taskRowContent(row)}</button> : <details className={styles.taskRow} key={row.id}><summary className={styles.taskSummary}>{taskRowContent(row)}</summary>{taskDetail(row)}</details>)
  ] : [];
  // Display options: order every layout the same way; only the list is grouped. Default keeps the read order.
  const stateOrder = ["planned", ...Object.keys(viewStates)];
  const entries = [
    ...(data ? planTasks : []).map(row => ({ key: row.id, title: row.forecast.title, date: row.forecast.latest_finish ?? null, state: "assigned", owner: "unassigned", source: "plan", phase: planTaskStage(row.forecast), actual: false })),
    ...visibleTasks.map(row => ({ key: row.id, title: row.title, date: taskDates(row)?.value ?? null, state: viewState(row), owner: row.assignee_id ?? "unassigned", source: taskSource(row), phase: row.npi_template?.phase_id ?? linkedPlanStages(row)[0] ?? "", actual: true })),
  ].map((entry, index) => ({ ...entry, node: rowNodes[index] }));
  const { groupBy, sortBy, hidden } = taskView.display;
  const time = (value: string | null) => { const at = value ? Date.parse(value) : NaN; return Number.isFinite(at) ? at : Infinity; };
  const sortedEntries = sortBy === "default" ? entries : [...entries].sort((a, b) => sortBy === "date" ? time(a.date) - time(b.date) : sortBy === "state" ? stateOrder.indexOf(a.state) - stateOrder.indexOf(b.state) : a.title.localeCompare(b.title, "zh-CN"));
  const taskRows = sortedEntries.map(entry => entry.node);
  const groupOrder = groupBy === "state" ? stateOrder : groupBy === "owner" ? [...members.map(member => member.id), "unassigned"] : groupBy === "source" ? Object.keys(sourceNames) : [...phaseOrder, ""];
  const groupName = (value: string) => groupBy === "state" ? (viewStates[value] ?? value) : groupBy === "owner" ? (value === "unassigned" ? "未指定负责人" : name(value)) : groupBy === "source" ? sourceNames[value] ?? value : value ? phases.get(value) ?? value : "额外任务";
  const rank = (value: string) => { const index = groupOrder.indexOf(value); return index < 0 ? groupOrder.length : index; };
  const taskGroups = groupBy === "none" ? null : [...sortedEntries.reduce((groups, entry) => groups.set(entry[groupBy], [...groups.get(entry[groupBy]) ?? [], entry]), new Map<string, typeof sortedEntries>())].sort(([a], [b]) => rank(a) - rank(b)).map(([key, items]) => ({ key, label: groupName(key), items }));
  // The NPI framework is the outline: with no filter or search, stages without tasks still show, quietly.
  const narrowed = !!(phaseFilter || sourceFilter || ownerFilter || stateFilter || query.trim());
  if (taskGroups && groupBy === "phase" && !narrowed) for (const key of frameworkStages) if (!taskGroups.some(group => group.key === key)) taskGroups.push({ key, label: groupName(key), items: [] });
  if (taskGroups && groupBy === "phase") taskGroups.sort((a, b) => rank(a.key) - rank(b.key));
  // Previous / next in the detail follow the list as it is shown now (grouped, sorted, filtered).
  const listOrder = (layout === "list" && taskGroups ? taskGroups.flatMap(group => group.items) : sortedEntries).filter(entry => entry.actual).map(entry => entry.key);
  const position = inspectedId ? listOrder.indexOf(inspectedId) : -1, previousId = position > 0 ? listOrder[position - 1] : null, nextId = position >= 0 && position < listOrder.length - 1 ? listOrder[position + 1] : null;
  const detailOpen = !!inspected && !denied && !showEditor;
  useEffect(() => {
    if (!detailOpen || typeof document === "undefined") return;
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null, key = event.key.toLowerCase();
      if (event.metaKey || event.ctrlKey || event.altKey || target?.closest("input, textarea, select, [contenteditable]") || (key !== "j" && key !== "k")) return;
      const next = key === "j" ? nextId : previousId;
      if (next) { event.preventDefault(); inspectTask(next); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [detailOpen, nextId, previousId, inspectTask]);
  // A new task in the same sheet starts at its top.
  useEffect(() => { if (inspectedId && typeof document !== "undefined") document.getElementById("task-detail-top")?.scrollIntoView({ block: "start" }); }, [inspectedId]);
  const detailNav = <span className={styles.detailNav}>{position >= 0 && <span className={styles.detailCount}>{position + 1} / {listOrder.length}</span>}<button type="button" aria-label="上一项" title="上一项（K）" disabled={!previousId} onClick={() => previousId && inspectTask(previousId)}><CaretUp size={14} aria-hidden="true"/></button><button type="button" aria-label="下一项" title="下一项（J）" disabled={!nextId} onClick={() => nextId && inspectTask(nextId)}><CaretDown size={14} aria-hidden="true"/></button></span>;
  useEffect(() => { if (!flash) return; const timer = setTimeout(() => { setFlash(""); setNotice(current => current === "已保存。" ? "" : current); }, 4000); return () => clearTimeout(timer); }, [flash]);
  const savedLine = view === "tasks" && local.receipt && !denied && flash === `${local.receipt.operation}:${local.receipt.id}` ? `已${workOperationNames[local.receipt.operation]}` : "";
  // Newest first, with withdrawn reports in their own place and clearly marked (P290).
  const reports = data ? [...data.updates, ...(data.withdrawn_updates ?? [])].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at)) : [];
  const updatesList = data && <section className={styles.updates} aria-label="周报记录">{reports.length ? reports.map(value => {
    const withdrawn = "withdrawn_at" in value ? value as WithdrawnStatus : null;
    return <article className={styles.update} key={value.id} data-withdrawn={withdrawn ? true : undefined}><header><Person name={name(value.actor_id)}/><time dateTime={value.created_at} title={timeLabel(value.created_at)}>{shortTime(value.created_at)}</time></header>
      {value.automatic && <small>按规则自动发布</small>}
      {withdrawn && <small>已撤回{withdrawn.withdrawn_by ? ` · ${name(withdrawn.withdrawn_by)}` : ""} · {shortTime(withdrawn.withdrawn_at)}{withdrawn.withdrawn_reason ? ` · ${withdrawn.withdrawn_reason}` : ""}</small>}
      <p>{value.fact_summary}</p>{value.next_steps && <p><span className={styles.unset}>下一步 </span>{value.next_steps}</p>}{value.task_refs.length > 0 && <small>涉及任务：{value.task_refs.map(v => data.tasks.find(row => row.id === v.id)?.title ?? "另一项任务").join("、")}</small>}
      {!withdrawn && mayWithdraw(principalId, value.actor_id, { ownerId: data.project.owner_id, status: data.project.status }) && <WithdrawReport api={api} scope={scope} updateId={value.id} onDone={refreshAll}/>}
    </article>;
  }) : <p className={styles.note}>还没有周报。</p>}</section>;
  const hasChanges = !!data && (!!data.change_requests?.length || data.tasks.some(task => ["accepted", "in_progress"].includes(task.state)));
  // Filters keep the old selects' values exactly; only how they are picked changed.
  const filterFields: FilterField[] = [
    { key: "phase", label: filterLabels.phase, options: Array.from(phases, ([value, label]) => ({ value, label })) },
    { key: "source", label: filterLabels.source, options: Object.entries(sourceNames).map(([value, label]) => ({ value, label })) },
    { key: "state", label: filterLabels.state, options: [...Object.entries(viewStates).map(([value, label]) => ({ value, label }))] },
    { key: "owner", label: filterLabels.owner, options: [{ value: "unassigned", label: "未指定负责人" }, ...members.map(member => ({ value: member.id, label: member.name }))] },
  ];
  const activeFilterFields = filterFields.filter(field => taskView.filters[field.key]);
  const views = savedViews?.views ?? [], activeView = views.find(value => value.id === activeViewId);
  const viewModified = !sameTaskView(taskView, activeView ?? defaultTaskView);
  const setFilter = (key: TaskFilterKey, value: string) => setTaskView(current => ({ ...current, filters: { ...current.filters, [key]: value } }));
  const setDisplay = (display: TaskDisplay) => setTaskView(current => ({ ...current, display }));
  const clearFilters = () => { setQuery(""); setTaskView(current => ({ ...current, filters: emptyFilters })); };
  const applyView = (value?: SavedTaskView) => { setActiveViewId(value?.id ?? ""); setTaskView(value ? { filters: value.filters, display: value.display } : defaultTaskView); };
  // Storage may refuse the write; the views then stay for this visit and the tab bar says so.
  const storeViews = (next: SavedTaskView[]) => setSavedViews({ views: next, ok: writeSavedViews(viewsKey, next) });
  const saveView = (viewName: string) => { const value = { id: newViewId(), name: viewName, ...taskView }; storeViews([...views, value]); setActiveViewId(value.id); };
  const changeView = (id: string, changes: Partial<SavedTaskView>) => storeViews(views.map(value => value.id === id ? { ...value, ...changes } : value));
  const deleteView = (id: string) => { storeViews(views.filter(value => value.id !== id)); if (id === activeViewId) applyView(); allViewsTab.current?.focus(); };
  const quickStage = currentStage && phaseFilter !== currentStage.key ? { key: "phase" as const, value: currentStage.key, label: `当前阶段 · ${phases.get(currentStage.key) ?? currentStage.key}` } : undefined;
  const filtering = activeFilterFields.length > 0 || !!query;
  // Calendar: each task on the date its list row shows; tasks without one are only counted.
  const atRisk = (row: WorkTask) => !!row.due_at && !!row.time_basis?.forecast_finish && !["completed", "cancelled"].includes(row.state) && Date.parse(row.time_basis.forecast_finish) > Date.parse(row.due_at);
  // One reading of a task's state for the calendar and the timeline: late or stuck is the only warning.
  const lateOrStuck = (row: WorkTask) => !!row.blocked || overdue(row.due_at, row.state) || atRisk(row);
  const notStarted = (row: WorkTask) => ["proposed", "assigned", "accepted"].includes(row.state);
  const taskTone = (row: WorkTask): VizTone => row.state === "completed" ? "success" : row.state === "cancelled" ? "neutral" : lateOrStuck(row) ? "warning" : row.state === "in_progress" ? "primary" : row.state === "submitted" ? "info" : "neutral";
  // P258 / D858 step 2e: the plan is the tasks — a timeline of their computed dates, grouped by stage, discipline or assignee.
  const timelineLanes: Lane[] = (() => {
    if (layout !== "timeline" || !data) return [];
    const unsetLabel = { stage: "未分阶段", discipline: "未填专业", assignee: "尚未分派" }[timelineBy];
    const groups = new Map<string, Lane>();
    for (const row of visibleTasks) {
      const basis = row.time_basis, start = basis?.planned_start ?? row.actual_start?.at ?? null, end = basis?.forecast_finish ?? basis?.planned_finish ?? null;
      if (!start && !end) continue;
      const stage = row.schedule?.stage_key;
      const label = timelineBy === "stage" ? (stage ? phases.get(stage) ?? stage : unsetLabel) : timelineBy === "discipline" ? row.schedule?.discipline?.trim() || unsetLabel : row.assignee_id ? name(row.assignee_id) : unsetLabel;
      const depends = row.schedule?.depends_on?.length ?? 0;
      const late = overdue(row.due_at, row.state) ? "已逾期" : atRisk(row) ? "预测晚于截止" : row.blocked ? "等外部" : "";
      const lane = groups.get(label) ?? { id: label, label, items: [] };
      lane.items.push({ id: row.id, title: row.title, start, end, tone: taskTone(row), pending: notStarted(row) && !lateOrStuck(row), critical: !!basis?.critical, meta: [stateLabel(row), timelineBy === "assignee" ? "" : row.assignee_id ? name(row.assignee_id) : "", late, basis?.critical ? "关键路径" : "", depends ? `前置 ${depends} 项` : ""].filter(Boolean).join(" · "), onOpen: () => inspectTask(row.id) });
      groups.set(label, lane);
    }
    const order = timelineBy === "stage" ? phaseOrder.map(key => phases.get(key) ?? key) : [];
    const rank = (lane: Lane) => lane.label === unsetLabel ? 1000 : order.indexOf(lane.label) + 1 || 999;
    return [...groups.values()].sort((a, b) => rank(a) - rank(b) || a.label.localeCompare(b.label, "zh-CN"));
  })();
  const timelineLegend = [
    { key: "done", label: "已完成", tone: "success" as const },
    { key: "doing", label: "进行中", tone: "primary" as const },
    { key: "review", label: "待验收", tone: "info" as const },
    { key: "late", label: "逾期、预测晚于截止或等外部", tone: "warning" as const },
    { key: "todo", label: "未开始", tone: "neutral" as const, pending: true },
    { key: "critical", label: "关键路径", critical: true },
  ];
  const calendarEvents: CalendarEvent[] = layout === "calendar" && data ? [
    ...planTasks.map(row => ({ id: `plan:${row.id}`, date: row.forecast.latest_finish ?? null, title: row.forecast.title, tone: "neutral" as const, meta: "待开始 · 计划完成" })),
    ...visibleTasks.map(row => { const due = taskDates(row); return { id: row.id, date: due?.value ?? null, title: row.title, tone: taskTone(row), meta: `${stateLabel(row)}${due ? ` · ${due.kind}` : ""}${atRisk(row) ? " · 预测晚于截止" : ""}`, onOpen: () => inspectTask(row.id) }; }),
  ] : [];
  // P258 / D858: the task's own place in the plan — predecessors, duration, earliest start, stage.
  const scheduleFields = data ? <details className={styles.details}><summary>排期（可选）</summary>
    <fieldset className={styles.form}><legend className="sr-only">任务排期</legend>
      <div><h4>前置任务</h4>{data.tasks.filter(row => row.id !== task?.id && row.state !== "cancelled").length === 0 ? <p className={styles.note}>项目里还没有其他任务。</p> : data.tasks.filter(row => row.id !== task?.id && row.state !== "cancelled").map(row => <label className={styles.inline} key={row.id}><input type="checkbox" checked={array<string>(d.schDeps, []).includes(row.id)} onChange={event => { const chosen = array<string>(d.schDeps, []).filter(id => id !== row.id); change("schDeps", json(event.target.checked ? [...chosen, row.id] : chosen)); }}/>{row.title}</label>)}<p className={styles.note}>前置任务完成后本任务才能开始，排程据此推算日期。</p></div>
      <label>最短工期（工作小时）<input type="number" min={0} step={0.5} value={d.schMin ?? ""} placeholder="未知" onChange={e => change("schMin", e.target.value)}/></label>
      <label>最长工期（工作小时）<input type="number" min={0} step={0.5} value={d.schMax ?? ""} placeholder="未知" onChange={e => change("schMax", e.target.value)}/></label>
      {(d.schMin || d.schMax) && <label>工期估计依据<textarea rows={2} maxLength={2000} value={d.schBasis ?? ""} placeholder="例如：上一代样机同类工作用时" onChange={e => change("schBasis", e.target.value)}/></label>}
      <label>最早开始（可选）<input type="date" value={d.schNotBefore ?? ""} onChange={e => change("schNotBefore", e.target.value)}/></label>
      {phases.size > 0 && <label>所属阶段<select value={d.schStage ?? ""} onChange={e => change("schStage", e.target.value)}><option value="">不指定</option>{[...phases].map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>}
      <label>专业（可选）<input maxLength={80} value={d.schDiscipline ?? ""} placeholder="例如：结构、电子、NPI" onChange={e => change("schDiscipline", e.target.value)}/></label>
    </fieldset></details> : null;
  const editor = data && !denied && !local.pending && !prepared ? <section className={view === "all" ? styles.panel : styles.drawerForm} aria-label="任务办理表单">{view === "all" && <div className={styles.heading}><h3>{local.operation === "work.task.create" && d.npiTemplate ? "添加 NPI 任务" : workOperationNames[local.operation]}{task && ` · ${task.title}`}</h3><Button size="xs" variant="ghost" onClick={() => { setEditorOpen(false); }} aria-label="收起任务编辑区（保留草稿）"><X/></Button></div>}{view !== "all" && task && <p className={styles.note}>{task.title}</p>}<fieldset className={styles.form} disabled={!editable || !mayAct}>
        {local.operation === "work.task.revise" && <><label>本次维护<select value={d.action ?? "edit"} onChange={e=>change("action",e.target.value)}><option value="edit">修改任务内容</option><option value="cancel">取消任务</option><option value="replace_sources">更换已撤回的来源</option><option value="split">拆分成计划里的新任务</option><option value="merge" disabled={!task || !["proposed","assigned"].includes(task.state)}>合并尚未承接的任务</option></select></label>{d.action === "cancel" && <p>取消后保留原记录和引用。</p>}{d.action === "split" && <fieldset><legend>拆分接续任务</legend><p>先在项目计划中加入拆分后的工作并分派，再选择至少两项接续任务。原任务保留取消记录和来源。</p>{data.tasks.filter(row=>row.id!==task?.id && row.state!=="cancelled" && row.plan_task && currentPlanTasks.some(planned=>planned.id===row.plan_task!.id)).map(row=><label className={styles.inline} key={row.id}><input type="checkbox" checked={array<{id:string}>(d.splitInto,[]).some(ref=>ref.id===row.id)} onChange={event=>{
 const selected=array<{id:string;revision:number}>(d.splitInto,[]).filter(ref=>ref.id!==row.id);
 change("splitInto",json(event.target.checked?[...selected,{id:row.id,revision:row.revision}]:selected));
 }}/>{row.title}</label>)}</fieldset>}{d.action === "merge" && <fieldset><legend>合并来源任务</legend>{data.tasks.filter(row=>row.id!==task?.id && ["proposed","assigned"].includes(row.state)).map(row=><label className={styles.inline} key={row.id}><input type="checkbox" checked={array<{id:string}>(d.mergeFrom,[]).some(ref=>ref.id===row.id)} onChange={event=>selectMergeTask(row.id,event.target.checked)}/>{row.title}</label>)}<p>当前任务接续合并后的成果，所选来源任务保留取消状态及指向本任务的关联。确认前请核对双方成果和来源。</p></fieldset>}</>}
        {local.operation === "work.task.revise" && (d.action ?? "edit") === "edit" && <><label>截止日期<input type="date" value={d.dueDate ?? ""} onChange={e => change("dueDate", e.target.value)}/></label>{scheduleFields}</>}
        {(local.operation === "work.task.create" || local.operation === "work.task.revise" && !["cancel","split","replace_sources"].includes(d.action ?? "edit")) && <>{local.draft.g0OpenItem && <p className={styles.note}>{currentG0 ? `接续原立项${currentG0.kind === "risk" ? "风险" : "待办"}：${currentG0.title} · 固定决定 ${currentG0.decision_id}` : "原立项事项尚未读回或已变化，请刷新核对。"}{existingG0Task && "；本事项已有关联任务，请从原事项选中同一任务。"}</p>}<label>任务标题<input value={d.title ?? ""} onChange={e => change("title", e.target.value)}/></label><label>任务目标<textarea value={d.goal ?? ""} onChange={e => change("goal", e.target.value)}/></label><div><h4>成果定义</h4>{itemOutcomes.map((row, index) => <div className={styles.outcome} key={index}><span className={styles.outcomeIndex}>成果 {index + 1}</span><input aria-label={`成果 ${index + 1} 说明`} placeholder="交付什么，例如：结构方案评审记录" value={row.text} onChange={e => change("outcomes", json(itemOutcomes.map((v, i) => i === index ? { ...v, text: e.target.value } : v)))}/><label className={styles.inline}><input type="checkbox" checked={row.required} onChange={e => change("outcomes", json(itemOutcomes.map((v, i) => i === index ? { ...v, required: e.target.checked } : v)))}/>必需</label></div>)}<Button size="sm" variant="outline" type="button" onClick={() => change("outcomes", json([...itemOutcomes, { key: `outcome-${itemOutcomes.length + 1}`, text: "", required: true }]))}>添加成果定义</Button></div></>}
        {local.operation === "work.task.create" && <>
          <label>任务执行人（可选）<select value={d.assignee ?? ""} onChange={e => change("assignee", e.target.value)}><option value="">暂不分派</option>{members.filter(v => v.can_write).map(v => <option key={v.id} value={v.id}>{v.name}{v.id === principalId ? "（本人）" : ""}</option>)}</select></label>
          {d.assignee && <label>验收人（可选）<select value={d.recipient ?? ""} onChange={e => change("recipient", e.target.value)}><option value="">不需要验收：执行人完成即完成</option>{members.filter(v => v.id !== d.assignee).map(v => <option key={v.id} value={v.id}>{v.name}{v.id === principalId ? "（本人）" : ""}</option>)}</select></label>}
          <label>截止日期（可选）<input type="date" value={d.dueDate ?? ""} onChange={e => change("dueDate", e.target.value)}/></label>
          {scheduleFields}
          <p className={styles.note}>{d.assignee ? "创建后直接进入分派确认，确认一次即可。" : "不选执行人就只创建任务，之后可以在任务上分派。"}截止日期之后可以随时修改。</p>
        </>}
        {local.operation === "work.task.assign" && <label>任务执行人<select value={d.assignee ?? ""} onChange={e => change("assignee", e.target.value)}><option value="">请选择执行人</option>{assignees.map(v => <option key={v.id} value={v.id} disabled={!!v.blocked}>{v.name}{v.blocked ? `（${v.blocked}）` : v.roleHint ? `（${v.roleHint}）` : ""}</option>)}</select></label>}
        {local.operation === "work.task.assign" && <label>截止日期（可选）<input type="date" value={d.dueDate ?? ""} onChange={e => change("dueDate", e.target.value)}/></label>}
        {local.operation === "work.task.assign" && assignRole && <p className={styles.note}>{assignees.some(v => v.roleHint) ? `建议角色：${assignRole.name}（也可直接分派给其他项目成员）。` : `建议角色：${assignRole.name}；团队中暂无人标注该角色，你仍可直接分派给其他项目成员。`}</p>}
        {local.operation === "work.task.assign" && <label>验收人（可选）<select value={d.recipient === d.assignee ? "" : d.recipient ?? ""} onChange={e => change("recipient", e.target.value)}><option value="">不需要验收：执行人完成即完成</option>{members.filter(v => v.id !== d.assignee).map(v => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>}
        {["work.task.start", "work.task.submit", "work.task.review"].includes(local.operation) && <details className={styles.details}><summary>发生时间与时区（默认当前本机时间 · {d.timezone || zone()}）</summary>
          {["work.task.start", "work.task.submit", "work.task.review"].includes(local.operation) && <label>实际发生时间（按本机时间）<input type="datetime-local" value={d.actualAt ?? ""} onChange={e => change("actualAt", e.target.value)}/></label>}
          <label>发生地时区<input value={d.timezone ?? ""} onChange={e => change("timezone", e.target.value)}/></label>
        </details>}
        {local.operation === "work.task.submit" && resultRows.map((row, index) => <div className={styles.result} key={row.key}><h4>{task?.outcomes.find(v => v.key === row.key)?.text ?? row.key}</h4><label>成果内容<textarea placeholder="简述本次交付的核心结论、链接或完成情况" value={row.text} onChange={e => updateResult(index, { text: e.target.value })}/></label><label>提供情况<select value={row.status} onChange={e => updateResult(index, { status: e.target.value as WorkResult["status"] })}><option value="present">已提供</option><option value="partial">部分提供</option><option value="missing">尚缺</option></select></label><p className={styles.note}>成果依据可选；如需附文件，可直接<a href={projectWorkspaceHref(categoryId, productId, projectId, "prep", "files")} target="_blank" rel="noreferrer" className="underline text-primary mx-1">上传产品文件</a>并在下方“任务依据”中勾选。</p></div>)}
        {local.operation === "work.task.review" && <><label>本次决定<select value={d.decision ?? ""} onChange={e => change("decision", e.target.value)}><option value="" disabled>请选择（不设默认）</option><option value="accepted">验收通过</option><option value="returned">退回修改</option></select></label>{checkRows.map((row, index) => <div className={styles.result} key={row.key}><h4>{task?.outcomes.find(v => v.key === row.key)?.text ?? row.key}</h4><label>逐项核对<select value={row.decision} onChange={e => updateCheck(index, { decision: e.target.value as WorkCheck["decision"] })}><option value="unknown">未知 / 待核实</option><option value="accepted">满足并接收</option><option value="rejected">不满足</option></select></label><label>核对依据与原因<textarea value={row.reason} onChange={e => updateCheck(index, { reason: e.target.value })}/></label></div>)}</>}
        {local.operation === "work.status_update.create" && <><div className={styles.statusDraft} role="group" aria-label="周报起草">
          <Button type="button" size="sm" variant="outline" disabled={!editable || drafting} onClick={() => void draftStatus(false)}>{drafting ? "正在起草…" : "按当前事实起草"}</Button>
          {onAskPai && <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => onAskPai(statusDraftPrompt)}><Sparkle aria-hidden="true"/>让小Pai 起草</Button>}
          {draftAsk && <p role="status">已填的本期进展和下一步会被替换。<Button type="button" size="sm" variant="outline" disabled={drafting} onClick={() => void draftStatus(true)}>替换</Button><Button type="button" size="sm" variant="ghost" onClick={() => setDraftAsk(false)}>不替换</Button></p>}
          {draftNote && <p role="status">{draftNote}</p>}
          <p>“按当前事实起草”由规则把上次周报以来登记的任务、阶段、成本和问题写成文字，不经过模型；“让小Pai 起草”会准备一条待你确认的候选。每个项目默认在上次更新 5 个工作日后提醒你，打开即按事实起草好；要换成固定周期或让小Pai 自动起草，到 <a href={`/?area=settings&settings=pai&sub=rules&category=${categoryId}`}>设置 → 小Pai与模型 → 自动化</a> 设定项目周报周期。</p>
        </div><label>本期进展<textarea value={d.factSummary ?? ""} onChange={e => change("factSummary", e.target.value)}/></label><label>下一步<textarea value={d.nextSteps ?? ""} onChange={e => change("nextSteps", e.target.value)}/></label><div>引用任务当前版本{data.tasks.map(row => <label key={row.id} className={styles.inline}><input type="checkbox" checked={taskRefs.some(v => v.id === row.id)} onChange={e => change("taskRefs", json(e.target.checked ? [...taskRefs.filter(v => v.id !== row.id), { id: row.id, revision: row.revision }] : taskRefs.filter(v => v.id !== row.id)))}/>{row.title}</label>)}</div></>}
        <label>{local.operation === "work.task.review" && d.decision === "returned" ? "退回理由（必填）" : "说明（可选）"}<textarea value={d.reason ?? ""} onChange={e => change("reason", e.target.value)}/></label>{!assignHasBasis && <WorkSourcePicker api={api} scope={scope} projectVisibility={data.project.visibility} disabled={!editable || !mayAct} value={array<WorkSource>(d.sources, [])} onChange={sources => change("sources", json(sources))}/>}
        <Button type="button" disabled={!editable || !mayAct} onClick={start}>{local.operation === "work.task.create" ? (d.assignee ? "创建并分派" : "创建任务") : local.operation === "work.task.revise" ? (["cancel", "split", "merge", "replace_sources"].includes(d.action ?? "") ? "下一步" : "保存修改") : ({ "work.task.assign": "确认分派", "work.task.accept": "确认承接", "work.task.start": "确认开工", "work.task.submit": task && ownTask(task) ? "确认完成" : "确认提交", "work.task.review": d.decision === "returned" ? "确认退回" : "确认验收", "work.status_update.create": "发布周报" } as Record<string, string>)[local.operation] ?? workOperationNames[local.operation]}</Button>
      </fieldset>{!canWrite && <p className={styles.note}>你在本项目只能查看。</p>}{!mayAct && canWrite && <p className={styles.note}>{local.operation === "work.task.create" && !createG0Ready ? "原立项事项已关联任务、已变化或尚未读回，请从原事项选择同一任务或刷新核对。" : "这个任务现在不能执行这个操作。"}</p>}</section> : null;
  // What an unfinished operation was about, so the person can tell it from the task they are looking at now.
  const pendingSubject = (pending: WorkPending) => {
    const ref = (pending.command.payload as { task?: { id?: string } }).task?.id;
    const title = ref ? data?.tasks.find(row => row.id === ref)?.title : undefined;
    return `${workOperationNames[pending.command.operation]}${title ? `「${title}」` : ""}还没有办完，`;
  };
  const messages = <>{error && <p className={styles.error} role="alert">{error}</p>}{notice && <p className={styles.notice} role="status">{notice}</p>}</>;
  const actionState = <>
{local.pending && !denied && <section className={styles.pending} aria-label="还没有办完的操作"><h3>{local.pending.stage === "execute" ? "还不确定是否已保存" : "还没有确认"}</h3><p>{pendingSubject(local.pending)}填写的内容已保留。{local.pending.stage !== "execute" && "先继续确认或返回编辑，才能办理别的任务。"}</p><Button variant={prepared && local.pending.stage !== "execute" ? "outline" : "default"} disabled={busy || !storageOk} onClick={() => void run(local.pending!)}>{local.pending.stage === "execute" ? "重试提交" : "继续确认"}</Button>{local.pending.stage !== "execute" && !prepared && <Button variant="outline" disabled={busy || !storageOk} onClick={() => saveEvent({ ...localRef.current, pending: null })}>返回编辑</Button>}</section>}
    {prepared && !denied && <section className={styles.preview} role="dialog" aria-modal="false" aria-label="确认本次任务办理"><h3>确认{workOperationNames[prepared.command.operation]}</h3><dl><dt>任务</dt><dd>{task ? task.title : "周报"}</dd>{previewFacts(prepared.command.payload).map(([label, value]) => <Fragment key={label}><dt>{label}</dt><dd>{value}</dd></Fragment>)}</dl><div className={styles.actions}><Button disabled={busy || !storageOk} onClick={confirm}><CheckCircle aria-hidden="true"/>确认保存</Button><Button variant="outline" disabled={busy || !storageOk} onClick={() => { if (saveEvent({ ...localRef.current, pending: null })) setPrepared(null); }}>返回编辑</Button></div></section>}
    {/* D672: only a save made in this visit is announced; a receipt kept from an earlier visit is not news. */}
    {local.receipt && !denied && view === "all" && flash === `${local.receipt.operation}:${local.receipt.id}` && <p className={styles.success} role="status">已{workOperationNames[local.receipt.operation]}</p>}
  </>;
  return <div className={styles.root}>
    {detailOpen && inspected && <DetailSheet title="任务详情" size="wide" onClose={() => inspectTask(null)}>{messages}{actionState}{taskDetail(inspected, "sheet", detailNav)}<ObjectComments key={inspected.id} api={api as typeof browserApi} scope={{ categoryId, productId, projectId }} subjectType="work_task" subjectId={inspected.id} onOpenRun={onOpenRun} events={activityEvents(inspected)} delegation={{ task: inspected, principalId, onDelegated: () => setAttempt(value => value + 1) }}/></DetailSheet>}
    {panel && data && !denied && <DetailSheet title={panelTitles[panel]} size={panel === "changes" ? "wide" : "default"} onClose={() => setPanel(null)}>
      {panel === "changes" && <TaskChanges api={api} scope={scope} data={data} disabled={!editable} onSaved={refreshAll}/>}
      {panel === "updates" && updatesList}
    </DetailSheet>}
    {view !== "tasks" && <header className={styles.heading}><div><h2 className={view === "updates" || planSection ? "sr-only" : undefined}>{view === "plan" ? "协调与外部等待" : "项目任务"}</h2></div><div className={styles.actions}>{view === "all" && data && (<div className={styles.actions}>{!showEditor && Boolean(local.taskId || local.draft.title || local.draft.factSummary) && <Button size="sm" variant="ghost" onClick={() => setEditorOpen(true)}>继续编辑</Button>}<Button size="sm" variant="outline" disabled={!editable} onClick={() => select("work.task.create")}><Plus aria-hidden="true"/>新建任务</Button><Button size="sm" variant="outline" disabled={!editable} onClick={() => select("work.status_update.create")}><ClipboardText aria-hidden="true"/>写周报</Button></div>)}{view === "all" && <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => setAttempt(v => v + 1)}><ArrowClockwise aria-hidden="true"/>刷新任务</Button>}{view === "all" && <ExportButton exportUrl={exportHref("project", { categoryId, productId }, projectId)} label="导出 Excel"/>}</div></header>}
    {notice && !(view === "tasks" && data && !denied && !readError) && <p className={styles.notice} role="status">{notice}</p>}{error && <p className={styles.error} role="alert">{error}</p>}
    {!storageOk && hydrated && !(view !== "all" && showEditor) && <Button type="button" variant="outline" onClick={() => saveEvent(localRef.current)}>重试本机保存</Button>}
    {readError ? <p className={styles.error} role="alert">项目任务读取失败：{readError}。请刷新重试。</p> : !data ? <ListSkeleton label="正在读取本项目任务…" rows={4}/> : !denied && <>

      {(view === "tasks" || view === "all") && g0Tasks.length > 0 && <details className={styles.g0Group}><summary>立项评审留下的待办 <span>{g0Tasks.length}</span></summary><section className={styles.panel} aria-label="立项决定留下的待办">{<div className={styles.cards}>{g0Tasks.map(item => {
        const linked = item.task ?? data.tasks.find(row => row.g0_open_item?.id === item.id && row.g0_open_item.decision_id === item.decision_id), readable = !!linked && data.tasks.some(row => row.id === linked.id);
        return <article className={styles.g0Item} key={item.id} id={"openItem-" + item.id} tabIndex={-1}><header className={styles.heading}><h4>{item.title}</h4><span className={styles.badge}>待办</span></header>{item.note && <p>{item.note}</p>}<p className={styles.note}>原安排负责人 {name(item.owner_id)} · 原安排期限 <time dateTime={item.due_date}>{item.due_date}</time></p><p className={styles.note}>固定决定 {item.decision_id}</p>{linked ? <><p>已接续任务 · v{linked.revision} · {states[linked.state]}</p><Button type="button" size="sm" variant="outline" disabled={!editable || !readable} onClick={() => chooseG0Task(item)}>选中关联任务</Button>{!readable && <p className={styles.note}>关联任务当前不可读，请刷新或核对项目可见范围。</p>}</> : <Button type="button" size="sm" variant="outline" disabled={!editable} onClick={() => continueG0(item)}>接续任务草稿</Button>}<details className={styles.details}><summary>固定事项与原始来源</summary><p>事项 {item.id} · 决定 {item.decision_id}</p><p>{item.source.kind === "question" ? "原问题" : "原规格"} {item.source.id}</p>{linked && <p>关联任务 {linked.id}</p>}</details></article>;
      })}</div>}</section></details>}
      {(view === "tasks" || view === "all") && <section className={styles.taskPanel} aria-label="当前项目任务"><h3 className="sr-only">当前任务</h3>
        <OnboardingHint hintKey="project_tasks"/>
        {frameworkStages.length > 0 && <ol className={styles.stageStrip} aria-label="NPI 阶段">{frameworkStages.map(key => { const count = entries.filter(entry => entry.phase === key).length, current = key === currentStage?.key; return <li key={key}><button type="button" aria-pressed={phaseFilter === key} data-current={current || undefined} title={phaseFilter === key ? "显示全部阶段" : "只看这个阶段"} onClick={() => setFilter("phase", phaseFilter === key ? "" : key)}><strong>{phases.get(key) ?? key}</strong><span>{current ? `当前 · ${count} 项` : `${count} 项`}</span></button></li>; })}</ol>}
        <div className={styles.taskToolbar}>
          <div className={styles.viewTabs} role="group" aria-label="任务视图">
            <button type="button" ref={allViewsTab} className={styles.viewTab} aria-pressed={!activeView} onClick={() => applyView()}>全部任务</button>
            {views.map(value => <span className={styles.viewTabItem} key={value.id} data-current={value.id === activeViewId || undefined}><button type="button" className={styles.viewTab} aria-pressed={value.id === activeViewId} onClick={() => applyView(value)}>{value.name}{value.id === activeViewId && viewModified && <span className={styles.modifiedDot} title="有未保存的更改"/>}</button>{value.id === activeViewId && <ViewMenu name={value.name} modified={viewModified} onRename={viewName => changeView(value.id, { name: viewName })} onUpdate={() => changeView(value.id, taskView)} onDelete={() => deleteView(value.id)}/>}</span>)}
            {savedViews && !savedViews.ok && views.length > 0 && <span className={styles.viewNote} title="浏览器没有保存这些视图，关闭页面后不再保留">未存到本机</span>}
          </div>
          <div className={styles.taskTools}>
            <FilterMenu fields={filterFields} filters={taskView.filters} onPick={setFilter} quick={quickStage}/>
            <DisplayMenu display={taskView.display} onChange={setDisplay} groupable={layout === "list"}/>
            <span className={styles.toolDivider} aria-hidden="true"/>
            <div className={styles.viewSwitch} role="group" aria-label="任务显示方式"><button type="button" aria-pressed={layout === "list"} onClick={() => setLayout("list")}><List size={14} aria-hidden="true"/>列表</button><button type="button" aria-pressed={layout === "board"} onClick={() => setLayout("board")}><Columns size={14} aria-hidden="true"/>看板</button><button type="button" aria-pressed={layout === "calendar"} onClick={() => setLayout("calendar")}><CalendarBlank size={14} aria-hidden="true"/>日历</button><button type="button" aria-pressed={layout === "timeline"} onClick={() => setLayout("timeline")}><Rows size={14} aria-hidden="true"/>时间线</button></div>
            <label className={styles.search}><MagnifyingGlass size={14} aria-hidden="true"/><input aria-label="搜索项目任务" type="search" placeholder="搜索任务" value={query} onChange={event => setQuery(event.target.value)}/></label>{view === "tasks" && <><span className={styles.taskCount}>{planTasks.length + visibleTasks.length} 项</span>{onAskPai && <Button size="sm" variant="outline" className={styles.askPai} title="让小Pai拆解" onClick={() => onAskPai(`请围绕当前项目「${data.project.name}」${currentStage ? `（当前阶段：${phases.get(currentStage.key) ?? currentStage.key}）` : ""}的任务（尚未分派 ${planTasks.length} 项、已分派或进行中 ${data.tasks.length} 项），列出可执行的子任务拆解建议（包含具体交付物、建议角色与前后置依赖），交我核对后再逐条确认创建。`)}><Sparkle aria-hidden="true"/>让小Pai拆解</Button>}<Button size="sm" variant="outline" disabled={!editable} onClick={() => select("work.task.create")}><Plus aria-hidden="true"/>新建任务</Button><ToolbarMenu label={<DotsThree size={16} weight="bold" aria-hidden="true"/>} triggerLabel="更多任务操作" triggerClassName={`${menuStyles.toolButton} ${styles.moreTrigger}`} panelLabel="更多任务操作" panelClassName={styles.morePanel}>{close => {
              const item = (icon: ReactNode, text: string, onClick: () => void, disabled = false) => <button type="button" role="menuitem" data-menu-item className={menuStyles.item} disabled={disabled} onClick={() => { close(); onClick(); }}>{icon}<span>{text}</span></button>;
              return <div className={menuStyles.list}>
                {!showEditor && Boolean(local.taskId || local.draft.title || local.draft.factSummary) && item(<PencilSimpleLine size={14} aria-hidden="true"/>, "继续编辑", () => setEditorOpen(true))}
                {item(<ClipboardText size={14} aria-hidden="true"/>, "写周报", () => select("work.status_update.create"), !editable)}
                <hr className={menuStyles.rule}/>
                {hasChanges && item(<ArrowsLeftRight size={14} aria-hidden="true"/>, "改派与合并", () => setPanel("changes"))}
                {item(<Notebook size={14} aria-hidden="true"/>, "周报记录", () => setPanel("updates"))}
                <hr className={menuStyles.rule}/>
                {item(<ArrowClockwise size={14} aria-hidden="true"/>, "刷新任务", () => setAttempt(v => v + 1), busy)}
                <span className={styles.moreExport}><ExportButton exportUrl={exportHref("project", { categoryId, productId }, projectId)} label="导出 Excel"/></span>
              </div>;
            }}</ToolbarMenu></>}
          </div>
        </div>
        {view === "tasks" && data && !canWrite && <p className={styles.note} role="status">你在本项目只能查看任务。需要编辑权限请联系品类负责人。</p>}
        {(filtering || viewModified) && <div className={styles.filterBar} role="group" aria-label="当前筛选">
          {activeFilterFields.map(field => <FilterChip key={field.key} field={field} fields={filterFields} filters={taskView.filters} onPick={setFilter}/>)}
          {filtering && <button type="button" className={styles.clearFilters} onClick={clearFilters}>清除</button>}
          <span className={styles.filterBarEnd}>
            {filtering && view !== "tasks" && <span className={styles.taskCount}>匹配 {planTasks.length + visibleTasks.length} 项</span>}
            {viewModified && activeView && <button type="button" className={styles.clearFilters} onClick={() => applyView(activeView)}>还原</button>}
            {viewModified && activeView && <button type="button" className={styles.saveChanges} onClick={() => changeView(activeView.id, taskView)}>保存更改</button>}
            {viewModified && <SaveViewMenu suggestion={suggestViewName(taskView.filters, filterFields, views)} disabled={viewLimitReached(views)} onSave={saveView}/>}
          </span>
        </div>}
        {view === "tasks" && (savedLine || (notice && notice !== "已保存。")) && <p className={styles.noticeLine} role="status" data-tone={savedLine && (!notice || notice === "已保存。") ? "success" : undefined}>{savedLine && (!notice || notice === "已保存。") ? savedLine : notice}</p>}
        {!plan ? <p className={styles.note} role="status">正在读取计划任务…</p> : plan.error ? <p className={styles.error} role="status">计划任务暂不可读：{plan.error}</p> : null}
        <div className={[styles.taskList, ...hidden.map(key => styles[`hide-${key}`])].join(" ")}>
          {layout === "list" ? taskGroups ? <>{taskGroups.filter(group => showEmptyStages || !(groupBy === "phase" && group.items.length === 0 && group.key !== currentStage?.key)).map(group => { const real = group.items.filter(entry => entry.actual), done = real.filter(entry => entry.state === "completed" || entry.state === "cancelled").length; const stageGroup = groupBy === "phase"; const folded = stageGroup && (foldedStages[group.key] ?? (group.key !== "" && taskGroups.filter(other => other.items.length > 0).length > 1 && real.length > 0 && done === real.length && group.items.length === real.length && group.key !== currentStage?.key)); return <Fragment key={group.key}>{stageGroup ? <h4 className={`workspace-group-head ${styles.stageHead}`} data-current={group.key === currentStage?.key || undefined} data-empty={group.items.length === 0 || undefined} title={group.items.length === 0 ? "这个阶段还没有任务" : undefined}><button type="button" aria-expanded={!folded} onClick={() => setFoldedStages(value => ({ ...value, [group.key]: !folded }))}><CaretDown size={12} aria-hidden="true" className={styles.stageCaret}/>{group.label}{group.key === currentStage?.key && <span className={styles.stageNow}>当前阶段</span>}<span>{group.items.length}</span></button>{real.length > 0 && <span className={styles.stageProgress} title={`已完成 ${done}/${real.length}`}><i style={{ width: `${(done / real.length) * 100}%` }}/></span>}{real.length > 0 && <span className={styles.stageCount}>{done}/{real.length}</span>}</h4> : <h4 className="workspace-group-head">{groupBy === "state" && <TaskStateIcon state={group.key} label={group.label}/>}{group.label}<span>{group.items.length}</span></h4>}{!folded && group.items.map(entry => entry.node)}{!folded && stageGroup && group.items.length === 0 && group.key === currentStage?.key && <p className={styles.stageEmpty}>这个阶段还没有任务。可以让小Pai 按框架拆出建议任务，逐条确认后加入；也可以手动新建。</p>}</Fragment>; })}{(() => { const empty = groupBy === "phase" ? taskGroups.filter(group => group.items.length === 0 && group.key !== currentStage?.key) : []; return empty.length > 0 && <button type="button" className={styles.emptyStages} aria-expanded={showEmptyStages} onClick={() => setShowEmptyStages(value => !value)}>{showEmptyStages ? <CaretDown size={12} aria-hidden="true"/> : <CaretRight size={12} aria-hidden="true"/>}{showEmptyStages ? "收起没有任务的阶段" : `${empty.map(group => group.label).join("、")} 还没有任务`}</button>; })()}</> : taskRows : layout === "calendar" ? calendarEvents.length > 0 && <div className={styles.calendar}><MonthCalendar label="任务日历" events={calendarEvents}/></div> : layout === "timeline" ? (timelineLanes.length ? <div className={styles.calendar}><div className={`workspace-segmented ${styles.timelineGroup}`} role="group" aria-label="时间线分组">{([["stage", "按阶段"], ["discipline", "按专业"], ["assignee", "按负责人"]] as const).map(([key, label]) => <button type="button" key={key} aria-pressed={timelineBy === key} onClick={() => setTimelineBy(key)}>{label}</button>)}</div><Swimlanes label="任务时间线" laneHeading={{ stage: "阶段", discipline: "专业", assignee: "负责人" }[timelineBy]} lanes={timelineLanes} legend={timelineLegend}/></div> : <p className={styles.empty}>还没有带日期的任务。给任务填上工期和前置任务，或采用计划后，这里会排出时间线。</p>) : <div className={styles.board} aria-label="任务看板">{lanes.map(lane => {
            const planned = lane.key === "pending" ? planTasks : [], actual = visibleTasks.filter(row => lane.states.includes(row.state));
            return <section className={styles.lane} key={lane.key} aria-label={lane.label}><header><h4>{lane.label}</h4><span>{planned.length + actual.length}</span></header>{taskRows.filter(row => [...planned, ...actual].some(task => task.id === row.key))}{!planned.length && !actual.length && <p className={styles.laneEmpty}>暂无任务</p>}</section>;
          })}</div>}
        {layout !== "board" && visibleTasks.length === 0 && planTasks.length === 0 && plan && !plan.error && <p className={styles.empty}>{narrowed ? "暂无匹配任务" : "还没有任务。项目负责人采用计划或新建并分派后，任务会出现在这里。"}</p>}
        </div>
      </section>}
      {view === "all" && hasChanges ? <details className={styles.details}><summary>已开始任务的改派与合并</summary><TaskChanges api={api} scope={scope} data={data} disabled={!editable} onSaved={refreshAll}/></details> : null}
      {(view === "plan" || view === "all") && planSection !== "commitments" && <ProjectCoordination data={data} principalId={principalId} disabled={!editable} onAction={select}/>}
      {view === "all" && showEditor && editor}
      {(view === "plan" || view === "all") && planSection !== "resources" && <><ExternalWaits api={api} scope={scope} tasks={data.tasks.filter(row => ["proposed", "assigned", "accepted", "in_progress"].includes(row.state)).map(row => ({ id: row.id, revision: row.revision, title: row.title }))} readVersion={readVersion + attempt} onRefresh={() => { setAttempt(value => value + 1); void onRefresh?.(); }}/>
</>}
      {view === "all" && <details className={styles.details}><summary>周报记录</summary>{updatesList}</details>}
    </>}
    {view !== "all" && showEditor && !denied ? <DetailSheet title={workOperationNames[local.operation]} onClose={() => { if (!busy) { setEditorOpen(false); onCloseEditor?.(); } }}>
      {readError ? <div className={styles.error} role="alert"><p>项目任务读取失败：{readError}</p><Button size="sm" variant="outline" disabled={busy} onClick={() => setAttempt(value => value + 1)}>重新读取当前任务</Button></div> : !data && !local.pending && <p role="status">正在读取当前任务资料…</p>}
      {!storageOk && hydrated && <Button type="button" variant="outline" onClick={() => saveEvent(localRef.current)}>重试本机保存</Button>}
      {editor}{messages}{actionState}
    </DetailSheet> : !detailOpen && actionState}
  </div>;
}
