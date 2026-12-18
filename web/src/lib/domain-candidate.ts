import { verificationBuildRef, type VerificationBuildRef } from "./verification-action";
import type { SavedVerificationPreparation } from "@/features/xiaopai/verification-preparation-card";
const dedicatedCandidateLabels: Record<string, string> = {
  "work.task.create": "资料跟进任务",
  "work.status_update.create": "项目周报",
  "verification.preparation.record": "复验准备", "verification.request.create": "复验请求",
  "platform.link.create": "平台关联", "proposal.create": "立项书",
  "proposal.g0.submit": "提交立项评审",
  "proposal.question.create": "待决问题", "proposal.item.patch": "立项书条目修订",
  "product.definition.item.patch": "定义条目修订", "category.knowledge.add": "品类资料",
  "category.knowledge.withdraw": "品类资料撤回", "category.knowledge.promote": "去标识资料沉淀",
  "category.parameter.publish": "规格字典版本",
  "research.snapshot.register": "研究来源登记",
};
/** D712 通用确认卡：服务器 `generic_candidates.OPERATION_LABELS` 的镜像（测试核对两边一致）。
    The server stays the authority: it records the event only after checking the run, model call
    and loaded skill, and previews and execution check the frozen command again. */
export const genericCandidateLabels: Record<string, string> = {
  "scope_note.save": "团队备忘", "scope_note.retire": "停用或撤回团队备忘", "scope_note.observation.record": "范围观察",
  "evidence.claim.withdraw": "撤回来源事实", "evidence.original.withdraw": "撤回原件",
  "evidence.lifecycle.cancel": "取消原件生命周期变更", "evidence.lifecycle.protection.record": "登记原件保留保护",
  "evidence.lifecycle.quarantine": "隔离原件", "evidence.lifecycle.restore": "恢复原件", "evidence.lifecycle.upload.abandon": "放弃未完成上传",
  "product.definition.update": "更新型号定义", "product.definition.review": "评审型号定义",
  "product.variant.derive": "派生型号草稿", "product.variant.rebase": "型号变体变基",
  "engineering.bom.revise": "修订 BOM", "engineering.configuration.create": "建立工程配置", "engineering.interface.update": "更新接口合同",
  "build.create": "新建试制轮次", "build.start": "开始试制轮次", "build.configuration.actual.record": "登记实作配置",
  "build.output.record": "登记试制产出", "build.sample.allocate": "分配样件", "build.sample.readiness.record": "登记样件就绪",
  "npi.process.revise": "修订工艺路线", "npi.tooltrial.create": "登记试模记录",
  "cost.inputs.record": "登记成本输入", "supply.snapshot.record": "登记供料快照",
  "work.framework.draft": "起草品类研发流程模板", "work.stage.adopt": "采用项目阶段路径", "work.stage.milestone.bind": "绑定阶段里程碑任务",
  "work.stage.review.submit": "提交阶段门禁评审", "work.task.change.propose": "发起已开始任务变更", "work.task.change.decide": "回复任务变更请求",
  "work.plan.apply": "应用项目计划", "verification.method.prepare": "准备验证方法",
  // D712 第二批：页面上要先过 inputs() 的高频写操作，服务器在记候选时已按同一 inputs() 补齐读集。
  "work.task.accept": "承接任务", "work.task.start": "开始任务", "work.task.review": "验收任务成果", "work.task.assign": "分派任务", "work.task.revise": "修订任务",
  // P292：项目问题与风险的登记，及登记人本人的撤回。
  "work.issue.record": "登记项目问题", "work.issue.withdraw": "撤回项目问题",
  "quality.issue.triage": "分拣品质问题",
  // D787 / D712 第三批：剩余 26 项 T1 写操作全量收口（与 generic_candidates.OPERATION_LABELS 一致）。
  "field.feedback.action.record": "登记现场反馈措施", "field.feedback.followup.link": "关联现场反馈后续", "field.feedback.locate": "定位现场反馈",
  "quality.capa.actions.complete": "完成 CAPA 措施", "quality.capa.followup.link": "关联 CAPA 后续", "quality.capa.observation.record": "登记 CAPA 观察记录",
  "quality.capa.verification.candidate.record": "登记 CAPA 验证候选", "quality.issue.containment.record": "登记品质问题围堵", "quality.issue.merge": "合并品质问题",
  "test.results.import": "导入测试结果", "test.run.plan": "编制测试运行计划", "test.run.start": "启动测试运行",
  "verification.actual_method.prepare": "准备实际验证方法",
  "verification.handoff.accept": "接收验证样件交接", "verification.handoff.offer": "发起验证样件交接", "verification.handoff.return": "归还验证样件",
  "change.request.withdraw": "撤回变更请求",
  "change.order.reassess": "退回重评变更影响",
  "change.verification.retry": "重新发起变更验证",
  "change.order.renew": "到期后重新送审变更单",
  "change.effectivity.record": "登记变更生效", "change.implementation.record": "登记变更实施", "change.order.prepare": "准备变更单",
  "npi.control_plan.record": "登记控制计划", "npi.manufacturing_baseline.record": "登记制造基线", "npi.pilot.create": "新建试产 Pilot",
  "npi.pilot.result.record": "登记试产结果", "npi.work_instruction.record": "登记作业指导书",
};
export const candidateLabels: Record<string, string> = { ...genericCandidateLabels, ...dedicatedCandidateLabels };
export type CandidateKind = "verification_preparation" | "work_followup" | "status_update" | "generic";
export type DomainCommand = {
  command_id: string; idempotency_key: string; category_id: string; product_id: string | null;
  operation: string; expected_revision: number; source_read_set: unknown[];
  payload: Record<string, unknown> & { prepared_by_run_id?: string; candidate_digest?: string; prepared_event_id?: string; snapshot_id?: string; confirmation_token?: string | null };
};
export type CandidateReceipt = { subject_revision?: number; product_id?: string | null; id: string; subject_id: string; subject_type: string; operation: string; result: Record<string, unknown> };
export type DomainCandidate = {
  kind?: CandidateKind;
  task?: { id: string; revision: number; title: string; state: string } | null;
  assignment?: { assignee_id: string; recipient_id: string } | null;
  target?: VerificationBuildRef; preparation?: SavedVerificationPreparation | null;
  basis_count?: number;
  material_binding?: { kind: "competitor" | "voice" | "parameter"; digest: string; target: string };
  event_id: string; sequence: number; operation: string | null;
  command_id: string | null; idempotency_key: string | null;
  /** superseded (P290): a later run prepared the same thing; only that newer card can be confirmed. */
  state: "pending" | "adopted" | "cancelled" | "unavailable" | "superseded";
  superseded_by_run?: string | null;
  command: DomainCommand | null; receipt: CandidateReceipt | null;
  /** research snapshot: title/url/visibility/retrieved_at; generic (D712): server-authored title and label. */
  summary?: { title: string; label?: string; url?: string; visibility?: string; retrieved_at?: string };
};
export type CandidatePage = { run_id: string; items: DomainCandidate[]; next_cursor: number | null };
export type CandidatePreview = { command: DomainCommand; expires_at: string; review: Record<string, unknown> };
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
export type CandidateActionKind = CandidateKind | "verification_request";
/** Display name: the server's label for a generic candidate, else the client's own label. */
export function candidateLabel(item: { kind?: string; operation?: string | null; summary?: { label?: string } } | null | undefined, fallback = "领域候选") {
  const own = candidateLabels[item?.operation ?? ""];
  const server = item?.kind === "generic" && typeof item.summary?.label === "string" && item.summary.label.trim() ? item.summary.label.trim() : "";
  return server || own || fallback;
}
/** A generic candidate's short title from the server, when it says more than the label. */
export function candidateTitle(item: { kind?: string; summary?: { title?: string; label?: string } } | null | undefined) {
  const title = item?.kind === "generic" && typeof item.summary?.title === "string" ? item.summary.title.trim() : "";
  return title && title !== item?.summary?.label ? title : "";
}
export function boundCandidateCommand(value: unknown, category: string, run: string, eventId?: string, kind?: CandidateActionKind): value is DomainCommand {
  const base = object(value) && typeof value.operation === "string" && Object.hasOwn(candidateLabels, value.operation)
    && value.category_id === category && typeof value.command_id === "string" && uuid.test(value.command_id)
    && typeof value.idempotency_key === "string" && value.idempotency_key.length >= 8
    && (value.product_id === null || typeof value.product_id === "string" && uuid.test(value.product_id))
    && Number.isSafeInteger(value.expected_revision) && Number(value.expected_revision) > 0
    && Array.isArray(value.source_read_set) && object(value.payload);
  if (!base || !object(value) || !object(value.payload)) return false;
  // D712: a generic candidate is the model's own command, frozen by the server for this run.
  if (kind === "generic") return Object.hasOwn(genericCandidateLabels, value.operation as string)
    && typeof eventId === "string" && uuid.test(eventId)
    && String(value.idempotency_key).startsWith(`agent:${run}:model:`)
    && ["prepared_by_run_id", "candidate_digest", "prepared_event_id", "approval_token"].every(key => (value.payload as Record<string, unknown>)[key] === undefined);
  if (value.operation === "work.status_update.create") return typeof eventId === "string" && uuid.test(eventId)
    && typeof value.product_id === "string" && uuid.test(value.product_id)
    && String(value.idempotency_key).startsWith(`agent:${run}:model:`)
    && typeof value.payload.project_id === "string" && uuid.test(value.payload.project_id)
    && typeof value.payload.fact_summary === "string" && !!value.payload.fact_summary.trim()
    && typeof value.payload.next_steps === "string" && !!value.payload.next_steps.trim()
    && typeof value.payload.reason === "string" && !!value.payload.reason.trim()
    && Array.isArray(value.payload.sources) && value.payload.sources.length > 0
    && Array.isArray(value.payload.task_refs)
    && Object.keys(value.payload).every(key => ["project_id", "sources", "reason", "fact_summary", "next_steps", "task_refs", "confirmation_token"].includes(key));
  if (value.operation === "proposal.g0.submit") return typeof eventId === "string" && uuid.test(eventId)
    && value.product_id === null && String(value.idempotency_key).startsWith(`agent:${run}:model:`)
    && typeof value.payload.proposal_id === "string" && uuid.test(value.payload.proposal_id)
    && typeof value.payload.reviewer_id === "string" && uuid.test(value.payload.reviewer_id)
    && value.payload.expected_revision === value.expected_revision
    && Object.keys(value.payload).every(key => ["proposal_id", "reviewer_id", "expected_revision", "no_alternative_reason", "missing_inputs_reason", "confirmation_token"].includes(key));
  if (value.operation === "verification.preparation.record") return kind === "verification_preparation"
    && typeof eventId === "string" && uuid.test(eventId) && typeof value.product_id === "string"
    && typeof value.payload.request_id === "string" && uuid.test(value.payload.request_id)
    && typeof value.payload.build_id === "string" && uuid.test(value.payload.build_id)
    && Number.isSafeInteger(value.payload.expected_build_revision) && Number(value.payload.expected_build_revision) > 0
    && Number.isSafeInteger(value.payload.expected_request_revision) && Number(value.payload.expected_request_revision) >= 0
    && typeof value.payload.title === "string" && typeof value.payload.purpose === "string"
    && Array.isArray(value.payload.items) && value.payload.items.length > 0 && Array.isArray(value.payload.sources)
    && value.payload.prepared_by_run_id === undefined && value.payload.candidate_digest === undefined && value.payload.prepared_event_id === undefined;
  if (value.operation === "verification.request.create") return kind === "verification_request"
    && typeof eventId === "string" && uuid.test(eventId) && typeof value.product_id === "string"
    && typeof value.payload.request_id === "string" && uuid.test(value.payload.request_id)
    && typeof value.payload.preparation_id === "string" && uuid.test(value.payload.preparation_id)
    && Number.isSafeInteger(value.payload.expected_preparation_revision) && Number(value.payload.expected_preparation_revision) > 0
    && typeof value.payload.preparation_sha256 === "string" && /^[a-f0-9]{64}$/.test(value.payload.preparation_sha256)
    && typeof value.payload.reason === "string" && !!value.payload.reason.trim()
    && Object.keys(value.payload).every(key => ["request_id", "preparation_id", "expected_preparation_revision", "preparation_sha256", "reason"].includes(key));
  if (value.operation === "research.snapshot.register") return typeof eventId === "string" && uuid.test(eventId)
    && value.payload.prepared_event_id === eventId && typeof value.payload.snapshot_id === "string" && uuid.test(value.payload.snapshot_id)
    && Object.keys(value.payload).every(key => ["snapshot_id", "prepared_event_id", "confirmation_token"].includes(key));
  return value.payload.prepared_by_run_id === run && typeof value.payload.candidate_digest === "string"
    && /^[a-f0-9]{64}$/.test(value.payload.candidate_digest);
}
function canonical(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonical);
  if (!object(value)) return value;
  return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])]));
}
export function sameCandidateCommand(a: DomainCommand, b: DomainCommand) {
  const withoutToken = (command: DomainCommand) => {
    const payload = { ...command.payload }; delete payload.confirmation_token;
    return canonical({ ...command, payload });
  };
  return JSON.stringify(withoutToken(a)) === JSON.stringify(withoutToken(b));
}
export function matchesPendingCandidate(item: DomainCandidate | undefined, command: DomainCommand, eventId: string, category: string, run: string) {
  return !!item && item.event_id === eventId && item.state === "pending" && (item.kind !== "verification_preparation" || verificationPreparationCandidate(item)) && !!item.command
    && item.command_id === command.command_id && item.idempotency_key === command.idempotency_key
    && boundCandidateCommand(command, category, run, eventId, item.kind)
    && boundCandidateCommand(item.command, category, run, eventId, item.kind)
    && sameCandidateCommand(item.command, command);
}

export function verificationPreparationCandidate(item: DomainCandidate): boolean {
  return item.kind === "verification_preparation" && verificationBuildRef(item.target)
    && item.operation === "verification.preparation.record" && item.command?.operation === item.operation
    && item.command.product_id === item.target.product_id && item.command.payload.build_id === item.target.id
    && item.command.payload.expected_build_revision === item.target.revision;
}
export function matchesPendingVerificationRequest(item: DomainCandidate | undefined, command: DomainCommand, eventId: string, category: string, run: string) {
  const preparation = item?.preparation;
  return !!item && item.event_id === eventId && item.state === "adopted" && verificationPreparationCandidate(item)
    && !!preparation && item.receipt?.subject_id === preparation.preparation_id
    && item.receipt.id === preparation.receipt_id && item.receipt.operation === "verification.preparation.record"
    && boundCandidateCommand(command, category, run, eventId, "verification_request")
    && command.product_id === item.command?.product_id
    && command.payload.preparation_id === preparation.preparation_id
    && command.payload.expected_preparation_revision === preparation.expected_preparation_revision
    && command.payload.preparation_sha256 === preparation.preparation_sha256;
}
