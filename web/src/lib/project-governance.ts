import type { TaskForecast } from "./project-plan-view";
export type GateState = "READY" | "READY_WITH_CONDITIONS" | "BLOCKED" | "UNKNOWN";
export type StageFreezePoint = { key: string; name: string; scope: string; when_any?: string[] };
export type StageFact = { id: string; key: string; name: string; rules: string[]; freeze_points?: StageFreezePoint[]; actual?: string|null; status: "passed" | "current" | "upcoming" };
export type StageFollowUp = { task:{id:string;revision:number}; owner_id:string; owner_name?:string; title:string; due_date:string; next_stage_id:string };
/** P251 第 4 项 (D820): an open exit check carried into the next stage, prefilled by the server. */
export type RiskSignature = {actor_id:string; reason:string; receipt_id:string};
export type StageCondition = { risk_required?:boolean; cosign_required?:boolean; cosignature?:RiskSignature|null; risk_acceptance?:(RiskSignature & {cosignature?:RiskSignature}); check_key:string; label:string; state:GateState; owner_id:string; due_date:string; owner_fixed?:boolean; next_stage_id?:string };
export type BasisChange = { key:string|null; label:string; before:GateState|null; after:GateState|null };
/** What the project owner needs to decide the submitted review (P251 第 4–6 项). */
export type StageDecisionBasis = { basis_digest:string; basis_changes?:BasisChange[]; baseline_plan:{id:string;revision:number}|null; conditions:StageCondition[]; open_checks:number; next_stage_name:string|null; people:{id:string;name:string}[] };
export type PlanFinish = { forecast:string|null; baseline:string|null };
export type FrameworkReview = { from:{revision:number}; to:{revision:number}; redlines:{key:string;name:string}[] };
export type GateCheck = { bindable?:boolean; suggestion?:{id:string; revision:number; name?:string}; ref?:unknown; key: string; label: string; state: GateState; detail: string; assessment?: {state:GateState; checks:{key?:string;code?:string;state?:string;detail?:string;message?:string}[]; blocked:string[]; unknown:string[]}|null; scope?:{quantity?:string;unit?:string;site?:string;regions?:string[]}|null; purpose?:string|null; decisions?:{id:string;receipt_id:string}[] };
export type ReviewMetric = {warnings?:string[];stage?:string;key:string;name:string;minimum_percent:number;state:"met"|"unmet"|"unknown";percent?:number|null;total?:number;rule_version?:string;reason?:string;counts?:{pass:number;fail:number;indeterminate:number}};
export type MetricInput = {kind?:"pilot_result"|"test_result";id:string;revision:number;run_id:string;run_revision:number;result:string;final:boolean;basis_sha256:string;required_source_read_set:{artifact_id:string;expected_revision:number}[]};
export type MetricBinding = {kind?:"pilot_result"|"test_result";id:string;revision:number};
/** D981: 出口项就绪数与指标达标数, counted by the server (governance/service.gate_counts); 小Pai reads the same. */
export type GateCounts = {checks_ready:number;checks_blocked:number;checks_unknown:number;checks_total:number;metrics_met:number;metrics_total:number};
export type GateFact = {counts?:GateCounts;framework_review?:FrameworkReview;review_metrics?:ReviewMetric[];stage_id:string|null;state:GateState;checks:GateCheck[];maturity:Record<string,GateCheck>;review_current?:boolean;required_source_read_set:{artifact_id:string;expected_revision:number}[]};
export type GateTimeline = { task_key: string | null; baseline: TaskForecast | null; forecast: TaskForecast | null; actual:string|null };
export type GovernanceSummary = { current_stage: StageFact | null; stages: StageFact[]; health:{state:string;label:string;reason:string}; gate_state:GateState; next_gate_name:string|null; timeline:GateTimeline|null; completed:boolean };
export type OutcomeWaiverBasis = {
 framework:{id:string;revision:number}; definition:{id:string;revision:number};
 outcomes:{key:string;name:string;role:string;redline:boolean}[];
 current:Record<string,{reason:string;actor_id:string;receipt_id:string;at:string}>;
};
// P252 item 4 (D823): the current stage's review, assembled before the owner asks.
export type ReviewPack = { stage_id: string; stage_name: string; gate_state: GateState; ready: number; total: number; gaps: { key: string; label: string; state: GateState }[]; release_package: { id: string; revision: number } | null; review_date: string | null; milestone_done: boolean; trigger: "ready" | "milestone" | "date" | null; basis: string };
export type Governance = {condition_actions?:Record<string, ("close"|"waive")[]>;risks_to_cosign?:{key:string;label:string}[];review_pack?:ReviewPack;metric_inputs?:{items:MetricInput[];has_more:boolean};waiver_basis?:OutcomeWaiverBasis;available_follow_ups?:Omit<StageFollowUp,"due_date"|"next_stage_id">[];specification?:{id:string;revision:number;title:string;state:string;receipt_id:string|null;source_status:string;open_items:{key:string;name:string;state:string}[]};customer_acceptances?:{id:string;revision:number;state:string;customer:string;covered:string[];not_covered:string[]}[];project_id:string;product_revision:number;project_revision:number;revision:number;template:{id:string;name:string}|null;stages:StageFact[];current_stage:StageFact|null;completed:boolean;gate:GateFact;next_gate:GateFact|null;baseline:{id:string;revision:number;plan:{id:string;revision:number};approved_by:string;at:string}|null;review:{id:string;revision:number;stage_id:string;submitted_at:string}|null;health:GovernanceSummary["health"];timeline:GateTimeline;history:{id:string;revision:number;operation:string;actor_id:string;at:string;receipt_id:string;reason:string;outcome?:string;stage_name?:string;withdrawal_receipt_id?:string|null;follow_ups?:StageFollowUp[];conditions?:StageCondition[];baseline_plan?:{id:string;revision:number};basis_refixed?:boolean}[];can_approve?:boolean;can_manage:boolean;templates:{id:string;name:string;stages:{key:string;name:string}[]}[];release_packages_cursor:string|null;release_packages:{id:string;revision:number;purpose:string;applicability:string;current?:{version:{id:string}}}[];plan_tasks:{key:string;title:string}[];plan:{id:string;revision:number;finish?:PlanFinish}|null;decision?:StageDecisionBasis;bindings:Record<string,{task_key?:string;release_package?:{id:string;revision:number}|null;metric_bindings?:Record<string,MetricBinding[]>}>};
// D848: the same words as the server's CONDITION_NAMES (cockpit/rules.py); one set on every page.
export const gateStateNames:Record<GateState,string>={READY:"满足",READY_WITH_CONDITIONS:"有条件满足",BLOCKED:"阻塞",UNKNOWN:"未知"};

