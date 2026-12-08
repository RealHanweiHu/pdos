/* 要我决定 · 小Pai 运行 (D78): the personal read and its strict parse. No runtime
   imports, so the shell's reminder count can use it without the candidate modules. */
import type { DomainCommand } from "@/lib/domain-candidate";
import { goalTitle } from "@/lib/goal-title";

export type RunDecisionsApi = <T>(path: string, body?: unknown) => Promise<T>;
export type RunQuestion = { id: string; question: string; why: string; options: { value: string; label: string }[]; allow_free_text: boolean };
export type RunCandidate = {
  event_id: string; sequence: number; operation: string | null; write_tier: "T0" | "T1" | "T2" | null;
  kind: string | null; package: boolean; separate_reason: "separate_entry" | "named_decision" | null;
  command: DomainCommand | null; summary?: { title?: string; url?: string };
};
export type RunDecision = {
  run_id: string; goal: string; status: string; error_code: string | null; reading_token: string; created_at: string;
  /** What the run works on (D797); absent from an older server and for a personal run. */
  subject?: { kind: "proposal" | "project"; id: string; title: string } | null;
  scope: "category" | "personal"; category: { id: string; name: string } | null;
  product_id: string | null; proposal_id: string | null; project_id: string | null;
  questions: RunQuestion[]; question_sequence: number | null; needs_review: boolean;
  candidates: RunCandidate[]; more_candidates: boolean;
  /** D798, absent from an older server: this run's inbox state, which 忽略 writes. */
  inbox?: { revision: number; followed: boolean };
  /** Not acted on for `aged_days`: folded away and not counted. */
  aged?: boolean;
  /** A newer package on the same proposal leads; this one folds under that run. */
  superseded_by?: string | null;
};
/** A run the person set aside and that has not changed since. */
export type SetAsideRun = { run_id: string; goal: string; subject?: RunDecision["subject"]; created_at: string; category: { id: string; name: string } | null; reading_token: string; inbox: { revision: number; followed: boolean } };
export type RunDecisionsPage = {
  version: "personal-run-decisions/v1"; principal_id: string; as_of: string; runs: RunDecision[];
  listed_runs?: number; set_aside_runs?: SetAsideRun[]; set_aside_count?: number; aged_days?: number;
  total_runs: number; candidate_count: number; question_count: number; truncated: boolean; unavailable_runs: number;
  /** D426: where the next older page starts when this one is truncated. */
  next_before?: string | null;
};

