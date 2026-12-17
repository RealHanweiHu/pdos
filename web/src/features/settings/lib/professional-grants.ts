/**
 * D950c (P277 item 1): pure view-logic, contract helpers, and display terms for the
 * per-category settings page "专业职责与资格".
 *
 * Kept strictly isolated from server internals so the UI can be wired cleanly once
 * D950a lands. Every stored code is rendered through `labelOf` / dedicated lookup tables;
 * raw operation keys, raw IDs, and raw revisions never reach page text.
 */
import { labelOf } from "@/lib/display-terms";
import { formatDay } from "@/lib/format-time";
import {
  makeCategoryCommand,
  previewCommand,
  type CommandReceipt,
  type NamedCommand,
  type PreparedCommand,
} from "@/lib/named-command";
import type { ProjectApi, SourceRead } from "@/lib/project-plan-view";

export const PROFESSIONAL_GRANT_OPERATIONS = {
  record: "professional.grant.record",
  revoke: "professional.grant.revoke",
} as const;

export const PROFESSIONAL_ROLES = ["engineering", "quality", "manufacturing", "knowledge", "customer", "regulatory"] as const;
export type ProfessionalRole = (typeof PROFESSIONAL_ROLES)[number];

export const PROFESSIONAL_KINDS = ["duty", "qualification"] as const;
export type ProfessionalKind = (typeof PROFESSIONAL_KINDS)[number];

export const PROFESSIONAL_STATES = ["active", "revoked"] as const;
export type ProfessionalGrantState = (typeof PROFESSIONAL_STATES)[number];

export const PROFESSIONAL_ROLE_LABELS: Readonly<Record<string, string>> = {
  engineering: "工程",
  quality: "品质 / 测试",
  manufacturing: "制造",
  knowledge: "知识",
  customer: "客户复签",
  regulatory: "法规复签",
  test: "测试",
};

export const PROFESSIONAL_KIND_LABELS: Readonly<Record<string, string>> = {
  duty: "专业职责",
  qualification: "专业资格",
};

export const PROFESSIONAL_KIND_HINTS: Readonly<Record<ProfessionalKind, string>> = {
  duty: "授权成员以本专业身份执行、签署或批准对应业务操作。",
  qualification: "确认成员具备本专业及指定用途的独立专业胜任资格。",
};

export const PROFESSIONAL_STATE_LABELS: Readonly<Record<string, string>> = {
  active: "有效",
  revoked: "已撤销",
};

export function roleLabel(value: unknown): string {
  return labelOf(PROFESSIONAL_ROLE_LABELS, value, "其他专业");
}

export function kindLabel(value: unknown): string {
  return labelOf(PROFESSIONAL_KIND_LABELS, value, "专业授权");
}

export function grantStateLabel(value: unknown): string {
  return labelOf(PROFESSIONAL_STATE_LABELS, value, "状态待核对");
}

// ── Lifecycle-grouped operation catalog ────────────────────────────────────────
// Mirrors server OPERATION_ROLES (58 operations) in chronological R&D lifecycle order.
// Raw keys are kept internal for command payloads; pages only render `label` and stage `name`.
export type LifecycleStageKey =
  | "engineering_design"
  | "trial_build"
  | "verification_testing"
  | "quality_capa"
  | "change_control"
  | "manufacturing_release"
  | "knowledge_governance";

export type LifecycleStage = {
  key: LifecycleStageKey;
  name: string;
  description: string;
};

export const LIFECYCLE_STAGES: readonly LifecycleStage[] = [
  { key: "engineering_design", name: "产品与工程准备", description: "接口合同与替代料批准" },
  { key: "trial_build", name: "试制与开模", description: "试制开工授权、样件就绪、试模与治具验收" },
  { key: "verification_testing", name: "验证与测试", description: "验证准备、样件交接、测试执行、复核与处置" },
  { key: "quality_capa", name: "品质问题与整改", description: "问题分诊、根因判定、整改落实与有效性核验" },
  { key: "change_control", name: "受控工程变更", description: "变更请求、影响评估、变更单审批与生效关闭" },
  { key: "manufacturing_release", name: "制造准备、试产与放行", description: "工艺基线、试产、客户送样、放行决定与外部移交" },
  { key: "knowledge_governance", name: "知识与经验规则", description: "已核实经验规则正式发布" },
];

export type ProfessionalOperationOption = {
  key: string;
  label: string;
  stage: LifecycleStageKey;
  roles: readonly ProfessionalRole[];
};

