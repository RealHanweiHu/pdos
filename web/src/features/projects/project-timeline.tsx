"use client";

import type { PortfolioProject } from "@/lib/portfolio-reads";
import { projectForecast } from "@/features/projects/lib/project-presentation";
import styles from "./project-timeline.module.css";

/**
 * 项目 · 时间轴 (design C roadmap): one row per project, months across.
 * The current stage runs to its gate; the four gate dates stay separate marks —
 * 基线, 预测, 承诺, 实际 — and a missing one is said in words, never drawn as a guess.
 */

type Tone = "success" | "warning" | "danger" | "neutral";
type Mark = { kind: "baseline" | "forecast" | "commitment" | "actual"; day: string; label: string };
const markNames: Record<Mark["kind"], string> = { baseline: "基线", forecast: "预测", commitment: "承诺", actual: "实际" };

const dayOf = (value: string | null | undefined) => value ? value.slice(0, 10) : null;
const timeOf = (day: string) => new Date(`${day}T12:00:00`).getTime();
const short = (day: string) => `${Number(day.slice(5, 7))}-${Number(day.slice(8, 10))}`;
function localDay(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}
export function healthTone(state: string | undefined): Tone {
  return state === "normal" ? "success" : state === "blocked" ? "danger" : !state || state === "unknown" ? "neutral" : "warning";
}

/**
 * Everything the row can say about its gate, read the way the list column reads it:
 * 基线 is the baseline's late finish, 预测 the gate forecast (or the plan's, when no gate task is linked),
 * every recorded 承诺 on its own, and 实际.
 */
export function timelineOf(entry: PortfolioProject) {
  const g = entry.project.governance, t = g?.timeline, linked = !!t?.task_key;
  const marks: Mark[] = [];
  const gate = linked ? g?.next_gate_name ?? (g?.current_stage ? `${g.current_stage.name} 出口` : "门禁") : "项目完成";
  const baseline = dayOf(t?.baseline?.latest_finish), actual = dayOf(t?.actual);
  const range = projectForecast(entry), early = dayOf(range.earliest), late = dayOf(range.latest);
  if (baseline) marks.push({ kind: "baseline", day: baseline, label: `${gate} 基线 ${short(baseline)}` });
  if (early ?? late) marks.push({ kind: "forecast", day: (early ?? late)!, label: `${gate} 预测 ${early && late && early !== late ? `${short(early)} — ${short(late)}` : short((early ?? late)!)}` });
  for (const promise of t?.commitments ?? []) {
    const day = dayOf(promise.promised_at);
    if (day) marks.push({ kind: "commitment", day, label: `${gate} 承诺 ${short(day)}${promise.fulfilled ? "（已兑现）" : ""}` });
  }
  if (actual) marks.push({ kind: "actual", day: actual, label: `${gate} 实际 ${short(actual)}` });
  const start = dayOf(t?.forecast?.earliest_start ?? t?.baseline?.earliest_start);
  // The current-stage bar needs a gate milestone; a plan-only forecast is the whole project's end, not this stage's.
  const stageEnd = linked ? early ?? baseline : null;
  const planEnd = dayOf(entry.project.plan?.forecast.latest_finish ?? entry.project.plan?.forecast.earliest_finish);
  const later = (g?.stages ?? []).filter(stage => stage.status === "upcoming").map(stage => stage.name);
  const missing = entry.project.plan_state === "not_created" && !marks.length ? "还没有采用计划"
    : !g ? "治理信息暂不可读"
    : g.completed && !marks.length ? "全部阶段已完成"
    : !marks.length ? `${g.current_stage?.name ?? "当前阶段"}出口日期未定` : "";
  return { gate, marks, start, stageEnd, planEnd, later, missing, spread: early && late && early < late ? [early, late] as const : null, stage: g?.current_stage?.name ?? (g?.completed ? "阶段已完成" : null), health: g?.health };
}

/** First of this month through the end of the month holding the latest date, 4 to 12 months wide. */
export function windowOf(rows: ReturnType<typeof timelineOf>[], now: Date) {
  const first = new Date(now.getFullYear(), now.getMonth(), 1, 12);
  const latest = Math.max(now.getTime(), ...rows.flatMap(row => [row.stageEnd, row.planEnd, row.spread?.[1], ...row.marks.map(mark => mark.day)]).filter((day): day is string => !!day).map(timeOf));
  const last = new Date(latest);
  const span = Math.min(12, Math.max(4, (last.getFullYear() - first.getFullYear()) * 12 + last.getMonth() - first.getMonth() + 1));
  const months = Array.from({ length: span }, (_, index) => new Date(first.getFullYear(), first.getMonth() + index, 1, 12));
  const end = new Date(first.getFullYear(), first.getMonth() + span, 1, 12).getTime();
  return { months, start: first.getTime(), end };
}