const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const uuid = (value: unknown): value is string => typeof value === "string" && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value);
const timestamp = (value: unknown): value is string => typeof value === "string" && Number.isFinite(Date.parse(value));
const count = (value: unknown) => Number.isSafeInteger(value) && Number(value) >= 0;
function question(value: unknown): value is RunQuestion {
  return record(value) && typeof value.id === "string" && typeof value.question === "string" && !!value.question.trim()
    && typeof value.why === "string" && Array.isArray(value.options)
    && value.options.every(option => record(option) && typeof option.value === "string" && typeof option.label === "string")
    && typeof value.allow_free_text === "boolean";
}
function candidate(value: unknown, run: Record<string, unknown>): value is RunCandidate {
  if (!record(value) || !uuid(value.event_id) || !Number.isSafeInteger(value.sequence) || typeof value.package !== "boolean") return false;
  if (!(value.write_tier === null || ["T0", "T1", "T2"].includes(String(value.write_tier)))) return false;
  if (!value.package) return value.command === null;
  // A package item always carries its frozen command for this run and category.
  const command = value.command;
  const category = record(run.category) ? run.category.id : null;
  return record(command) && command.operation === value.operation && command.category_id === category
    && ["T0", "T1"].includes(String(value.write_tier)) && value.separate_reason === null && record(command.payload);
}
function run(value: unknown): value is RunDecision {
  if (!record(value) || !uuid(value.run_id) || typeof value.goal !== "string" || typeof value.status !== "string"
    || !timestamp(value.created_at) || !["category", "personal"].includes(String(value.scope))
    || !(value.category === null || record(value.category) && uuid(value.category.id) && typeof value.category.name === "string")
    || (value.scope === "category") !== (value.category !== null)
    || !Array.isArray(value.questions) || !value.questions.every(question)
    || !Array.isArray(value.candidates) || typeof value.needs_review !== "boolean" || typeof value.more_candidates !== "boolean") return false;
  const ids = value.candidates.map(item => record(item) ? item.event_id : null);
  return value.candidates.every(item => candidate(item, value)) && new Set(ids).size === ids.length;
}
/** A foreign, partial or malformed read never shows as "nothing to decide". */
export function parseRunDecisions(value: unknown, principalId: string): RunDecisionsPage {
  if (!record(value) || value.version !== "personal-run-decisions/v1" || value.principal_id !== principalId || !timestamp(value.as_of)
    || !Array.isArray(value.runs) || !value.runs.every(run) || !count(value.total_runs) || value.total_runs !== value.runs.length
    || !count(value.candidate_count) || !count(value.question_count) || typeof value.truncated !== "boolean" || !count(value.unavailable_runs)
    || new Set(value.runs.map(item => (item as RunDecision).run_id)).size !== value.runs.length) throw new Error("小Pai 运行的待决定事项未完整取得，不能显示为空。");
  const page = value as RunDecisionsPage;
  if (page.candidate_count !== page.runs.reduce((total, item) => total + item.candidates.length, 0)
    || page.question_count !== page.runs.reduce((total, item) => total + item.questions.length, 0)) throw new Error("小Pai 运行的待决定数量与明细不一致，请刷新。");
  return page;
}
export const runDecisionsPath = "v1/personal/run-decisions";
/** D426: the next older page of runs, read from the oldest run already shown. */
export const olderRunDecisionsPath = (before: string) => `${runDecisionsPath}?${new URLSearchParams({ before })}`;
export function parseOlderRunDecisions(value: unknown): { runs: RunDecision[]; nextBefore: string | null } {
  if (!record(value) || value.version !== "personal-run-decisions/v1" || !Array.isArray(value.runs) || !value.runs.every(run)
    || typeof value.truncated !== "boolean" || !(value.next_before === undefined || value.next_before === null || timestamp(value.next_before))
    || new Set(value.runs.map(item => (item as RunDecision).run_id)).size !== value.runs.length) throw new Error("更早的待决定运行未完整取得，请刷新。");
  return { runs: value.runs as RunDecision[], nextBefore: value.truncated ? (value.next_before as string | null | undefined) ?? null : null };
}
export const runTitle = (goal: string) => goalTitle(goal, "小Pai 运行");
/** What still asks for attention: not aged, and not an earlier package on the same proposal (D798). */
export const listedRun = (item: Pick<RunDecision, "aged" | "superseded_by">) => !item.aged && !item.superseded_by;
/**
 * 忽略 / 恢复 one run (D798): the same personal state the inbox's 归档 writes, so the two pages
 * agree. It names the run as it is now; when the run changes it counts as waiting again.
 * Nothing about the run or its candidates is written.
 */
export function setAsideBody(item: Pick<RunDecision, "run_id" | "reading_token" | "inbox">, archived: boolean, requestKey: string) {
  return { kind: "run", target_id: item.run_id, expected_revision: item.inbox?.revision ?? 0, observed_token: item.reading_token, mark_read: true, archived, followed: item.inbox?.followed ?? false, request_key: requestKey };
}
export const inboxStatesPath = "v1/personal/inbox/states";
/**
 * The card's title (D797): the proposal or project and how much waits there. Thirty runs
 * started from one prompt used to show thirty identical, cut-off prompts.
 */
export function decisionTitle(item: Pick<RunDecision, "goal" | "subject" | "candidates" | "questions">): string {
  const waiting = item.candidates.length + item.questions.length, title = item.subject?.title?.trim();
  return title && waiting ? `${title} · ${waiting} 项待确认` : runTitle(item.goal);
}

/** Deep link into 要我决定 with one candidate version preselected (B8). */
export function decideHref(runId: string, eventId?: string) {
  const query = new URLSearchParams({ area: "work", decide: runId });
  if (eventId) query.set("candidate", eventId);
  return `/?${query}`;
}
export function decideTarget(search: string): { runId: string; eventId: string | null } | null {
  const params = new URLSearchParams(search);
  const runId = params.get("decide"), eventId = params.get("candidate");
  return uuid(runId) ? { runId, eventId: uuid(eventId) ? eventId : null } : null;
}
/** Default: every package item; a deep link to one version selects only that version. */
export function initialSelection(item: RunDecision, eventId: string | null): string[] {
  const eligible = item.candidates.filter(entry => entry.package).map(entry => entry.event_id);
  return eventId ? eligible.filter(id => id === eventId) : eligible;
}

