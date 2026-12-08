import { parsePersonalSummary, type PersonalSummary } from "@/lib/personal-summary";

/** P252 item 5 / P265 (D824): the working-day morning card, read-only and derived on read. */
export type DailyRun = { run_id: string; category_id: string | null; project_id: string | null; goal: string; trigger: string; at: string; writes: number; operations: string[]; reverted: boolean };
export type DailyTask = { task_id: string; title: string; category_id: string; product_id: string; project_id: string; project_name: string; due_at: string; overdue: boolean };
export type DailySummary = {
  version: "personal-daily/v1"; principal_id: string; day: string; timezone: string;
  calendar: { basis: string; basis_label: string; timezone: string };
  ready: boolean; next_at: string | null; since: string; as_of: string; model_used: false;
  done_by_xiaopai: DailyRun[]; done_more: boolean; due_today: DailyTask[]; due_more: boolean;
  summary: PersonalSummary | null;
};

const record = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const id = (v: unknown) => typeof v === "string" && /^[0-9a-f-]{36}$/i.test(v);
const text = (v: unknown) => typeof v === "string";
const time = (v: unknown) => typeof v === "string" && !Number.isNaN(Date.parse(v));
const run = (v: unknown): v is DailyRun => record(v) && id(v.run_id) && (v.category_id === null || id(v.category_id)) && (v.project_id === null || id(v.project_id)) && text(v.goal) && text(v.trigger) && time(v.at) && Number.isSafeInteger(v.writes) && Array.isArray(v.operations) && v.operations.every(text) && typeof v.reverted === "boolean";
const task = (v: unknown): v is DailyTask => record(v) && id(v.task_id) && text(v.title) && id(v.category_id) && id(v.product_id) && id(v.project_id) && text(v.project_name) && time(v.due_at) && typeof v.overdue === "boolean";

/** Reject an incomplete read; it never shows as "nothing today". */
export function parseDailySummary(v: unknown, principalId: string): DailySummary {
  if (!record(v) || v.version !== "personal-daily/v1" || v.principal_id !== principalId || !/^\d{4}-\d{2}-\d{2}$/.test(String(v.day)) || !text(v.timezone)
    || !record(v.calendar) || !text(v.calendar.basis_label) || typeof v.ready !== "boolean" || !(v.next_at === null || time(v.next_at)) || !time(v.since) || !time(v.as_of) || v.model_used !== false
    || !Array.isArray(v.done_by_xiaopai) || !v.done_by_xiaopai.every(run) || typeof v.done_more !== "boolean"
    || !Array.isArray(v.due_today) || !v.due_today.every(task) || typeof v.due_more !== "boolean"
    || (v.ready ? v.summary === null : v.summary !== null)) throw new Error("今日摘要没能完整读取，请刷新。");
  return { ...(v as DailySummary), summary: v.summary === null ? null : parsePersonalSummary(v.summary, principalId) };
}

export const dailySummaryPath = "v1/personal/inbox/daily-summary";