export const PROFESSIONAL_OPERATIONS: readonly ProfessionalOperationOption[] = [
  // 产品与工程准备
  { key: "engineering.interface.update", label: "更新接口合同", stage: "engineering_design", roles: ["engineering"] },
  { key: "supply.alternate.approve", label: "批准替代料", stage: "engineering_design", roles: ["engineering"] },

  // 试制与开模
  { key: "build.engineering.authorize", label: "工程批准试制开工", stage: "trial_build", roles: ["engineering"] },
  { key: "build.manufacturing.authorize", label: "制造批准试制开工", stage: "trial_build", roles: ["manufacturing"] },
  { key: "build.start", label: "试制轮次开工", stage: "trial_build", roles: ["manufacturing"] },
  { key: "build.sample.readiness.record", label: "确认样件就绪", stage: "trial_build", roles: ["manufacturing"] },
  { key: "npi.tooltrial.create", label: "登记试模记录", stage: "trial_build", roles: ["engineering", "manufacturing"] },
  { key: "npi.fixture.accept", label: "验收工装治具", stage: "trial_build", roles: ["manufacturing"] },

  // 验证与测试
  { key: "verification.request.create", label: "提交验证请求", stage: "verification_testing", roles: ["engineering", "quality"] },
  { key: "verification.method.prepare", label: "准备验证方法", stage: "verification_testing", roles: ["quality"] },
  { key: "verification.schedule.propose", label: "提议验证排期", stage: "verification_testing", roles: ["quality"] },
  { key: "verification.actual_method.prepare", label: "确认实际验证方法", stage: "verification_testing", roles: ["quality"] },
  { key: "verification.handoff.offer", label: "交出验证样件", stage: "verification_testing", roles: ["engineering", "manufacturing"] },
  { key: "verification.handoff.accept", label: "接收验证样件", stage: "verification_testing", roles: ["quality"] },
  { key: "verification.handoff.return", label: "退回验证样件", stage: "verification_testing", roles: ["quality"] },
  { key: "test.run.plan", label: "编制测试计划", stage: "verification_testing", roles: ["quality"] },
  { key: "test.run.start", label: "开始测试运行", stage: "verification_testing", roles: ["quality"] },
  { key: "test.results.import", label: "导入测试结果", stage: "verification_testing", roles: ["quality"] },
  { key: "test.result.compute", label: "判定测试结果", stage: "verification_testing", roles: ["quality"] },
  { key: "test.run.review", label: "复核测试结果", stage: "verification_testing", roles: ["quality"] },
  { key: "test.disposition.decide", label: "决定测试处置", stage: "verification_testing", roles: ["quality"] },

  // 品质问题与整改
  { key: "quality.issue.create", label: "新建品质问题", stage: "quality_capa", roles: ["quality", "engineering"] },
  { key: "quality.issue.merge", label: "合并品质问题", stage: "quality_capa", roles: ["quality", "engineering"] },
  { key: "quality.issue.triage", label: "分诊品质问题", stage: "quality_capa", roles: ["quality", "engineering"] },
  { key: "quality.issue.containment.record", label: "登记围堵措施", stage: "quality_capa", roles: ["quality", "engineering"] },
  { key: "quality.capa.draft", label: "起草整改方案", stage: "quality_capa", roles: ["quality", "engineering"] },
  { key: "quality.capa.action.reassign", label: "改派整改措施", stage: "quality_capa", roles: ["quality"] },
  { key: "quality.issue.close_no_action", label: "无需措施关闭", stage: "quality_capa", roles: ["quality"] },
  { key: "quality.issue.root_cause.decide", label: "确定问题根因", stage: "quality_capa", roles: ["quality"] },
  { key: "quality.capa.actions.complete", label: "完成整改措施", stage: "quality_capa", roles: ["quality", "engineering"] },
  { key: "quality.capa.followup.link", label: "关联整改输出", stage: "quality_capa", roles: ["quality", "engineering"] },
  { key: "quality.capa.verification.candidate.record", label: "提交整改验证候选", stage: "quality_capa", roles: ["quality", "engineering"] },
  { key: "quality.capa.observation.record", label: "登记整改观察记录", stage: "quality_capa", roles: ["quality", "engineering"] },
  { key: "quality.capa.verification.rule.import", label: "导入整改验证规则", stage: "quality_capa", roles: ["quality"] },
  { key: "quality.capa.verification.review", label: "复核整改验证结果", stage: "quality_capa", roles: ["quality"] },
  { key: "quality.capa.effectiveness.decide", label: "判定整改有效性", stage: "quality_capa", roles: ["quality"] },

  // 受控工程变更
  { key: "change.request.create", label: "提交变更请求", stage: "change_control", roles: ["engineering", "manufacturing", "quality"] },
  { key: "change.impact.compute", label: "计算变更影响", stage: "change_control", roles: ["engineering", "manufacturing", "quality"] },
  { key: "change.policy.import", label: "导入变更规则", stage: "change_control", roles: ["quality"] },
  { key: "change.selection.decide", label: "选定受控变更范围", stage: "change_control", roles: ["engineering", "manufacturing", "quality"] },
  { key: "change.order.prepare", label: "起草变更单", stage: "change_control", roles: ["engineering", "manufacturing", "quality"] },
  { key: "change.order.approve", label: "批准变更单", stage: "change_control", roles: ["engineering", "manufacturing", "quality", "customer", "regulatory"] },
  { key: "change.implementation.record", label: "登记变更实施", stage: "change_control", roles: ["engineering", "manufacturing", "quality"] },
  { key: "change.effectivity.record", label: "登记变更生效", stage: "change_control", roles: ["engineering", "manufacturing", "quality"] },
  { key: "change.verification.record", label: "复核变更验证", stage: "change_control", roles: ["quality"] },
  { key: "change.close", label: "关闭变更单", stage: "change_control", roles: ["quality"] },

  // 制造准备、试产与放行
  { key: "npi.work_instruction.record", label: "登记作业指导书", stage: "manufacturing_release", roles: ["manufacturing"] },
  { key: "npi.control_plan.record", label: "登记控制计划", stage: "manufacturing_release", roles: ["manufacturing"] },
  { key: "npi.manufacturing_baseline.record", label: "登记制造基线", stage: "manufacturing_release", roles: ["manufacturing"] },
  { key: "npi.manufacturing_baseline.publish", label: "发布制造基线", stage: "manufacturing_release", roles: ["manufacturing"] },
  { key: "npi.pilot.create", label: "安排试产", stage: "manufacturing_release", roles: ["manufacturing"] },
  { key: "npi.pilot.result.record", label: "登记试产结果", stage: "manufacturing_release", roles: ["manufacturing"] },
  { key: "customer.sample.send", label: "批准客户送样", stage: "manufacturing_release", roles: ["engineering"] },
  { key: "release.policy.import", label: "导入放行规则", stage: "manufacturing_release", roles: ["engineering", "manufacturing", "quality"] },
  { key: "release.engineering.approve", label: "工程批准放行决定", stage: "manufacturing_release", roles: ["engineering"] },
  { key: "release.manufacturing.approve", label: "制造批准放行决定", stage: "manufacturing_release", roles: ["manufacturing"] },
  { key: "release.exception.decide", label: "签署放行例外", stage: "manufacturing_release", roles: ["engineering", "manufacturing", "quality"] },
  { key: "release.exception.withdraw", label: "撤回放行例外", stage: "manufacturing_release", roles: ["engineering", "manufacturing", "quality"] },
  { key: "integration.handoff.authorize", label: "批准外部交接与回执", stage: "manufacturing_release", roles: ["engineering", "manufacturing", "quality"] },

  // 知识与经验规则
  { key: "knowledge.rule.publish", label: "发布知识规则", stage: "knowledge_governance", roles: ["knowledge"] },
];

