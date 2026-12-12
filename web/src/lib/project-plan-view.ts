import type { DefinitionRevision } from "@/lib/product-view";
import { formatMoment } from "@/lib/format-time";

export type ProjectApi = <T>(path: string, body?: unknown) => Promise<T>;
export type SourceRead = { artifact_id: string; expected_revision: number };
export type Discipline = "engineering" | "npi";
export type CalendarInput = {
  key: string; version: string; timezone: string; working_weekdays: number[];
  intervals: { start_minute: number; end_minute: number }[]; holidays: string[];
  timezone_rules_sha256?: string | null;
};
export type PlanTaskInput = {
  key: string; title: string; discipline: Discipline; depends_on: string[];
  not_before?: string | null;
  duration_min_minutes: number | null; duration_max_minutes: number | null; estimate_source: string | null;
};
export type ScheduleInput = { activate_work?:boolean;
  npi?: { basis: Record<string, unknown>; checked: { source_read_set?: SourceRead[] } }; start: string; calendar: CalendarInput; tasks: PlanTaskInput[] };
export type CalendarRef = { key: string; version: string; timezone: string; timezone_rules_sha256?: string | null };
export type TaskForecast = PlanTaskInput & {
  role?: string; deliverable?: string; outcome_keys?: string[];
  /** Every stage whose exit depends on this task, in alphabetical order; not where the task is done. */
  stage_keys?: string[];
  /** The stage the task itself belongs to (PJ6). */
  primary_stage?: string | null; resolved_assignee_id?: string | null;
  earliest_start: string | null; earliest_finish: string | null; latest_start: string | null; latest_finish: string | null;
  calendar_ref: CalendarRef; unknown_reasons: string[]; blocked_by: string[];
};
export type PlanForecast = {
  calendar_basis?: { basis_label: string; shift_basis?: string; calendar_name?: string; calendar_revision?: number };
  algorithm_version: string; input_start: string; calendar_ref: CalendarRef; tasks: TaskForecast[];
  earliest_finish: string | null; latest_finish: string | null; warnings: string[];
};
export type ResourceDemand = { task_key: string; resource_id: string; kind: "person" | "resource"; coordinator_id: string; purpose: string; units: number };
export type PlanProposal = { id: string; revision: number; reason: string; input_snapshot: ScheduleInput; forecast: PlanForecast; project_revision: number; base_plan_id?: string | null; resource_demands?: ResourceDemand[] };
export type Project = {
  can_create_build?: boolean;
  governance?: import("./project-governance").GovernanceSummary;
  id: string; name: string; purpose: string; scope: string; owner_id: string; visibility: "private" | "category" | "audience";
  revision: number; status: string; source_status: string; created_at: string;
  definition: { id: string; title: string; revision: number; status: string; source_status: string };
  required_source_read_set: SourceRead[]; proposals: PlanProposal[];
  plan: { id: string; revision: number; status: string; forecast: PlanForecast; input_snapshot?: ScheduleInput; resource_demands?: ResourceDemand[] } | null;
  timeline: { baseline: null; forecast: PlanForecast | null; commitment: null; actual: null };
  work_packages: { id: string; discipline: Discipline }[];
  tasks: { id: string; key: string; lineage_ids?: string[]; work_package_id: string; forecast: TaskForecast }[];
};
export type ProjectList = { items: Project[]; has_more: boolean; unavailable_count: number };
export type CreateProjectPayload = {
  name: string; purpose: string; scope: string; definition_id: string; expected_definition_revision: number;
  visibility: "private" | "category" | "audience"; confirmation_token?: string | null;
};
export type ProposePlanPayload = { project_id: string; expected_project_revision: number; base_plan_id?: string | null; resource_demands?: ResourceDemand[]; schedule: ScheduleInput; reason: string; npi?: Record<string, unknown>; activate_work?:boolean; execution_recipient_id?:string };
export type ApplyPlanPayload = { project_id: string; proposal_id?: string; draft?: ProposePlanPayload; expected_project_revision: number; confirmation_token?: string | null };
export type ProjectCommand = {
  command_id: string; idempotency_key: string; operation: "project.create" | "work.plan.propose" | "work.plan.apply";
  product_id: string; expected_revision: number; source_read_set: SourceRead[];
  payload: CreateProjectPayload | ProposePlanPayload | ApplyPlanPayload;
};
export type FrameworkDiff = {
  section: string; key: string;
  before: { name?: string; title?: string; mode?: string; redline?: boolean } | null;
  after: { name?: string; title?: string; mode?: string; redline?: boolean } | null;
};
export type StandardPlan = {
  activation_mode: "all" | "stage_gated";
  path: "full" | "light";
  start_utc: string;
  tasks: PlanTaskInput[];
  npi: Record<string, unknown>;
};
export type RoleException = { task_key: string; role: string; reason: "role_missing" | "role_ambiguous" };
export type NpiPlanning = {
  project_id: string;
  project_revision: number;
  framework: { id: string; revision: number; project_type: "new_product" | "derivative" } | null;
  new_framework: { id: string; revision: number; project_type?: "new_product" | "derivative" } | null;
  activation_mode?: "all" | "stage_gated";
  path?: "full" | "light";
  differences: FrameworkDiff[];
  standard_plan?: StandardPlan | null;
  execution_recipients?: {id:string;name:string}[];
  generation: {
    run_id: string | null; state: string; reason?: string | null;
    retry_available?: boolean;
    candidate: { command: ProjectCommand; role_exceptions: RoleException[] } | null;
    failures: { issues: { key: string | null; code: string }[] }[];
  } | null;
};
export type ProjectReview = {
  activate_work?: boolean; execution_recipient?:{id:string;name:string}|null; operation: ProjectCommand["operation"]; name: string; effect: string; purpose?: string; scope?: string;
  visibility?: "private" | "category" | "audience"; definition?: { id: string; title: string; revision: number; status: string };
  project_id?: string; project_revision?: number; proposal_id?: string; proposal_revision?: number;
  forecast?: PlanForecast; input_snapshot?: ScheduleInput; reason?: string;
  resources?: import("@/features/projects/project-plan-resources").ResourceAnalysis;
  framework_upgrade?: { from: { revision: number }; to: { revision: number }; differences: FrameworkDiff[] } | null;
};
export type PreparedProject = { command: ProjectCommand; review: ProjectReview; expires_at: string; confirmation_token: string };
export type TaskDraft = { key: string; title: string; discipline: Discipline; depends_on: string[]; minimum: string; maximum: string; basis: string; notBefore?: string };
export type ProjectDraft = {
  name: string; purpose: string; scope: string; definitionId: string; visibility: "private" | "category" | "audience";
  basePlanId?: string | null; resources?: ResourceDemand[]; npiBasis?: string; activateWork?:boolean;
  projectId: string; startUtc: string; timezone: string; calendarVersion: string; weekdays: number[];
  intervals: string; holidays: string; tasks: TaskDraft[]; reason: string;
};
export type WaitingProject = { stage: "preview" | "execute"; command: ProjectCommand };
export type LocalProjectDraft = { draft: ProjectDraft; pending: WaitingProject | null };

