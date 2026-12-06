"use client";

import { useState, type ReactNode } from "react";
import { Plus } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { Dot, Person, type Tone } from "@/components/ui/list-rows";
import { StackedBar, Swimlanes, type Lane, type LaneItem } from "@/components/ui/viz";
import s from "./project-directory-view.module.css";

export type ProjectDirectoryDate = { label: string; position?: number; description?: string };
/** Raw milestone instants. The four times stay separate; a missing one is null, never filled in. */
export type ProjectMilestones = { baseline: string | null; forecastEarliest: string | null; forecastLatest: string | null; commitments: string[]; actual: string | null };
export type ProjectDirectoryEntry = {
  id: string; name: string; code?: string; phase: string | null; health: string | null;
  lead: string; next: string | null; gateDates: string; note: string;
  statusUpdateMissing?: boolean;
  stages?: string[]; at?: number;
  dates: Record<"基线" | "预测" | "承诺" | "实际", ProjectDirectoryDate>;
  milestones?: ProjectMilestones;
};

type Props = {
  entries: ProjectDirectoryEntry[]; phaseOrder?: string[];
  /** Kept for callers that still pass it; the timeline now draws its own axis from the dates. */
  timeScale?: string[];
  onOpenProject: (id: string) => void; onOpenPlan: (id: string) => void;
  onStartProposal?: () => void; children?: ReactNode;
  /** The manager cockpit (P75-2): a fourth reading of the same projects, shown only when given. */
  cockpit?: ReactNode; initialView?: string; onViewChange?: (name: string) => void;
  /** 时间轴 drawn by the caller from the full project facts; without it the lanes below are used. */
  timeline?: ReactNode;
};

function healthTone(health: string | null): Tone {
  if (!health || /未知|待核对/.test(health)) return "hollow";
  if (/正常/.test(health)) return "success";
  if (/阻塞|严重|逾期/.test(health)) return "danger";
  return "warning";
}

/**
 * U7: the bar counts projects under the health wording the project itself shows (正常、有风险、有阻塞、待核对…),
 * not a second set of names; a project whose health is not readable counts as 未知. Worst first.
 */
const toneOrder: Tone[] = ["danger", "warning", "success", "hollow"];
export function healthSegments(entries: { health: string | null }[]) {
  const counts = new Map<string, number>();
  for (const entry of entries) { const label = entry.health ?? "未知"; counts.set(label, (counts.get(label) ?? 0) + 1); }
  return [...counts].map(([label, value]) => ({ key: label, label, value, tone: healthTone(label === "未知" ? null : label) }))
    .sort((a, b) => toneOrder.indexOf(a.tone) - toneOrder.indexOf(b.tone));
}
/** U12: the open view is in the address (?area=projects&tab=…); 列表 is the bare address. */
const viewTabs: Record<string, string> = { board: "看板", timeline: "时间轴", cockpit: "驾驶舱" };
export function directoryView(search: string): string | undefined {
  return viewTabs[new URLSearchParams(search).get("tab") ?? ""];
}
export function directoryViewSearch(search: string, view: string): string {
  const params = new URLSearchParams(search), tab = Object.keys(viewTabs).find(key => viewTabs[key] === view);
  if (tab) params.set("tab", tab); else params.delete("tab");
  const text = params.toString();
  return text ? `?${text}` : "";
}

const valid = (value: string | null | undefined): value is string => !!value && Number.isFinite(Date.parse(value));
/** Same calendar day the list column shows (UTC month/day). */
const md = (value: string) => { const date = new Date(value); return `${date.getUTCMonth() + 1}月${date.getUTCDate()}日`; };

/** One lane per project: baseline, forecast range, each commitment and the actual date, each drawn on its own. */
function projectLane(p: ProjectDirectoryEntry, onOpenProject: (id: string) => void, onOpenPlan: (id: string) => void): Lane {
  const m = p.milestones, plan = () => onOpenPlan(p.id), items: LaneItem[] = [];
  if (m) {
    if (valid(m.baseline)) items.push({ id: "baseline", title: `基线 ${md(m.baseline)}`, start: m.baseline, tone: "neutral", meta: "批准基线 · 点开查看计划", onOpen: plan });
    const earliest = valid(m.forecastEarliest) ? m.forecastEarliest : null, latest = valid(m.forecastLatest) ? m.forecastLatest : null;
    if (earliest && latest ? Date.parse(earliest) <= Date.parse(latest) : earliest || latest)
      items.push({ id: "forecast", title: "预测", start: earliest ?? latest, end: earliest && latest ? latest : null, tone: "info", meta: `${p.dates.预测.label} · 点开查看计划`, onOpen: plan });
    m.commitments.filter(valid).forEach((at, index) => items.push({ id: `commitment-${index}`, title: `承诺 ${md(at)}`, start: at, tone: "primary", meta: "责任人的承诺 · 点开查看计划", onOpen: plan }));
    if (valid(m.actual)) items.push({ id: "actual", title: `实际 ${md(m.actual)}`, start: m.actual, tone: "success", meta: "实际完成 · 点开查看计划", onOpen: plan });
  }
  return { id: p.id, label: p.name, sub: [p.phase ?? "阶段未提供", items.length ? "" : "日期未知"].filter(Boolean).join(" · "), onOpen: () => onOpenProject(p.id), items };
}