const OPERATION_LABEL_TABLE: Readonly<Record<string, string>> = Object.fromEntries(
  PROFESSIONAL_OPERATIONS.map(item => [item.key, item.label]),
);

const OPERATION_BY_KEY = new Map<string, ProfessionalOperationOption>(
  PROFESSIONAL_OPERATIONS.map(item => [item.key, item]),
);

export type LifecycleOperationGroup = {
  stage: LifecycleStage;
  operations: ProfessionalOperationOption[];
};

/** Human-readable Chinese label for a stored operation key; unknown keys never leak raw English. */
export function operationLabel(key: unknown): string {
  return labelOf(OPERATION_LABEL_TABLE, key, "其他专业操作");
}

/** Group selectable operations by lifecycle stage, optionally narrowed to one professional role. */
export function groupOperationsByStage(role?: ProfessionalRole | null): LifecycleOperationGroup[] {
  const groups: LifecycleOperationGroup[] = [];
  for (const stage of LIFECYCLE_STAGES) {
    const ops = PROFESSIONAL_OPERATIONS.filter(
      item => item.stage === stage.key && (!role || item.roles.includes(role)),
    );
    if (ops.length > 0) {
      groups.push({ stage, operations: ops });
    }
  }
  return groups;
}

/** Group a grant's stored operation keys into ordered lifecycle stage summaries with Chinese labels only. */
export function summarizeOperationsByStage(
  keys: readonly string[],
): { stageKey: string; stageName: string; labels: string[] }[] {
  const byStage = new Map<string, string[]>();
  const unknownLabels: string[] = [];
  const seen = new Set<string>();
  for (const key of keys) {
    if (typeof key !== "string" || seen.has(key)) continue;
    seen.add(key);
    const meta = OPERATION_BY_KEY.get(key);
    if (!meta) {
      if (!unknownLabels.includes("其他专业操作")) unknownLabels.push("其他专业操作");
      continue;
    }
    const list = byStage.get(meta.stage) ?? [];
    list.push(meta.label);
    byStage.set(meta.stage, list);
  }
  const result: { stageKey: string; stageName: string; labels: string[] }[] = [];
  for (const stage of LIFECYCLE_STAGES) {
    const labels = byStage.get(stage.key);
    if (labels?.length) {
      result.push({ stageKey: stage.key, stageName: stage.name, labels });
    }
  }
  if (unknownLabels.length) {
    result.push({ stageKey: "other", stageName: "其他范围", labels: unknownLabels });
  }
  return result;
}