export const disciplineNames: Record<Discipline, string> = { engineering: "工程", npi: "NPI / 制造导入" };
export const weekdayNames = ["一", "二", "三", "四", "五", "六", "日"];
export const forecastReasonNames: Record<string, string> = {
  DURATION_MIN_UNKNOWN: "最低工时未知", DURATION_MAX_UNKNOWN: "最高工时未知",
  DEPENDENCY_MIN_UNKNOWN: "前置任务的最早完成时间未知", DEPENDENCY_MAX_UNKNOWN: "前置任务的最晚完成时间未知",
};
export const forecastWarningNames: Record<string, string> = {
  START_ROUNDED_UP_TO_MINUTE: "起点已向上取整至下一分钟", ESTIMATE_SOURCE_UNSPECIFIED: "部分工时尚未记录估计依据",
};
export function blankProjectDraft(purpose: string): ProjectDraft {
  return { name: "", purpose, scope: "", definitionId: "", visibility: "private", projectId: "", startUtc: "",
    timezone: "UTC", calendarVersion: "manual-v1", weekdays: [0, 1, 2, 3, 4],
    intervals: "09:00-12:00\n13:00-17:00", holidays: "",
    tasks: [{ key: "task-1", title: "", discipline: "engineering", depends_on: [], minimum: "", maximum: "", basis: "" }], reason: "" };
}
export function definitionReadSet(definition: DefinitionRevision): SourceRead[] {
  return [...new Map(definition.sources.map(ref => [ref.artifact_id, { artifact_id: ref.artifact_id, expected_revision: ref.expected_revision }])).values()];
}
export function planSourceReads(basis: Record<string, unknown> | undefined, inherited: SourceRead[]): SourceRead[] {
  const reads = new Map(inherited.map(ref => [ref.artifact_id, ref.expected_revision]));
  if (basis && isRecord(basis.tasks)) {
    for (const task of Object.values(basis.tasks)) {
      if (!isRecord(task) || !Array.isArray(task.sources)) continue;
      for (const source of task.sources) {
        if (!isRecord(source) || source.kind !== "artifact") continue;
        if (typeof source.id !== "string" || !/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(source.id)
          || !Number.isSafeInteger(source.revision) || Number(source.revision) < 1) failure("原件来源须固定实际标识和版本。");
        const previous = reads.get(source.id);
        if (previous !== undefined && previous !== source.revision) failure("同一原件引用了不同版本，请重新核对。");
        reads.set(source.id, Number(source.revision));
      }
    }
  }
  return [...reads].sort(([left],[right])=>left.localeCompare(right)).map(([artifact_id,expected_revision])=>({artifact_id,expected_revision}));
}
function stringFields(item: Record<string, unknown>, fields: string[]) { return fields.every(key => typeof item[key] === "string"); }
function isRecord(value: unknown): value is Record<string, unknown> { return !!value && typeof value === "object" && !Array.isArray(value); }
export function restoreProjectDraft(value: unknown, productId: string): LocalProjectDraft | null {
  if (!isRecord(value) || !isRecord(value.draft)) return null;
  const draft = value.draft;
  if (!stringFields(draft, ["name", "purpose", "scope", "definitionId", "projectId", "startUtc", "timezone", "calendarVersion", "intervals", "holidays", "reason"]) || !["private", "category", "audience"].includes(String(draft.visibility))) return null;
  if (!Array.isArray(draft.weekdays) || !draft.weekdays.every(day => Number.isInteger(day) && Number(day) >= 0 && Number(day) <= 6)) return null;
  if (!Array.isArray(draft.tasks) || draft.tasks.length > 500 || !draft.tasks.every(task => isRecord(task) && stringFields(task, ["key", "title", "minimum", "maximum", "basis"]) && ["engineering", "npi"].includes(String(task.discipline)) && Array.isArray(task.depends_on) && task.depends_on.every(key => typeof key === "string"))) return null;
  if (draft.npiBasis != null && typeof draft.npiBasis !== "string") return null;
  if (draft.basePlanId != null && (typeof draft.basePlanId !== "string" || !/^[a-f0-9-]{36}$/i.test(draft.basePlanId))) return null;
  if (draft.resources != null && (!Array.isArray(draft.resources) || !draft.resources.every(d => isRecord(d) && stringFields(d, ["task_key", "resource_id", "coordinator_id", "purpose"]) && ["person", "resource"].includes(String(d.kind)) && Number.isSafeInteger(d.units) && Number(d.units) >= 1))) return null;
  if (value.pending != null) {
    const pending = value.pending;
    if (!isRecord(pending) || !["preview", "execute"].includes(String(pending.stage)) || !isRecord(pending.command)) return null;
    const command = pending.command;
    if (!stringFields(command, ["command_id", "idempotency_key"]) || command.product_id !== productId || !["project.create", "work.plan.propose", "work.plan.apply"].includes(String(command.operation)) || !Number.isInteger(command.expected_revision) || Number(command.expected_revision) < 1 || !isRecord(command.payload)) return null;
    if (pending.stage === "preview" && command.operation === "work.plan.propose") return null;
    if (!Array.isArray(command.source_read_set) || !command.source_read_set.every(read => isRecord(read) && typeof read.artifact_id === "string" && Number.isInteger(read.expected_revision) && Number(read.expected_revision) > 0)) return null;
  }
  return { draft: draft as unknown as ProjectDraft, pending: (value.pending ?? null) as WaitingProject | null };
}
function failure(message: string): never { throw new Error(message); }
function duration(value: string, title: string): number | null {
  if (!value.trim()) return null;
  if (!/^\d+$/.test(value.trim()) || Number(value) > 525600) failure(`${title}工时须为 0–525600 的整数分钟；未知时留空。`);
  return Number(value);
}
function localMinute(value: string, end: boolean): number {
  const match = /^(\d{2}):(\d{2})$/.exec(value);
  if (!match) failure("每日工作时段请按 09:00-12:00 填写，每行一个。");
  const result = Number(match[1]) * 60 + Number(match[2]);
  if (Number(match[2]) > 59 || Number(match[1]) > 24 || result > 1440 || (!end && result === 1440) || (Number(match[1]) === 24 && Number(match[2]) !== 0)) failure("工作时段中的时刻无效；跨午夜时段请拆成两段。");
  return result;
}
export function buildSchedule(draft: ProjectDraft): ScheduleInput {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(draft.startUtc)) failure("请填写明确的 UTC 计划起点。");
  const start = `${draft.startUtc}:00.000Z`;
  const point = new Date(start);
  if (!Number.isFinite(point.getTime()) || point.toISOString() !== start) failure("UTC 计划起点不是有效日期或时刻。");
  if (!draft.timezone.trim() || draft.timezone.length > 100) failure("请填写有效的 IANA 工作日历时区。");
  try { new Intl.DateTimeFormat("en", { timeZone: draft.timezone.trim() }).format(point); } catch { failure("工作日历时区无效，例如 Asia/Shanghai 或 UTC。"); }
  if (!draft.calendarVersion.trim() || draft.calendarVersion.length > 80) failure("请填写不超过 80 字的工作日历版本。");
  if (!draft.weekdays.length || new Set(draft.weekdays).size !== draft.weekdays.length) failure("请选择至少一个工作日，且不能重复。");
  const intervalLines = draft.intervals.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  if (!intervalLines.length || intervalLines.length > 12) failure("请填写 1–12 个每日工作时段。");
  const intervals = intervalLines.map(line => {
    const match = /^(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2})$/.exec(line);
    if (!match) failure("每日工作时段请按 09:00-12:00 填写，每行一个。");
    const start_minute = localMinute(match[1], false), end_minute = localMinute(match[2], true);
    if (end_minute <= start_minute) failure("工作时段结束须晚于开始；跨午夜时段请拆成两段。");
    return { start_minute, end_minute };
  }).sort((a, b) => a.start_minute - b.start_minute);
  if (intervals.some((item, index) => index > 0 && intervals[index - 1].end_minute > item.start_minute)) failure("每日工作时段不能重叠。");
  const holidays = draft.holidays.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  if (holidays.length > 3660 || new Set(holidays).size !== holidays.length || holidays.some(day => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return true;
    const instant = new Date(`${day}T00:00:00.000Z`);
    return !Number.isFinite(instant.getTime()) || instant.toISOString().slice(0, 10) !== day;
  })) failure("休息日期须为有效且不重复的 YYYY-MM-DD，每行一项。");
  if (!draft.tasks.length || draft.tasks.length > 500) failure("请填写 1–500 个真实任务。");
  const tasks = draft.tasks.map(task => {
    if (!/^[a-zA-Z0-9_-]{1,80}$/.test(task.key) || !task.title.trim() || task.title.length > 200) failure("每个任务都需要有效标识及不超过 200 字的标题。");
    const minimum = duration(task.minimum, task.title), maximum = duration(task.maximum, task.title);
    if (minimum !== null && maximum !== null && minimum > maximum) failure(`${task.title}的最低工时不能大于最高工时。`);
    if ((minimum !== null || maximum !== null) && !task.basis.trim()) failure(`${task.title}已有工时估计，请填写估计依据。`);
    if (task.basis.length > 2000) failure(`${task.title}的估计依据不能超过 2000 字。`);
    if (task.depends_on.length > 100 || new Set(task.depends_on).size !== task.depends_on.length) failure(`${task.title}的前置任务重复或超过 100 项。`);
    return { key: task.key, title: task.title.trim(), discipline: task.discipline, depends_on: [...task.depends_on], duration_min_minutes: minimum, duration_max_minutes: maximum, estimate_source: task.basis.trim() || null, ...(task.notBefore ? { not_before: new Date(`${task.notBefore}:00Z`).toISOString() } : {}) };
  });
  const keys = new Set(tasks.map(task => task.key));
  if (keys.size !== tasks.length) failure("任务标识不能重复。");
  if (tasks.some(task => task.depends_on.some(key => !keys.has(key)))) failure("前置任务已不存在，请先核对依赖。");
  const unresolved = new Set(keys);
  while (unresolved.size) {
    const next = tasks.filter(task => unresolved.has(task.key) && task.depends_on.every(key => !unresolved.has(key)));
    if (!next.length) failure("任务依赖存在循环，请先解除循环。");
    next.forEach(task => unresolved.delete(task.key));
  }
  return { start, calendar: { key: "manual", version: draft.calendarVersion.trim(), timezone: draft.timezone.trim(), working_weekdays: [...draft.weekdays].sort(), intervals, holidays }, tasks };
}
/**
 * A plan, stage or record instant for display. D799: shown in the viewer's own time zone in
 * the shared long form; it used to print "2026-11-22 12:09 UTC". The name is kept for its
 * callers until the remaining ad-hoc formats are swept.
 */
