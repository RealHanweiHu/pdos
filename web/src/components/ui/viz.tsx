"use client";

import { useMemo, useState, type ReactNode } from "react";
import { CaretLeft, CaretRight } from "@phosphor-icons/react";
import s from "./viz.module.css";

/**
 * Shared, dependency-free visualizations: a month calendar, a swimlane timeline and a stacked bar.
 * They only draw dates the caller already has; items without a date are counted, never placed at a guessed day.
 */
export type VizTone = "neutral" | "success" | "warning" | "danger" | "primary" | "info";

const DAY = 86_400_000;
const pad = (n: number) => String(n).padStart(2, "0");
/** Local calendar day for an ISO instant or a plain YYYY-MM-DD. */
export function dayKey(value: string | Date): string | null {
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())}`;
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const time = Date.parse(value);
  return Number.isFinite(time) ? dayKey(new Date(time)) : null;
}
const fromKey = (key: string) => { const [y, m, d] = key.split("-").map(Number); return new Date(y, m - 1, d); };
const todayKey = () => dayKey(new Date())!;

/* ---------------------------------------------------------------- Calendar */

export type CalendarEvent = { id: string; date: string | null; title: string; tone?: VizTone; meta?: string; onOpen?: () => void };

const weekdays = ["一", "二", "三", "四", "五", "六", "日"];

export function MonthCalendar({ events, label = "日历", initialMonth, maxPerDay = 3 }: { events: CalendarEvent[]; label?: string; initialMonth?: string; maxPerDay?: number }) {
  const dated = useMemo(() => {
    const map = new Map<string, CalendarEvent[]>();
    for (const event of events) { const key = event.date && dayKey(event.date); if (!key) continue; map.set(key, [...(map.get(key) ?? []), event]); }
    return map;
  }, [events]);
  const undated = events.filter(event => !event.date || !dayKey(event.date)).length;
  const firstDated = [...dated.keys()].sort().find(key => key >= todayKey()) ?? [...dated.keys()].sort().at(-1);
  const start = initialMonth ?? (firstDated ?? todayKey()).slice(0, 7);
  const [month, setMonth] = useState(start);
  const [open, setOpen] = useState<string | null>(null);
  const [year, mon] = month.split("-").map(Number);
  const first = new Date(year, mon - 1, 1);
  const lead = (first.getDay() + 6) % 7;
  const days = new Date(year, mon, 0).getDate();
  const cells = Array.from({ length: Math.ceil((lead + days) / 7) * 7 }, (_, index) => {
    const date = new Date(year, mon - 1, index - lead + 1);
    return { key: dayKey(date)!, day: date.getDate(), inMonth: date.getMonth() === mon - 1 };
  });
  const shift = (delta: number) => { const next = new Date(year, mon - 1 + delta, 1); setMonth(`${next.getFullYear()}-${pad(next.getMonth() + 1)}`); setOpen(null); };
  const today = todayKey();
  const monthEvents = cells.filter(cell => cell.inMonth && dated.has(cell.key));
  const Chip = ({ event }: { event: CalendarEvent }) => {
    const body = <><i className={s.dot} data-tone={event.tone ?? "neutral"} aria-hidden="true"/><span>{event.title}</span></>;
    return event.onOpen ? <button type="button" className={s.chip} title={event.meta ? `${event.title} · ${event.meta}` : event.title} onClick={event.onOpen}>{body}</button> : <span className={s.chip} title={event.title}>{body}</span>;
  };
  return <section className={s.calendar} aria-label={label}>
    <header className={s.calHead}>
      <h3>{year}年{mon}月</h3>
      <div className={s.calNav}>
        <button type="button" onClick={() => shift(-1)} aria-label="上个月"><CaretLeft size={14}/></button>
        <button type="button" onClick={() => { setMonth(today.slice(0, 7)); setOpen(null); }}>今天</button>
        <button type="button" onClick={() => shift(1)} aria-label="下个月"><CaretRight size={14}/></button>
      </div>
      {undated > 0 && <span className={s.calNote}>另有 {undated} 项没有日期</span>}
    </header>
    <div className={s.grid} role="grid" aria-label={`${year}年${mon}月`}>
      {weekdays.map(day => <div key={day} className={s.weekday} role="columnheader">{day}</div>)}
      {cells.map(cell => { const list = dated.get(cell.key) ?? []; const shown = open === cell.key ? list : list.slice(0, maxPerDay); return <div key={cell.key} role="gridcell" className={s.cell} data-out={!cell.inMonth || undefined} data-today={cell.key === today || undefined} data-weekend={[5, 6].includes((fromKey(cell.key).getDay() + 6) % 7) || undefined}>
        <span className={s.dayNum}>{cell.day}</span>
        {shown.map(event => <Chip key={event.id} event={event}/>)}
        {list.length > shown.length && <button type="button" className={s.more} onClick={() => setOpen(cell.key)}>还有 {list.length - shown.length} 项</button>}
      </div>; })}
    </div>
    <ol className={s.agenda} aria-label={`${year}年${mon}月日程`}>
      {monthEvents.length === 0 && <li className={s.agendaEmpty}>这个月没有安排。</li>}
      {monthEvents.map(cell => <li key={cell.key}><span className={s.agendaDay} data-today={cell.key === today || undefined}>{mon}月{cell.day}日 · 周{weekdays[(fromKey(cell.key).getDay() + 6) % 7]}</span>{dated.get(cell.key)!.map(event => <Chip key={event.id} event={event}/>)}</li>)}
    </ol>
  </section>;
}

/* --------------------------------------------------------------- Swimlanes */

/** `pending`: not started yet, drawn as an outline. `critical`: on the critical path, marked on its leading edge. */
export type LaneItem = { id: string; title: string; start?: string | null; end?: string | null; tone?: VizTone; meta?: string; onOpen?: () => void; pending?: boolean; critical?: boolean };
export type LaneLegend = { key: string; label: string; tone?: VizTone; pending?: boolean; critical?: boolean };
export type Lane = { id: string; label: string; sub?: string; onOpen?: () => void; items: LaneItem[] };

type Placed = LaneItem & { from: number; to: number; point: boolean; row: number };

export function Swimlanes({ lanes, label = "泳道", minDays = 28, laneHeading = "", tickUnit, legend }: { lanes: Lane[]; label?: string; minDays?: number; laneHeading?: string; /** Force the axis unit; by default weeks up to 16 weeks, then months. */ tickUnit?: "week" | "month" | "quarter"; /** What the bar styles mean, shown under the lanes. */ legend?: LaneLegend[] }) {
  const today = fromKey(todayKey()).getTime();
  const time = (value?: string | null) => { const key = value ? dayKey(value) : null; return key ? fromKey(key).getTime() : null; };
  const all = lanes.flatMap(lane => lane.items.flatMap(item => [time(item.start), time(item.end)])).filter((value): value is number => value !== null);
  let lo = Math.min(today, ...all), hi = Math.max(today, ...all);
  lo -= ((new Date(lo).getDay() + 6) % 7) * DAY; // start on Monday
  if (hi - lo < minDays * DAY) hi = lo + minDays * DAY;
  hi += 7 * DAY;
  const span = hi - lo;
  const pct = (value: number) => ((value - lo) / span) * 100;
  const weeks = Math.ceil(span / (7 * DAY));
  const unit = tickUnit ?? (weeks > 16 ? "month" : "week");
  const ticks: { at: number; label: string }[] = [];
  if (unit === "quarter") { const d = new Date(lo); d.setDate(1); d.setMonth(Math.floor(d.getMonth() / 3) * 3 + 3); for (; d.getTime() < hi; d.setMonth(d.getMonth() + 3)) ticks.push({ at: d.getTime(), label: `${d.getFullYear()} Q${Math.floor(d.getMonth() / 3) + 1}` }); }
  else if (unit === "month") { const d = new Date(lo); d.setDate(1); d.setMonth(d.getMonth() + 1); for (; d.getTime() < hi; d.setMonth(d.getMonth() + 1)) ticks.push({ at: d.getTime(), label: `${d.getMonth() + 1}月` }); }
  else for (let at = lo; at < hi; at += 7 * DAY) { const d = new Date(at); ticks.push({ at, label: `${d.getMonth() + 1}/${d.getDate()}` }); }
  const placed = lanes.map(lane => {
    const rows: number[] = [];
    const items: Placed[] = [];
    let undated = 0;
    for (const item of [...lane.items].sort((a, b) => (time(a.start ?? a.end) ?? 0) - (time(b.start ?? b.end) ?? 0))) {
      const a = time(item.start), b = time(item.end);
      if (a === null && b === null) { undated++; continue; }
      const from = pct(a ?? b!), to = b !== null && a !== null ? pct(b + DAY) : from;
      const point = a === null || b === null || a === b;
      const width = point ? 0 : to - from;
      // Greedy packing so overlapping bars get their own row instead of covering each other.
      const need = from + Math.max(width, 14);
      let row = rows.findIndex(end => end <= from);
      if (row === -1) { row = rows.length; rows.push(need); } else rows[row] = need;
      items.push({ ...item, from, to: point ? from : to, point, row });
    }
    return { lane, items, rows: Math.max(rows.length, 1), undated };
  });
  return <section className={s.lanes} aria-label={label}>
    <div className={s.laneScroll}>
      <div className={s.laneTable}>
        <div className={s.axis}>
          <div className={s.laneLabelHead}>{laneHeading}</div>
          <div className={s.track}>
            {ticks.map(tick => <span key={tick.at} className={s.tick} style={{ left: `${pct(tick.at)}%` }}>{tick.label}</span>)}
          </div>
        </div>
        {placed.map(({ lane, items, rows, undated }) => <div key={lane.id} className={s.lane}>
          <div className={s.laneLabel}>
            {lane.onOpen ? <button type="button" onClick={lane.onOpen}>{lane.label}</button> : <strong>{lane.label}</strong>}
            {(lane.sub || undated > 0) && <small>{[lane.sub, undated > 0 ? `${undated} 项无日期` : ""].filter(Boolean).join(" · ")}</small>}
          </div>
          <div className={s.track} style={{ height: rows * 30 + 12 }}>
            {ticks.map(tick => <i key={tick.at} className={s.gridLine} style={{ left: `${pct(tick.at)}%` }} aria-hidden="true"/>)}
            <i className={s.todayLine} style={{ left: `${pct(today)}%` }} aria-hidden="true"/>
            {items.map(item => {
              const style = { left: `${item.from}%`, top: item.row * 30 + 6, ...(item.point ? {} : { width: `${Math.max(item.to - item.from, 0.8)}%` }) };
              const content = <>{item.point && <i className={s.diamond} aria-hidden="true"/>}<span>{item.title}</span></>;
              const title = [item.title, item.meta].filter(Boolean).join(" · ");
              return item.onOpen
                ? <button type="button" key={item.id} className={item.point ? s.marker : s.bar} data-tone={item.tone ?? "neutral"} data-pending={item.pending || undefined} data-critical={item.critical || undefined} style={style} title={title} onClick={item.onOpen}>{content}</button>
                : <span key={item.id} className={item.point ? s.marker : s.bar} data-tone={item.tone ?? "neutral"} data-pending={item.pending || undefined} data-critical={item.critical || undefined} style={style} title={title}>{content}</span>;
            })}
          </div>
        </div>)}
      </div>
    </div>
    {legend && legend.length > 0 && <p className={`${s.legend} ${s.laneLegend}`}>{legend.map(entry => <span key={entry.key}><i className={s.laneSwatch} data-tone={entry.tone ?? "neutral"} data-pending={entry.pending || undefined} data-critical={entry.critical || undefined} aria-hidden="true"/>{entry.label}</span>)}</p>}
  </section>;
}

/* ------------------------------------------------------------ LimitMeter */

/** Used and held against a limit: a solid part, a hatched part, and the rest of the track. */
export function LimitMeter({ label, used, held, limit, text }: { label: string; used: number; held: number; limit: number; text: ReactNode }) {
  const share = (value: number) => `${Math.min(100, limit > 0 ? (value / limit) * 100 : 0)}%`;
  const over = limit > 0 && used + held >= limit;
  return <div className={s.meterRow}>
    <span className={s.meterLabel}>{label}</span>
    <span className={s.meterTrack} role="img" aria-label={`${label}：${typeof text === "string" ? text : ""}`} data-full={over || undefined}>
      <i className={s.meterUsed} style={{ width: share(used) }}/>
      <i className={s.meterHeld} style={{ left: share(used), width: share(held) }}/>
    </span>
    <span className={s.meterText}>{text}</span>
  </div>;
}

/* ------------------------------------------------------------- DailyBars */

/** One bar per day, scaled to the busiest day; a day with nothing keeps a thin baseline mark. */
export function DailyBars({ days, label, format }: { days: { date: string; value: number; note?: string }[]; label: string; format: (value: number) => string }) {
  const max = Math.max(...days.map(day => day.value), 0);
  const md = (value: string) => { const [, m, d] = value.split("-"); return `${Number(m)}/${Number(d)}`; };
  const total = days.reduce((sum, day) => sum + day.value, 0);
  return <figure className={s.daily} aria-label={label}>
    <div className={s.dailyBars} role="img" aria-label={`${label}：共 ${format(total)}，单日最高 ${format(max)}`}>
      {days.map(day => <span key={day.date} className={s.dailyBar} data-zero={day.value === 0 || undefined} title={`${md(day.date)} · ${format(day.value)}${day.note ? ` · ${day.note}` : ""}`}><i style={{ height: max > 0 ? `${(day.value / max) * 100}%` : 0 }}/></span>)}
    </div>
    {days.length > 0 && <figcaption className={s.dailyAxis}><span>{md(days[0].date)}</span><span>{md(days[days.length - 1].date)}</span></figcaption>}
  </figure>;
}

/* ---------------------------------------------------------- PlanActualLine */

/** Cumulative planned (dashed) against done (solid) over time; done stops at now. One y-axis: counts. */
export function PlanActualLine({ points, total, label }: { points: { at: string; planned: number; done: number | null; now?: boolean }[]; total: number; label: string }) {
  const times = points.map(point => fromKey(dayKey(point.at) ?? point.at).getTime());
  const lo = times[0], hi = times[times.length - 1], top = Math.max(total, 1);
  const x = (index: number) => hi > lo ? ((times[index] - lo) / (hi - lo)) * 100 : 0;
  const y = (value: number) => 100 - (value / top) * 100;
  const path = (values: (number | null)[]) => values.map((value, index) => value === null ? "" : `${index && values[index - 1] !== null ? "L" : "M"}${x(index).toFixed(2)} ${y(value).toFixed(2)}`).join(" ");
  const lastDone = points.reduce((found, point, index) => point.done !== null ? index : found, -1);
  const md = (value: string) => { const [, m, d] = (dayKey(value) ?? value).split("-"); return `${Number(m)}/${Number(d)}`; };
  const ticks = [...new Set([0, Math.floor((points.length - 1) / 2), points.length - 1])];
  return <figure className={s.planLine} aria-label={label}>
    <div className={s.planYAxis} aria-hidden="true"><span>{total}</span><span>0</span></div>
    <div className={s.planPlot} role="img" aria-label={`${label}：共 ${total} 项，${lastDone >= 0 ? `到 ${md(points[lastDone].at)} 完成 ${points[lastDone].done} 项，按计划应完成 ${points[lastDone].planned} 项` : "还没有完成的任务"}`}>
      <i className={s.planGrid} style={{ top: 0 }} aria-hidden="true"/><i className={s.planGrid} style={{ top: "50%" }} aria-hidden="true"/>
      {lastDone >= 0 && <i className={s.planNow} style={{ left: `${x(lastDone)}%` }} aria-hidden="true"/>}
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <path className={s.planPlanned} d={path(points.map(point => point.planned))} vectorEffect="non-scaling-stroke"/>
        <path className={s.planDone} d={path(points.map(point => point.done))} vectorEffect="non-scaling-stroke"/>
      </svg>
      {lastDone >= 0 && <i className={s.planDot} style={{ left: `${x(lastDone)}%`, top: `${y(points[lastDone].done!)}%` }} aria-hidden="true"/>}
      <div className={s.planHits}>{points.map((point, index) => <span key={point.at + index} style={{ left: `${index === 0 ? 0 : (x(index - 1) + x(index)) / 2}%`, width: `${((index === points.length - 1 ? 100 : (x(index) + x(index + 1)) / 2) - (index === 0 ? 0 : (x(index - 1) + x(index)) / 2))}%` }} title={`${md(point.at)}${point.now ? "（今天）" : ""} · 计划 ${point.planned} 项${point.done !== null ? ` · 完成 ${point.done} 项` : ""}`}/>)}</div>
    </div>
    <span aria-hidden="true"/>
    <div className={s.planXAxis} aria-hidden="true">{ticks.map(index => <span key={index} style={{ left: `${x(index)}%` }}>{md(points[index].at)}</span>)}</div>
    <figcaption className={s.legend}><span><i className={s.planKeyPlanned} aria-hidden="true"/>按计划应完成</span><span><i className={s.planKeyDone} aria-hidden="true"/>实际完成</span></figcaption>
  </figure>;
}

/* ------------------------------------------------------------- StackedBar */

export function StackedBar({ segments, label, caption }: { segments: { key: string; label: string; value: number; tone: VizTone }[]; label: string; caption?: ReactNode }) {
  const total = segments.reduce((sum, item) => sum + item.value, 0);
  return <figure className={s.stacked} aria-label={label}>
    <div className={s.stackTrack} role="img" aria-label={`${label}：${segments.map(item => `${item.label} ${item.value}`).join("，")}`}>
      {total > 0 && segments.filter(item => item.value > 0).map(item => <i key={item.key} data-tone={item.tone} style={{ flexGrow: item.value }}/>)}
    </div>
    <figcaption className={s.legend}>
      {segments.map(item => <span key={item.key}><i className={s.dot} data-tone={item.tone} aria-hidden="true"/>{item.label}<b>{item.value}</b></span>)}
      {caption}
    </figcaption>
  </figure>;
}

/* ------------------------------------------------------------------ Donut */

/** A ring split by value; the caller supplies the legend (usually as filter buttons). */
export function Donut({ segments, label, center, size = 112 }: { segments: { key: string; value: number; tone: VizTone }[]; label: string; center?: ReactNode; size?: number }) {
  const total = segments.reduce((sum, item) => sum + item.value, 0);
  let offset = 25; // start at 12 o'clock
  return <figure className={s.donut} style={{ width: size, height: size }} aria-label={label}>
    <svg viewBox="0 0 42 42" role="img" aria-label={`${label}：${segments.map(item => `${item.key} ${item.value}`).join("，")}`}>
      <circle cx="21" cy="21" r="15.915" className={s.donutTrack}/>
      {total > 0 && segments.filter(item => item.value > 0).map(item => {
        const share = (item.value / total) * 100, gap = segments.filter(x => x.value > 0).length > 1 ? 1.2 : 0;
        const el = <circle key={item.key} cx="21" cy="21" r="15.915" className={s.donutArc} data-tone={item.tone} strokeDasharray={`${Math.max(share - gap, 0.5)} ${100 - Math.max(share - gap, 0.5)}`} strokeDashoffset={offset}/>;
        offset -= share;
        return el;
      })}
    </svg>
    {center && <figcaption className={s.donutCenter}>{center}</figcaption>}
  </figure>;
}

/* ---------------------------------------------------------------- BarList */

/** Horizontal bars with a label and a count; bars scale to the largest value (no percentages shown). */
export function BarList({ items, label, empty = "暂无数据" }: { items: { key: string; label: string; value: number; display?: string; tone?: VizTone; title?: string; onClick?: () => void }[]; label: string; empty?: string }) {
  const max = Math.max(1, ...items.map(item => item.value));
  if (!items.length) return <p className={s.barEmpty}>{empty}</p>;
  return <ul className={s.barList} aria-label={label}>
    {items.map(item => {
      const body = <><span className={s.barLabel}>{item.label}</span><span className={s.barTrack}><i data-tone={item.tone ?? "primary"} style={{ transform: `scaleX(${item.value / max})` }}/></span><b>{item.display ?? item.value}</b></>;
      return <li key={item.key} title={item.title ?? `${item.label} ${item.value}`}>{item.onClick ? <button type="button" onClick={item.onClick}>{body}</button> : <div>{body}</div>}</li>;
    })}
  </ul>;
}

/* -------------------------------------------------------------- DotPlot */

export type DotPoint = { key: string; label: string; value?: number; lower?: number; upper?: number; tone: VizTone; title: string; mark?: "target" };
const plotNumber = (value: number) => value.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
function niceTicks(min: number, max: number, count = 4) {
  const span = max - min, raw = span / count, power = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map(x => x * power).find(x => x >= raw) ?? raw;
  const start = Math.floor(min / step) * step, end = Math.ceil(max / step) * step, ticks: number[] = [];
  for (let at = start; at <= end + step / 2; at += step) ticks.push(Number(at.toPrecision(12)));
  return ticks;
}

/**
 * One row per item on a shared value axis: a dot for a single value, a bar for a range.
 * Only numbers the caller passes are drawn; unknown values are left out and counted by the caller.
 */
export function DotPlot({ points, label, unit }: { points: DotPoint[]; label: string; unit?: string | null }) {
  const values = points.flatMap(point => [point.value, point.lower, point.upper]).filter((value): value is number => typeof value === "number" && Number.isFinite(value));
  if (!values.length) return <p className={s.barEmpty}>没有可画的数值</p>;
  let min = Math.min(...values), max = Math.max(...values);
  if (min === max) { const pad = Math.abs(min) * 0.1 || 1; min -= pad; max += pad; }
  const ticks = niceTicks(min, max), lo = ticks[0], hi = ticks[ticks.length - 1];
  const at = (value: number) => ((value - lo) / (hi - lo)) * 100;
  const sorted = [...points].sort((a, b) => (a.value ?? a.lower ?? a.upper ?? 0) - (b.value ?? b.lower ?? b.upper ?? 0));
  return <figure className={s.dotPlot} aria-label={label}>
    <ul>{sorted.map(point => {
      const from = point.value ?? point.lower ?? point.upper, to = point.value ?? point.upper ?? point.lower;
      if (from === undefined || to === undefined) return null;
      const left = at(Math.min(from, to)), width = Math.abs(at(to) - at(from));
      return <li key={point.key} title={point.title} data-mark={point.mark}>
        <span className={s.dotLabel}>{point.label}</span>
        <span className={s.dotTrack}>{ticks.map(tick => <i key={tick} className={s.dotGrid} style={{ left: `${at(tick)}%` }} aria-hidden="true"/>)}
          {point.value === undefined && <i className={s.dotRange} data-tone={point.tone} style={{ left: `${left}%`, width: `${Math.max(width, 0.8)}%` }} aria-hidden="true"/>}
          {point.value !== undefined && <i className={point.mark === "target" ? s.dotTarget : s.dotMark} data-tone={point.tone} style={{ left: `${left}%` }} aria-hidden="true"/>}
        </span>
        <b className={s.dotValue}>{point.value !== undefined ? plotNumber(point.value) : `${point.lower !== undefined ? plotNumber(point.lower) : "不限"}～${point.upper !== undefined ? plotNumber(point.upper) : "不限"}`}</b>
      </li>;
    })}</ul>
    <div className={s.dotAxis} aria-hidden="true"><span/><span className={s.dotTicks}>{ticks.map(tick => <small key={tick} style={{ left: `${at(tick)}%` }}>{plotNumber(tick)}</small>)}</span><span>{unit ?? ""}</span></div>
  </figure>;
}
