/**
 * 开模进度（D806 B3，确认稿 P232）· the read and the wording of its figures.
 *
 * The server composes plan tasks, tool trials and external waits and computes the five
 * headline facts; this file only reads that answer and says where each figure came from.
 */
import { formatDay } from "@/lib/format-time";

export type ToolingApi = <T>(path: string, body?: unknown) => Promise<T>;
export type Person = { id: string; name: string | null };
export type StepFact = { at: string | null; basis: "wait" | "trial" | "task" | null; planned: string | null; state: string | null };
export type ToolingTask = { id: string; state: string; assignee: Person | null; promised_at: string | null; submitted_at: string | null; accepted_at: string | null };
export type ToolingMilestone = { id: string | null; key: string | null; title: string; stage: string | null; stage_name?: string | null; step: "award" | "t0" | "t1" | null; planned_start: string | null; planned_finish: string | null; task: ToolingTask | null };
export type ToolingRound = { id: string; round: string; purpose: string; issues: string[]; corrective_actions: string[]; tooling_version: string | null; build: { id: string; name: string | null }; recorded_at: string; recorded_by: Person | null; result: "accepted" | "rejected" | "unknown" };
export type ToolingMold = { id: string; revision: number; part: string | null; version: string | null; supplier_ref: string | null; cavities: number | null; rounds: ToolingRound[]; rework_count: number; version_changes: number };
export type ToolingWait = { id: string; state: "open" | "closed"; title: string; target: string; blocking: boolean; matched_by: "milestone" | "build" | "text"; responsible: Person | null; initiated_at: string | null; promised_at: string | null; promise_due: boolean; replied_at: string | null; reply_status: string | null; next_check_at: string | null; closed_at: string | null };
export type ToolingProgress = {
  version: string; as_of: string; project: { id: string; name: string };
  summary: { award: StepFact; t0: StepFact; t1: StepFact; rework_count: number | null; trial_rounds: number | null; expected_arrival: string | null; arrival_overdue: boolean };
  stages: { key: string; name: string; node: string | null; status: "passed" | "current" | "upcoming"; passed_at: string | null }[];
  milestones: ToolingMilestone[]; molds: ToolingMold[]; waits: ToolingWait[]; other_open_waits: number;
};

export const toolingProgressPath = (productId: string, projectId: string) => `v1/products/${productId}/projects/${projectId}/tooling-progress`;
export async function readToolingProgress(api: ToolingApi, path: string): Promise<ToolingProgress> {
  const value = await api<ToolingProgress>(path);
  if (!value || value.version !== "tooling-progress/v1" || !Array.isArray(value.milestones) || !Array.isArray(value.molds) || !Array.isArray(value.waits)) throw new Error("开模进度的返回内容无法识别，请刷新后重试。");
  return value;
}

export const taskStates: Record<string, string> = { proposed: "待开始", assigned: "待开始", accepted: "待开始", in_progress: "进行中", submitted: "待验收", completed: "已完成", cancelled: "已取消" };
export const stageStates = { passed: "已通过", current: "进行中", upcoming: "未开始" } as const;
export const roundResults = { accepted: "已接受", rejected: "未接受", unknown: "未处置" } as const;
export const waitMatches = { milestone: "关联了模具节点", build: "关联了有试模记录的试制轮次", text: "标题或对象里写明了模具" } as const;
const bases = { wait: "向模具厂发出", trial: "试模记录", task: "任务已验收" } as const;
export const personName = (person?: Person | null) => person?.name?.trim() || (person ? "未取得姓名" : "未分派");

/** One headline step: what happened, else what the plan says, else "未记录" — never an estimate. */
export function stepText(fact: StepFact, now?: Date): { value: string; note: string; done: boolean } {
  const planned = fact.planned ? `计划 ${formatDay(fact.planned, { now })}` : "";
  if (fact.at && fact.basis) return { value: formatDay(fact.at, { now }), note: [bases[fact.basis], planned].filter(Boolean).join(" · "), done: true };
  if (fact.planned) return { value: formatDay(fact.planned, { now }), note: ["计划日期", fact.state ? taskStates[fact.state] ?? "" : "尚未建任务"].filter(Boolean).join(" · "), done: false };
  // A task exists for this step but nobody has put a date on it yet.
  if (fact.state) return { value: "未排期", note: `已建任务 · ${taskStates[fact.state] ?? fact.state}`, done: false };
  return { value: "未记录", note: "计划和记录里都没有", done: false };
}