export function utcText(value: string | null): string {
  if (value === null) return "未知 / 暂不可预测";
  if (!Number.isFinite(new Date(value).getTime())) return "时间需要重核";
  return formatMoment(value, { form: "long" });
}
export function durationText(minimum: number | null, maximum: number | null): string {
  return `${minimum === null ? "未知" : minimum} ～ ${maximum === null ? "未知" : maximum} 分钟`;
}

export function frameworkDiffLabel(change: FrameworkDiff): string {
  if (change.section === "definition_review_roles") return "规格协审专业";
  if (change.section === "activation_mode") return "阶段任务解锁方式";
  return change.after?.name ?? change.after?.title ?? change.before?.name ?? change.before?.title ?? change.key;
}

export function draftFromStandardPlan(draft: ProjectDraft, project: Project, standard: StandardPlan): ProjectDraft {
  return {
    ...draft,
    projectId: project.id,
    basePlanId: project.plan?.id ?? null,
    activateWork: true,
    startUtc: draft.startUtc || standard.start_utc.slice(0, 16),
    npiBasis: JSON.stringify(standard.npi, null, 2),
    tasks: standard.tasks.map(t => ({
      key: t.key,
      title: t.title,
      discipline: t.discipline,
      depends_on: [...t.depends_on],
      minimum: t.duration_min_minutes?.toString() ?? "",
      maximum: t.duration_max_minutes?.toString() ?? "",
      basis: t.estimate_source ?? "",
      ...(t.not_before ? { notBefore: t.not_before.slice(0, 16) } : {}),
    })),
    reason: draft.reason.trim().length >= 3 ? draft.reason : project.plan ? "按品类标准 NPI 流程更新计划" : "采用品类标准确定性 NPI 流程计划",
  };
}