/** Return all operation keys eligible for a given role. */
export function operationsForRole(role: ProfessionalRole): string[] {
  return PROFESSIONAL_OPERATIONS.filter(item => item.roles.includes(role)).map(item => item.key);
}

// ── Purposes ───────────────────────────────────────────────────────────────────
export const PRESET_PURPOSES: readonly { value: string; label: string }[] = [
  // "*" = any purpose for the chosen operations (category grants only, P277 D950a).
  { value: "*", label: "所选操作的全部用途" },
  { value: "试制与开工", label: "试制与开工" },
  { value: "验证与测试", label: "验证与测试" },
  { value: "品质与整改", label: "品质与整改" },
  { value: "受控工程变更", label: "受控工程变更" },
  { value: "客户送样", label: "客户送样" },
  { value: "量产放行", label: "量产放行" },
  { value: "知识规则发布", label: "知识规则发布" },
];

const PURPOSE_CODE_LABELS: Readonly<Record<string, string>> = {
  "*": "全部适用用途",
  all: "全部适用用途",
  customer_sample: "客户送样",
  trial_build: "试制与开工",
  verification: "验证与测试",
  quality_capa: "品质与整改",
  change_control: "受控工程变更",
  mass_production_release: "量产放行",
  knowledge_rule: "知识规则发布",
  test: "测试验证",
  independent: "独立复核",
};

/** Display text for a purpose entry: known machine codes map to Chinese; human Chinese strings pass through cleanly. */
export function purposeLabel(value: unknown): string {
  if (typeof value !== "string") return "指定用途";
  const trimmed = value.trim();
  if (!trimmed) return "指定用途";
  if (Object.hasOwn(PURPOSE_CODE_LABELS, trimmed)) return PURPOSE_CODE_LABELS[trimmed];
  // Pure ASCII snake/dot machine identifiers should not leak raw English into the page.
  if (/^[a-z0-9_.:-]+$/i.test(trimmed)) return "指定用途";
  return trimmed;
}

// ── Domain entities & reading normalization ────────────────────────────────────
export type EvidenceOriginalRef = {
  id: string;
  revision?: number;
  title: string;
};

export type ProfessionalGrant = {
  id: string;
  revision?: number;
  principal_id: string;
  person_name: string;
  role: string;
  kind: string;
  operations: string[];
  purposes: string[];
  valid_from: string | null;
  valid_until: string | null;
  state: ProfessionalGrantState;
  granted_by_name: string;
  granted_at: string | null;
  reason: string;
  revoked_by_name: string | null;
  revoked_at: string | null;
  revoked_reason: string | null;
  evidence_original: EvidenceOriginalRef | null;
  self_granted: boolean;
};

export type ProfessionalGrantsReading = {
  items: ProfessionalGrant[];
  can_manage: boolean | null;
  category_revision: number | null;
};

export type CategoryMemberOption = {
  id: string;
  name: string;
  owner: boolean;
};

export type EvidenceOriginalOption = {
  id: string;
  revision: number;
  title: string;
  filename: string;
  artifact_id: string | null;
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const nonEmptyString = (value: unknown): string | null =>
  typeof value === "string" && value.trim().length > 0 ? value.trim() : null;

const stringArray = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === "string" && item.trim().length > 0) : [];

function parseEvidenceOriginal(row: Record<string, unknown>): EvidenceOriginalRef | null {
  const raw = row.evidence_original;
  if (isRecord(raw) && typeof raw.id === "string" && raw.id.trim()) {
    const title = nonEmptyString(raw.title) ?? nonEmptyString(raw.filename) ?? "已附证据原件";
    return {
      id: raw.id.trim(),
      revision: typeof raw.revision === "number" && Number.isSafeInteger(raw.revision) ? raw.revision : undefined,
      title,
    };
  }
  const directId = nonEmptyString(row.evidence_ref) ?? nonEmptyString(row.evidence_original_id);
  if (directId) {
    const title = nonEmptyString(row.evidence_original_title) ?? nonEmptyString(row.evidence_title) ?? "已附证据原件";
    return { id: directId, title };
  }
  return null;
}

/**
 * Normalize `GET /v1/categories/{category_id}/professional-grants`.
 * Accepts both `{ items: [...] }` and a bare array, and tolerates reasonable field aliases
 * between D950a and the UI contract while failing closed on malformed payloads.
 */
