import { parseSummarySelection, summaryLocalClock, weeklySlotSchedule, type SummarySelection } from "./personal-summary";

/** AutomationRule transport. Service authority and trigger admission remain server-owned. */
export type WorkspaceApi = <T>(path: string, body?: unknown) => Promise<T>;
export type AutomationScope = { principalId: string; categoryId: string };
export type AutomationBudget = { limit_micro_usd: number; input_token_limit: number; output_token_limit: number; call_limit: number };
export type AutomationSkill = { key: string; version: string; digest: string; name?: string };
export type AutomationTriggerKind = "manual" | "schedule" | "domain_event" | "relative_milestone";
/** D75: the two rule templates a person instantiates (P34-6, P65, P290); the others are always on. */
export const STATUS_UPDATE_TEMPLATE = "status_update_draft";
/** P290: on each slot the rules write and publish the report; no model, no skill, no budget. */
export const STATUS_PUBLISH_TEMPLATE = "status_update_publish";
/** Ten years of weeks: the schedule ends when its owner stops it, not on a hidden count. */
const STATUS_PUBLISH_RUNS = 520;
export type AutomationTemplateKey = typeof STATUS_UPDATE_TEMPLATE | typeof STATUS_PUBLISH_TEMPLATE;
/** What enabling a rule authorizes (P290): done directly, prepared for a click, never done. */
export type AutomationPromise = { does: string[]; prepares: string[]; never: string[] };
export type AutomationTemplate = { promise?: AutomationPromise; preview_hours?: number; key: string; name: string; summary: string; mode: "deterministic" | "model"; model_calls: boolean; always_on: boolean; instantiable: boolean; queue: string; scope: string; basis_label: string; defaults?: { name: string; goal: string; purpose: string; stop_condition: string; interval_seconds: number; original_timezone: string; cooldown_seconds: number } };
export type AutomationConditions = { task_id: string | null; only_states: string[]; stop_states: string[] };
export type AutomationSchedule = { calendar?: "weekly_monday" | "weekdays" | null; first_at: string; original_timezone: string; interval_seconds: number | null; expires_at: string | null; project_id?: string };
export type AutomationEvent = { event_types: string[]; subject_id: string | null; merge_window_seconds: number; expires_at: string | null; project_id?: string };
export type AutomationRelative = { source_kind: "plan_task" | "commitment"; project_id: string; task_id: string; clock: "earliest_start" | "earliest_finish" | "latest_start" | "latest_finish" | "promised_at"; promisor_id: string | null; recipient_id: string | null; offset_seconds: number; expires_at: string | null };
export type AutomationSpec = { personal_summary?: SummarySelection | null; name: string; goal: string; purpose: string; stop_condition: string; trigger_kind: AutomationTriggerKind; trigger_config?: AutomationSchedule | AutomationEvent | AutomationRelative | null; conditions?: AutomationConditions; max_cascade_depth?: number; external_sources_enabled?: false; product_id: string | null; skill_keys: AutomationSkill[]; validation_budget_id: string | null; token_limit: number; budget: AutomationBudget; cooldown_seconds: number; max_runs: number; allow_network: false; mcp_tools: []; cross_object_write: false; template?: AutomationTemplateKey };
export type AutomationVersion = { id: string; revision: number; spec: AutomationSpec };
export type AutomationServiceGrant = { id: string; service_principal_id: string; delegator_id: string; version_id: string; receipt_id: string; expires_at: string | null; state: "active" | "paused" | "superseded" | "expired" | "stopped" };
export type AutomationRule = { id: string; revision: number; name: string; state: "draft" | "active" | "paused" | "retired"; draft: AutomationVersion | null; published: AutomationVersion | null; admitted_count: number; last_admitted_at: string | null; service_grant: AutomationServiceGrant | null };
export type AutomationList = { category_revision: number; as_of: string; rules: AutomationRule[]; skills: (AutomationSkill & { name: string })[]; budgets: (AutomationBudget & { id: string })[]; event_types: string[] };
export type AutomationTriggerHistory = { id: string; version_id: string; kind: AutomationTriggerKind; source: Record<string, unknown>; decision: "queued" | "admitted" | "suppressed"; error_code: string | null; run_id: string | null; created_at: string; admitted_at: string | null };
export type AutomationDetail = { rule: AutomationRule; history: { id: string; revision: number; action: string; actor_id: string; created_at: string; receipt_id: string }[]; runs: { id: string; version_id: string; run_id: string; state: string; created_at: string }[]; triggers: AutomationTriggerHistory[] };
export type AutomationOperation = "ai.automation.draft.save" | "ai.automation.activate" | "ai.automation.pause";
export type AutomationPayload = { rule_id: string | null; expected_rule_revision: number; spec: AutomationSpec; restored_from: null } | { rule_id: string; expected_rule_revision: number; version_id: string; confirmation_token?: string | null };
export type AutomationCommand = { category_id: string; product_id: null; operation: AutomationOperation; expected_revision: number; source_read_set: []; payload: AutomationPayload; command_id: string; idempotency_key: string };
export type AutomationPreview = { command: AutomationCommand; confirmation_token: string; expires_at: string; review: Record<string, unknown> };
export type AutomationTrigger = { expected_rule_revision: number; version_id: string; idempotency_key: string };
export type AutomationPending = { kind: "command"; stage: "preview" | "confirm" | "execute"; command: AutomationCommand; preview?: AutomationPreview } | { kind: "trigger"; ruleId: string; body: AutomationTrigger };
export type AutomationForm = { template: string; scheduleProject: string; personalSummary: SummarySelection | null; calendar: string; summaryClock: string; productId: string; name: string; goal: string; purpose: string; stop: string; skills: string[]; budgetId: string; amount: string; input: string; output: string; calls: string; tokens: string; cooldown: string; maxRuns: string; triggerKind: AutomationTriggerKind; firstAt: string; timezone: string; interval: string; expiry: string; eventTypes: string[]; eventSubject: string; mergeWindow: string; relativeSource: "plan_task" | "commitment"; relativeProject: string; relativeTask: string; relativeClock: AutomationRelative["clock"]; promisor: string; recipient: string; offset: string; conditionTask: string; onlyStates: string[]; stopStates: string[]; cascade: string };
export type AutomationLocal = { schema_version: 1; scope: AutomationScope; selectedRuleId: string | null; editRuleId: string | null; form: AutomationForm; pending: AutomationPending | null };
export const automationRecord = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const uuid = (v: unknown): v is string => typeof v === "string" && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(v);
const text = (v: unknown): v is string => typeof v === "string" && !!v.trim();
const integer = (v: unknown, minimum = 1): v is number => Number.isSafeInteger(v) && Number(v) >= minimum;
const timestamp = (v: unknown): v is string => typeof v === "string" && /(?:Z|[+-]\d{2}:\d{2})$/.test(v) && Number.isFinite(Date.parse(v));
const unique = (values: string[]) => new Set(values).size === values.length;
const fields = (v: Record<string, unknown>, allowed: string[]) => Object.keys(v).every(key => allowed.includes(key));
const skill = (v: unknown) => automationRecord(v) && text(v.key) && text(v.version) && typeof v.digest === "string" && /^[a-f0-9]{64}$/.test(v.digest);
const limits = (v: unknown): v is AutomationBudget => automationRecord(v) && integer(v.limit_micro_usd, 0) && integer(v.input_token_limit) && integer(v.output_token_limit) && integer(v.call_limit);
const nullableId = (v: unknown) => v === null || uuid(v);
const expiry = (v: unknown) => v === null || timestamp(v);
const triggerKinds = ["manual", "schedule", "domain_event", "relative_milestone"];
export const automationTaskStates = ["proposed", "assigned", "accepted", "in_progress", "submitted", "completed"];
const stateList = (v: unknown): v is string[] => Array.isArray(v) && v.every(row => automationTaskStates.includes(row));
const zone = (v: unknown): v is string => { if (!text(v)) return false; try { new Intl.DateTimeFormat("en", { timeZone: v }); return true; } catch { return false; } };
function conditions(v: unknown): boolean { if (v === undefined) return true; if (!automationRecord(v) || !fields(v, ["task_id", "only_states", "stop_states"]) || !nullableId(v.task_id) || !stateList(v.only_states) || !stateList(v.stop_states) || v.task_id === null && v.only_states.length > 0) return false; const stops = v.stop_states; return !v.only_states.some(state => stops.includes(state)); }
function triggerConfig(kind: unknown, v: unknown): boolean {
  if (kind === "manual") return v === undefined || v === null;
  if (!automationRecord(v) || !expiry(v.expires_at)) return false;
  if (kind === "schedule") return fields(v, ["first_at", "original_timezone", "interval_seconds", "expires_at", "calendar", "project_id"]) && (v.project_id === undefined || uuid(v.project_id)) && (v.calendar == null || ["weekly_monday", "weekdays"].includes(String(v.calendar)) && v.interval_seconds === null) && timestamp(v.first_at) && zone(v.original_timezone) && (v.interval_seconds === null || integer(v.interval_seconds));
  if (kind === "domain_event") return fields(v, ["event_types", "subject_id", "merge_window_seconds", "expires_at", "project_id"]) && (v.project_id === undefined || uuid(v.project_id)) && Array.isArray(v.event_types) && v.event_types.length > 0 && v.event_types.every(text) && unique(v.event_types) && nullableId(v.subject_id) && integer(v.merge_window_seconds, 0);
  if (kind !== "relative_milestone" || !fields(v, ["source_kind", "project_id", "task_id", "clock", "promisor_id", "recipient_id", "offset_seconds", "expires_at"]) || !uuid(v.project_id) || !uuid(v.task_id) || !Number.isSafeInteger(v.offset_seconds)) return false;
  return v.source_kind === "plan_task" ? ["earliest_start", "earliest_finish", "latest_start", "latest_finish"].includes(String(v.clock)) && v.promisor_id === null && v.recipient_id === null : v.source_kind === "commitment" && v.clock === "promised_at" && uuid(v.promisor_id) && uuid(v.recipient_id);
}
function grant(v: unknown): boolean { return v === undefined || v === null || automationRecord(v) && uuid(v.id) && uuid(v.service_principal_id) && uuid(v.delegator_id) && uuid(v.version_id) && uuid(v.receipt_id) && expiry(v.expires_at) && ["active", "paused", "superseded", "expired", "stopped"].includes(String(v.state)); }
export function automationSame(a: unknown, b: unknown): boolean { const stable = (v: unknown): unknown => Array.isArray(v) ? v.map(stable) : automationRecord(v) ? Object.fromEntries(Object.keys(v).sort().map(key => [key, stable(v[key])])) : v; return JSON.stringify(stable(a)) === JSON.stringify(stable(b)); }
export function parseAutomationSpec(v: unknown): AutomationSpec {
  const publish = automationRecord(v) && v.template === STATUS_PUBLISH_TEMPLATE;
  const summary = automationRecord(v) && v.personal_summary != null, walletless = publish || summary && v.validation_budget_id === null;
  if (!automationRecord(v) || !fields(v, ["name", "goal", "purpose", "stop_condition", "personal_summary", "trigger_kind", "trigger_config", "conditions", "max_cascade_depth", "external_sources_enabled", "product_id", "skill_keys", "validation_budget_id", "token_limit", "budget", "cooldown_seconds", "max_runs", "allow_network", "mcp_tools", "cross_object_write", "template"]) || !text(v.name) || !text(v.goal) || !text(v.purpose) || !text(v.stop_condition) || !triggerKinds.includes(String(v.trigger_kind)) || !triggerConfig(v.trigger_kind, v.trigger_config) || !conditions(v.conditions) || !(v.max_cascade_depth === undefined || integer(v.max_cascade_depth, 0)) || !(v.external_sources_enabled === undefined || v.external_sources_enabled === false) || !(v.product_id === null || uuid(v.product_id)) || v.trigger_kind === "relative_milestone" && v.product_id === null || !Array.isArray(v.skill_keys) || (!v.skill_keys.length && !summary && !publish) || !v.skill_keys.every(row => skill(row) && fields(row, ["key", "version", "digest"])) || !unique(v.skill_keys.map(row => row.key)) || !(walletless ? v.validation_budget_id === null && v.skill_keys.length === 0 && v.token_limit === 1 && automationRecord(v.budget) && ["limit_micro_usd", "input_token_limit", "output_token_limit", "call_limit"].every(key => v.budget && automationRecord(v.budget) && v.budget[key] === 0) : uuid(v.validation_budget_id) && limits(v.budget)) || !integer(v.token_limit) || !automationRecord(v.budget) || !fields(v.budget, ["limit_micro_usd", "input_token_limit", "output_token_limit", "call_limit"]) || !integer(v.cooldown_seconds, 0) || !integer(v.max_runs) || v.allow_network !== false || !Array.isArray(v.mcp_tools) || v.mcp_tools.length !== 0 || v.cross_object_write !== false) throw new Error("规则须明确触发设置、实际范围、固定技能与预算；当前未开放外部来源、联网、MCP 或业务写入。");
  if (v.personal_summary != null) { parseSummarySelection(v.personal_summary); if (v.trigger_kind === "manual") throw new Error("结构摘要须使用本人已确认的自动规则。"); }
  const project = ["schedule", "domain_event"].includes(String(v.trigger_kind)) && automationRecord(v.trigger_config) ? v.trigger_config.project_id : undefined;
  if (v.template !== undefined && (![STATUS_UPDATE_TEMPLATE, STATUS_PUBLISH_TEMPLATE].includes(String(v.template)) || v.trigger_kind !== "schedule" || project === undefined || v.product_id === null || v.personal_summary != null)) throw new Error("项目周报周期须是绑定一个项目的定时规则。");
  if (v.template === undefined && project !== undefined && (v.product_id === null || v.personal_summary != null)) throw new Error("只在一个项目里运行的规则须同时固定该项目的型号。");
  return structuredClone(v) as AutomationSpec;
}
function version(v: unknown): v is AutomationVersion { if (!automationRecord(v) || !uuid(v.id) || !integer(v.revision)) return false; try { parseAutomationSpec(v.spec); return true; } catch { return false; } }
function rule(v: unknown): v is AutomationRule { return automationRecord(v) && uuid(v.id) && integer(v.revision) && text(v.name) && ["draft", "active", "paused", "retired"].includes(String(v.state)) && (v.draft === null || version(v.draft)) && (v.published === null || version(v.published)) && integer(v.admitted_count, 0) && (v.last_admitted_at === null || timestamp(v.last_admitted_at)) && grant(v.service_grant); }
function historyTrigger(v: unknown): v is AutomationTriggerHistory { return automationRecord(v) && uuid(v.id) && uuid(v.version_id) && triggerKinds.includes(String(v.kind)) && automationRecord(v.source) && ["queued", "admitted", "suppressed"].includes(String(v.decision)) && (v.error_code === null || text(v.error_code)) && nullableId(v.run_id) && timestamp(v.created_at) && expiry(v.admitted_at); }
export function parseAutomationList(v: unknown): AutomationList { if (!automationRecord(v) || !integer(v.category_revision) || !timestamp(v.as_of) || !Array.isArray(v.rules) || !v.rules.every(rule) || !unique(v.rules.map(row => row.id)) || !Array.isArray(v.skills) || !v.skills.every(row => skill(row) && text(row.name)) || !unique(v.skills.map(row => row.key)) || !Array.isArray(v.budgets) || !v.budgets.every(row => automationRecord(row) && uuid(row.id) && limits(row)) || !unique(v.budgets.map(row => row.id)) || !(v.event_types === undefined || Array.isArray(v.event_types) && v.event_types.every(text) && unique(v.event_types))) throw new Error("规则与授权材料读取不完整，不能显示为空或已就绪。"); return { ...v, rules: v.rules.map(row => ({ ...row, service_grant: row.service_grant ?? null })), event_types: v.event_types ?? [] } as AutomationList; }
export function parseAutomationDetail(v: unknown, ruleId: string): AutomationDetail { if (!automationRecord(v) || !rule(v.rule) || v.rule.id !== ruleId || !Array.isArray(v.history) || !v.history.every(row => automationRecord(row) && uuid(row.id) && integer(row.revision) && text(row.action) && uuid(row.actor_id) && timestamp(row.created_at) && uuid(row.receipt_id)) || !unique(v.history.map(row => row.id)) || !Array.isArray(v.runs) || !v.runs.every(row => automationRecord(row) && uuid(row.id) && uuid(row.version_id) && uuid(row.run_id) && text(row.state) && timestamp(row.created_at)) || !unique(v.runs.map(row => row.id)) || !(v.triggers === undefined || Array.isArray(v.triggers) && v.triggers.every(historyTrigger) && unique(v.triggers.map(row => row.id)))) throw new Error("原规则版本或运行历史未完整取得。"); return { ...v, rule: { ...v.rule, service_grant: v.rule.service_grant ?? null }, triggers: v.triggers ?? [] } as AutomationDetail; }
export const automationRoot = (scope: AutomationScope) => `v1/categories/${scope.categoryId}/automation-rules`;
export const automationCommands = (scope: AutomationScope) => `v1/categories/${scope.categoryId}/commands`;
export const automationStorageKey = (scope: AutomationScope) => `pdos.automation-rules.v1:${scope.principalId}:${scope.categoryId}`;
export function automationSemantic(payload: AutomationPayload) { const value = structuredClone(payload) as Record<string, unknown>; delete value.confirmation_token; return value; }
export function validAutomationCommand(v: unknown, scope: AutomationScope): v is AutomationCommand {
  if (!automationRecord(v) || !fields(v, ["category_id", "product_id", "operation", "expected_revision", "source_read_set", "payload", "command_id", "idempotency_key"]) || v.category_id !== scope.categoryId || v.product_id !== null || !["ai.automation.draft.save", "ai.automation.activate", "ai.automation.pause"].includes(String(v.operation)) || !integer(v.expected_revision) || !Array.isArray(v.source_read_set) || v.source_read_set.length !== 0 || !uuid(v.command_id) || !text(v.idempotency_key) || !automationRecord(v.payload)) return false;
  const p = v.payload;
  if (v.operation === "ai.automation.draft.save") { if (!fields(p, ["rule_id", "expected_rule_revision", "spec", "restored_from"]) || !(p.rule_id === null || uuid(p.rule_id)) || !integer(p.expected_rule_revision, 0) || (p.rule_id === null ? p.expected_rule_revision !== 0 : p.expected_rule_revision < 1) || p.restored_from !== null) return false; try { parseAutomationSpec(p.spec); return true; } catch { return false; } }
  return fields(p, ["rule_id", "expected_rule_revision", "version_id", "confirmation_token"]) && uuid(p.rule_id) && integer(p.expected_rule_revision) && uuid(p.version_id) && (p.confirmation_token == null || text(p.confirmation_token));
}
export function newAutomationCommand(scope: AutomationScope, categoryRevision: number, operation: AutomationOperation, payload: AutomationPayload): AutomationCommand { const value = { category_id: scope.categoryId, product_id: null, operation, expected_revision: categoryRevision, source_read_set: [], payload: structuredClone(payload), command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID() }; if (!validAutomationCommand(value, scope)) throw new Error("请先核对当前规则、版本与实际办理范围。"); return value; }
export function parseAutomationPreview(v: unknown, original: AutomationCommand, scope: AutomationScope): AutomationPreview {
  if (original.operation === "ai.automation.draft.save" || !automationRecord(v) || !validAutomationCommand(v.command, scope) || !text(v.confirmation_token) || !timestamp(v.expires_at) || !automationRecord(v.review) || !("confirmation_token" in v.command.payload) || v.command.payload.confirmation_token !== v.confirmation_token || !automationSame({ ...original, payload: automationSemantic(original.payload) }, { ...v.command, payload: automationSemantic(v.command.payload) })) throw new Error("共同确认与原规则请求不一致，尚不能执行。");
  return v as AutomationPreview;
}
export function automationPreviewCurrent(v: AutomationPreview, at = Date.now()) { return Date.parse(v.expires_at) > at; }
export function validAutomationPending(v: unknown, scope: AutomationScope): v is AutomationPending {
  if (!automationRecord(v)) return false;
  if (v.kind === "trigger") return fields(v, ["kind", "ruleId", "body"]) && uuid(v.ruleId) && automationRecord(v.body) && fields(v.body, ["expected_rule_revision", "version_id", "idempotency_key"]) && integer(v.body.expected_rule_revision) && uuid(v.body.version_id) && text(v.body.idempotency_key);
  if (v.kind !== "command" || !fields(v, ["kind", "stage", "command", "preview"]) || !["preview", "confirm", "execute"].includes(String(v.stage)) || !validAutomationCommand(v.command, scope)) return false;
  if (v.command.operation === "ai.automation.draft.save") return v.stage === "execute" && v.preview === undefined;
  if (v.stage === "preview") return v.preview === undefined && !("confirmation_token" in v.command.payload && v.command.payload.confirmation_token != null);
  if (!text((v.command.payload as Record<string, unknown>).confirmation_token)) return false;
  if (v.stage === "execute") return v.preview === undefined;
  try { return automationSame(parseAutomationPreview(v.preview, v.command, scope).command, v.command); } catch { return false; }
}
export async function runAutomationRequest(api: WorkspaceApi, pending: AutomationPending, scope: AutomationScope, active: () => boolean) {
  if (!validAutomationPending(pending, scope)) throw new Error("原规则请求或恢复范围不一致。");
  if (!active()) return null;
  if (pending.kind === "command" && pending.stage === "confirm") return { kind: "preview" as const, preview: pending.preview! };
  if (pending.kind === "command" && pending.stage === "preview") { const value = await api<unknown>(`${automationCommands(scope)}/preview`, pending.command); if (!active()) return null; return { kind: "preview" as const, preview: parseAutomationPreview(value, pending.command, scope) }; }
  if (pending.kind === "command") { const value = await api<unknown>(automationCommands(scope), pending.command); if (!active()) return null; if (!automationRecord(value) || !uuid(value.id) || value.operation !== pending.command.operation || value.category_id !== scope.categoryId || value.product_id !== null || value.writer_id !== scope.principalId || value.requester_id !== scope.principalId || value.agent_run_id !== null || value.subject_type !== "automation_rule" || !uuid(value.subject_id) || value.subject_revision !== pending.command.payload.expected_rule_revision + 1 || !automationRecord(value.result) || !uuid(value.result.rule_id) || (pending.command.payload.rule_id !== null && value.result.rule_id !== pending.command.payload.rule_id)) throw new Error("没能确认规则是否保存成功，请再试一次，不会重复保存。"); return { kind: "saved" as const, receiptId: value.id, ruleId: value.result.rule_id }; }
  const value = await api<unknown>(`${automationRoot(scope)}/${pending.ruleId}/trigger`, pending.body); if (!active()) return null; if (!automationRecord(value) || !uuid(value.run_id) || value.rule_id !== pending.ruleId || value.version_id !== pending.body.version_id || value.queued !== true) throw new Error("没能确认是否已开始运行，请再试一次，不会重复运行。"); return { kind: "triggered" as const, runId: value.run_id, ruleId: pending.ruleId };
}
export function blankAutomationForm(): AutomationForm { return { template: "", scheduleProject: "", personalSummary: null, calendar: "", summaryClock: "09:00", productId: "", name: "", goal: "", purpose: "", stop: "", skills: [], budgetId: "", amount: "", input: "", output: "", calls: "", tokens: "10000", cooldown: "0", maxRuns: "1", triggerKind: "manual", firstAt: "", timezone: "", interval: "", expiry: "", eventTypes: [], eventSubject: "", mergeWindow: "0", relativeSource: "plan_task", relativeProject: "", relativeTask: "", relativeClock: "earliest_start", promisor: "", recipient: "", offset: "0", conditionTask: "", onlyStates: [], stopStates: ["completed"], cascade: "3" }; }
export function automationDollars(micro: number) { return String(micro / 1_000_000); }
export function automationForm(spec: AutomationSpec): AutomationForm {
  const form: AutomationForm = { ...blankAutomationForm(), personalSummary: spec.personal_summary ? parseSummarySelection(spec.personal_summary) : null, productId: spec.product_id ?? "", name: spec.name, goal: spec.goal, purpose: spec.purpose, stop: spec.stop_condition, skills: spec.skill_keys.map(row => row.key), budgetId: spec.validation_budget_id ?? "", amount: automationDollars(spec.budget.limit_micro_usd), input: String(spec.budget.input_token_limit), output: String(spec.budget.output_token_limit), calls: String(spec.budget.call_limit), tokens: String(spec.token_limit), cooldown: String(spec.cooldown_seconds), maxRuns: String(spec.max_runs), triggerKind: spec.trigger_kind, conditionTask: spec.conditions?.task_id ?? "", onlyStates: spec.conditions?.only_states ?? [], stopStates: spec.conditions?.stop_states ?? ["completed"], cascade: String(spec.max_cascade_depth ?? 3) };
  if (spec.trigger_kind === "schedule") { const c = spec.trigger_config as AutomationSchedule; Object.assign(form, { template: spec.template ?? "", scheduleProject: c.project_id ?? "", calendar: c.calendar ?? "", summaryClock: summaryLocalClock(c.first_at, c.original_timezone), firstAt: c.first_at, timezone: c.original_timezone, interval: c.interval_seconds === null ? "" : String(c.interval_seconds), expiry: c.expires_at ?? "" }); }
  if (spec.trigger_kind === "domain_event") { const c = spec.trigger_config as AutomationEvent; Object.assign(form, { scheduleProject: c.project_id ?? "", eventTypes: c.event_types, eventSubject: c.subject_id ?? "", mergeWindow: String(c.merge_window_seconds), expiry: c.expires_at ?? "" }); }
  if (spec.trigger_kind === "relative_milestone") { const c = spec.trigger_config as AutomationRelative; Object.assign(form, { relativeSource: c.source_kind, relativeProject: c.project_id, relativeTask: c.task_id, relativeClock: c.clock, promisor: c.promisor_id ?? "", recipient: c.recipient_id ?? "", offset: String(c.offset_seconds), expiry: c.expires_at ?? "" }); }
  return form;
}
export function automationFormSpec(form: AutomationForm, reading: AutomationList): AutomationSpec {
  if (form.personalSummary && form.calendar && summaryLocalClock(form.firstAt, form.timezone) !== form.summaryClock) throw new Error("摘要本地时间与首次时点不一致，请重新选择时间与时区。");
  if (!/^\d+(?:\.\d{1,6})?$/.test(form.amount)) throw new Error("费用额度须为非负 USD，最多六位小数。");
  const [whole, fraction = ""] = form.amount.split("."), micro = Number(BigInt(whole) * BigInt(1_000_000) + BigInt(fraction.padEnd(6, "0")));
  const selected = form.skills.map(key => { const row = reading.skills.find(skill => skill.key === key); if (!row) throw new Error("原技能版本当前未在目录中，请重新选择。"); return { key: row.key, version: row.version, digest: row.digest }; });
  if (!(form.personalSummary && form.budgetId === "") && !reading.budgets.some(row => row.id === form.budgetId)) throw new Error("请选择当前列表中实际可见的本人预算。");
  let config: AutomationSpec["trigger_config"];
  if (form.template === STATUS_PUBLISH_TEMPLATE) throw new Error("自动发周报请在该项目的概览里修改。");
  const cadence = form.template === STATUS_UPDATE_TEMPLATE && form.triggerKind === "schedule";
  if (cadence && !uuid(form.scheduleProject)) throw new Error("请选择本人负责的实际项目。");
  // P290 item 6: any schedule or event rule may work inside one project of its product.
  const bound = form.scheduleProject && !form.personalSummary ? { project_id: form.scheduleProject } : {};
  if (form.triggerKind === "schedule") config = { first_at: form.firstAt, original_timezone: form.timezone, interval_seconds: form.interval === "" ? null : Number(form.interval), expires_at: form.expiry || null, ...(form.calendar ? { calendar: form.calendar as "weekly_monday" | "weekdays" } : {}), ...bound };
  if (form.triggerKind === "domain_event") { if (!form.eventTypes.every(type => reading.event_types.includes(type))) throw new Error("事件须来自服务器当前实际目录，请重新读取。"); config = { event_types: form.eventTypes, subject_id: form.eventSubject || null, merge_window_seconds: Number(form.mergeWindow), expires_at: form.expiry || null, ...bound }; }
  if (form.triggerKind === "relative_milestone") config = { source_kind: form.relativeSource, project_id: form.relativeProject, task_id: form.relativeTask, clock: form.relativeClock, promisor_id: form.promisor || null, recipient_id: form.recipient || null, offset_seconds: Number(form.offset), expires_at: form.expiry || null };
  const condition = { task_id: form.conditionTask || null, only_states: form.onlyStates, stop_states: form.stopStates };
  const extra = { ...(form.triggerKind !== "manual" ? { trigger_config: config, external_sources_enabled: false as const } : {}), ...(form.triggerKind !== "manual" || !automationSame(condition, { task_id: null, only_states: [], stop_states: ["completed"] }) ? { conditions: condition } : {}), ...(form.triggerKind !== "manual" || form.cascade !== "3" ? { max_cascade_depth: Number(form.cascade) } : {}) };
  return parseAutomationSpec({ ...(form.personalSummary ? { personal_summary: parseSummarySelection(form.personalSummary) } : {}), name: form.name, goal: form.goal, purpose: form.purpose, stop_condition: form.stop, trigger_kind: form.triggerKind, ...extra, product_id: form.productId || null, skill_keys: selected, validation_budget_id: form.budgetId || null, token_limit: Number(form.tokens), budget: { limit_micro_usd: micro, input_token_limit: Number(form.input), output_token_limit: Number(form.output), call_limit: Number(form.calls) }, cooldown_seconds: Number(form.cooldown), max_runs: Number(form.maxRuns), allow_network: false, mcp_tools: [], cross_object_write: false, ...(cadence ? { template: STATUS_UPDATE_TEMPLATE } : {}) });
}
export const automationTemplatesPath = (scope: AutomationScope) => `v1/categories/${scope.categoryId}/automation-templates`;
/** Fixed server templates; a missing or partial read is an error, never an empty catalog. */
export function parseAutomationTemplates(v: unknown): AutomationTemplate[] {
  if (!automationRecord(v) || v.version !== "automation-templates/v1" || !Array.isArray(v.templates) || !v.templates.length || !v.templates.every(row => automationRecord(row) && text(row.key) && text(row.name) && text(row.summary) && ["deterministic", "model"].includes(String(row.mode)) && typeof row.model_calls === "boolean" && typeof row.always_on === "boolean" && typeof row.instantiable === "boolean" && text(row.queue) && text(row.scope) && text(row.basis_label)) || !unique(v.templates.map(row => String((row as Record<string, unknown>).key)))) throw new Error("规则模板目录未完整取得。");
  const cadence = v.templates.find(row => automationRecord(row) && row.key === STATUS_UPDATE_TEMPLATE) as Record<string, unknown> | undefined, d = cadence?.defaults;
  if (!cadence || !automationRecord(d) || !text(d.name) || !text(d.goal) || !text(d.purpose) || !text(d.stop_condition) || !integer(d.interval_seconds) || !zone(d.original_timezone) || !integer(d.cooldown_seconds, 0)) throw new Error("项目周报模板缺少固定预填内容。");
  return structuredClone(v.templates) as AutomationTemplate[];
}
const lines = (v: unknown): v is string[] => Array.isArray(v) && v.every(text);
/** The server's own words for what a rule may do; an incomplete one is not shown as "nothing". */
export function parseAutomationPromise(v: unknown): AutomationPromise | null {
  return automationRecord(v) && lines(v.does) && lines(v.prepares) && lines(v.never) && v.never.length > 0 ? { does: v.does, prepares: v.prepares, never: v.never } : null;
}
/** P290: the whole rule the project owner switches on from the project page. */
export function statusPublishSpec(template: AutomationTemplate, project: { id: string; productId: string }, firstAt: string, zoneName: string): AutomationSpec {
  const d = template.defaults;
  if (template.key !== STATUS_PUBLISH_TEMPLATE || !d) throw new Error("自动发周报的模板未完整取得，请重试。");
  return parseAutomationSpec({ name: d.name, goal: d.goal, purpose: d.purpose, stop_condition: d.stop_condition, trigger_kind: "schedule", trigger_config: { first_at: firstAt, original_timezone: zoneName, interval_seconds: d.interval_seconds, expires_at: null, project_id: project.id }, product_id: project.productId, skill_keys: [], validation_budget_id: null, token_limit: 1, budget: { limit_micro_usd: 0, input_token_limit: 0, output_token_limit: 0, call_limit: 0 }, cooldown_seconds: d.cooldown_seconds, max_runs: STATUS_PUBLISH_RUNS, allow_network: false, mcp_tools: [], cross_object_write: false, template: STATUS_PUBLISH_TEMPLATE });
}
/** Prefill only; the owner reviews every field, and activation is still one confirmation. */
export function statusUpdateFormPatch(template: AutomationTemplate, skills: AutomationList["skills"], now = Date.now()): Partial<AutomationForm> {
  const d = template.defaults;
  if (template.key !== STATUS_UPDATE_TEMPLATE || !d) throw new Error("所选模板不是项目周报周期。");
  if (!skills.some(row => row.key === "work_management")) throw new Error("当前目录中没有项目工作技能，不能设置项目周报起草。");
  let firstAt = "";
  if (d.interval_seconds === 7 * 86400) {
    try { firstAt = weeklySlotSchedule(4, d.original_timezone, "17:00", now); } catch { firstAt = ""; }
  }
  return { template: STATUS_UPDATE_TEMPLATE, personalSummary: null, calendar: "", triggerKind: "schedule", firstAt, name: d.name, goal: d.goal, purpose: d.purpose, stop: d.stop_condition, skills: ["work_management"], interval: String(d.interval_seconds), timezone: d.original_timezone, cooldown: String(d.cooldown_seconds), maxRuns: "52", expiry: "" };
}
export function blankAutomationLocal(scope: AutomationScope): AutomationLocal { return { schema_version: 1, scope: structuredClone(scope), selectedRuleId: null, editRuleId: null, form: blankAutomationForm(), pending: null }; }
export function restoreAutomationLocal(v: unknown, scope: AutomationScope): AutomationLocal | null {
  if (!automationRecord(v) || !fields(v, ["schema_version", "scope", "selectedRuleId", "editRuleId", "form", "pending"]) || v.schema_version !== 1 || !automationSame(v.scope, scope) || !(v.selectedRuleId === null || uuid(v.selectedRuleId)) || !(v.editRuleId === null || uuid(v.editRuleId)) || !automationRecord(v.form) || !(v.pending === null || validAutomationPending(v.pending, scope))) return null;
  const saved = v.form, defaults = blankAutomationForm(), legacy = ["productId", "name", "goal", "purpose", "stop", "skills", "budgetId", "amount", "input", "output", "calls", "tokens", "cooldown", "maxRuns"];
  if (!fields(saved, Object.keys(defaults)) || !legacy.every(key => key in saved)) return null;
  const form: Record<string, unknown> = { ...defaults, ...saved };
  try { if (form.personalSummary !== null) parseSummarySelection(form.personalSummary); } catch { return null; }
  if (!Object.keys(defaults).filter(key => key !== "personalSummary").every(key => ["skills", "eventTypes", "onlyStates", "stopStates"].includes(key) ? Array.isArray(form[key]) && form[key].every(text) && unique(form[key]) : typeof form[key] === "string") || !triggerKinds.includes(String(form.triggerKind))) return null;
  // Upgrade only the editable form. Original pending bodies/keys/tokens are never normalized.
  return structuredClone({ ...v, form }) as AutomationLocal;
}
