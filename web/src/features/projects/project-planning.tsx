"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowClockwise, ArrowsClockwise, CalendarBlank, CheckCircle, PencilSimple, Plus, Sparkle, X } from "@phosphor-icons/react";
import styles from "./project-plan-compact.module.css";
import { ProjectForecastRefresh } from "./project-forecast-refresh";
import { PlanAlternatives } from "./project-plan-alternatives";
import { ResourceInputs, ResourceResults } from "./project-plan-resources";
import { draftFromPlan, draftFromStandardPlan, frameworkDiffLabel } from "@/lib/project-plan-view";
import { PlanTaskEditor } from "./plan-task-editor";
import { PlanBoard } from "./plan/plan-board";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/list-states";
import { OverflowMenu } from "@/components/ui/overflow-menu";
import { blankProjectDraft, buildSchedule, planSourceReads, disciplineNames, durationText, forecastReasonNames, forecastWarningNames, utcText, weekdayNames, type ApplyPlanPayload, type NpiPlanning, type PlanForecast, type PlanProposal, type PreparedProject, type Project, type ProjectApi, type ProjectCommand, type ProjectDraft, type ProjectList, type ProposePlanPayload, type ScheduleInput, type SourceRead, type WaitingProject } from "@/lib/project-plan-view";
import { planningStorageKey, projectCreationMoved, restorePlanningDraft } from "./project-planning-state";

type Props = { compact?: boolean; product: { id: string; name: string; purpose: string; revision: number }; categoryId?: string; projectId?: string; principalId: string; api: ProjectApi; onSaved: () => void | Promise<void> };
type Receipt = { id: string; subject_type: string; subject_id: string };
type PlanOperation = Exclude<ProjectCommand["operation"], "project.create">;
const receiptTypes: Record<PlanOperation, string> = { "work.plan.propose": "plan_proposal", "work.plan.apply": "plan_revision" };
const successMessages: Record<PlanOperation, string> = {
  "work.plan.propose": "计划草稿已保存，可以对比后采用。",
  "work.plan.apply": "新计划已采用。",
};

function CalendarSnapshot({ value, basis }: { value: ScheduleInput; basis?: PlanForecast["calendar_basis"] }) {
  const minuteText = (minute: number) => `${String(Math.floor(minute / 60)).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}`;
  return <section className="min-w-0 rounded-lg border border-border p-3 text-sm" aria-label="工作日历"><h4 className="font-medium">工作日历</h4><dl className="mt-2 space-y-2"><div><dt className="subtle">计划开始时间</dt><dd className="break-words">{utcText(value.start)}</dd></div><div><dt className="subtle">时区</dt><dd className="break-words">{value.calendar.timezone} · {value.calendar.version}</dd></div><div><dt className="subtle">每周工作日</dt><dd className="break-words">{value.calendar.working_weekdays.map(day => `周${weekdayNames[day]}`).join("、")}</dd></div><div><dt className="subtle">每日工作时段（本地时刻）</dt><dd className="break-words">{value.calendar.intervals.map(interval => `${minuteText(interval.start_minute)}–${minuteText(interval.end_minute)}`).join("；")}</dd></div><div><dt className="subtle">额外休息日期（本地日期）</dt><dd className="break-words">{value.calendar.holidays.join("、") || "未声明额外休息日期"}</dd></div></dl><p className="subtle mt-3">{basis ? [basis.basis_label, basis.shift_basis].filter(Boolean).join(" · ") : ""}</p></section>;
}

function Forecast({ value }: { value: PlanForecast }) {
  const names = new Map(value.tasks.map(task => [task.key, task.title]));
  return <div className="min-w-0 space-y-4">
    <div className="rounded-lg border border-border bg-muted/40 p-3 text-sm"><p className="font-medium">全部任务预测完成区间</p><p className="mt-1 break-words">{utcText(value.earliest_finish)} ～ {utcText(value.latest_finish)}</p><p className="subtle mt-2 break-words">{value.calendar_basis?.basis_label ?? "工作日历"} · {value.calendar_ref.timezone} · {value.calendar_ref.version}。区间上界来自最高工时估计，不代表截止日期；未考虑资源预约。</p></div>
    {value.warnings.length > 0 && <ul className="subtle list-inside list-disc">{value.warnings.map(warning => <li key={warning}>{forecastWarningNames[warning] ?? "预测条件有变化，需要重新计算"}</li>)}</ul>}
    <div className="min-w-0 space-y-3">{value.tasks.map(task => <details key={task.key} className="min-w-0 border-b border-border py-2">
      <summary className="grid cursor-pointer grid-cols-[minmax(120px,1fr)_auto] items-center gap-3 text-xs"><span>{task.title}</span><span className="subtle">{utcText(task.latest_finish)}</span></summary><p className="subtle mt-2">{disciplineNames[task.discipline]} · {durationText(task.duration_min_minutes, task.duration_max_minutes)}</p>
      <dl className="mt-3 grid min-w-0 gap-x-3 gap-y-1 text-sm sm:grid-cols-[auto_minmax(0,1fr)]"><dt className="subtle">最低估时下的开始 / 完成</dt><dd className="break-words">{utcText(task.earliest_start)} / {utcText(task.earliest_finish)}</dd><dt className="subtle">最高估时下的开始 / 完成</dt><dd className="break-words">{utcText(task.latest_start)} / {utcText(task.latest_finish)}</dd><dt className="subtle">估计依据</dt><dd className="whitespace-pre-wrap break-words">{task.estimate_source ?? "尚未记录"}</dd><dt className="subtle">前置任务</dt><dd className="break-words">{task.depends_on.map(key => names.get(key) ?? key).join("；") || "无"}</dd></dl>
      {task.unknown_reasons.length > 0 && <p className="mt-3 break-words rounded-lg bg-muted p-2 text-sm">无法精确预测：{task.unknown_reasons.map(reason => forecastReasonNames[reason] ?? "预测条件待确认").join("；")}{task.blocked_by.length > 0 ? `。受前置任务影响：${task.blocked_by.map(key => names.get(key) ?? key).join("；")}` : ""}</p>}
    </details>)}</div>
  </div>;
}