export function normalizeGrantsReading(raw: unknown): ProfessionalGrantsReading {
  if (!Array.isArray(raw) && !isRecord(raw)) {
    throw new Error("专业职责与资格列表返回格式不完整，请刷新核对。");
  }
  const list = Array.isArray(raw) ? raw : Array.isArray(raw.items) ? raw.items : Array.isArray(raw.grants) ? raw.grants : null;
  if (!list) {
    throw new Error("专业职责与资格列表缺少记录项，请刷新核对。");
  }
  const items: ProfessionalGrant[] = list.map((entry, index) => {
    if (!isRecord(entry)) {
      throw new Error(`第 ${index + 1} 条专业授权记录格式无效。`);
    }
    const id = nonEmptyString(entry.id) ?? nonEmptyString(entry.grant_id) ?? `grant-row-${index}`;
    const principalId = nonEmptyString(entry.subject_id) ?? nonEmptyString(entry.principal_id) ?? "";
    const personName =
      nonEmptyString(entry.subject_name) ??
      nonEmptyString(entry.person_name) ??
      nonEmptyString(entry.principal_name) ??
      nonEmptyString(entry.grantee_name) ??
      nonEmptyString(entry.holder_name) ??
      "未署名成员";
    const grantedByObj = isRecord(entry.granted_by) ? entry.granted_by : null;
    const grantedByName =
      nonEmptyString(entry.granted_by_name) ??
      (grantedByObj ? nonEmptyString(grantedByObj.name) : nonEmptyString(entry.granted_by)) ??
      "已登记授予人";
    const revokedByObj = isRecord(entry.revoked_by) ? entry.revoked_by : null;
    const revokedByName =
      nonEmptyString(entry.revoked_by_name) ??
      (revokedByObj ? nonEmptyString(revokedByObj.name) : nonEmptyString(entry.revoked_by));
    const state: ProfessionalGrantState = entry.state === "revoked" ? "revoked" : "active";
    const revision =
      typeof entry.revision === "number" && Number.isSafeInteger(entry.revision) && entry.revision >= 0
        ? entry.revision
        : undefined;
    return {
      id,
      revision,
      principal_id: principalId,
      person_name: personName,
      role: nonEmptyString(entry.role) ?? "unknown",
      kind: nonEmptyString(entry.kind) ?? "duty",
      operations: stringArray(entry.operations),
      purposes: stringArray(entry.purposes),
      valid_from: nonEmptyString(entry.valid_from),
      valid_until: openEndedUntil(nonEmptyString(entry.valid_until)),
      state,
      granted_by_name: grantedByName,
      granted_at: nonEmptyString(entry.granted_at) ?? nonEmptyString(entry.created_at),
      reason: nonEmptyString(entry.reason) ?? "",
      revoked_by_name: revokedByName,
      revoked_at: nonEmptyString(entry.revoked_at),
      revoked_reason: nonEmptyString(entry.revoked_reason) ?? nonEmptyString(entry.revoke_reason),
      evidence_original: parseEvidenceOriginal(entry),
      self_granted: entry.self_granted === true,
    };
  });

  const record = isRecord(raw) ? raw : null;
  const canManage = record && typeof record.can_manage === "boolean" ? record.can_manage : null;
  const categoryRevision =
    record && typeof record.category_revision === "number" && Number.isSafeInteger(record.category_revision) && record.category_revision > 0
      ? record.category_revision
      : null;
  return { items, can_manage: canManage, category_revision: categoryRevision };
}

// ── Permission gating ──────────────────────────────────────────────────────────
export type GrantPermissionContext = {
  /** Authoritative server flag from GET /professional-grants when provided. */
  serverCanManage?: boolean | null;
  /** Current session is tenant administrator. */
  administrator?: boolean;
  /** Current signed-in user principal ID. */
  principalId?: string;
  /** Category members list (used to check whether the current user is category owner). */
  members?: readonly { id: string; owner: boolean }[];
};

/**
 * Only a tenant admin or the category owner may see and use grant/revoke controls;
 * everyone else gets a read-only view. Server `can_manage` is authoritative when supplied.
 */
export function canManageProfessionalGrants(context: GrantPermissionContext): boolean {
  if (typeof context.serverCanManage === "boolean") {
    return context.serverCanManage;
  }
  if (context.administrator === true) {
    return true;
  }
  if (context.principalId && Array.isArray(context.members)) {
    return context.members.some(member => member.id === context.principalId && member.owner === true);
  }
  return false;
}

// ── Open-ended grants & validation failures (D988) ─────────────────────────────
/**
 * The server stores "no expiry" as 9999-12-31 (its column is NOT NULL). Pages treat that
 * instant, and anything later, as 长期有效 and never print the year 9999.
 */
export const OPEN_ENDED_UNTIL_YEAR = 9999;

export function openEndedUntil(value: string | null): string | null {
  if (!value) return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) && new Date(ms).getUTCFullYear() >= OPEN_ENDED_UNTIL_YEAR ? null : value;
}

