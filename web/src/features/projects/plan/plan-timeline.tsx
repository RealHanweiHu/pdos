"use client";

import type { CSSProperties } from "react";
import { Swimlanes, type Lane, type LaneItem } from "@/components/ui/viz";
import { disciplineNames, planTaskStage, type PlanForecast, type Project } from "@/lib/project-plan-view";
import { lateTasks, scheduleIncomplete, timelineWidth, validTime as valid, zoomMinDays, type PlanZoom } from "./plan-schedule";
import styles from "../project-plan-compact.module.css";

/**
 * Plan tasks as a Gantt: one lane per stage (else per role, else per work type), each bar running from the
 * forecast earliest start to the latest finish. The gate's four times sit in their own lane as separate marks.
 * Tasks forecast past the gate's commitment (or baseline) are drawn in the warning tone.
 */
export function PlanTimeline({ value, governance, zoom = "month" }: { value: PlanForecast; governance?: Project["governance"]; zoom?: PlanZoom }) {
  const stageNames = new Map((governance?.stages ?? []).map(stage => [stage.key, stage.name]));
  const byStage = value.tasks.some(task => task.stage_keys?.length), byRole = !byStage && value.tasks.some(task => task.role);
  const groupOf = (task: PlanForecast["tasks"][number]) => byStage ? (planTaskStage(task) ? stageNames.get(planTaskStage(task)) ?? "其他阶段" : "未分阶段")
    : byRole ? task.role || "未指定角色" : disciplineNames[task.discipline];
  const order = byStage ? [...(governance?.stages ?? []).map(stage => stage.name), "其他阶段", "未分阶段"] : [];
  const late = lateTasks(value, governance), gateTask = governance?.timeline?.task_key;
  const groups = new Map<string, LaneItem[]>();
  for (const label of order) groups.set(label, []);
  for (const task of value.tasks) {
    const start = valid(task.earliest_start) ? task.earliest_start : null, end = valid(task.latest_finish) ? task.latest_finish : null;
    const ordered = !start || !end || Date.parse(start) <= Date.parse(end);
    const overdue = late.get(task.key), incomplete = scheduleIncomplete(task);
    const item: LaneItem = { id: task.key, title: task.title, start: ordered ? start : null, end: ordered ? end : null,
      tone: overdue ? "warning" : task.key === gateTask ? "primary" : incomplete ? "neutral" : "info",
      meta: [task.key === gateTask ? "门禁任务" : "", overdue ? `晚于门禁${overdue.basis} ${overdue.days} 天` : "", incomplete ? "排期信息不全" : ""].filter(Boolean).join(" · ") || undefined };
    const label = groupOf(task);
    groups.set(label, [...(groups.get(label) ?? []), item]);
  }
  const lanes: Lane[] = [...groups].filter(([, items]) => items.length).map(([label, items]) => ({ id: label, label, items }));
  const timeline = governance?.timeline, gate: LaneItem[] = [];
  if (timeline) {
    if (valid(timeline.baseline?.latest_finish)) gate.push({ id: "baseline", title: "基线", start: timeline.baseline.latest_finish, tone: "neutral", meta: "批准基线" });
    if (valid(timeline.forecast?.latest_finish)) gate.push({ id: "forecast", title: "预测", start: timeline.forecast.latest_finish, tone: "info", meta: "门禁预测完成" });
    timeline.commitments.forEach((commitment, index) => { if (valid(commitment.promised_at)) gate.push({ id: `commitment-${index}`, title: "承诺", start: commitment.promised_at, tone: "primary", meta: commitment.fulfilled ? "已履行" : "责任人的承诺" }); });
    if (valid(timeline.actual)) gate.push({ id: "actual", title: "实际", start: timeline.actual, tone: "success", meta: "实际完成" });
  }
  if (gate.length) lanes.unshift({ id: "gate", label: governance?.next_gate_name ? `门禁 · ${governance.next_gate_name}` : "门禁", sub: "基线 / 预测 / 承诺 / 实际", items: gate });
  const times = lanes.flatMap(lane => lane.items.flatMap(item => [item.start, item.end])).filter(valid).map(text => Date.parse(text));
  if (!times.length) return <p className="subtle" role="status">还没有带日期的计划任务。</p>;
  // The shared Swimlanes fits its track to the container; the zoom sets how wide that container is and this wrapper scrolls it.
  return <div className={styles.timelineScroll}><div className={styles.timelineCanvas} style={{ "--plan-width": `${timelineWidth(times, zoom)}px` } as CSSProperties}>
    <Swimlanes label="计划时间线" laneHeading={byStage ? "阶段" : byRole ? "角色" : "工作类型"} lanes={lanes} minDays={zoomMinDays(zoom)} tickUnit={zoom === "week" ? "week" : zoom === "quarter" ? "quarter" : "month"}/>
  </div></div>;
}