export function ProjectTimeline({ entries, now = new Date(), onOpen, onOpenPlan }: {
  entries: PortfolioProject[];
  now?: Date;
  onOpen?: (entry: PortfolioProject) => void;
  /** The dates come from the plan, so the track opens it. */
  onOpenPlan?: (entry: PortfolioProject) => void;
}) {
  const rows = entries.map(entry => ({ entry, line: timelineOf(entry) }));
  const range = windowOf(rows.map(row => row.line), now);
  const at = (day: string) => ((timeOf(day) - range.start) / (range.end - range.start)) * 100;
  const inside = (day: string) => timeOf(day) >= range.start && timeOf(day) < range.end;
  const clamp = (value: number) => Math.min(100, Math.max(0, value));
  const today = localDay(now), todayAt = at(today);

  return <section className={styles.timeline} aria-label="项目时间轴">
    <div className={styles.head}>
      <span className={styles.name}>项目</span>
      <div className={styles.months} style={{ gridTemplateColumns: `repeat(${range.months.length}, minmax(0, 1fr))` }}>
        {range.months.map((month, index) => <span key={month.getTime()}>{month.getMonth() === 0 || (index === 0 && month.getFullYear() !== now.getFullYear()) ? `${month.getFullYear()} 年 ` : ""}{month.getMonth() + 1} 月</span>)}
      </div>
    </div>
    <ul className={styles.rows}>
      {rows.map(({ entry, line }) => {
        const dates = line.marks.map(mark => mark.label).join("，");
        const begin = clamp(at(line.start ?? today));
        const stageEnd = line.stageEnd ? clamp(at(line.stageEnd)) : null;
        const planEnd = line.planEnd && line.stageEnd && line.planEnd > line.stageEnd ? clamp(at(line.planEnd)) : null;
        const label = <>
          <span className={styles.dot} data-tone={healthTone(line.health?.state)} aria-hidden="true" />
          <span className={styles.nameText}>
            <span>{entry.project.name}</span>
            <span title={line.health ? `${line.health.label}${line.health.reason ? `：${line.health.reason}` : ""}` : undefined}>{[line.stage ?? "阶段未设定", line.health?.state !== "normal" && line.health?.reason ? line.health.reason : line.health?.label].filter(Boolean).join(" · ")}</span>
          </span>
        </>;
        return <li key={entry.project.id} className={styles.row}>
          {onOpen
            ? <button type="button" className={styles.name} onClick={() => onOpen(entry)} aria-label={`${entry.project.name}${dates ? `：${dates}` : line.missing ? `：${line.missing}` : ""}`}>{label}</button>
            : <div className={styles.name}>{label}</div>}
          {(() => { const track = <>
            {todayAt >= 0 && todayAt <= 100 && <span className={styles.today} style={{ left: `${todayAt}%` }} />}
            {stageEnd !== null && stageEnd > begin && <span className={styles.bar} data-kind="current" style={{ left: `${begin}%`, width: `${stageEnd - begin}%` }}>{line.stage}</span>}
            {planEnd !== null && stageEnd !== null && planEnd > stageEnd && <span className={styles.bar} data-kind="later" style={{ left: `${stageEnd}%`, width: `${planEnd - stageEnd}%` }}>{line.later.join(" → ") || "后续计划"}</span>}
            {line.spread && <span className={styles.spread} style={{ left: `${clamp(at(line.spread[0]))}%`, width: `${clamp(at(line.spread[1])) - clamp(at(line.spread[0]))}%` }} />}
            {line.marks.filter(mark => inside(mark.day)).map(mark => <span key={mark.kind + mark.day} className={styles.mark} data-kind={mark.kind} title={mark.label} style={{ left: `${at(mark.day)}%` }} />)}
            {line.missing && (onOpenPlan && !line.marks.length ? <button type="button" className={styles.missing} data-action onClick={() => onOpenPlan(entry)}>{line.missing}<span>打开计划</span></button> : <span className={styles.missing}>{line.missing}</span>)}
            {!line.missing && line.marks.some(mark => !inside(mark.day)) && <span className={styles.outside}>{line.marks.filter(mark => !inside(mark.day)).map(mark => `${markNames[mark.kind]} ${short(mark.day)}`).join(" · ")}</span>}
          </>;
          return onOpenPlan && line.marks.length
            ? <button type="button" className={styles.track} aria-label={`查看「${entry.project.name}」的计划：${dates}`} onClick={() => onOpenPlan(entry)}>{track}</button>
            : <div className={styles.track} aria-hidden={!line.missing || undefined}>{track}</div>; })()}
        </li>;
      })}
    </ul>
    <p className={styles.legend}>
      <span><i className={styles.mark} data-kind="commitment" />承诺</span>
      <span><i className={styles.mark} data-kind="forecast" />预测</span>
      <span><i className={styles.mark} data-kind="baseline" />基线</span>
      <span><i className={styles.mark} data-kind="actual" />实际</span>
      <span><i className={styles.todayKey} />今天 {short(today)}</span>
      <span>浅色是后续阶段的计划</span>
    </p>
  </section>;
}
