"use client";

import { useState } from "react";
import { disciplineNames, forecastWarningNames, type PlanForecast, type Project } from "@/lib/project-plan-view";
import { GateMilestones } from "./gate-milestones";
import { PlanTimeline } from "./plan-timeline";
import { lateTasks, planZoomNames, scheduleIncomplete, type PlanZoom } from "./plan-schedule";
import styles from "../project-plan-compact.module.css";

/** The adopted plan: a Gantt by default (list on demand), schedule exceptions above it and the gate's four times below. */
export function PlanBoard({ value, governance }: { value: PlanForecast; governance?: Project["governance"] }) {
  const [layout, setLayout] = useState<"list" | "timeline">("timeline");
  const [zoom, setZoom] = useState<PlanZoom>("month");
  const zone = value.calendar_ref?.timezone;
  const date = (text: string | null) => { if (!text) return "未知"; try { return new Date(text).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric", timeZone: zone }); } catch { return new Date(text).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" }); } };
  const late = lateTasks(value, governance);
  const incomplete = value.tasks.filter(scheduleIncomplete).length;
  return <div className={styles.page}>
    <div className={styles.toolbar}>
      <div className={styles.viewSwitch} role="group" aria-label="计划任务显示方式">
        <button type="button" aria-pressed={layout === "timeline"} onClick={() => setLayout("timeline")}>时间线</button>
        <button type="button" aria-pressed={layout === "list"} onClick={() => setLayout("list")}>列表</button>
      </div>
      {layout === "timeline" && <div className={styles.viewSwitch} role="group" aria-label="时间线缩放">
        {(Object.keys(planZoomNames) as PlanZoom[]).map(key => <button key={key} type="button" aria-pressed={zoom === key} onClick={() => setZoom(key)}>{planZoomNames[key]}</button>)}
      </div>}
      <div className={styles.flags}>
        {late.size > 0 && <span className={styles.flag} data-tone="warning">{late.size} 项晚于门禁</span>}
        {incomplete > 0 && <span className={styles.flag}>排期信息不全 {incomplete} 项</span>}
      </div>
    </div>
    {layout === "timeline" ? <PlanTimeline value={value} governance={governance} zoom={zoom}/> : <div className={styles.scroll}><table><thead><tr><th>计划任务</th><th>工作包</th><th>预测开始</th><th>预测完成</th><th>前置任务</th></tr></thead><tbody>{value.tasks.map(task => {
      const overdue = late.get(task.key);
      return <tr key={task.key}><td>{task.title}{scheduleIncomplete(task) && <small>排期信息不全</small>}</td><td>{disciplineNames[task.discipline]}</td><td>{date(task.earliest_start)}</td><td>{date(task.earliest_finish)} — {date(task.latest_finish)}{overdue && <small className={styles.late}>晚于门禁{overdue.basis} {overdue.days} 天</small>}</td><td>{task.depends_on.length ? task.depends_on.map(key => value.tasks.find(row => row.key === key)?.title ?? "前置任务").join("、") : "—"}</td></tr>;
    })}</tbody></table></div>}
    <GateMilestones governance={governance} timezone={zone}/>
    <details className={styles.basis}><summary>预测怎么算的</summary><p>按 {zone ?? "项目"} 工作日历和任务估时推算，区间上界取最长估时。预测不代替门禁、批准基线、承诺或实际完成。</p>{value.warnings.map(warning => <p key={warning}>{forecastWarningNames[warning] ?? "预测条件待核对"}</p>)}</details>
  </div>;
}