/** The approved ui-lab project surface and the live directory share this presentation. */
export function ProjectDirectoryView({ entries, phaseOrder = [], onOpenProject, onOpenPlan, onStartProposal, children, cockpit, timeline, onViewChange, initialView = "列表" }: Props) {
  const [view, setViewState] = useState(cockpit || initialView !== "驾驶舱" ? initialView : "列表");
  const setView = (name: string) => {
    setViewState(name);
    if (typeof window === "undefined") return;
    const search = directoryViewSearch(window.location.search, name);
    if (search !== window.location.search) window.history.replaceState(null, "", search || window.location.pathname);
  };
  const views = cockpit ? ["列表", "看板", "时间轴", "驾驶舱"] : ["列表", "看板", "时间轴"];
  const phases = [...new Set([...phaseOrder, ...entries.map(p => p.phase ?? "阶段未提供")])];
  const health = healthSegments(entries);
  const lanes = view === "时间轴" ? entries.map(p => projectLane(p, onOpenProject, onOpenPlan)) : [];
  return <div className={s.page}>
    <header className={s.heading}>
      <div><h1>项目</h1></div>
      {onStartProposal && <Button size="sm" variant="outline" onClick={onStartProposal}><Plus aria-hidden="true"/>从提案开始</Button>}
    </header>
    <div className={s.tabs} role="group" aria-label="项目视图">
      {views.map(name => <button type="button" key={name} aria-pressed={view === name} onClick={() => { setView(name); onViewChange?.(name); }}>{name}</button>)}
    </div>
    {view === "驾驶舱" && cockpit}
    {view !== "驾驶舱" && children}
    {view !== "驾驶舱" && entries.length > 0 && <div className={s.health}><StackedBar label="项目健康度" segments={health.map(item => ({ ...item, tone: item.tone === "hollow" ? "neutral" : item.tone }))}/></div>}
    {view !== "驾驶舱" && entries.length > 0 && (view === "列表" ? <ul className="workspace-rows" aria-label="项目列表">{entries.map(p => <li key={p.id}><button type="button" className="workspace-row" onClick={() => onOpenProject(p.id)}>
      <span className="workspace-row-lead"><Dot tone={healthTone(p.health)} label={`健康度：${p.health ?? "未知"}`}/></span>
      <span className="workspace-row-main"><span className="workspace-row-title">{p.name}</span>{p.next && <span className="workspace-row-sub">下一门禁 · {p.next}</span>}</span>
      <span className="workspace-row-meta">{p.health && p.health !== "正常" && <span className="workspace-chip">{p.health}</span>}{p.statusUpdateMissing && <span className="workspace-chip">项目周报缺失</span>}<span className="workspace-chip">{p.phase ?? "阶段未提供"}</span><Person name={p.lead}/><span className="workspace-row-date" title="承诺日期与预测完成日期">{p.gateDates}</span></span>
    </button></li>)}</ul> : view === "看板" ? <div className={s.board}>
      {phases.map(phase => { const items = entries.filter(p => (p.phase ?? "阶段未提供") === phase); return <section key={phase} aria-label={`${phase}看板，${items.length} 个项目`} data-empty={!items.length || undefined}>
        <h2 className={s.sectionTitle}>{phase}<span>{items.length}</span></h2>
        {items.map(p => <button type="button" key={p.id} onClick={() => onOpenProject(p.id)}>
          {p.code && <span>{p.code}</span>}<h2>{p.name}</h2><p>{p.note}</p>
          <div><span className={s.status} data-tone={!p.health || healthTone(p.health) === "hollow" ? undefined : healthTone(p.health) === "success" ? "success" : "warning"}><span/>{p.health ?? "未知"}</span><small>{p.lead}</small></div>
          {!!p.stages?.length && p.at !== undefined && <span className={s.miniStages} aria-label={`当前阶段：${p.phase}`}>
            {p.stages.map((stage, index) => <i key={stage} title={stage} data-state={index < p.at! ? "done" : index === p.at ? "current" : "future"}/>)}
          </span>}
        </button>)}
      </section>; })}
    </div> : timeline ? timeline : lanes.some(lane => lane.items.length) ? <div className={s.timeline}>
      <p className={s.legend}><span data-kind="基线"><i/>基线</span><span data-kind="预测"><i/>预测</span><span data-kind="承诺"><i/>承诺</span><span data-kind="实际"><i/>实际</span><small>点项目名打开项目，点日期查看计划。</small></p>
      <Swimlanes label="项目时间轴" laneHeading="项目" lanes={lanes}/>
    </div> : <p className={s.emptyNote} role="status">还没有带日期的里程碑。</p>)}
  </div>;
}