// Business-flow review 12-16, gap 2: a quality professional confirms the first verification rule
// for one CAPA. The server offers the fixed issue version and the failed samples (`rule_setup`);
// the person picks the method, criterion, sampling and acceptance lines. Everything is rechecked
// by `named_rule.confirm`; nothing here decides effectiveness.
import type { FactBinding } from "./fact-workflow-contract";

export type PickedLine = { id: string; revision: number; kind: "artifact"; position: string };
export type RuleTarget = { key: string; kind: "sample" | "lot" | "population"; ref: { id: string; revision: number }; actual_configuration: unknown; label: string };
export type RuleSetup = {
  origin: { id: string; revision: number; snapshot_sha256: string };
  targets: RuleTarget[];
  minimum_records: number;
  policy_ready: boolean;
  authority: { authorized: boolean; qualified: boolean | null };
  missing: { code: string; detail: string }[];
};

export type RuleDraft = {
  method: PickedLine[];
  criterion: PickedLine[];
  samplingMethod: PickedLine[];
  acceptance: PickedLine[];
  identity: PickedLine[];
  targetKeys: string[];
  from: string | null;
  until: string | null;
  validUntil: string | null;
  minimumRecords: string;
  runReview: boolean;
  disposition: boolean;
  reason: string;
};

export const blankRuleDraft = (setup: RuleSetup): RuleDraft => ({
  method: [], criterion: [], samplingMethod: [], acceptance: [], identity: [], targetKeys: setup.targets.map(target => target.key),
  from: null, until: null, validUntil: null, minimumRecords: String(setup.minimum_records), runReview: true, disposition: true, reason: "",
});

const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const lineRef = (value: unknown) => record(value) && typeof value.id === "string" && Number.isSafeInteger(value.revision);

/** Accept only a complete server offer; anything else hides the form rather than guessing. */
export function readRuleSetup(value: unknown): RuleSetup | null {
  if (!record(value) || !record(value.origin) || typeof value.origin.id !== "string" || !Number.isSafeInteger(value.origin.revision)
    || typeof value.origin.snapshot_sha256 !== "string" || !Array.isArray(value.targets) || !Number.isSafeInteger(value.minimum_records)
    || typeof value.policy_ready !== "boolean" || !record(value.authority) || typeof value.authority.authorized !== "boolean" || !Array.isArray(value.missing)) return null;
  const targets = value.targets.filter((row): row is RuleTarget => record(row) && typeof row.key === "string" && ["sample", "lot", "population"].includes(String(row.kind)) && lineRef(row.ref) && typeof row.label === "string");
  if (targets.length !== value.targets.length) return null;
  return value as unknown as RuleSetup;
}

function one(lines: PickedLine[], label: string): PickedLine {
  if (!lines[0]) throw new Error(`请选择${label}的一行原文。`);
  return { ...lines[0] };
}

function moment(value: string | null, label: string): Date {
  const parsed = value ? new Date(value) : null;
  if (!parsed || !Number.isFinite(parsed.getTime())) throw new Error(`请填写${label}。`);
  return parsed;
}

const key = (ref: PickedLine) => JSON.stringify([ref.id, ref.revision, ref.kind, ref.position]);

/** Body for POST .../capa-facts/confirm-rule. */
export function ruleConfirmation(binding: FactBinding, setup: RuleSetup, draft: RuleDraft, idempotencyKey: string, at: Date): Record<string, unknown> {
  const method = one(draft.method, "检验方法"), criterion = one(draft.criterion, "判定标准");
  const samplingMethod = one(draft.samplingMethod, "抽样方法"), acceptance = one(draft.acceptance, "验收标准");
  if (!draft.identity.length) throw new Error("请选择能识别所观察样件的原文行。");
  const targets = setup.targets.filter(target => draft.targetKeys.includes(target.key));
  if (!targets.length) throw new Error("请至少选择一个观察对象。");
  const from = moment(draft.from, "观察开始时间"), until = moment(draft.until, "观察结束时间"), validUntil = moment(draft.validUntil, "规则有效期");
  if (until.getTime() <= from.getTime()) throw new Error("观察结束时间须晚于开始时间。");
  if (validUntil.getTime() <= at.getTime()) throw new Error("规则有效期须晚于现在。");
  const minimum = Number(draft.minimumRecords);
  if (!Number.isSafeInteger(minimum) || minimum < setup.minimum_records) throw new Error(`观察记录数不能少于品类规定的 ${setup.minimum_records} 条。`);
  const reason = draft.reason.trim();
  if (!reason) throw new Error("请填写确认说明。");
  const identity = draft.identity.map(ref => ({ ...ref }));
  const sources = [...new Map([method, criterion, samplingMethod, acceptance, ...identity].map(ref => [key(ref), ref])).values()];
  return {
    issue_id: binding.issue_id,
    expected_issue_revision: binding.current_issue.revision,
    capa_id: binding.capa_id,
    origin: { ...setup.origin },
    method,
    criterion,
    sampling: {
      targets: targets.map(target => ({ key: target.key, kind: target.kind, ref: { ...target.ref }, actual_configuration: target.actual_configuration ?? null, identity_sources: identity })),
      minimum_records: minimum,
      sampling_method: samplingMethod,
      acceptance,
      observation_from: from.toISOString(),
      observation_until: until.toISOString(),
      require_named_review: true,
      require_run_review: draft.runReview,
      require_disposition: draft.disposition,
    },
    valid_until: validUntil.toISOString(),
    sources,
    reason,
    visibility: binding.visibility,
    idempotency_key: idempotencyKey,
  };
}
