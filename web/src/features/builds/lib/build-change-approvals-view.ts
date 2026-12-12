import type { CommandPlan } from "@/features/quality/change-control/contracts";
import { handoffTime } from "@/lib/build-handoff-view";
import { readOrderScope, type OrderApi, type OrderContext, type OrderReadSource, type OrderSource } from "./build-change-orders-view";
import { qualityReads, qualityRecord, qualityRevision, qualitySame, qualitySourceKey, qualityTime, sourceReads, validQualitySource } from "@/lib/build-quality-loop-view";
import { proofClockCurrent } from "@/lib/proof-clock";
import type { DefinitionSource } from "@/lib/product-view";
import type { SourceRead } from "@/lib/project-plan-view";

export const approvalDisciplines = ["engineering", "manufacturing", "quality", "customer", "regulatory"] as const;
export type ApprovalDiscipline = typeof approvalDisciplines[number];
export const approvalDisciplineNames: Record<ApprovalDiscipline, string> = { engineering: "工程", manufacturing: "制造", quality: "品质", customer: "客户", regulatory: "法规" };
export type ReviewDecision = "reconfirmed" | "no_recertification_needed";
export type ApprovalDecision = { actor_id: string; at: string; text: string; review_decision?: ReviewDecision; self_approved?: boolean; reason?: string; sources: OrderReadSource[]; discipline: ApprovalDiscipline; decision_id: string; content_digest: string; expires_at: string | null };
export type ApprovalOrder = { id: string; assessment_id: string; assessment_digest: string; content_digest: string; plan: CommandPlan; policy: OrderReadSource; required_disciplines: ApprovalDiscipline[]; approvals: ApprovalDecision[]; implementations: unknown[]; effectivity: unknown[]; verifications: unknown[]; closure: unknown };
export type ApprovalScope = { context: OrderContext; orders: ApprovalOrder[]; sources: DefinitionSource[] };
export type ApprovalDraft = { discipline: "" | ApprovalDiscipline; text: string; review_decision?: ReviewDecision; reason?: string; expiresAt: string; sources: OrderSource[] };
export type ApprovalCommand = { command_id: string; idempotency_key: string; product_id: string; expected_revision: number; operation: "change.order.approve"; payload: { change_id: string; expected_change_revision: number; visibility: string; discipline: ApprovalDiscipline; text: string; review_decision?: ReviewDecision; reason?: string; expires_at: string | null; sources: OrderSource[]; approval_token?: string | null }; source_read_set: SourceRead[]; category_id?: string | null };
export type ApprovalPending = { stage: "inputs" | "preview" | "execute"; orderId: string; command: ApprovalCommand };
export type ApprovalLocal = { selectedOrderId: string; drafts: Record<string, ApprovalDraft>; pending: ApprovalPending | null };
export type ApprovalPreview = { command: ApprovalCommand; expires_at: string | null; write_tier: "T2"; named_decision: true; review: Record<string, unknown> & { before: Record<string, unknown>; after: Record<string, unknown>; effect: string } };
export const blankApprovalLocal = (): ApprovalLocal => ({ selectedOrderId: "", drafts: {}, pending: null });
export const blankApprovalDraft = (): ApprovalDraft => ({ discipline: "", text: "", expiresAt: "", sources: [] });
const uuid = (value: unknown): value is string => typeof value === "string" && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(value);
const discipline = (value: unknown): value is ApprovalDiscipline => approvalDisciplines.includes(value as ApprovalDiscipline);
const provenance = (value: unknown): value is OrderReadSource => qualityRecord(value) && uuid(value.id) && qualityRevision(value.revision) && ["artifact", "domain", "command"].includes(String(value.kind)) && typeof value.position === "string" && !!value.position;
const regulatedDiscipline = (value: unknown) => value === "customer" || value === "regulatory";
function validReview(discipline: unknown, decision: unknown) {
  return regulatedDiscipline(discipline)
    ? decision === "reconfirmed" || decision === "no_recertification_needed"
    : decision === undefined;
}
const nullableTime = (value: unknown) => value === null || !!qualityTime(value);
const exactKeys = (value: Record<string, unknown>, keys: string[]) => Object.keys(value).every(key => keys.includes(key));
function validDecision(value: unknown): value is ApprovalDecision {
  return qualityRecord(value) && validReview(value.discipline, value.review_decision) && (value.self_approved === undefined || (value.self_approved === true && typeof value.reason === "string" && !!value.reason.trim())) && uuid(value.actor_id) && uuid(value.decision_id) && !!qualityTime(value.at) && typeof value.text === "string" && !!value.text.trim() && discipline(value.discipline) && typeof value.content_digest === "string" && !!value.content_digest && nullableTime(value.expires_at) && Array.isArray(value.sources) && !!value.sources.length && value.sources.every(provenance);
}
export function approvalOrders(context: OrderContext): ApprovalOrder[] {
  const values = context.change.request.orders;
  if (!Array.isArray(values) || values.some(value => !qualityRecord(value) || !uuid(value.id) || !uuid(value.assessment_id) || typeof value.assessment_digest !== "string" || typeof value.content_digest !== "string" || !value.content_digest || !qualityRecord(value.plan) || !uuid(value.plan.id) || !nullableTime(value.plan.expires_at) || !Array.isArray(value.plan.items) || !value.plan.items.length || !value.plan.items.every(qualityRecord) || !Array.isArray(value.plan.dispositions) || !value.plan.dispositions.every(qualityRecord) || !provenance(value.policy) || !Array.isArray(value.required_disciplines) || !value.required_disciplines.length || !value.required_disciplines.every(discipline) || new Set(value.required_disciplines).size !== value.required_disciplines.length || !Array.isArray(value.approvals) || !value.approvals.every(validDecision) || new Set(value.approvals.map(row => row.discipline)).size !== value.approvals.length || value.approvals.some(row => !(value.required_disciplines as unknown[]).includes(row.discipline) || row.content_digest !== value.content_digest) || !["implementations", "effectivity", "verifications"].every(key => Array.isArray(value[key])) || !("closure" in value))) throw new Error("没能读取完整的变更令，请重试。");
  if (new Set(values.map(row => row.id)).size !== values.length) throw new Error("变更令有重复，暂不能批准，请联系管理员。");
  return values as ApprovalOrder[];
}
export async function readApprovalScope(api: OrderApi, productId: string, changeId: string, projectId: string, current: () => boolean): Promise<ApprovalScope | null> {
  if (!uuid(productId) || !uuid(changeId) || (projectId && !uuid(projectId))) throw new Error("请选择型号、项目和变更。");
  const value = await readOrderScope(api, productId, changeId, projectId, current);
  if (!value || !current()) return null;
  const context = value.context, indexed = value.changes.find(row => row.change_id === changeId);
  if (!context || !indexed || indexed.current !== true || indexed.id !== context.change.id || indexed.revision !== context.change.revision || indexed.project_id !== context.change.project_id || indexed.status !== context.change.status || context.change.current === false || (context.change.source_status !== undefined && context.change.source_status !== "current") || !qualityRecord(context.change.request.scope) || context.change.request.scope.product_id !== productId || context.change.request.scope.project_id !== context.change.project_id || context.change.request.id !== changeId || context.change.request.revision !== context.change.revision || context.change.request.status !== context.change.status) throw new Error("所选变更已更新，请刷新。");
  return { context, orders: approvalOrders(context), sources: value.sources };
}
function canonical(value: unknown, field = ""): unknown {
  if (Array.isArray(value)) return value.map(row => canonical(row));
  if (qualityRecord(value)) return Object.fromEntries(Object.entries(value).filter(([key]) => key !== "approval_token").map(([key, row]) => [key, canonical(row, key)]));
  return ["expires_at", "valid_from", "valid_until"].includes(field) && value !== null ? handoffTime(value) : value;
}
function sameCommand(value: unknown, original: ApprovalCommand, reads: boolean): value is ApprovalCommand {
  if (!validApprovalCommand(value, original.product_id, original.payload.change_id) || !["command_id", "idempotency_key", "product_id", "expected_revision", "operation"].every(key => value[key as keyof ApprovalCommand] === original[key as keyof ApprovalCommand]) || (original.category_id != null && value.category_id !== original.category_id) || !qualitySame(canonical(value.payload), canonical(original.payload))) return false;
  return !reads || qualitySame(value.source_read_set, original.source_read_set);
}
export function approvalInputs(value: unknown, command: ApprovalCommand): ApprovalCommand | null {
  if (!qualityRecord(value) || typeof value.allowed !== "boolean" || !sameCommand(value.command, command, false)) throw new Error("核对结果与提交内容不一致，请重试。");
  const returned = value.command;
  qualityReads(command.source_read_set, returned.source_read_set);
  if (command.source_read_set.some(read => !returned.source_read_set.some(row => row.artifact_id === read.artifact_id && row.expected_revision === read.expected_revision))) throw new Error("核对结果缺少所选依据，请重试。");
  return value.allowed ? returned : null;
}
export function makeApprovalCommand(product: { id: string; revision: number }, scope: ApprovalScope, orderId: string, draft: ApprovalDraft, id: string, key: string, now = Date.now()): ApprovalCommand {
  const order = scope.orders.at(-1), change = scope.context.change;
  if (!order || order.id !== orderId || change.status !== "review" || !qualityRecord(change.request.scope) || change.request.scope.product_id !== product.id || !uuid(id) || !uuid(key) || !uuid(product.id) || !qualityRevision(product.revision) || !discipline(draft.discipline) || !order.required_disciplines.includes(draft.discipline) || order.approvals.some(row => row.discipline === draft.discipline)) throw new Error("请选择当前变更令和待批准的专业；历史变更令不能批准。");
  const regulated = regulatedDiscipline(draft.discipline);
  if (regulated && !validReview(draft.discipline, draft.review_decision)) throw new Error("请选择复签结论并填写依据。");
  const text = draft.text.trim(), expires = draft.expiresAt.trim(), reason = draft.reason?.trim();
  if (!text || text.length > 2000 || (expires && (!qualityTime(expires) || Date.parse(expires) <= now || (order.plan.expires_at !== null && Date.parse(expires) > Date.parse(order.plan.expires_at))))) throw new Error("请填写批准说明。有效期须含时区、晚于现在且不超过变更计划；留空则不设期限。");
  if (reason && reason.length > 2000) throw new Error("自批理由最多可填 2000 字。");
  if (new Set(draft.sources.map(qualitySourceKey)).size !== draft.sources.length || draft.sources.some(ref => !scope.sources.some(row => row.id === ref.id && row.revision === ref.revision && row.status === "active"))) throw new Error("依据须来自当前有效的资料，且不能重复。");
  return { command_id: id, idempotency_key: key, product_id: product.id, expected_revision: product.revision, operation: "change.order.approve", payload: { change_id: change.change_id, expected_change_revision: change.revision, visibility: change.visibility, discipline: draft.discipline, text, ...(regulated ? { review_decision: draft.review_decision } : {}), ...(reason ? { reason } : {}), expires_at: expires || null, sources: draft.sources.map(row => ({ ...row })) }, source_read_set: sourceReads(draft.sources) };
}
export function validApprovalPreview(value: unknown, original: ApprovalCommand, scope: ApprovalScope, orderId: string, principalId: string, now = Date.now()): value is ApprovalPreview {
  if (!qualityRecord(value) || !sameCommand(value.command, original, true) || value.write_tier !== "T2" || value.named_decision !== true || !proofClockCurrent("T2", value.expires_at, now) || typeof value.command.payload.approval_token !== "string" || value.command.payload.approval_token.length < 16 || !qualityRecord(value.review) || value.review.operation !== original.operation || typeof value.review.effect !== "string" || !value.review.effect.trim() || !qualityRecord(value.review.before) || !qualityRecord(value.review.after)) return false;
  const before = value.review.before, after = value.review.after, expected = scope.orders.at(-1);
  if (!expected || expected.id !== orderId || before.id !== original.payload.change_id || before.revision !== original.payload.expected_change_revision || before.status !== "review" || !qualitySame(canonical(before), canonical(scope.context.change.request)) || after.id !== before.id || after.revision !== Number(before.revision) + 1 || !Array.isArray(after.orders) || after.orders.length !== scope.orders.length) return false;
  const unchanged = (request: Record<string, unknown>) => Object.fromEntries(Object.entries(request).filter(([key]) => !["revision", "status", "orders", "history"].includes(key)));
  if (!qualitySame(canonical(unchanged(before)), canonical(unchanged(after)))) return false;
  const order = after.orders.at(-1);
  if (!qualityRecord(order) || !Array.isArray(order.approvals) || order.approvals.length !== expected.approvals.length + 1 || !qualitySame(canonical(after.orders.slice(0, -1)), canonical(scope.orders.slice(0, -1))) || !qualitySame(canonical({ ...order, approvals: expected.approvals }), canonical(expected)) || !qualitySame(canonical(order.approvals.slice(0, -1)), canonical(expected.approvals))) return false;
  const decision = order.approvals.at(-1), payload = original.payload;
  if (!qualityRecord(decision) || decision.actor_id !== principalId || decision.discipline !== payload.discipline || decision.text !== payload.text || decision.review_decision !== payload.review_decision || decision.content_digest !== expected.content_digest || decision.at !== "server_on_save" || decision.decision_id !== "actual_consumed_named_proof_on_save" || !qualitySame(canonical({ expires_at: decision.expires_at }), canonical({ expires_at: payload.expires_at })) || !Array.isArray(decision.sources) || !decision.sources.length || !decision.sources.every(provenance)) return false;
  if (before.requester_id === principalId) {
    if (decision.self_approved !== true || !payload.reason?.trim() || decision.reason !== payload.reason.trim()) return false;
  } else if (decision.self_approved === true) return false;
  if (!Array.isArray(before.sources) || !before.sources.length || !before.sources.every(provenance)) return false;
  const decisionSources = [...new Map([...before.sources, expected.policy].map(ref => [JSON.stringify([ref.kind, ref.id, ref.revision, ref.position]), ref])).values()];
  if (!qualitySame(decision.sources, decisionSources)) return false;
  const completed = new Set([...expected.approvals.map(row => row.discipline), payload.discipline]);
  return after.status === (expected.required_disciplines.every(row => completed.has(row)) ? "approved" : "review");
}
export function validApprovalReceipt(value: unknown, command: ApprovalCommand, principalId: string): value is { id: string; subject_id: string } {
  return qualityRecord(value) && uuid(value.id) && uuid(value.subject_id) && value.product_id === command.product_id && value.operation === command.operation && value.subject_type === "change_request" && value.subject_revision === command.payload.expected_change_revision + 1 && value.writer_id === principalId && value.requester_id === principalId && value.agent_run_id === null;
}
function validApprovalCommand(value: unknown, productId: string, changeId: string): value is ApprovalCommand {
  if (!qualityRecord(value) || !uuid(value.command_id) || !uuid(value.idempotency_key) || value.product_id !== productId || !qualityRevision(value.expected_revision) || value.operation !== "change.order.approve" || !qualityRecord(value.payload) || value.payload.change_id !== changeId || !qualityRevision(value.payload.expected_change_revision) || !["private", "category", "audience"].includes(String(value.payload.visibility)) || !discipline(value.payload.discipline) || typeof value.payload.text !== "string" || !value.payload.text.trim() || value.payload.text.length > 2000 || !nullableTime(value.payload.expires_at) || !Array.isArray(value.payload.sources) || !value.payload.sources.length || !value.payload.sources.every(validQualitySource) || !Array.isArray(value.source_read_set) || !exactKeys(value.payload, ["change_id", "expected_change_revision", "visibility", "discipline", "text", "review_decision", "reason", "expires_at", "sources", "approval_token"])) return false;
  if (!validReview(value.payload.discipline, value.payload.review_decision)) return false;
  if (value.payload.reason !== undefined && (typeof value.payload.reason !== "string" || !value.payload.reason.trim() || value.payload.reason.length > 2000)) return false;
  try { qualityReads(value.source_read_set as SourceRead[]); } catch { return false; }
  return true;
}
export function restoreApprovals(value: unknown, productId: string, principalId: string, projectId: string, changeId: string): ApprovalLocal | null {
  if (!qualityRecord(value) || value.schema_version !== 1 || value.product_id !== productId || value.principal_id !== principalId || value.project_id !== projectId || value.change_id !== changeId || typeof value.selectedOrderId !== "string" || (value.selectedOrderId && !uuid(value.selectedOrderId)) || !qualityRecord(value.drafts)) return null;
  if (Object.entries(value.drafts).some(([id, row]) => !uuid(id) || !qualityRecord(row) || !(row.discipline === "" || discipline(row.discipline)) || typeof row.text !== "string" || (row.reason !== undefined && typeof row.reason !== "string") || typeof row.expiresAt !== "string" || !Array.isArray(row.sources) || !row.sources.every(validQualitySource))) return null;
  if (value.pending !== null && (!qualityRecord(value.pending) || !["inputs", "preview", "execute"].includes(String(value.pending.stage)) || !uuid(value.pending.orderId) || value.pending.orderId !== value.selectedOrderId || !validApprovalCommand(value.pending.command, productId, changeId) || (value.pending.stage === "execute" && (typeof value.pending.command.payload.approval_token !== "string" || value.pending.command.payload.approval_token.length < 16)))) return null;
  return { selectedOrderId: value.selectedOrderId, drafts: value.drafts as Record<string, ApprovalDraft>, pending: value.pending as ApprovalPending | null };
}