export function draftFromPlan(draft: ProjectDraft, project: Project): ProjectDraft {
  const value = project.plan?.input_snapshot;
  if (!value) return { ...draft, basePlanId: project.plan?.id ?? null };
  const clock = (minute: number) => `${String(Math.floor(minute / 60)).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}`;
  return { ...draft, projectId: project.id, activateWork: value.activate_work === true, basePlanId: project.plan!.id, reason: "", npiBasis: value.npi ? JSON.stringify(value.npi.basis, null, 2) : undefined, startUtc: value.start.slice(0, 16), timezone: value.calendar.timezone, calendarVersion: value.calendar.version, weekdays: value.calendar.working_weekdays, intervals: value.calendar.intervals.map(v => `${clock(v.start_minute)}-${clock(v.end_minute)}`).join("\n"), holidays: value.calendar.holidays.join("\n"), resources: project.plan?.resource_demands ?? [], tasks: value.tasks.map(t => ({ key: t.key, title: t.title, discipline: t.discipline, depends_on: t.depends_on, minimum: t.duration_min_minutes?.toString() ?? "", maximum: t.duration_max_minutes?.toString() ?? "", basis: t.estimate_source ?? "", notBefore: t.not_before?.slice(0, 16) ?? "" })) };
}

/** The stage a plan task is done in: its own stage, never the first of the stages that depend on it (PJ6). */
export function planTaskStage(task: { primary_stage?: string | null; stage_keys?: string[] }): string {
  return task.primary_stage || task.stage_keys?.[0] || "";
}
