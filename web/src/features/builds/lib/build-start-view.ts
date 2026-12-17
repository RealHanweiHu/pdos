import type { BuildKit } from "@/features/builds/build-kit";
import { proofClockCurrent } from "@/lib/proof-clock";
import type { DefinitionReference, DefinitionSource } from "@/lib/product-view";
import type { SourceRead } from "@/lib/project-plan-view";
import type { Build } from "@/lib/build-preparation-view";
import type { ProfessionalAuthority } from "@/lib/verification-professional";

export type BuildStartApi = <T>(path: string, body?: unknown) => Promise<T>;
export const startOperations = ["build.readiness.compute", "build.engineering.authorize", "build.manufacturing.authorize", "build.start"] as const;
export type StartOperation = typeof startOperations[number];
export type AuthorizationRole = "engineering" | "manufacturing";
export const startOperationNames: Record<StartOperation, string> = { "build.readiness.compute": "固定用途准备度计算", "build.engineering.authorize": "工程批准 / 撤回", "build.manufacturing.authorize": "制造批准 / 撤回", "build.start": "真实开工事件登记" };
export const authorizationRoleNames: Record<AuthorizationRole, string> = { engineering: "工程", manufacturing: "制造" };
export type ExecutionScope = { purpose: string; quantity: string; unit: string; site: string; window_start: string; window_end: string; window_timezone: string };
export type ScopeDraft = { purpose: string; quantity: string; unit: string; site: string; start: string; finish: string; timezone: string; reason: string };
export const professionalRuleNames = { product_definition_applicability: "型号定义对本用途的适用性", verification_objective_applicability: "本轮验证目标对本用途的适用性", process_configuration_applicability: "固定制造配置对本用途的适用性", output_disposition_applicability: "产出与异常品处置要求对本用途的适用性" };
export type ProfessionalRule = keyof typeof professionalRuleNames;
export const roleRules: Record<AuthorizationRole, ProfessionalRule[]> = { engineering: ["product_definition_applicability", "verification_objective_applicability"], manufacturing: ["process_configuration_applicability", "output_disposition_applicability"] };
export const startControlNames = { no_test_run_or_sample_qualification: "本次批准不授予测试开测或样件合格资格", no_external_delivery: "本次批准不授权任何外部交付", retain_traceable_outputs: "产出与异常品必须保留可追溯记录", stop_on_configuration_deviation: "固定配置发生偏离时停止执行并重新办理" };
export type StartControl = keyof typeof startControlNames;
export type ProfessionalRuleDraft = { ruleId: ProfessionalRule; status: "applicable" | "unknown" | "blocked"; validUntil: string; reason: string; references: DefinitionReference[] };
export type ProfessionalApplicability = { rule_id: ProfessionalRule; status: "applicable" | "unknown" | "blocked"; valid_until: string | null; reason: string; sources: DefinitionReference[] };
export type AuthorizationDraft = { action: "approve" | "revoke"; validUntil: string; reason: string; references: DefinitionReference[]; professional: ProfessionalRuleDraft[]; controls: StartControl[] };
export type StartEventDraft = { occurredAt: string; timezone: string; eventSource: DefinitionReference | null; reason: string };
export const blankAuthorization = (role?: AuthorizationRole): AuthorizationDraft => ({ action: "approve", validUntil: "", reason: "", references: [], professional: role ? roleRules[role].map(ruleId => ({ ruleId, status: "unknown", validUntil: "", reason: "", references: [] })) : [], controls: [] });
export const blankStartEvent = (): StartEventDraft => ({ occurredAt: "", timezone: "", eventSource: null, reason: "" });
export const blankScope = (build?: Build): ScopeDraft => ({ purpose: build?.purpose ?? "", quantity: build?.planned_quantity ?? "", unit: build?.unit ?? "", site: "", start: "", finish: "", timezone: "", reason: "" });
export const startRecord = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
export function stableStart(value: unknown): unknown { return Array.isArray(value) ? value.map(stableStart) : startRecord(value) ? Object.fromEntries(Object.keys(value).sort().map(key => [key, stableStart(value[key])])) : value; }
export const sameStart = (a: unknown, b: unknown): boolean => JSON.stringify(stableStart(a)) === JSON.stringify(stableStart(b));
export function startTime(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?(Z|[+-]\d{2}:\d{2})$/.exec(value);
  if (!match || !Number.isFinite(Date.parse(value))) return null;
  const date = new Date(0); date.setUTCFullYear(Number(match[1]), Number(match[2]), 0);
  if (Number(match[2]) < 1 || Number(match[2]) > 12 || Number(match[3]) < 1 || Number(match[3]) > date.getUTCDate() || Number(match[4]) > 23 || Number(match[5]) > 59 || Number(match[6] ?? 0) > 59) return null;
  const fraction = (match[7] ?? "").padEnd(6, "0").replace(/0+$/, "");
  return new Date(Date.parse(value.replace(/\.\d+(?=Z|[+-]\d{2}:\d{2}$)/i, ""))).toISOString().replace(/\.000Z$/, `${fraction ? `.${fraction}` : ""}Z`);
}
export function startZone(value: string): string { const zone = value.trim(); if (!zone || zone.length > 120) throw new Error("请填写原始 IANA 时区，例如 America/Los_Angeles。"); try { new Intl.DateTimeFormat("zh-CN", { timeZone: zone }); } catch { throw new Error("原始 IANA 时区尚不有效，请核对。"); } return zone; }
export function startText(value: string, label: string, max = 2000, min = 1): string { const text = value.trim(); if (text.length < min || text.length > max) throw new Error(`${label}须为 ${min}–${max} 字的明确说明。`); return text; }
export function startDecimal(value: string): string { const text = value.trim(), match = /^(\d+)(?:\.(\d+))?$/.exec(text); if (!match || !/[1-9]/.test(text) || (match[1].replace(/^0+/, "").length || 1) + (match[2]?.length ?? 0) > 24 || (match[2]?.length ?? 0) > 8) throw new Error("数量须为大于零的十进制数，最多 24 位总数与 8 位小数，不能用零代替未知。"); const whole = match[1].replace(/^0+/, "") || "0", fraction = (match[2] ?? "").replace(/0+$/, ""); return fraction ? `${whole}.${fraction}` : whole; }
export function startReads(...sets: SourceRead[][]): SourceRead[] { const map = new Map<string, number>(); for (const ref of sets.flat()) { if (!ref.artifact_id || !Number.isSafeInteger(ref.expected_revision) || ref.expected_revision < 1) throw new Error("要用到的依据没有读全，请刷新。"); if (map.has(ref.artifact_id) && map.get(ref.artifact_id) !== ref.expected_revision) throw new Error("同一来源采用了不同版本，请先重核。"); map.set(ref.artifact_id, ref.expected_revision); } return [...map].sort(([a], [b]) => a.localeCompare(b)).map(([artifact_id, expected_revision]) => ({ artifact_id, expected_revision })); }
export const startReferenceReads = (refs: DefinitionReference[]): SourceRead[] => startReads(refs.map(ref => ({ artifact_id: ref.artifact_id, expected_revision: ref.expected_revision })));
export const startReferenceKey = (ref: DefinitionReference): string => JSON.stringify([ref.artifact_id, ref.expected_revision, ref.line, ref.quote]);
export function exactStartReference(source: DefinitionSource, line: number, value: string): DefinitionReference { const quote = value.trim(); if (source.status !== "active" || !Number.isSafeInteger(line) || line < 1 || !quote || quote.length > 4000 || !source.content.split(/\r?\n/)[line - 1]?.includes(quote)) throw new Error("请选择有效原文行，并保留可精确核对的摘录。"); return { artifact_id: source.id, expected_revision: source.revision, line, quote }; }
export const startCapability = (value: unknown, operation: string): boolean => startRecord(value) && value[operation] === true;
export const startAuthorityReads = (authority?: ProfessionalAuthority): SourceRead[] => startReads(authority?.required_source_read_set ?? []);