const intentNames: Record<string, string> = { new_definition_revision: "修订冻结规格", new_engineering_configuration: "新工程配置", new_manufacturing_configuration: "新制造配置", new_build: "新试制轮次", new_test_run: "新测试", erp_mes_effectivity: "ERP/MES 生效" };
/** D850 M-8: the impact a change-order approver needs first, computed from the order's own plan. */
export function approvalOrderSummary(order: Pick<ApprovalOrder, "plan" | "required_disciplines" | "approvals">) {
  const objects = new Set(order.plan.items.flatMap(item => item.selection.objects.map(ref => `${ref.kind}:${ref.id}`)));
  const units = new Set(order.plan.items.flatMap(item => item.selection.units));
  const handled = (kind: string) => order.plan.dispositions.filter(row => row.handling === kind).length;
  const effects = [...new Set(order.plan.items.map(item => intentNames[item.intent.kind] ?? "其他"))];
  const unknownObjects = order.plan.dispositions.filter(row => row.handling === "unknown").map(row => row.rationale.trim() || "一项影响对象的处理方式未定");
  const waiting = order.required_disciplines.filter(role => !order.approvals.some(row => row.discipline === role));
  return {
    objects: objects.size, units: [...units], effects,
    dispositions: { covered: handled("covered_by_plan"), unchanged: handled("reviewed_no_change"), unknown: handled("unknown") },
    unknownObjects, waiting,
  };
}
