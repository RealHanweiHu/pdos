import type { PlanForecast, Project, TaskForecast } from "@/lib/project-plan-view";

const DAY = 86_400_000;
export const validTime = (value: string | null | undefined): value is string => !!value && Number.isFinite(Date.parse(value));

export type PlanZoom = "week" | "month" | "quarter";
export const planZoomNames: Record<PlanZoom, string> = { week: "周", month: "月", quarter: "季度" };
/** Pixels per day and the shortest span each zoom shows, so a short plan still reads at quarter scale. */
const zoomScale: Record<PlanZoom, { perDay: number; minDays: number }> = { week: { perDay: 18, minDays: 28 }, month: { perDay: 6, minDays: 56 }, quarter: { perDay: 2, minDays: 180 } };
export const zoomMinDays = (zoom: PlanZoom) => zoomScale[zoom].minDays;

/** Width the timeline needs at this zoom: the dated span (always including today) plus the lane label column. */
export function timelineWidth(times: number[], zoom: PlanZoom, today = Date.now()) {
  const lo = Math.min(today, ...times), hi = Math.max(today, ...times);
  const days = Math.max(zoomScale[zoom].minDays, Math.ceil((hi - lo) / DAY)) + 14;
  return 200 + days * zoomScale[zoom].perDay;
}

/**
 * The date the next gate is held to: its earliest open commitment, else its approved baseline. Never a forecast —
 * a forecast is what the plan says, not what anyone agreed to.
 */
export function gateDue(governance?: Project["governance"]): { at: string; basis: "承诺" | "基线" } | null {
  const timeline = governance?.timeline;
  if (!timeline) return null;
  const promised = timeline.commitments.filter(item => !item.fulfilled && validTime(item.promised_at)).map(item => item.promised_at as string).sort((a, b) => Date.parse(a) - Date.parse(b));
  if (promised.length) return { at: promised[0], basis: "承诺" };
  const baseline = timeline.baseline?.latest_finish;
  return validTime(baseline) ? { at: baseline, basis: "基线" } : null;
}

/** Tasks that must land before the next gate (its own task and the current stage's tasks) yet are forecast to finish after it. */
export function lateTasks(value: PlanForecast, governance?: Project["governance"]): Map<string, { days: number; basis: "承诺" | "基线" }> {
  const due = gateDue(governance), late = new Map<string, { days: number; basis: "承诺" | "基线" }>();
  if (!due) return late;
  const gateTask = governance?.timeline?.task_key, stage = governance?.current_stage?.key;
  for (const task of value.tasks) {
    const bound = task.key === gateTask || (!!stage && !!task.stage_keys?.includes(stage));
    if (!bound || !validTime(task.latest_finish)) continue;
    const over = Date.parse(task.latest_finish) - Date.parse(due.at);
    if (over > 0) late.set(task.key, { days: Math.max(1, Math.ceil(over / DAY)), basis: due.basis });
  }
  return late;
}

/** A task whose range cannot be drawn honestly: missing estimates, open estimate conditions or no forecast finish. */
export const scheduleIncomplete = (task: TaskForecast) => task.unknown_reasons.length > 0 || task.duration_min_minutes === null || task.duration_max_minutes === null || !validTime(task.latest_finish);