export type StartRow = { id: string; revision: number; build_id: string; project_id: string; owner_id: string; visibility: string; status: string; created_at: string | null; source_status: string; required_source_read_set: SourceRead[] } & Record<string, unknown>;
export type ExecutionAssessment = StartRow & { execution_scope: ExecutionScope; result: { state: string; checks: Record<string, unknown>[]; fact_refs: Record<string, unknown>[]; facts_revision: string | null; valid_until: string | null; nature: string } & Record<string, unknown>; snapshot_sha256: string; is_current: boolean };
export type ExecutionAuthorization = StartRow & { role: AuthorizationRole; action: "approve" | "revoke"; assessment_id: string; assessment_revision: number; assessment_sha256: string; authority_snapshot: ProfessionalAuthority; valid_until: string | null; is_current: boolean; reason: string; sources: DefinitionReference[]; professional_assessments?: ProfessionalApplicability[]; accepted_controls?: StartControl[] };
export type BuildStartFact = StartRow & { assessment_id: string; occurred_at: string; occurred_timezone: string; received_at?: string; event_source: DefinitionReference | null; reason: string; engineering_authorization_id: string; manufacturing_authorization_id: string; reservations: Record<string, unknown> | Record<string, unknown>[] };
export type BuildStartCapabilities = Partial<Record<"readiness_compute" | "engineering_approve" | "engineering_revoke" | "manufacturing_approve" | "manufacturing_revoke" | "start", boolean>> & { blockers?: unknown[]; authority?: Record<string, ProfessionalAuthority>; revoke_authority?: Partial<Record<AuthorizationRole, ProfessionalAuthority>>; required_source_read_set?: SourceRead[]; stop_required?: boolean; execution_status?: string; execution_qualification?: string };
export type BuildStartList = { assessments: ExecutionAssessment[]; current_assessment_by_build: Record<string, { assessment_id: string; revision: number }>; authorizations: ExecutionAuthorization[]; current_authorization_by_build: Record<string, Partial<Record<AuthorizationRole, { decision_id: string; revision: number }>>>; starts: BuildStartFact[]; capabilities_by_build: Record<string, BuildStartCapabilities>; kit_by_build: Record<string, BuildKit>; has_more: boolean; unavailable_count: number };
export const emptyBuildStart: BuildStartList = { assessments: [], current_assessment_by_build: {}, authorizations: [], current_authorization_by_build: {}, starts: [], capabilities_by_build: {}, kit_by_build: {}, has_more: false, unavailable_count: 0 };
export type AssessmentPayload = { build_id: string; expected_build_revision: number; execution_scope: ExecutionScope; previous_assessment_id: string | null; expected_previous_revision: number; reason: string };
export type AssessmentInputs = { build_id: string; build_revision: number; execution_scope: ExecutionScope; required_source_read_set: SourceRead[]; result: ExecutionAssessment["result"] };
export function validAssessmentInputs(value: unknown, payload: AssessmentPayload): value is AssessmentInputs {
  if (!startRecord(value) || value.build_id !== payload.build_id || value.build_revision !== payload.expected_build_revision || !startRecord(value.execution_scope) || !startRecord(value.result) || !Array.isArray(value.result.checks) || !Array.isArray(value.required_source_read_set)) return false;
  const scope: Record<string, unknown> = { ...value.execution_scope, window_start: startTime(value.execution_scope.window_start), window_end: startTime(value.execution_scope.window_end) };
  if (typeof scope.quantity !== "string") return false;
  try { scope.quantity = startDecimal(scope.quantity); startReads(value.required_source_read_set as SourceRead[]); } catch { return false; }
  return sameStart(scope, payload.execution_scope);
}
export type AuthorizationPayload = { assessment_id: string; expected_assessment_revision: number; expected_assessment_sha256: string; action: "approve" | "revoke"; previous_decision_id: string | null; expected_previous_revision: number; valid_until: string | null; reason: string; professional_assessments: ProfessionalApplicability[]; accepted_controls: StartControl[]; sources: DefinitionReference[]; approval_token?: string | null };
export type StartPayload = { assessment_id: string; expected_assessment_revision: number; expected_assessment_sha256: string; engineering_authorization_id: string; expected_engineering_authorization_revision: number; manufacturing_authorization_id: string; expected_manufacturing_authorization_revision: number; occurred_at: string; occurred_timezone: string; event_source: DefinitionReference | null; reason: string; kit_confirmation_id?: string; expected_kit_confirmation_revision?: number; confirmation_token?: string | null };
export type StartCommand = { command_id: string; idempotency_key: string; product_id: string; expected_revision: number; operation: StartOperation; source_read_set: SourceRead[]; payload: AssessmentPayload | AuthorizationPayload | StartPayload };
export type StartPending = { stage: "preview" | "execute"; command: StartCommand };
export type StartPreview = { command: StartCommand; expires_at: string | null; write_tier?: "T1" | "T2"; approval_token?: string; confirmation_token?: string; review: { operation?: StartOperation; before: unknown; after: Record<string, unknown>; effect: string; reason?: string; authority?: ProfessionalAuthority } & Record<string, unknown> };
export type BuildStartDraft = { scope: ScopeDraft; engineering: AuthorizationDraft; manufacturing: AuthorizationDraft; event: StartEventDraft; references: DefinitionReference[] };
export type LocalBuildStart = { selectedBuildId: string; selectedAssessmentId: string; drafts: Record<string, BuildStartDraft>; pending: StartPending | null };
export const blankBuildStart = (build?: Build): BuildStartDraft => ({ scope: blankScope(build), engineering: blankAuthorization("engineering"), manufacturing: blankAuthorization("manufacturing"), event: blankStartEvent(), references: [] });
export const startTier = (operation: StartOperation): "T0" | "T1" | "T2" => operation === "build.readiness.compute" ? "T0" : operation === "build.start" ? "T1" : "T2";
export function normalizeBuildStart(value: unknown): BuildStartList {
  if (!startRecord(value) || !Array.isArray(value.assessments) || !Array.isArray(value.authorizations) || !Array.isArray(value.starts) || !startRecord(value.current_assessment_by_build) || !startRecord(value.current_authorization_by_build) || !startRecord(value.capabilities_by_build)) throw new Error("当前试制准备、授权或开工读模型不完整，请刷新核对。");
  const rows = [...value.assessments, ...value.authorizations, ...value.starts];
  if (rows.some(row => !startRecord(row) || typeof row.id !== "string" || !Number.isSafeInteger(row.revision) || typeof row.build_id !== "string" || !Array.isArray(row.required_source_read_set)) || value.assessments.some(row => !startRecord(row) || !startRecord(row.execution_scope) || !startRecord(row.result) || !Array.isArray(row.result.checks) || typeof row.snapshot_sha256 !== "string")) throw new Error("固定评估与事实缺少关键版本信息，未启用后续动作。");
  return { assessments: value.assessments as ExecutionAssessment[], authorizations: value.authorizations as ExecutionAuthorization[], starts: value.starts as BuildStartFact[], current_assessment_by_build: value.current_assessment_by_build as BuildStartList["current_assessment_by_build"], current_authorization_by_build: value.current_authorization_by_build as BuildStartList["current_authorization_by_build"], capabilities_by_build: value.capabilities_by_build as BuildStartList["capabilities_by_build"], kit_by_build: startRecord(value.kit_by_build) ? value.kit_by_build as BuildStartList["kit_by_build"] : {}, unavailable_count: typeof value.unavailable_count === "number" ? value.unavailable_count : 0, has_more: value.has_more === true };
}
export function scopePayload(build: Build, draft: ScopeDraft, previous?: ExecutionAssessment): AssessmentPayload {
  const start = startTime(draft.start.trim()), finish = startTime(draft.finish.trim());
  if (!start || !finish || Date.parse(finish) <= Date.parse(start)) throw new Error("请明确带时区的执行窗口，结束须晚于开始。");
  if (previous && previous.build_id !== build.id) throw new Error("复评须固定同一轮当前评估，不能串用其他轮次。");
  const unit = startText(draft.unit, "单位", 160); if (unit !== build.unit) throw new Error("执行单位须与本轮固定计划一致，不进行未知单位换算。");
  const quantity = startDecimal(draft.quantity); if (quantity !== startDecimal(build.planned_quantity)) throw new Error("本版执行数量须精确等于原计划数量，不提供缩量换算路径。");
  return { build_id: build.id, expected_build_revision: build.revision, execution_scope: { purpose: startText(draft.purpose, "本次执行用途", 160), quantity, unit, site: startText(draft.site, "明确执行场地", 160), window_start: start, window_end: finish, window_timezone: startZone(draft.timezone) }, previous_assessment_id: previous?.id ?? null, expected_previous_revision: previous?.revision ?? 0, reason: startText(draft.reason, "准备度计算原因") };
}
function assessmentBinding(assessment: ExecutionAssessment): { assessment_id: string; expected_assessment_revision: number; expected_assessment_sha256: string } { if (!/^[0-9a-f]{64}$/.test(assessment.snapshot_sha256) || !Number.isSafeInteger(assessment.revision) || assessment.revision < 1) throw new Error("固定评估摘要尚未核对，请刷新。"); return { assessment_id: assessment.id, expected_assessment_revision: assessment.revision, expected_assessment_sha256: assessment.snapshot_sha256 }; }
export function authorizationPayload(assessment: ExecutionAssessment, role: AuthorizationRole, draft: AuthorizationDraft, previous?: ExecutionAuthorization): AuthorizationPayload {
  if (!["approve", "revoke"].includes(draft.action) || !draft.references.length) throw new Error("工程或制造决定须明确批准或撤回，并选择 至少一条精确原文依据。");
  if (previous && (previous.build_id !== assessment.build_id || previous.role !== role)) throw new Error("上一份决定须属于同一轮和同一专业职责。");
  if (draft.action === "revoke" && !previous) throw new Error("撤回须指向本专业已有的那份决定。");
  const until = draft.validUntil.trim() ? startTime(draft.validUntil.trim()) : null; if (draft.validUntil.trim() && !until) throw new Error("临时决定的有效至时点须明确包含时区。");
  let professional: ProfessionalApplicability[] = [], controls: StartControl[] = [];
  if (draft.action === "approve") {
    if (until && Date.parse(until) < Date.parse(assessment.execution_scope.window_end)) throw new Error("批准有效期须覆盖整个执行窗口。");
    if (draft.professional.length !== roleRules[role].length || new Set(draft.professional.map(row => row.ruleId)).size !== draft.professional.length || draft.professional.some(row => !roleRules[role].includes(row.ruleId))) throw new Error("须逐项核对本专业的两个固定适用要求，不能替换规则或用另专业结论代替。");
    professional = draft.professional.map(row => { const validUntil = row.validUntil.trim() ? startTime(row.validUntil.trim()) : null; if (row.status !== "applicable" || !row.references.length || row.validUntil.trim() && !validUntil || validUntil && Date.parse(validUntil) < Date.parse(assessment.execution_scope.window_end)) throw new Error("批准须逐项写明是否适用并给出依据；临时结论须覆盖整个执行范围。"); return { rule_id: row.ruleId, status: row.status, valid_until: validUntil, reason: startText(row.reason, "专业适用核对原因"), sources: row.references.map(ref => ({ ...ref })) }; });
    if (new Set(draft.controls).size !== 4 || draft.controls.length !== 4 || draft.controls.some(key => !Object.hasOwn(startControlNames, key))) throw new Error("须逐条接受全部四项内部执行限制，不能默认勾选或扩大放行范围。"); controls = Object.keys(startControlNames) as StartControl[];
  }
  return { ...assessmentBinding(assessment), action: draft.action, previous_decision_id: previous?.id ?? null, expected_previous_revision: previous?.revision ?? 0, valid_until: until, reason: startText(draft.reason, "专业决定原因"), professional_assessments: professional, accepted_controls: controls, sources: draft.references.map(ref => ({ ...ref })) };
}
export function startEventPayload(assessment: ExecutionAssessment, engineering: ExecutionAuthorization, manufacturing: ExecutionAuthorization, draft: StartEventDraft, now = Date.now(), kit?: { id: string; revision: number } | null): StartPayload {
  const occurred = startTime(draft.occurredAt.trim()); if (!occurred || Date.parse(occurred) > now) throw new Error("请核对真实已经发生的开工时点，不能登记未来事件。");
  if (engineering.role !== "engineering" || manufacturing.role !== "manufacturing" || engineering.build_id !== assessment.build_id || manufacturing.build_id !== assessment.build_id || engineering.assessment_id !== assessment.id || manufacturing.assessment_id !== assessment.id) throw new Error("须选定本评估对应的工程与制造两份决定。");
  return { ...assessmentBinding(assessment), engineering_authorization_id: engineering.id, expected_engineering_authorization_revision: engineering.revision, manufacturing_authorization_id: manufacturing.id, expected_manufacturing_authorization_revision: manufacturing.revision, occurred_at: occurred, occurred_timezone: startZone(draft.timezone), event_source: draft.eventSource ? { ...draft.eventSource } : null, reason: startText(draft.reason, "实际开工记录原因"), ...(kit ? { kit_confirmation_id: kit.id, expected_kit_confirmation_revision: kit.revision } : {}) };
}
export function makeStartCommand(product: { id: string; revision: number }, operation: StartOperation, payload: StartCommand["payload"], reads: SourceRead[], id: string, key: string): StartCommand { return { command_id: id, idempotency_key: key, product_id: product.id, expected_revision: product.revision, operation, payload, source_read_set: startReads(reads) }; }
function normalizedCommandPayload(value: Record<string, unknown>): Record<string, unknown> { const result = { ...value }; delete result.confirmation_token; delete result.approval_token; for (const key of ["valid_until", "occurred_at"]) if (key in result) result[key] = startTime(result[key]); if (Array.isArray(result.professional_assessments)) result.professional_assessments = result.professional_assessments.map(row => startRecord(row) ? { ...row, valid_until: startTime(row.valid_until) } : row); return result; }
export function validStartPreview(value: unknown, original: StartCommand, now = Date.now()): value is StartPreview {
  if (!startRecord(value) || !startRecord(value.command) || !startRecord(value.command.payload) || !startRecord(value.review) || !startRecord(value.review.after) || typeof value.review.effect !== "string" || !value.review.effect.trim() || !proofClockCurrent(startTier(original.operation), value.expires_at, now) || startTier(original.operation) === "T0") return false;
  const tier = startTier(original.operation), command = value.command, fields = command.payload, token = tier === "T2" ? "approval_token" : "confirmation_token";
  if (!startRecord(fields)) return false;
  const after = value.review.after, binding = original.payload as AuthorizationPayload | StartPayload;
  if (after.assessment_id !== binding.assessment_id || after.assessment_revision !== binding.expected_assessment_revision || after.assessment_sha256 !== binding.expected_assessment_sha256 || tier === "T2" && (after.role !== (original.operation === "build.engineering.authorize" ? "engineering" : "manufacturing") || after.action !== (original.payload as AuthorizationPayload).action)) return false;
  return ["command_id", "idempotency_key", "operation", "product_id", "expected_revision"].every(key => command[key] === original[key as keyof StartCommand]) && typeof fields[token] === "string" && fields[token].length >= 20 && (tier !== "T2" || value.write_tier === "T2" && value.approval_token === fields.approval_token) && sameStart(normalizedCommandPayload(fields), normalizedCommandPayload(original.payload as unknown as Record<string, unknown>)) && sameStart(command.source_read_set, original.source_read_set) && (value.review.operation === undefined || value.review.operation === original.operation);
}
export const startReceiptTypes: Record<StartOperation, string> = { "build.readiness.compute": "build_execution_assessment", "build.engineering.authorize": "build_authorization", "build.manufacturing.authorize": "build_authorization", "build.start": "build_start" };
export function validStartReceipt(value: unknown, command: StartCommand): value is { id: string; subject_id: string; subject_type: string; operation: string } { return startRecord(value) && typeof value.id === "string" && !!value.id && typeof value.subject_id === "string" && !!value.subject_id && value.subject_type === startReceiptTypes[command.operation] && value.operation === command.operation; }
// A refused start states its own rule ("实际开工不能早于两项具名批准。"); pass that
// plain-language reason through instead of a catch-all (walkthrough N2). Only
// short Chinese sentences are shown, never codes, identifiers or stack text.
export function startRefusalReason(value: unknown): string | null { const message = startRecord(value) && typeof value.message === "string" ? value.message.trim() : ""; return message && message.length <= 240 && /[\u4e00-\u9fff]/.test(message) && !/[A-Z]{3,}_[A-Z_]+|traceback|stack trace|[0-9a-f]{8}-[0-9a-f]{4}-/i.test(message) ? message : null; }
export function safeStartError(value: unknown, readOnly = false): { status?: number; message: string } { const failure = startRecord(value) ? value : {}, status = typeof failure.status === "number" ? failure.status : undefined, refused = [400, 404, 409, 410, 422].includes(status ?? 0); return { status, message: readOnly ? "当前试制准备、授权与事实暂时无法读取，请刷新核对。本次只读刷新没有发起操作。" : status === 401 || status === 403 ? "当前用途的访问、职责或专业资格不足，请重新核对授权范围。" : refused ? startRefusalReason(failure) ?? "当前版本、用途窗口、来源、资格或真实事件不符合办理条件，请刷新并逐项核对。" : "没能确认是否办理成功。请再试一次，不会重复办理。" }; }
const strings = (value: Record<string, unknown>, keys: string[]): boolean => keys.every(key => typeof value[key] === "string");
const validReference = (value: unknown): value is DefinitionReference => startRecord(value) && typeof value.artifact_id === "string" && !!value.artifact_id && Number.isSafeInteger(value.expected_revision) && Number(value.expected_revision) > 0 && Number.isSafeInteger(value.line) && Number(value.line) > 0 && typeof value.quote === "string" && !!value.quote && value.quote.length <= 4000;
const validReferences = (value: unknown): value is DefinitionReference[] => Array.isArray(value) && value.every(validReference);
function validLocalDraft(value: unknown): value is BuildStartDraft {
  if (!startRecord(value) || !startRecord(value.scope) || !strings(value.scope, ["purpose", "quantity", "unit", "site", "start", "finish", "timezone", "reason"]) || !startRecord(value.event) || !strings(value.event, ["occurredAt", "timezone", "reason"]) || !(value.event.eventSource === null || validReference(value.event.eventSource)) || !validReferences(value.references)) return false;
  return [value.engineering, value.manufacturing].every(draft => startRecord(draft) && ["approve", "revoke"].includes(String(draft.action)) && strings(draft, ["validUntil", "reason"]) && validReferences(draft.references) && Array.isArray(draft.professional) && draft.professional.length <= 4 && draft.professional.every(row => startRecord(row) && Object.hasOwn(professionalRuleNames, String(row.ruleId)) && ["applicable", "unknown", "blocked"].includes(String(row.status)) && strings(row, ["validUntil", "reason"]) && validReferences(row.references)) && Array.isArray(draft.controls) && draft.controls.length <= 4 && draft.controls.every(key => typeof key === "string" && Object.hasOwn(startControlNames, key)));
}
export function restoreBuildStart(value: unknown, productId: string, principalId: string): LocalBuildStart | null {
  if (!startRecord(value) || value.schema_version !== 1 || value.product_id !== productId || value.principal_id !== principalId || !strings(value, ["selectedBuildId", "selectedAssessmentId"]) || !startRecord(value.drafts) || !Object.values(value.drafts).every(validLocalDraft)) return null;
  if (value.pending !== null) {
    const pending = value.pending; if (!startRecord(pending) || !["preview", "execute"].includes(String(pending.stage)) || !startRecord(pending.command)) return null;
    const command = pending.command;
    if (command.product_id !== productId || !strings(command, ["command_id", "idempotency_key"]) || !command.command_id || !command.idempotency_key || !Number.isSafeInteger(command.expected_revision) || Number(command.expected_revision) < 1 || !startOperations.includes(command.operation as StartOperation) || !Array.isArray(command.source_read_set) || !command.source_read_set.every(ref => startRecord(ref) && typeof ref.artifact_id === "string" && !!ref.artifact_id && Number.isSafeInteger(ref.expected_revision) && Number(ref.expected_revision) > 0) || !startRecord(command.payload) || typeof command.payload.reason !== "string") return null;
    const payload = command.payload, tier = startTier(command.operation as StartOperation);
    if (tier === "T0") { if (pending.stage !== "execute" || typeof payload.build_id !== "string" || payload.build_id !== value.selectedBuildId || !Number.isSafeInteger(payload.expected_build_revision) || !startRecord(payload.execution_scope) || !strings(payload.execution_scope, ["purpose", "quantity", "unit", "site", "window_start", "window_end", "window_timezone"])) return null; }
    else {
      if (typeof payload.assessment_id !== "string" || !Number.isSafeInteger(payload.expected_assessment_revision) || Number(payload.expected_assessment_revision) < 1 || typeof payload.expected_assessment_sha256 !== "string" || !/^[0-9a-f]{64}$/.test(payload.expected_assessment_sha256)) return null;
      if (pending.stage === "execute") { const token = tier === "T2" ? payload.approval_token : payload.confirmation_token; if (typeof token !== "string" || token.length < 20) return null; }
      if (tier === "T2") { if (!["approve", "revoke"].includes(String(payload.action)) || (payload.valid_until !== null && !startTime(payload.valid_until)) || !validReferences(payload.sources) || payload.sources.length < 1 || !(payload.previous_decision_id === null || typeof payload.previous_decision_id === "string") || !Number.isSafeInteger(payload.expected_previous_revision) || Number(payload.expected_previous_revision) < 0 || (payload.previous_decision_id === null) !== (payload.expected_previous_revision === 0)) return null; }
      else if (!strings(payload, ["engineering_authorization_id", "manufacturing_authorization_id", "occurred_at", "occurred_timezone"]) || !startTime(payload.occurred_at) || !(payload.event_source === null || payload.event_source === undefined || validReference(payload.event_source))) return null;
    }
  }
  return { selectedBuildId: value.selectedBuildId as string, selectedAssessmentId: value.selectedAssessmentId as string, drafts: value.drafts as Record<string, BuildStartDraft>, pending: value.pending as StartPending | null };
}

/**
 * D999: "use the current time" for the actual start, as a wall-clock time with this machine's
 * offset, to the second (the server still refuses anything later than its own clock).
 */
export function nowWithOffset(at: Date = new Date()): string {
  const pad = (value: number) => String(Math.abs(value)).padStart(2, "0");
  const minutes = -at.getTimezoneOffset();
  const sign = minutes >= 0 ? "+" : "-";
  return `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}T${pad(at.getHours())}:${pad(at.getMinutes())}:${pad(at.getSeconds())}${sign}${pad(Math.trunc(minutes / 60))}:${pad(minutes % 60)}`;
}
