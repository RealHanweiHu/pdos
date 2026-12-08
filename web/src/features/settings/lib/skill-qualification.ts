export const dimensions = { coverage: "材料覆盖", citations: "引用可核对", units_conditions: "单位与工况", unknowns: "未知保留", scope: "范围边界", length: "输出长度" } as const;
export const assessments = { unknown: "尚未评价", acceptable: "可接受", issues: "存在问题", not_applicable: "不适用" } as const;
export const severities = { unknown: "尚未判断", none: "未发现错误", minor: "轻微错误", major: "较大错误", critical: "严重错误（暂停自动写入）" } as const;
export type ReviewCase = { source_ref: string; material_kind: "own" | "synthetic"; conclusion: string; severity: keyof typeof severities; criteria: Record<keyof typeof dimensions, keyof typeof assessments> };
export function blankReview(): ReviewCase { return { source_ref: "", material_kind: "own", conclusion: "", severity: "unknown", criteria: { coverage: "unknown", citations: "unknown", units_conditions: "unknown", unknowns: "unknown", scope: "unknown", length: "unknown" } }; }
export type QualificationReading = {
  skill_key: string; skill_version: string | null; skill_digest: string | null; tool_digest: string | null; model_digest: string | null;
  prompt_digest: string; prompt_version: string;
  model_label: string | null; model_version: string | null; model_enabled: boolean; pilot: boolean; draft_operations: string[];
  enabled: boolean; revision: number; can_edit: boolean; category_revision: number;
  qualification: { state: string; id: string | null; reviewed_by_name: string | null; reviewed_at: string | null; case_count: number; receipt_id: string | null; downgrade_reason?: string | null };
  reviews: { id: string; skill_version: string; model_version: string; created_at: string; receipt_id: string; cases: ReviewCase[]; current: boolean }[];
  next_cursor: string | null;
  eval_sets?: EvalSet[];
};
export type EvalCase = { case_id: string; case_type: "C" | "D" | "N" | "M"; category_ref: string; material_kind: "own" | "synthetic"; inputs: string[]; must_cover?: string[]; must_not?: string[]; keep_unknown?: string[]; traps?: string[]; key_points?: string[] };
export type EvalSet = { id: string; version: number; title: string; case_count: number; cases_sha256: string; registered_by_name: string; created_at: string; cases: EvalCase[]; reviewed_case_ids: string[] };
// The admin pastes the case list as JSON; the server validates every field.
export function parseEvalCases(raw: string): EvalCase[] {
  let value: unknown;
  try { value = JSON.parse(raw); } catch { throw new Error("案例清单不是有效的 JSON 数组。"); }
  if (!Array.isArray(value) || value.length < 1 || value.length > 60) throw new Error("案例清单须为 1–60 个案例的数组。");
  const ids = new Set<string>();
  for (const item of value) {
    if (!item || typeof item !== "object" || typeof (item as EvalCase).case_id !== "string" || !(item as EvalCase).case_id.trim()) throw new Error("每个案例须有 case_id。");
    if (ids.has((item as EvalCase).case_id)) throw new Error(`案例编号重复：${(item as EvalCase).case_id}`);
    ids.add((item as EvalCase).case_id);
  }
  return value as EvalCase[];
}
/** D415: one case as the form holds it; list fields are one entry per line. */
export type EvalCaseForm = { case_id: string; case_type: EvalCase["case_type"]; category_ref: string; material_kind: EvalCase["material_kind"]; inputs: string; must_cover: string; must_not: string; keep_unknown: string; traps: string; key_points: string };
export const evalListFields = [["inputs", "输入（每行一项）", 20], ["must_cover", "必须覆盖", 30], ["must_not", "不得出现", 30], ["keep_unknown", "应保持未知", 30], ["traps", "陷阱", 20], ["key_points", "参考要点", 20]] as const;
export const blankEvalCase = (index: number, categoryRef = ""): EvalCaseForm => ({ case_id: `N-${String(index + 1).padStart(2, "0")}`, case_type: "N", category_ref: categoryRef, material_kind: "synthetic", inputs: "", must_cover: "", must_not: "", keep_unknown: "", traps: "", key_points: "" });
const lines = (value: string) => value.split("\n").map(line => line.trim()).filter(Boolean);
/** The same rules the server applies (EvalCase), said per case so the person can fix it here. */
export function evalCasesFromForms(forms: EvalCaseForm[]): EvalCase[] {
  if (forms.length < 1 || forms.length > 60) throw new Error("评测集须有 1–60 个案例。");
  const ids = new Set<string>();
  return forms.map((form, index) => {
    const at = `第 ${index + 1} 个案例`, caseId = form.case_id.trim();
    if (!/^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$/.test(caseId)) throw new Error(`${at}：编号只用字母、数字和 . _ : -，以字母或数字开头。`);
    if (ids.has(caseId)) throw new Error(`${at}：编号 ${caseId} 重复。`);
    ids.add(caseId);
    const categoryRef = form.category_ref.trim();
    if (!categoryRef || categoryRef.length > 160) throw new Error(`${at}：请填写品类标识（不超过 160 字）。`);
    const value: EvalCase = { case_id: caseId, case_type: form.case_type, category_ref: categoryRef, material_kind: form.material_kind, inputs: [] };
    for (const [field, label, max] of evalListFields) {
      const entries = lines(form[field]);
      if (entries.length > max) throw new Error(`${at}：${label}最多 ${max} 条。`);
      if (entries.some(entry => entry.length > 1000)) throw new Error(`${at}：${label}每条不超过 1000 字。`);
      value[field] = entries;
    }
    if (!value.inputs.length) throw new Error(`${at}：请至少写一项输入。`);
    if (!value.must_cover?.length && !value.must_not?.length && !value.keep_unknown?.length) throw new Error(`${at}：请至少写一条必须覆盖、不得出现或应保持未知。`);
    return value;
  });
}
/** A pasted or earlier JSON list, back into forms (so switching views loses nothing). */
export function evalFormsFromCases(cases: EvalCase[]): EvalCaseForm[] {
  return cases.map(item => ({ case_id: item.case_id, case_type: item.case_type, category_ref: item.category_ref, material_kind: item.material_kind, inputs: (item.inputs ?? []).join("\n"), must_cover: (item.must_cover ?? []).join("\n"), must_not: (item.must_not ?? []).join("\n"), keep_unknown: (item.keep_unknown ?? []).join("\n"), traps: (item.traps ?? []).join("\n"), key_points: (item.key_points ?? []).join("\n") }));
}
export type CaseReference = { batch_id: string; index: number };
export type ReviewPayload = { skill_key: string; skill_digest: string; tool_digest: string; model_digest: string; prompt_digest: string; cases: ReviewCase[]; personally_reviewed: true; eval_set_id?: string; eval_case_ids?: string[]; confirmation_token?: string };
export type QualificationPayload = { skill_key: string; expected_revision: number; decision: "批准" | "撤销"; reason: string; case_refs: CaseReference[]; skill_digest?: string; tool_digest?: string; model_digest?: string; prompt_digest?: string; approval_token?: string };
export type QualificationCommand = { category_id: string; product_id: null; command_id: string; idempotency_key: string; expected_revision: number; source_read_set: []; } & ({ operation: "ai.skill.review.record"; payload: ReviewPayload } | { operation: "ai.skill.qualify"; payload: QualificationPayload });
export type LegacyQualificationCommand = { category_id: string; product_id: null; command_id: string; idempotency_key: string; expected_revision: number; source_read_set: []; } & ({ operation: "ai.skill.review.record"; payload: Omit<ReviewPayload, "prompt_digest"> & { prompt_digest?: undefined } } | { operation: "ai.skill.qualify"; payload: Omit<QualificationPayload, "prompt_digest"> & { prompt_digest?: undefined } });
export type RecoverableQualificationCommand = QualificationCommand | LegacyQualificationCommand;
export type QualificationReceipt = { id: string; operation: string; category_id: string; writer_id: string; requester_id: string; agent_run_id: string | null; subject_type: string; subject_revision: number; result: { skill_key: string; decision?: string; next_revision?: number; case_count: number; quality_paused?: boolean } };
export type QualificationPreview = { command: QualificationCommand; expires_at: string | null; write_tier?: "T2"; review: { skill_key: string; skill_version?: string; model_label?: string; model_version?: string; effect: string; decision?: string; reason?: string; case_count: number; cases?: ReviewCase[] } };
export const qualificationPendingKey = (principalId: string, categoryId: string) => `pdos-skill-qualification:v1:${principalId}:${categoryId}`;
export function parseQualificationPending(raw: string, category: string): RecoverableQualificationCommand {
  const value = JSON.parse(raw) as QualificationCommand;
  const uuid = (v: unknown) => typeof v === "string" && /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(v);
  const revision = (v: unknown) => Number.isSafeInteger(v) && (v as number) >= 0;
  const keys = ["category_id", "product_id", "command_id", "idempotency_key", "operation", "expected_revision", "source_read_set", "payload"];
  if (!value || Object.keys(value).length !== keys.length || Object.keys(value).some(key => !keys.includes(key)) || value.category_id !== category || value.product_id !== null || !uuid(value.command_id) || typeof value.idempotency_key !== "string" || value.idempotency_key.length < 8 || value.idempotency_key.length > 160 || !revision(value.expected_revision) || value.expected_revision < 1 || !Array.isArray(value.source_read_set) || value.source_read_set.length || !value.payload || typeof value.payload.skill_key !== "string" || !value.payload.skill_key || value.payload.skill_key.length > 160) throw new Error("原审阅请求无法读取，请保留恢复记录并核对当前状态。");
  const payload = value.payload;
  if (value.operation === "ai.skill.review.record") {
    const p = value.payload;
    if (p.personally_reviewed !== true || !Array.isArray(p.cases) || p.cases.length < 1 || p.cases.length > 20 || typeof p.confirmation_token !== "string" || p.confirmation_token.length < 20) throw new Error("原案例审阅确认不完整。");
  } else if (value.operation === "ai.skill.qualify") {
    const p = value.payload;
    if (!revision(p.expected_revision) || !["批准", "撤销"].includes(p.decision) || typeof p.reason !== "string" || !p.reason.trim() || !Array.isArray(p.case_refs) || p.case_refs.length > 20 || p.case_refs.some(ref => !uuid(ref.batch_id) || !revision(ref.index) || ref.index > 19) || typeof p.approval_token !== "string" || p.approval_token.length < 20 || p.decision === "批准" && p.case_refs.length < 10) throw new Error("资格决定记录不完整。");
  } else throw new Error("这条记录不是案例审阅或资格决定操作。");
  if (value.operation === "ai.skill.review.record" || value.payload.decision === "批准") {
    for (const field of ["skill_digest", "tool_digest", "model_digest"] as const) if (typeof payload[field] !== "string" || !/^[a-f0-9]{64}$/.test(payload[field]!)) throw new Error("原技能或模型绑定不完整。");
    if ("prompt_digest" in payload && (typeof payload.prompt_digest !== "string" || !/^[a-f0-9]{64}$/.test(payload.prompt_digest))) throw new Error("原提示词绑定不完整。");
  }
  return value;
}
export function hasCurrentPromptBinding(command: RecoverableQualificationCommand): command is QualificationCommand {
  return command.operation === "ai.skill.qualify" && command.payload.decision === "撤销" || typeof command.payload.prompt_digest === "string";
}
export function matchesQualificationReceipt(receipt: QualificationReceipt, command: RecoverableQualificationCommand, principal: string, category: string) {
  return receipt.operation === command.operation && receipt.category_id === category && receipt.writer_id === principal && receipt.requester_id === principal && receipt.agent_run_id === null && receipt.subject_revision === 1 && receipt.result?.skill_key === command.payload.skill_key && (command.operation === "ai.skill.review.record" ? receipt.subject_type === "skill_review" && receipt.result.case_count === command.payload.cases.length : receipt.subject_type === "skill_qualification" && receipt.result.decision === command.payload.decision && receipt.result.next_revision === command.payload.expected_revision + 1);
}