export type GatePreflightSummary = {
  stageName: string;
  totalChecks: number;
  readyCount: number;
  blockedChecks: GateCheck[];
  unknownChecks: GateCheck[];
  metricsTotal: number;
  metricsMet: number;
  pendingMetrics: ReviewMetric[];
  freezePoints: StageFreezePoint[];
  specUnfrozen: boolean;
  baselineUnapproved: boolean;
  readyForSubmit: boolean;
  paiPrompt: string;
};

export function summarizeGatePreflight(data: Governance): GatePreflightSummary | null {
  if (!data.current_stage) return null;
  const checks = data.gate.checks ?? [];
  // D981: the counts are the server's (the same 小Pai reads); only the gap lines are listed here.
  const counts = data.gate.counts;
  if (!counts) return null;
  const blockedChecks = checks.filter(c => c.state === "BLOCKED");
  const unknownChecks = checks.filter(c => c.state === "UNKNOWN");
  const metrics = data.gate.review_metrics ?? [];
  const pendingMetrics = metrics.filter(m => m.state !== "met");
  const freezePoints = data.current_stage.freeze_points ?? [];
  const specUnfrozen = Boolean(data.specification && data.specification.state !== "published");
  const baselineUnapproved = Boolean(data.plan && data.baseline?.plan.id !== data.plan.id);
  const readyForSubmit = data.gate.state === "READY" || data.gate.state === "READY_WITH_CONDITIONS";
  const freezeSuffix = freezePoints.length
    ? `\n本阶段显式冻结点：${freezePoints.map(fp => `「${fp.name}」（${fp.scope}）`).join("；")}。`
    : "";
  const gaps = [
    ...(specUnfrozen ? ["产品规格定义尚未完成冻结"] : []),
    ...(baselineUnapproved ? [`当前计划 v${data.plan!.revision} 尚未批准为 G1 基线`] : []),
    ...blockedChecks.map(c => `[阻塞] ${c.label}：${c.detail}`),
    ...unknownChecks.map(c => `[待补齐] ${c.label}：${c.detail}`),
    ...pendingMetrics.map(m => `[指标待达标] ${m.name}（要求 ≥ ${m.minimum_percent}%，当前 ${m.percent != null ? `${m.percent.toFixed(1)}%` : "未知"}）`),
  ];
  const paiPrompt = gaps.length
    ? `请对本项目当前阶段「${data.current_stage.name}」（stage_id=${data.current_stage.id}, governance_revision=${data.revision}）执行门禁评审预检与缺口追讨：\n` +
      gaps.map((line, idx) => `${idx + 1}. ${line}`).join("\n") +
      freezeSuffix +
      "\n请先用 work.task.read 与 work.reference.checklist.read 核查在途任务和交付证据缺口，为缺失成果准备追讨任务候选（T0/T1），并汇总本阶段门禁评审准备清单（阶段提交与批准仍由本人确认）。"
    : `当前阶段「${data.current_stage.name}」（stage_id=${data.current_stage.id}, governance_revision=${data.revision}）各项出口条件与评审指标已就绪${freezeSuffix ? `。${freezeSuffix.trim()}` : ""}，请帮我核对证据版本新鲜度并起草 work.stage.review.submit 阶段评审提交说明候选（T1）。`;
  return {
    stageName: data.current_stage.name,
    totalChecks: counts.checks_total,
    readyCount: counts.checks_ready,
    blockedChecks,
    unknownChecks,
    metricsTotal: counts.metrics_total,
    metricsMet: counts.metrics_met,
    pendingMetrics,
    freezePoints,
    specUnfrozen,
    baselineUnapproved,
    readyForSubmit,
    paiPrompt,
  };
}
