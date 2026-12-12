/** Read-only server projections. These fields describe facts, never grant authority. */
export type VersionRef = { id: string; revision: number };
export type SourceRef = VersionRef & { kind: "artifact" | "domain" | "command"; position: string; status: "current" | "stale" | "withdrawn" | "unknown" };
export type FailureRef = {
  /** Stable failure identity excludes delivery event ID and unrelated Run revisions. */
  failureKey: string;
  /** Delivery identity supplied by the authoritative result event adapter. */
  eventId: string;
  run: VersionRef;
  /** Measurement is immutable under its fixed Run revision, not a second versioned owner. */
  measurement: { id: string };
  sample: VersionRef;
  testItemId: string;
  criterion: SourceRef;
  criterionText: string;
  method: SourceRef;
  actualConfiguration: VersionRef;
  engineeringConfiguration: VersionRef;
  manufacturingConfiguration: VersionRef;
  source: SourceRef;
  /** Reader deliberately returns null if current source/ACL checks disallow the original measurement. */
  rawValue: string | null;
  unit: string | null;
  conditions: string | null;
  result: "fail" | "pass" | "indeterminate" | "invalid" | "unknown";
  runStatus: "planned" | "running" | "results_pending" | "reviewed" | "disposed";
  serverVerified: boolean;
  synthetic: boolean;
};
export type NamedConclusion = { text: string; actorId: string; actorLabel: string; decidedAt: string; sources: SourceRef[] };
export type IssueStatus = "open" | "triaged" | "actioning" | "awaiting_verification" | "closed" | "merged";
export type Issue = VersionRef & {
  title: string; status: IssueStatus; audience: string[]; failures: FailureRef[];
  mergedInto: VersionRef | null;
  aliases: string[];
  retainedOriginals: (VersionRef & { title: string; failureKeys: string[] })[];
  requiresRecheck: boolean; recheckReasons: string[];
  containment: { id: string; description: string; ownerId: string; state: "planned" | "completed"; sources: SourceRef[] }[];
  hypotheses: { id: string; text: string; origin: "ai" | "human"; sources: SourceRef[] }[];
  rootCause: NamedConclusion | null;
  history: { id: string; at: string; description: string }[];
  followUps: { kind: "change_request" | "change_order" | "build" | "run"; ref: VersionRef | null; description: string }[];
  capa: Capa | null;
};
export type EffectivenessConclusion = NamedConclusion & { result: "effective" | "ineffective"; independent: boolean; verificationRuns: VersionRef[] };
export type Capa = VersionRef & {
  description: string;
  actions: { id: string; description: string; ownerId: string; completed: boolean; sources: SourceRef[] }[];
  verificationRequirement: { description: string; policy: VersionRef; highRisk: boolean; independentRequired: boolean; requiredFailureKeys: string[] };
  effectiveness: EffectivenessConclusion | null;
  effectivenessHistory: EffectivenessConclusion[];
};
export const OPERATIONS = ["quality.issue.create", "quality.issue.merge", "quality.issue.triage", "quality.issue.containment.record", "quality.issue.root_cause.decide", "quality.issue.recheck", "quality.issue.close", "quality.capa.draft", "quality.capa.actions.complete", "quality.capa.effectiveness.decide"] as const;
export type Operation = typeof OPERATIONS[number];
export const CANONICAL_OPERATIONS: readonly Operation[] = ["quality.issue.create", "quality.issue.merge", "quality.capa.draft", "quality.capa.effectiveness.decide"];
export const T2_OPERATIONS: readonly Operation[] = ["quality.issue.root_cause.decide", "quality.issue.close", "quality.capa.effectiveness.decide"];
export type Context = {
  /** Must change for permission, current source/configuration, readset or policy changes. */
  key: string; portReady: boolean; unavailableReason: string | null;
  actor: { kind: "human" | "ai"; id: string; label: string } | null;
  capabilities: Partial<Record<Operation, { allowed: boolean; registered: boolean; tier: "T0" | "T1" | "T2"; reason: string | null }>>;
  decisionSources: SourceRef[];
  independentVerificationRuns: VersionRef[];
  verificationEvidence: { id: string; run: VersionRef; label: string; current: boolean; independent: boolean }[];
  accountablePeople: { id: string; label: string }[];
  draftIds: { containmentId: string; capaId: string; actionId: string } | null;
};
type IssueTarget = { issue: VersionRef };
export type EventTime = { occurredAt: string; originalTimezone: string; source: SourceRef };
export type ContainmentInput = { id: string; text: string; executorId: string; evidence: SourceRef[]; at: EventTime };
export type QualityIntent =
  | { operation: "quality.issue.create"; failureKey: string; runId: string; measurementId: string; eventId: string; title: string }
  | (IssueTarget & { operation: "quality.issue.merge"; sourceIssues: VersionRef[]; reason: string })
  | (IssueTarget & { operation: "quality.issue.triage"; reason: string })
  | (IssueTarget & { operation: "quality.issue.containment.record"; action: ContainmentInput })
  | (IssueTarget & { operation: "quality.issue.root_cause.decide"; text: string; sources: SourceRef[] })
  | (IssueTarget & { operation: "quality.issue.recheck"; reason: string })
  | (IssueTarget & { operation: "quality.issue.close"; text: string })
  | (IssueTarget & { operation: "quality.capa.draft"; capaId: string; hypotheses: { text: string; sources: SourceRef[] }[]; actions: { id: string; kind: "corrective" | "preventive"; text: string; executorId: string }[]; requirement: { method: string; acceptance: string; observationUntil: string; requiredFailureIds: string[] } })
  | (IssueTarget & { operation: "quality.capa.actions.complete"; completions: ContainmentInput[] })
  | (IssueTarget & { operation: "quality.capa.effectiveness.decide"; result: "effective" | "ineffective"; text: string; evidenceIds: string[] });