/**
 * The validity window the server fixed in the prepared command. A blank start is
 * resolved by the server preview to the preview time; a blank end to 长期有效.
 */
export function preparedGrantWindow(
  prepared: Pick<PreparedCommand, "command"> | null,
  draft: Pick<GrantFormDraft, "validFrom" | "validUntil">,
): { validFrom: string | null; validUntil: string | null } {
  const payload = prepared?.command.payload;
  if (!payload) return { validFrom: draft.validFrom, validUntil: draft.validUntil };
  return {
    validFrom: nonEmptyString(payload.valid_from) ?? draft.validFrom,
    validUntil: openEndedUntil(nonEmptyString(payload.valid_until)),
  };
}

export const GRANT_FIELD_LABELS: Readonly<Record<string, string>> = {
  subject_id: "被授予成员",
  role: "专业方向",
  kind: "授予类型",
  operations: "授权操作",
  purposes: "适用用途",
  valid_from: "生效开始时间",
  valid_until: "有效截止时间",
  reason: "授予理由",
  evidence_ref: "证据原件",
  grant_id: "所选授权",
  expected_revision: "所选授权",
};

/**
 * Page text for a failed grant preview/submission. A 422 that names fields says which
 * entries to fix (never a raw field name); anything else keeps the server message.
 */
export function grantFailureMessage(failure: unknown, fallback: string): string {
  if (!(failure instanceof Error)) return fallback;
  const detail = (failure as Error & { detail?: unknown }).detail;
  const fields = isRecord(detail) && Array.isArray(detail.fields) ? detail.fields : [];
  const labels = [
    ...new Set(
      fields
        .filter((field): field is string => typeof field === "string")
        .map(field => GRANT_FIELD_LABELS[field.split(".")[0]])
        .filter((label): label is string => Boolean(label)),
    ),
  ];
  if (labels.length > 0) {
    const window = labels.includes("有效截止时间") && !labels.includes("生效开始时间")
      ? "（截止时间须晚于开始时间，留空表示长期有效）"
      : "";
    return `请修改：${labels.join("、")}${window}。改好后重新预览。`;
  }
  return failure.message || fallback;
}

// ── Expiry assessment & highlighting ───────────────────────────────────────────
export const EXPIRING_SOON_DAYS = 30;
export const DAY_MS = 24 * 60 * 60 * 1000;

export type GrantExpiryStatus =
  | "revoked"
  | "expired"
  | "expiring_soon"
  | "not_yet_effective"
  | "valid"
  | "permanent";

export type GrantExpiryHighlight = "none" | "expiring_soon" | "expired";

export type GrantExpiryAssessment = {
  status: GrantExpiryStatus;
  highlight: GrantExpiryHighlight;
  daysRemaining: number | null;
  daysOverdue: number | null;
  badgeText: string;
  windowText: string;
};

/**
 * Assess expiry state of a professional grant relative to `now`.
 * - Revoked grants are never highlighted as expiring/expired.
 * - Active grants with `valid_until <= now` are highlighted as `expired`.
 * - Active grants with `0 < valid_until - now <= 30 days` are highlighted as `expiring_soon`.
 */