function TimelineFacts() {
  return <dl className="grid gap-2 text-sm sm:grid-cols-3"><div><dt className="subtle">批准基线</dt><dd>在“阶段与门禁”中查看</dd></div><div><dt className="subtle">截止日期</dt><dd>在各任务上查看</dd></div><div><dt className="subtle">实绩</dt><dd>请查看下方任务与执行记录</dd></div></dl>;
}

export function ProjectPlanning(props: Props) {
  return <ProjectPanel key={`${props.principalId}:${props.product.id}:${props.projectId ?? ""}`} {...props}/>;
}

function ProjectPanel({ compact = false, product, categoryId, projectId = "", principalId, api, onSaved }: Props) {
  const storageKey = planningStorageKey(principalId, product.id, projectId);
  const [draft, setDraft] = useState(() => ({ ...blankProjectDraft(product.purpose), projectId }));
  const [projects, setProjects] = useState<Project[]>([]);
  const [npi, setNpi] = useState<NpiPlanning | null>(null);
  const [executionRecipient, setExecutionRecipient] = useState("");
  const [npiError, setNpiError] = useState("");
  const [pending, setPending] = useState<WaitingProject | null>(null);
  const [preview, setPreview] = useState<PreparedProject | null>(null);
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [loading, setLoading] = useState(true);
  const [editorOpen, setEditorOpen] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  const [planIssues, setPlanIssues] = useState<{code:string;key?:string}[]>([]);
  const [notice, setNotice] = useState("");
  const [hidden, setHidden] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [rejected, setRejected] = useState(false);
  const alive = useRef(true);
  const lock = useRef(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLElement | null>(null);
  const project = projects.find(item => item.id === draft.projectId);
  const editable = ready && !busy && !pending && !preview;
  const owner = project?.owner_id === principalId;

  const refresh = useCallback(async () => {
    setLoading(true); setProjects([]); setHidden(0); setHasMore(false);
    setNpi(null); setNpiError(""); setExecutionRecipient("");
    try {
      const planned = await api<ProjectList>(`v1/products/${product.id}/projects${projectId ? `/${projectId}` : ""}`);
      if (projectId && (planned.items.length !== 1 || planned.items[0].id !== projectId)) throw new Error("项目资料没能完整读取，请刷新。");
      if (!alive.current) return;
      setProjects(planned.items); setHidden(planned.unavailable_count); setHasMore(planned.has_more);
      if (projectId) {
        try {
          const value = await api<NpiPlanning>(`v1/products/${product.id}/projects/${projectId}/npi`);
          if (alive.current && value.project_id === projectId) setNpi(value);
        } catch (failure) {
          if (alive.current) setNpiError((failure as Error).message);
        }
      }
    } catch (failure) { if (alive.current) setProjects([]); throw failure; }
    finally { if (alive.current) setLoading(false); }
  }, [api, product.id, projectId]);

  useEffect(() => {
    alive.current = true;
    void Promise.resolve().then(() => { if (alive.current) return refresh(); }).catch(failure => { if (alive.current) setError(failure.message); });
    void Promise.resolve().then(() => {
      if (!alive.current) return;
      try {
        const saved = localStorage.getItem(storageKey);
        const local = restorePlanningDraft(JSON.parse(saved ?? (projectId ? localStorage.getItem(planningStorageKey(principalId, product.id)) : null) ?? "null"), product.id, projectId);
        if (local) {
          setDraft(local.draft); setPending(local.pending);
          if (local.retiredCreation) {
            setNotice(projectCreationMoved);
          }
          if (local.retiredCreation || (projectId && !saved)) localStorage.setItem(storageKey, JSON.stringify({ draft: local.draft, pending: local.pending }));
        }
      } catch { /* Optional local storage does not alter server authority. */ }
      setReady(true);
    });
    return () => { alive.current = false; };
  }, [refresh, storageKey, product.id, projectId, principalId]);
  useEffect(() => { if (preview) dialog.current?.showModal(); }, [preview]);

  function remember(next: ProjectDraft, waiting: WaitingProject | null) {
    try { localStorage.setItem(storageKey, JSON.stringify({ draft: next, pending: waiting })); } catch { /* Online actions remain available. */ }
  }
  function edit(next: ProjectDraft) { setDraft(next); remember(next, pending); }
  function waitFor(value: WaitingProject | null) { setPending(value); remember(draft, value); }
  function closePreview() { dialog.current?.close(); setPreview(null); trigger.current?.focus(); }
  function command(operation: PlanOperation, payload: ProposePlanPayload | ApplyPlanPayload, sources: SourceRead[]): ProjectCommand {
    return { command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), operation, product_id: product.id, expected_revision: product.revision, source_read_set: sources.map(read => ({ ...read })), payload };
  }
  async function run(waiting: WaitingProject, element?: HTMLElement) {
    if (lock.current) return;
    const request = waiting.command;
    if (request.operation === "project.create") { waitFor(null); closePreview(); setNotice(projectCreationMoved); return; }
    if (projectId && (!("project_id" in request.payload) || request.payload.project_id !== projectId)) { setError("这次提交属于其他项目，不能在这里保存。"); return; }
    lock.current = true; setBusy(true); setError(""); setNotice(""); setRejected(false);
    if (element) trigger.current = element;
    waitFor(waiting);
    let committed = false;
    try {
      if (waiting.stage === "preview") {
        const value = await api<PreparedProject>("v1/commands/preview", request);
        if (!value.command || value.command.product_id !== product.id || value.command.operation !== request.operation || value.command.command_id !== request.command_id || value.command.idempotency_key !== request.idempotency_key || !("project_id" in value.command.payload) || !("project_id" in request.payload) || value.command.payload.project_id !== request.payload.project_id || !value.confirmation_token || value.review?.operation !== request.operation || !value.review.effect || !value.review.name || !value.review.forecast || !value.review.input_snapshot) throw new Error("检查没有完成，请重试。");
        if (!alive.current) return;
        waitFor(null); setPreview(value);
      } else {
        const receipt = await api<Receipt>("v1/commands", request);
        if (!receipt.id || receipt.subject_type !== receiptTypes[request.operation] || !receipt.subject_id) throw new Error("还不确定是否保存成功，请重试这次提交。");
        committed = true;
        if (!alive.current) return;
        waitFor(null); closePreview();
        setNotice(successMessages[request.operation]); setEditorOpen(false);
        await refresh(); await onSaved();
      }
    } catch (failure) {
      if (!alive.current) return;
      const failed = failure as Error & { status?: number; detail?:{issues?:{code:string;key?:string}[]} };
      setPlanIssues(Array.isArray(failed.detail?.issues) ? failed.detail.issues : []);
      if (!committed) setRejected([400, 401, 403, 404, 409, 422].includes(failed.status ?? 0));
      if (!committed && waiting.stage === "execute") closePreview();
      if (failed.status === 401 || failed.status === 403) setProjects([]);
      setError(committed ? "已保存，但没能刷新结果，请手动刷新。" : failed.message);
    } finally { lock.current = false; if (alive.current) setBusy(false); }
  }
  function proposePlan() {
    if (!project || !owner) { setError("请先选择本人负责的项目。"); return; }
    if (project.source_status !== "current") { setError("产品定义的依据已变化，请先更新定义。"); return; }
    try {
      if (draft.reason.trim().length < 3 || draft.reason.length > 2000) throw new Error("请填写计划说明（3–2000 字）。");
      const payload: ProposePlanPayload = { project_id: project.id, expected_project_revision: project.revision, base_plan_id: draft.basePlanId ?? null, resource_demands: draft.resources ?? [], schedule: buildSchedule(draft), reason: draft.reason.trim(), ...(draft.activateWork ? {activate_work:true} : {}), ...(draft.npiBasis ? {npi: JSON.parse(draft.npiBasis) as Record<string, unknown>} : {}) };
      setPlanIssues([]);
      const reads = planSourceReads(payload.npi, project.plan?.input_snapshot?.npi?.checked.source_read_set ?? project.required_source_read_set);
      void run({ stage: "execute", command: command("work.plan.propose", payload, reads) });
    } catch (failure) { setError((failure as Error).message); }
  }
  function applyPlan(target: Project, proposal: PlanProposal, element: HTMLElement) {
    const payload: ApplyPlanPayload = { project_id: target.id, proposal_id: proposal.id, expected_project_revision: target.revision };
    void run({ stage: "preview", command: command("work.plan.apply", payload, proposal.input_snapshot.npi?.checked.source_read_set ?? target.required_source_read_set) }, element);
  }
  function applySandboxToDraft(target: Project, deltaMinutesByKey: Record<string, number>, summaryReason: string) {
    if (target.owner_id !== principalId) return;
    const base = draftFromPlan(draft, target);
    const adjustedTasks = base.tasks.map(task => {
      const delta = deltaMinutesByKey[task.key] ?? 0;
      if (!delta) return task;
      const minVal = task.minimum ? Math.max(60, Number(task.minimum) + delta) : Math.max(60, 480 + delta);
      const maxVal = task.maximum ? Math.max(minVal, Number(task.maximum) + delta) : Math.max(minVal, minVal + 480);
      return {
        ...task,
        minimum: String(minVal),
        maximum: String(maxVal),
        basis: "human_estimate",
      };
    });
    edit({ ...base, tasks: adjustedTasks, reason: summaryReason });
    setEditorOpen(true);
    setNotice("已将关键路径沙盒方案载入计划编排草稿，核对后点击「保存并计算预测」即可生成对比候选。");
  }
  function openStandardSkeleton() {
    const target = scoped ?? project;
    if (!target || !npi?.standard_plan || target.owner_id !== principalId) return;
    edit(draftFromStandardPlan(draft, target, npi.standard_plan));
    setEditorOpen(true);
    setNotice("已载入本品类标准 NPI 任务与阶段里程碑骨架，可按需微调工时后提交。");
  }
  function applyStandardPlan(element: HTMLElement) {
    const target = scoped ?? project;
    if (!target || !npi?.standard_plan || target.owner_id !== principalId) { setError("请由项目负责人本人确认采用计划。"); return; }
    if (target.source_status !== "current") { setError("产品定义的依据已变化，请先更新定义。"); return; }
    try {
      const preparedDraft = draftFromStandardPlan(draft, target, npi.standard_plan);
      const draftPayload: ProposePlanPayload = {
        project_id: target.id,
        expected_project_revision: target.revision,
        base_plan_id: target.plan?.id ?? null,
        resource_demands: [],
        schedule: buildSchedule(preparedDraft),
        npi: structuredClone(npi.standard_plan.npi),
        activate_work: true,
        ...(executionRecipient ? { execution_recipient_id: executionRecipient } : {}),
        reason: npi.framework
          ? "采用本品类标准确定性 NPI 流程计划"
          : `补挂品类发布框架 v${npi.new_framework?.revision ?? 1} 并采用标准确定性 NPI 计划`,
      };
      const payload: ApplyPlanPayload = {
        project_id: target.id,
        draft: draftPayload,
        expected_project_revision: target.revision,
      };
      setPlanIssues([]);
      const reads = planSourceReads(draftPayload.npi, target.plan?.input_snapshot?.npi?.checked.source_read_set ?? target.required_source_read_set);
      void run({ stage: "preview", command: command("work.plan.apply", payload, reads) }, element);
    } catch (failure) {
      setError((failure as Error).message);
    }
  }
  function prepareFrameworkUpgrade() {
    const target = npi?.new_framework;
    const old = npi?.framework;
    if (!project?.plan || !target || !old || !owner) return;
    const candidate = draftFromPlan(draft, project);
    if (!candidate.npiBasis) return;
    type Source = { kind: string; id: string; revision: number };
    const basis = JSON.parse(candidate.npiBasis) as {
      framework_id: string; framework_revision: number; tasks: Record<string, { sources: Source[] }>;
    };
    basis.framework_id = target.id;
    basis.framework_revision = target.revision;
    for (const task of Object.values(basis.tasks)) {
      for (const source of task.sources) {
        if (source.kind === "framework_outcome" && source.id === old.id) {
          source.id = target.id;
          source.revision = target.revision;
        }
      }
    }
    edit({ ...candidate, npiBasis: JSON.stringify(basis, null, 2), reason: "升级到新版框架" });
    setEditorOpen(true);
    setNotice("已按新版框架准备计划草稿，请补齐差异后提交。");
  }
  async function retryNpi() {
    if (lock.current || !npi?.generation?.retry_available) return;
    lock.current = true;
    setBusy(true);
    setNpiError("");
    try {
      await api(`v1/products/${product.id}/projects/${npi.project_id}/npi/retry`, {
        expected_project_revision: npi.project_revision,
        previous_run_id: npi.generation.run_id,
      });
      await refresh();
    } catch (failure) {
      if (alive.current) setNpiError((failure as Error).message);
    } finally {
      lock.current = false;
      if (alive.current) setBusy(false);
    }
  }
  function addTask() {
    // A new task must never inherit a removed task's commitments or lineage.
    edit({ ...draft, tasks: [...draft.tasks, { key: `task-${crypto.randomUUID()}`, title: "", discipline: "engineering", depends_on: [], minimum: "", maximum: "", basis: "" }] });
  }


  const showEditor = !!pending || (editorOpen ?? false);
  const scoped = projectId ? projects.find(item => item.id === projectId) : undefined;
  const generation = npi?.generation, candidate = generation?.candidate;
  const firstPlanPending = !!npi?.framework && !projects[0]?.plan;
  const standardPlan = npi?.standard_plan ?? null;
  const modeLabel = (npi?.activation_mode ?? standardPlan?.activation_mode) === "stage_gated" ? " · 按门禁逐级解锁" : "";
  const frameworkLabel = npi?.framework ? `${npi.framework.project_type === "derivative" ? "派生" : "新品"}框架 · ${npi.path === "light" ? "轻量路径" : "完整路径"}${modeLabel}` : "";
  const editBlocked = Boolean(npi?.framework && !draft.npiBasis && !standardPlan);
  const stateParts: ReactNode[] = projectId
    ? !scoped ? [loading ? "正在读取计划…" : "计划暂不可读"] : [
      <strong key="state">{scoped.plan ? "已采用" : "还没有计划"}</strong>,
      scoped.plan ? `${scoped.plan.forecast.tasks.length} 项任务` : "",
      scoped.plan ? frameworkLabel : "",
      scoped.proposals.length ? `${scoped.proposals.length} 份草稿待比较` : "",
      scoped.owner_id !== principalId ? "仅查看" : "",
    ].filter(Boolean)
    : [<strong key="state">工作计划</strong>, loading ? "正在读取…" : `${projects.length} 个项目`];
  const generationText = candidate ? "小Pai 已起草好计划，等你确认"
    : generation?.state === "failed" ? "小Pai 没能起草计划"
    // A run that ended (partial/completed) without a candidate produced no plan; "待补充" read as progress.
    : generation && ["partial", "completed"].includes(generation.state) ? "小Pai 这次没有起草出计划，可以重试或手动编排"
    : generation ? (({ queued: "小Pai 正在排队起草计划…", running: "小Pai 正在起草计划…", cancelled: "小Pai 的起草已取消", reverted: "小Pai 的起草已撤回" } as Record<string, string>)[generation.state] ?? "小Pai 起草状态未知")
    : "等待小Pai 起草计划";
  const generationReason = generation?.reason ? (/^[A-Z0-9_]+$/.test(generation.reason) ? (generation.reason === "SOURCE_UNAVAILABLE" ? "需要的资料暂时读不到，请稍后重试。" : "原因未知，请重试。") : generation.reason) : "";
  const reload = () => { setError(""); void refresh().catch(failure => setError(failure.message)); };
  return <section className={styles.planRoot} aria-label="项目与计划">
    <h2 className="sr-only">工作计划</h2>
    <header className={styles.planHeader}>
      <p className={styles.planState} role={loading ? "status" : undefined}>{stateParts.map((part, index) => <span key={index}>{part}</span>)}</p>
      <div className={styles.planActions}>
        <Button size="sm" variant={showEditor || scoped?.plan || candidate || standardPlan || editBlocked || !projectId ? "outline" : "default"} title={editBlocked && !showEditor ? "按框架编排的计划由小Pai 起草" : undefined} disabled={busy || !!pending || !!preview || editBlocked} aria-expanded={showEditor} aria-controls={`project-editor-pane-${product.id}`} onClick={() => {
          if (!showEditor && npi?.framework && !draft.npiBasis && standardPlan && (scoped ?? project)) {
            edit(draftFromStandardPlan(draft, (scoped ?? project)!, standardPlan));
          }
          setEditorOpen(!showEditor);
        }}><CalendarBlank/>{showEditor ? "收起编排" : projectId && scoped && !scoped.plan ? standardPlan || candidate ? "自己编排" : "编排计划" : "编辑计划"}</Button>
        <OverflowMenu label="更多计划操作">
          {project?.plan && owner && <button type="button" role="menuitem" disabled={!editable} onClick={() => { edit(draftFromPlan(draft, project)); setEditorOpen(true); setNotice("已复制当前计划，修改后保存可与原计划对比。"); }}><PencilSimple aria-hidden/>基于当前计划修改</button>}
          {standardPlan && (scoped ?? project) && (scoped ?? project)?.owner_id === principalId && <button type="button" role="menuitem" disabled={!editable} onClick={openStandardSkeleton}><CalendarBlank aria-hidden/>载入品类标准骨架</button>}
          {npi?.framework && npi.new_framework && project?.plan && owner && <button type="button" role="menuitem" disabled={!editable} onClick={prepareFrameworkUpgrade}><ArrowsClockwise aria-hidden/>升级到新版框架</button>}
          {npi?.framework && generation?.retry_available && !firstPlanPending && <button type="button" role="menuitem" disabled={!editable} onClick={() => void retryNpi()}><Sparkle aria-hidden/>让小Pai 重试</button>}
          <button type="button" role="menuitem" disabled={busy || !!preview} onClick={reload}><ArrowClockwise aria-hidden/>刷新</button>
        </OverflowMenu>
      </div>
    </header>

    {npiError && <p role="alert" className={styles.notice} data-tone="danger">{npiError}</p>}
    {npi && !npi.framework && !projects[0]?.plan && <div className={styles.notice} aria-label="项目适用框架" role="status">
      <p>{npi.new_framework && standardPlan ? <>品类已有标准计划：{standardPlan.tasks.length} 项任务<small>{standardPlan.path === "light" ? "轻量路径" : "完整路径"}。可以直接采用，或先按标准骨架微调。</small></> : <>这个项目没有 研发流程模板，计划需要自己编排。{categoryId && <small>以后立项想自动生成计划，请管理员在<a href={`/?area=settings&category=${categoryId}`}>设置 → 研发流程模板</a>确认小Pai 推荐的模板并发布。</small>}</>}</p>
      {npi.new_framework && standardPlan && scoped?.owner_id === principalId && <div className={styles.noticeActions}>
        <label>成果接收人<select value={executionRecipient} disabled={!editable} onChange={event => setExecutionRecipient(event.target.value)}><option value="">暂不分派</option>{npi.execution_recipients?.map(person => <option key={person.id} value={person.id}>{person.name}</option>)}</select></label>
        <Button size="sm" disabled={!editable} onClick={event => applyStandardPlan(event.currentTarget)}>采用品类标准计划</Button>
        <Button size="sm" variant="outline" disabled={!editable} onClick={openStandardSkeleton}>按标准骨架微调</Button>
      </div>}
    </div>}
    {firstPlanPending && <div className={styles.notice} data-tone={candidate || standardPlan ? "primary" : undefined} aria-label="小Pai 起草计划">
      <p>{generationText}{generationReason && <small>{generationReason}</small>}{standardPlan && <small>也可以直接采用品类标准计划（{standardPlan.tasks.length} 项任务{standardPlan.activation_mode === "stage_gated" ? "，过门禁后逐级解锁" : ""}）。</small>}</p>
      <div className={styles.noticeActions}>
        {(candidate || standardPlan) && <label>成果接收人<select value={executionRecipient} disabled={!editable} onChange={event => setExecutionRecipient(event.target.value)}><option value="">暂不分派</option>{npi?.execution_recipients?.map(person => <option key={person.id} value={person.id}>{person.name}</option>)}</select></label>}
        {candidate && <Button size="sm" disabled={!editable} onClick={event => {
          const current = npi?.generation?.candidate;
          if (!current) return;
          const proposed = structuredClone(current.command);
          if ("draft" in proposed.payload && proposed.payload.draft && executionRecipient) {
            proposed.payload.draft.execution_recipient_id = executionRecipient;
          }
          void run({stage: "preview", command: proposed}, event.currentTarget);
        }}>查看并采用计划</Button>}
        {standardPlan && scoped?.owner_id === principalId && <Button size="sm" variant={candidate ? "outline" : "default"} disabled={!editable} onClick={event => applyStandardPlan(event.currentTarget)}>采用品类标准计划</Button>}
        {standardPlan && scoped?.owner_id === principalId && <Button size="sm" variant="outline" disabled={!editable} onClick={openStandardSkeleton}>按标准骨架微调</Button>}
        {generation?.retry_available && <Button size="sm" variant="outline" disabled={!editable} onClick={() => void retryNpi()}>让小Pai 重试</Button>}
      </div>
      {!!generation?.failures.length && <details>
        <summary>{generation.failures.length >= 2 ? "两次检查都没通过，需要负责人处理" : "上次检查发现的问题"}</summary>
        <ul>{generation.failures.at(-1)?.issues.map((issue, index) => <li key={index}>{issue.key ?? "计划"} · {issue.code === "DURATION_UNSUPPORTED" ? "工时缺少已登记的依据" : issue.code}</li>)}</ul>
      </details>}
      {!!candidate?.role_exceptions.length && <details>
        <summary>{candidate.role_exceptions.length} 项分派待处理</summary>
        <ul>{candidate.role_exceptions.map(issue => <li key={issue.task_key}>{issue.task_key} · {issue.role} · {issue.reason === "role_missing" ? "未找到成员" : "对应多位成员"}</li>)}</ul>
      </details>}
    </div>}
    {npi?.framework && npi.new_framework && <div className={styles.notice} aria-label="框架新版本">
      <p>框架有新版本{project?.plan && owner ? "，可在右上角「…」里升级" : ""}</p>
      <details><summary>查看 {npi.differences.length} 项变化</summary>
        <ul>{npi.differences.map(change => <li key={`${change.section}:${change.key}`}>{!change.before ? "新增" : !change.after ? "移除" : "修改"}{change.after?.redline ? "红线" : ""} · {frameworkDiffLabel(change)}</li>)}</ul>
      </details>
    </div>}

    {error && <p role="alert" className={styles.notice} data-tone="danger">{error}</p>}
    {!!planIssues.length && <ul className="space-y-1 text-sm text-destructive" aria-label="框架检查问题">{planIssues.map((issue,index)=><li key={`${issue.code}:${issue.key}:${index}`}>{draft.tasks.find(task=>task.key===issue.key)?.title ?? issue.key ?? "计划"} · {issue.code === "DURATION_UNSUPPORTED" ? "工时缺少已登记的依据" : issue.code}</li>)}</ul>}
    {notice && <p role="status" className={styles.notice}>{notice}</p>}
    {pending && <div className={styles.notice} data-tone="primary"><p>{pending.stage === "preview" ? "需要重试" : "还不确定是否已保存"}<small>填写内容已保留。</small></p><div className={styles.noticeActions}><Button size="sm" disabled={busy} onClick={() => void run(pending)}>重试提交</Button>{(pending.stage === "preview" || rejected) && <Button size="sm" disabled={busy} variant="outline" onClick={() => { waitFor(null); setRejected(false); closePreview(); setEditorOpen(true); setNotice("填写内容已保留。"); }}>返回编辑</Button>}</div></div>}
    {hidden > 0 && <p className="subtle">{hidden} 个项目的来源权限需要重核，项目派生内容暂时隐藏。</p>}
    {hasMore && <p className="subtle">当前显示最近 100 个可见项目。</p>}
    <div className="min-w-0">
      <div id={`project-editor-pane-${product.id}`} hidden={!showEditor} className={styles.editor}>
        <section className="min-w-0" aria-label="计划输入"><div className={styles.editorHead}><h3>编排计划</h3><Button type="button" size="icon-xs" variant="ghost" aria-label="收起编排" disabled={busy || !!pending} onClick={() => setEditorOpen(false)}><X/></Button></div><form noValidate onSubmit={event => { event.preventDefault(); proposePlan(); }}><fieldset disabled={!editable || loading} className="min-w-0">
          <label hidden={!!projectId}>研发项目<select disabled={!!projectId} value={draft.projectId} onChange={event => edit({ ...draft, projectId: event.target.value })}><option value="">选择真实项目</option>{projects.map(item => <option key={item.id} value={item.id}>{item.name}{item.owner_id !== principalId ? " · 仅查看" : ""}{item.plan ? " · 已有计划" : ""}</option>)}</select></label>
          {draft.projectId && !project && !loading && <p className="mb-3 text-sm">你已无法查看原来选的项目，填写内容已保留。</p>}
          {project && <div className={styles.editorContext}><p>产品定义：{project.definition.title} · {project.definition.status === "published" ? "已冻结" : "未冻结"}</p><p className="whitespace-pre-wrap">范围：{project.scope}</p>{!owner && <p>这个项目由其他负责人管理，你可以查看已保存的计划。</p>}{project.plan && <p>修订会保留原有任务与执行记录。</p>}</div>}
          <fieldset disabled={!project || !owner || project.source_status !== "current"} className="min-w-0">
            <label>计划起点（UTC）<input type="datetime-local" step={60} value={draft.startUtc} onChange={event => edit({ ...draft, startUtc: event.target.value })}/></label>
            <details className="mb-4 border-b border-border py-2"><summary className="cursor-pointer text-sm font-medium">工作日历</summary><div className="mt-3"><p className="subtle mb-3">默认每周一至五 09–12、13–17，请按工厂实际日历调整。</p><label>工作日历时区<input maxLength={100} value={draft.timezone} onChange={event => edit({ ...draft, timezone: event.target.value })} placeholder="例如 Asia/Shanghai"/></label><label>日历版本<input maxLength={80} value={draft.calendarVersion} onChange={event => edit({ ...draft, calendarVersion: event.target.value })}/></label><fieldset className="mb-3"><legend className="mb-2 text-sm font-medium">每周工作日</legend><div className="flex flex-wrap gap-2">{weekdayNames.map((name, index) => <label key={index} className="!mb-0 flex items-center gap-1.5 rounded-lg border border-border px-2 py-1.5"><input type="checkbox" className="!m-0 !w-auto" checked={draft.weekdays.includes(index)} onChange={event => edit({ ...draft, weekdays: event.target.checked ? [...draft.weekdays, index].sort() : draft.weekdays.filter(day => day !== index) })}/><span>周{name}</span></label>)}</div></fieldset><label>每日工作时段（每行一段，本地时刻）<textarea maxLength={500} value={draft.intervals} onChange={event => edit({ ...draft, intervals: event.target.value })} placeholder={"09:00-12:00\n13:00-17:00"}/></label><label>额外休息日期（YYYY-MM-DD，每行一天）<textarea maxLength={44000} value={draft.holidays} onChange={event => edit({ ...draft, holidays: event.target.value })} placeholder="未确认的节假日不会自动补入"/></label></div></details>
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2"><h4 className="text-sm font-semibold">任务</h4><Button type="button" size="sm" variant="outline" disabled={draft.tasks.length >= 500} onClick={addTask}><Plus/>新增任务</Button></div><p className="subtle mb-4">工时以分钟计，不确定可以留空。</p>
            <PlanTaskEditor draft={draft} onChange={edit}/>
            {draft.npiBasis && <details className="mt-4">
              <summary className="cursor-pointer text-sm">框架成果与负责角色</summary>
              <label>框架与任务对应<textarea rows={12} value={draft.npiBasis} onChange={event => edit({...draft, npiBasis: event.target.value})} /></label>
            </details>}
            {project && <ResourceInputs api={api} productId={product.id} draft={draft} onChange={edit}/>}<label className="mt-5">计划说明<textarea maxLength={2000} value={draft.reason} onChange={event => edit({ ...draft, reason: event.target.value })} placeholder="说明当前计划的范围、估计依据及未确定事项"/></label><div className={styles.editorFoot}><Button type="submit"><CalendarBlank/>保存并计算预测</Button></div>
          </fieldset>
        </fieldset></form></section>
      </div>
      {projectId ? <section hidden={showEditor} className="min-w-0 space-y-5" aria-label="已保存项目与计划">
        {scoped && (scoped.plan ? <PlanBoard value={scoped.plan.forecast} governance={scoped.governance}/> : firstPlanPending || (npi && !npi.framework) ? null : <EmptyState compact icon={<CalendarBlank/>} title="还没有计划" hint={npi?.framework ? candidate ? "确认小Pai 起草的计划后，时间线会显示在这里。" : generation?.retry_available ? "让小Pai 重试，起草好后会请你确认。" : "小Pai 起草好计划后，会请你确认。" : scoped.owner_id === principalId ? "点「编排计划」，按任务和估时排出时间线。" : "负责人编排计划后，时间线会显示在这里。"}/>)}
        {scoped && scoped.source_status !== "current" && <p className={styles.notice}>产品定义的依据已变化，更新后才能采用计划。</p>}
        {scoped?.plan && <ProjectForecastRefresh api={api} product={product} projectId={scoped.id} titles={Object.fromEntries(scoped.plan.forecast.tasks.map(task => [task.key, task.title]))} onApplySandbox={scoped.owner_id === principalId ? (deltas, text) => applySandboxToDraft(scoped, deltas, text) : undefined}/>}
        {scoped && <PlanAlternatives project={scoped} api={api} productId={product.id} editable={editable && scoped.owner_id === principalId} onApply={(proposal, element) => applyPlan(scoped, proposal, element)}/>}
      </section>
      : <section hidden={showEditor} className="min-w-0 space-y-4" aria-label="已保存项目与计划"><h3 className="font-semibold">已保存项目</h3>{!loading && !error && hidden === 0 && projects.length === 0 && <EmptyState compact title="还没有项目" hint="立项评审通过后，项目会出现在这里。"/>}{projects.map(item => <article key={item.id} className="panel space-y-4"><details hidden={compact} open><summary className="cursor-pointer text-xs text-muted-foreground">项目范围与定义</summary><div className="mt-3"><div className="flex flex-wrap items-start justify-between gap-2"><h4 className="break-words font-semibold">{item.name}</h4><span className="subtle">{item.owner_id === principalId ? "本人负责" : "仅查看"} · {item.visibility === "private" ? "仅本人" : item.visibility === "audience" ? "指定评审人" : "品类授权成员"}</span></div><p className="mt-2 whitespace-pre-wrap break-words text-sm">{item.purpose}</p><p className="subtle mt-2 break-words">{item.definition.title} · 未发布</p><details className="mt-2 text-sm"><summary className="cursor-pointer">查看研发范围</summary><p className="mt-2 whitespace-pre-wrap break-words">{item.scope}</p></details>{item.source_status !== "current" && <p className="mt-2 text-sm">产品定义的依据已变化，更新后才能采用计划。</p>}</div></details><details hidden={compact} className="text-xs text-muted-foreground"><summary>时间口径</summary><TimelineFacts/></details>
        {item.plan ? <section className="min-w-0 space-y-3"><p hidden={compact} className="flex items-center gap-2 font-medium"><CheckCircle className="text-primary"/>计划已采用</p><p className="subtle">{item.tasks.length} 项任务</p>{compact ? <PlanBoard value={item.plan.forecast} governance={item.governance}/> : <Forecast value={item.plan.forecast}/>}<ProjectForecastRefresh api={api} product={product} projectId={item.id} titles={Object.fromEntries(item.plan.forecast.tasks.map(task => [task.key, task.title]))} onApplySandbox={item.owner_id === principalId ? (deltas, text) => applySandboxToDraft(item, deltas, text) : undefined}/></section> : <><p className="subtle">还没有采用计划。</p>{item.owner_id === principalId && <Button disabled={!editable} variant="outline" onClick={() => { setEditorOpen(true); edit({ ...draft, projectId: item.id }); setNotice("已选择这个项目。"); }}>为这个项目编排计划</Button>}</>}
        <PlanAlternatives project={item} api={api} productId={product.id} editable={editable && item.owner_id === principalId} onApply={(proposal, element) => applyPlan(item, proposal, element)}/>
      </article>)}</section>}
    </div>
    <dialog ref={dialog} className="m-auto !w-[min(720px,calc(100vw-32px))] max-h-[90vh] overflow-auto !pb-0" aria-labelledby={`project-review-${product.id}`} onCancel={event => { event.preventDefault(); if (!busy && !pending) closePreview(); }}>
      {preview && <div className="min-w-0 space-y-5">
        <header className="space-y-1"><h2 id={`project-review-${product.id}`} className="text-base font-semibold">确认采用计划</h2><p className="subtle break-words !text-[12.5px]">{preview.review.effect}</p></header>
        <div className="space-y-2 text-sm"><p className="break-words font-medium">{preview.review.name}</p>{preview.review.definition && <p className="subtle break-words">产品定义：{preview.review.definition.title} · {preview.review.definition.status === "published" ? "已冻结" : "未冻结"}</p>}{preview.review.purpose && <div><p className="subtle">用途</p><p className="whitespace-pre-wrap break-words">{preview.review.purpose}</p></div>}{preview.review.scope && <div><p className="subtle">研发范围</p><p className="whitespace-pre-wrap break-words">{preview.review.scope}</p></div>}{preview.review.visibility && <p>可见范围：{preview.review.visibility === "private" ? "仅本人" : preview.review.visibility === "audience" ? "指定评审人" : "品类授权成员"}。负责人为当前本人。</p>}{preview.review.execution_recipient && <p>成果接收人 · {preview.review.execution_recipient.name}。角色明确的任务会同时分派，等成员本人承接。</p>}{preview.review.reason && <div><p className="subtle">计划说明</p><p className="whitespace-pre-wrap break-words">{preview.review.reason}</p></div>}</div>
        {preview.review.framework_upgrade && <div className="space-y-1 text-sm"><p className="font-medium">框架升级</p><ul className="subtle list-inside list-disc">{preview.review.framework_upgrade.differences.map(change => <li key={`${change.section}:${change.key}`}>{change.before ? change.after ? "修改" : "移除" : "新增"}{change.after?.redline ? "红线" : ""} · {frameworkDiffLabel(change)}</li>)}</ul></div>}
        {preview.review.input_snapshot && <CalendarSnapshot value={preview.review.input_snapshot} basis={preview.review.forecast?.calendar_basis}/>}{preview.review.resources && <ResourceResults value={preview.review.resources}/>} {preview.review.forecast && <><Forecast value={preview.review.forecast}/><details className="text-xs text-muted-foreground"><summary>时间口径</summary><TimelineFacts/></details></>}
        <footer className="sticky bottom-0 -mx-6 flex flex-wrap items-center justify-end gap-2 border-t border-border bg-[var(--surface)] px-6 py-4"><p className="subtle mr-auto">{preview.review.activate_work ? "确认后会采用这份计划，并为其中的任务建立草稿。" : "确认后会采用这份计划。"}</p><Button disabled={busy || !!pending} variant="outline" onClick={closePreview}>返回编辑</Button><Button disabled={busy || !!pending} onClick={() => void run({ stage: "execute", command: preview.command })}>确认采用</Button></footer>
      </div>}
    </dialog>
  </section>;
}