export type PreparedAction = {
  token: string; digest: string; contextKey: string; intent: QualityIntent;
  expiresAt: string; allowed: boolean; tier: "T0" | "T1" | "T2";
  summary: string; differences: string[]; preservedFailureKeys: string[];
  missing: { blocking: boolean; description: string }[];
};
export type Receipt = { outcome: "committed" | "replayed" | "rejected" | "unknown"; receiptId: string | null; message: string };
export type ControlledAction = {
  preview: PreparedAction | null; receipt: Receipt | null; busy: boolean; unknown: boolean;
  error: string | null; nowMs: number;
};
export type Callbacks = {
  /** Host maps to its existing preview entry point; no command execution in this component. */
  onPrepare?: (intent: QualityIntent, contextKey: string) => void | Promise<void>;
  /** Shared host handlers must absorb transport failures and publish unknown/error state. */
  onConfirm?: (preview: PreparedAction) => void | Promise<void>;
  onResolve?: (preview: PreparedAction) => void | Promise<void>;
  /** Host owns committed refresh and calls this from its shared receipt handler. */
  onCommitted?: (receipt: Receipt) => void | Promise<void>;
};
export function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value !== null && typeof value === "object") return `{${Object.entries(value).sort(([a], [b]) => a.localeCompare(b)).map(([key, item]) => `${JSON.stringify(key)}:${canonical(item)}`).join(",")}}`;
  return JSON.stringify(value) ?? "null";
}
export function operationProblem(operation: Operation, context: Context): string | null {
  if (!context.portReady) return context.unavailableReason || "暂时无法办理：测试结果或权限还未就绪。";
  const capability = context.capabilities[operation];
  if (!capability?.registered) return "此操作暂不可用。";
  if (!capability.allowed) return capability.reason || "你没有此操作的权限。";
  if (operation === "quality.issue.merge" && capability.tier !== "T1") return "合并操作暂不可用。";
  if (T2_OPERATIONS.includes(operation) && capability.tier !== "T2") return "此决定需要本人签字，当前入口不支持。";
  if ((T2_OPERATIONS.includes(operation) || capability.tier === "T2") && context.actor?.kind !== "human") return "此决定须由本人签字办理，小Pai 只能起草。";
  if (!context.actor?.id.trim() || !context.actor.label.trim()) return "无法确认你的身份，请重新登录。";
  return null;
}
export function failureProblem(failure: FailureRef): string | null {
  if (!failure.serverVerified) return "失败来源还未核实。";
  if (failure.runStatus === "planned") return "计划中的测试不是实际失败。";
  if (failure.result !== "fail") return "只有失败的测试结果才能建问题。";
  if (!failure.rawValue?.trim() || !failure.measurement.id || !failure.testItemId || !failure.source.position.trim()) return "缺少测量值、测试项或来源。";
  if ([failure.source, failure.method, failure.criterion].some(source => source.status !== "current")) return "来源已撤回或过期，需要重新核对。";
  return null;
}
export function previewProblem(preview: PreparedAction, intent: QualityIntent | null, context: Context, nowMs: number): string | null {
  const permission = operationProblem(preview.intent.operation, context);
  if (permission) return permission;
  if (!intent || canonical(preview.intent) !== canonical(intent)) return "内容已修改，请重新确认。";
  if (preview.contextKey !== context.key) return "来源、配置或权限已变化，请重新确认。";
  if (!preview.token || !preview.digest || !Number.isFinite(Date.parse(preview.expiresAt)) || !Number.isFinite(nowMs) || nowMs >= Date.parse(preview.expiresAt)) return "确认已过期，请重新确认。";
  if (context.capabilities[preview.intent.operation]?.tier !== preview.tier) return "操作要求已变化，请重新确认。";
  if (preview.intent.operation === "quality.issue.merge" && !preview.preservedFailureKeys.length) return "合并时需保留各条失败，请重新确认。";
  if (!preview.allowed || preview.missing.some(item => item.blocking)) return "还有未解决的阻塞项。";
  return null;
}
export function unresolvedAction(action: ControlledAction): boolean {
  return action.unknown || action.receipt?.outcome === "unknown" || (!!action.receipt && ["committed", "replayed"].includes(action.receipt.outcome) && !action.receipt.receiptId);
}
export function versionText(ref: VersionRef): string { return `${ref.id} · v${ref.revision}`; }
const sourceKindNames: Record<SourceRef["kind"], string> = { artifact: "文件", domain: "记录", command: "操作记录" };
const sourceStatusNames: Record<SourceRef["status"], string> = { current: "", stale: " · 已过期", withdrawn: " · 已撤回", unknown: " · 状态未知" };
export function sourceText(source: SourceRef): string { return `${sourceKindNames[source.kind] ?? source.kind} ${versionText(source)} · ${source.position}${sourceStatusNames[source.status] ?? ` · ${source.status}`}`; }