export function assessGrantExpiry(
  grant: Pick<ProfessionalGrant, "state" | "valid_from" | "valid_until">,
  now: number = Date.now(),
  timeZone?: string,
): GrantExpiryAssessment {
  const fromMs = grant.valid_from ? Date.parse(grant.valid_from) : Number.NaN;
  const untilMs = grant.valid_until ? Date.parse(grant.valid_until) : Number.NaN;
  const nowDate = new Date(now);
  const fromText = Number.isFinite(fromMs) ? formatDay(grant.valid_from, { form: "long", now: nowDate, timeZone }) : "";
  const untilText = Number.isFinite(untilMs) ? formatDay(grant.valid_until, { form: "long", now: nowDate, timeZone }) : "";

  if (grant.state === "revoked") {
    const windowText =
      fromText && untilText
        ? `原有效期 ${fromText} 至 ${untilText}`
        : untilText
          ? `原有效至 ${untilText}`
          : "已撤销";
    return {
      status: "revoked",
      highlight: "none",
      daysRemaining: null,
      daysOverdue: null,
      badgeText: "已撤销",
      windowText,
    };
  }

  if (Number.isFinite(untilMs)) {
    const diffMs = untilMs - now;
    if (diffMs <= 0) {
      const daysOverdue = Math.max(0, Math.floor((now - untilMs) / DAY_MS));
      return {
        status: "expired",
        highlight: "expired",
        daysRemaining: 0,
        daysOverdue,
        badgeText: daysOverdue > 0 ? `已到期 ${daysOverdue} 天` : "已到期",
        windowText: fromText ? `${fromText} 至 ${untilText}（已到期）` : `已于 ${untilText} 到期`,
      };
    }

    const daysRemaining = Math.max(1, Math.ceil(diffMs / DAY_MS));
    if (diffMs <= EXPIRING_SOON_DAYS * DAY_MS) {
      return {
        status: "expiring_soon",
        highlight: "expiring_soon",
        daysRemaining,
        daysOverdue: null,
        badgeText: `${daysRemaining} 天内到期`,
        windowText: fromText
          ? `${fromText} 至 ${untilText}（剩余 ${daysRemaining} 天）`
          : `有效至 ${untilText}（剩余 ${daysRemaining} 天）`,
      };
    }

    if (Number.isFinite(fromMs) && fromMs > now) {
      return {
        status: "not_yet_effective",
        highlight: "none",
        daysRemaining,
        daysOverdue: null,
        badgeText: "尚未生效",
        windowText: `${fromText} 至 ${untilText}`,
      };
    }

    return {
      status: "valid",
      highlight: "none",
      daysRemaining,
      daysOverdue: null,
      badgeText: "有效",
      windowText: fromText ? `${fromText} 至 ${untilText}` : `有效至 ${untilText}`,
    };
  }

  if (Number.isFinite(fromMs) && fromMs > now) {
    return {
      status: "not_yet_effective",
      highlight: "none",
      daysRemaining: null,
      daysOverdue: null,
      badgeText: "尚未生效",
      windowText: `自 ${fromText} 起长期有效`,
    };
  }

  return {
    status: "permanent",
    highlight: "none",
    daysRemaining: null,
    daysOverdue: null,
    badgeText: "长期有效",
    windowText: fromText ? `自 ${fromText} 起长期有效` : "长期有效",
  };
}

// ── Filtering & summary counts ─────────────────────────────────────────────────
export type RoleFilter = "all" | ProfessionalRole | "test";
export type StateFilter = "all" | "active" | "attention" | "revoked";

export type GrantFilterState = {
  role: RoleFilter;
  state: StateFilter;
};

export type GrantFilterCounts = {
  total: number;
  active: number;
  expired: number;
  expiringSoon: number;
  attention: number;
  revoked: number;
};

export function countGrantStates(grants: readonly ProfessionalGrant[], now: number = Date.now()): GrantFilterCounts {
  let active = 0;
  let expired = 0;
  let expiringSoon = 0;
  let revoked = 0;
  for (const grant of grants) {
    const expiry = assessGrantExpiry(grant, now);
    if (grant.state === "revoked") {
      revoked += 1;
    } else {
      active += 1;
      if (expiry.status === "expired") expired += 1;
      else if (expiry.status === "expiring_soon") expiringSoon += 1;
    }
  }
  return {
    total: grants.length,
    active,
    expired,
    expiringSoon,
    attention: expired + expiringSoon,
    revoked,
  };
}

export function filterGrants(
  grants: readonly ProfessionalGrant[],
  filter: GrantFilterState,
  now: number = Date.now(),
): ProfessionalGrant[] {
  return grants.filter(grant => {
    if (filter.role !== "all" && grant.role !== filter.role) return false;
    if (filter.state === "active") return grant.state === "active";
    if (filter.state === "revoked") return grant.state === "revoked";
    if (filter.state === "attention") {
      const expiry = assessGrantExpiry(grant, now);
      return expiry.highlight === "expired" || expiry.highlight === "expiring_soon";
    }
    return true;
  });
}

// ── Form validation & T2 command builders ──────────────────────────────────────
export type GrantFormDraft = {
  principalId: string;
  role: ProfessionalRole;
  kind: ProfessionalKind;
  operations: string[];
  purposes: string[];
  validFrom: string | null;
  validUntil: string | null;
  reason: string;
  evidenceOriginalId: string;
};

/**
 * D999: switching the discipline starts a fresh selection. Keeping the operations two
 * disciplines share made a manufacturing grant open with engineering's picks already ticked.
 */
export function withGrantRole(draft: GrantFormDraft, role: ProfessionalRole): GrantFormDraft {
  return draft.role === role ? draft : { ...draft, role, operations: [] };
}

export function blankGrantDraft(defaultRole: ProfessionalRole = "engineering"): GrantFormDraft {
  return {
    principalId: "",
    role: defaultRole,
    kind: "duty",
    operations: [],
    purposes: ["*"],
    validFrom: null,
    validUntil: null,
    reason: "",
    evidenceOriginalId: "",
  };
}

/** Compute an ISO instant `days` after `validFrom` (or `now`), for quick expiry presets. */
export function presetValidUntil(validFrom: string | null, days: number, now: number = Date.now()): string {
  const baseMs = validFrom && Number.isFinite(Date.parse(validFrom)) ? Date.parse(validFrom) : now;
  return new Date(baseMs + days * DAY_MS).toISOString();
}

export function validateGrantDraft(draft: GrantFormDraft): string | null {
  if (!draft.principalId.trim()) return "请选择要授予的品类成员。";
  if (!PROFESSIONAL_ROLES.includes(draft.role)) return "请选择有效的专业方向。";
  if (!PROFESSIONAL_KINDS.includes(draft.kind)) return "请选择授予类型（专业职责或专业资格）。";
  const allowedOps = new Set(operationsForRole(draft.role));
  const validOps = draft.operations.filter(op => allowedOps.has(op));
  if (validOps.length === 0) return "请至少勾选一项本专业对应的业务操作。";
  const purposes = draft.purposes.map(item => item.trim()).filter(Boolean);
  if (purposes.length === 0) return "请至少选择或添加一项适用用途。";
  if (draft.validFrom && !Number.isFinite(Date.parse(draft.validFrom))) return "生效开始时间无效，请重新选择。";
  if (draft.validUntil && !Number.isFinite(Date.parse(draft.validUntil))) return "有效截止时间无效，请重新选择。";
  if (draft.validFrom && draft.validUntil && Date.parse(draft.validUntil) <= Date.parse(draft.validFrom)) {
    return "有效截止时间须晚于生效开始时间。";
  }
  const reason = draft.reason.trim();
  if (reason.length < 3) return "请填写不少于 3 个字的授予理由。";
  if (reason.length > 2000) return "授予理由请控制在 2000 字以内。";
  return null;
}

export function buildGrantRecordCommand(
  category: { id: string; revision: number },
  draft: GrantFormDraft,
  evidenceOriginals: readonly EvidenceOriginalOption[] = [],
): NamedCommand {
  const error = validateGrantDraft(draft);
  if (error) throw new Error(error);
  const allowedOps = new Set(operationsForRole(draft.role));
  const operations = [...new Set(draft.operations.filter(op => allowedOps.has(op)))];
  const purposes = [...new Set(draft.purposes.map(item => item.trim()).filter(Boolean))];
  const chosenEvidence = draft.evidenceOriginalId
    ? evidenceOriginals.find(item => item.id === draft.evidenceOriginalId) ?? null
    : null;
  const reads: SourceRead[] =
    chosenEvidence && chosenEvidence.artifact_id
      ? [{ artifact_id: chosenEvidence.artifact_id, expected_revision: chosenEvidence.revision }]
      : [];
  const payload: Record<string, unknown> = {
    subject_id: draft.principalId.trim(),
    role: draft.role,
    kind: draft.kind,
    operations,
    purposes,
    valid_from: draft.validFrom,
    valid_until: draft.validUntil,
    reason: draft.reason.trim(),
    ...(chosenEvidence ? { evidence_ref: chosenEvidence.id } : {}),
  };
  return makeCategoryCommand(category, PROFESSIONAL_GRANT_OPERATIONS.record, payload, reads);
}

export function buildGrantRevokeCommand(
  category: { id: string; revision: number },
  grant: Pick<ProfessionalGrant, "id" | "revision">,
  reason: string,
): NamedCommand {
  const trimmed = reason.trim();
  if (trimmed.length < 3) throw new Error("请填写不少于 3 个字的撤销理由。");
  if (trimmed.length > 2000) throw new Error("撤销理由请控制在 2000 字以内。");
  const payload: Record<string, unknown> = {
    grant_id: grant.id,
    expected_revision: grant.revision,
    reason: trimmed,
  };
  return makeCategoryCommand(category, PROFESSIONAL_GRANT_OPERATIONS.revoke, payload);
}

/** Preview a core T2 professional-grant command on the server. */
export function previewGrantCommand(api: ProjectApi, command: NamedCommand): Promise<PreparedCommand> {
  return previewCommand(api, command, "T2");
}

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Submit a server-prepared T2 professional-grant command unchanged.
 * Validates the preview deadline and verifies the returned receipt matches the operation.
 */
export async function submitGrantCommand(
  api: ProjectApi,
  prepared: PreparedCommand,
  now: number = Date.now(),
): Promise<CommandReceipt> {
  if (prepared.expires_at !== null && Date.parse(prepared.expires_at) <= now) {
    throw new Error("签字确认已过期，请重新核对并预览。");
  }
  const raw = await api<unknown>("v1/commands", prepared.command);
  if (
    !isRecord(raw) ||
    typeof raw.id !== "string" ||
    !uuidPattern.test(raw.id) ||
    typeof raw.subject_id !== "string" ||
    !uuidPattern.test(raw.subject_id) ||
    raw.operation !== prepared.command.operation ||
    typeof raw.subject_type !== "string" ||
    !raw.subject_type.trim() ||
    !Number.isSafeInteger(raw.subject_revision)
  ) {
    throw new Error("没能确认是否办理成功，请刷新核对当前列表，不会重复提交。");
  }
  return raw as CommandReceipt;
}
