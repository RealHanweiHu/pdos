"use client";

import { useEffect, useState } from "react";
import { ArrowClockwise, ArrowUpRight, FloppyDisk, X } from "@phosphor-icons/react";
import { Swimlanes, type Lane, type LaneItem, type VizTone } from "@/components/ui/viz";
import { dateText, emptyView, filterOptions, filterRows, groupRows, healthTone, readProjectCockpit, readSavedViews, saveView, slipText, UNSET, writeSavedViews, type CockpitApi, type CockpitFocus, type CockpitRow, type CockpitView, type ProjectCockpit, type SavedView } from "@/lib/project-cockpit";
import s from "./project-manager-cockpit.module.css";

type Props = { api: CockpitApi; principalId: string; onOpenProject: (categoryId: string, projectId: string) => void };

function storage(): Storage | null { try { return typeof window === "undefined" ? null : window.localStorage; } catch { return null; } }

/** 管理者驾驶舱：按本人可见范围汇总，只下钻，不改期、不改分配（P75-3，B4）。 */
export function ProjectManagerCockpit({ api, principalId, onOpenProject }: Props) {
  const [reload, setReload] = useState(0);
  const key = JSON.stringify([principalId, reload]);
  const [reading, setReading] = useState<{ key: string; api: CockpitApi; data: ProjectCockpit | null; error: string } | null>(null);
  const [view, setView] = useState<CockpitView>(emptyView);
  const [saved, setSaved] = useState<{ owner: string; views: SavedView[] } | null>(null);
  const [naming, setNaming] = useState(""), [notice, setNotice] = useState("");
  useEffect(() => {
    let active = true;
    void readProjectCockpit(api).then(data => { if (active) setReading({ key, api, data, error: "" }); })
      .catch(failure => { if (active) setReading({ key, api, data: null, error: (failure as Error).message }); });
    return () => { active = false; };
  }, [api, key]);
  const views = saved?.owner === principalId ? saved.views : readSavedViews(storage(), principalId);
  const current = reading?.key === key && reading.api === api ? reading : null;
  if (!current) return <p role="status" className={s.muted}>正在读取驾驶舱…</p>;
  if (!current.data) return <div role="alert" className="workspace-read-error"><p>{current.error}</p><button type="button" className={s.chip} onClick={() => setReload(value => value + 1)}>重新读取</button></div>;
  const data = current.data;
  const options = filterOptions(data.items);
  const shown = filterRows(data.items, view);
  const groups = groupRows(shown, data.summary.health);
  const focus = (next: CockpitFocus) => setView(old => ({ ...old, focus: old.focus === next ? "" : next }));
  const persist = (next: SavedView[]) => { setSaved({ owner: principalId, views: next }); if (!writeSavedViews(storage(), principalId, next)) setNotice("本浏览器不能保存视图；筛选仍可用。"); };
  const filtered = view.set || view.category || view.owner || view.focus;

  const [adding, setAdding] = [naming !== "" || notice === "__naming__", (on: boolean) => setNotice(on ? "__naming__" : "")];
  const lanes: Lane[] = shown.map(row => {
    const times = row.next_node.times, items: LaneItem[] = [];
    if (times.baseline) items.push({ id: `${row.project.id}:b`, title: "基线", start: times.baseline, tone: "neutral" });
    if (times.forecast) items.push({ id: `${row.project.id}:f`, title: "预测", start: times.forecast, tone: "info" });
    times.commitments.forEach((c, index) => { if (c.promised_at) items.push({ id: `${row.project.id}:c${index}`, title: c.fulfilled ? "承诺（已履行）" : "承诺", start: c.promised_at, tone: "primary" }); });
    if (times.actual) items.push({ id: `${row.project.id}:a`, title: "实际", start: times.actual, tone: "success" });
    return { id: row.project.id, label: row.project.name, sub: row.next_node.name ?? "下一节点未知", onOpen: () => onOpenProject(row.project.category.id, row.project.id), items };
  });
  const dated = lanes.some(lane => lane.items.length > 0);
  const toneOf = (state: string): VizTone => { const tone = healthTone(state); return tone === "neutral" ? "neutral" : tone; };

  return <section className={s.cockpit} aria-label="管理者驾驶舱">
    <div className={s.summary} aria-label="驾驶舱汇总">
      <div className={s.stat}><span>在办</span><b>{data.summary.active}</b></div>
      <div className={s.healthStat}>
        <span className={s.statLabel}>健康度</span>
        <div className={s.bar} role="img" aria-label={data.summary.health.map(tier => `${tier.label} ${tier.count}`).join("，")}>{data.summary.health.filter(tier => tier.count > 0).map(tier => <i key={tier.state} data-tone={healthTone(tier.state)} style={{ flexGrow: tier.count }}/>)}</div>
        <div className={s.legend}>{data.summary.health.map(tier => <button type="button" key={tier.state} className={s.count} data-tone={healthTone(tier.state)} aria-pressed={view.focus === `health:${tier.state}`} onClick={() => focus(`health:${tier.state}`)}><span className={s.dot} data-tone={toneOf(tier.state)} aria-hidden="true"/>{tier.label} <b>{tier.count}</b></button>)}</div>
      </div>
      <div className={s.focusStats}>
        <button type="button" className={s.count} aria-pressed={view.focus === "slipped"} onClick={() => focus("slipped")} data-alert={data.summary.slipped_nodes > 0 || undefined}>滑期节点 <b>{data.summary.slipped_nodes}</b></button>
        <button type="button" className={s.count} aria-pressed={view.focus === "my_decisions"} onClick={() => focus("my_decisions")} data-alert={data.summary.my_stage_decisions > 0 || undefined}>待我决定的阶段评审 <b>{data.summary.my_stage_decisions}</b></button>
      </div>
      <div className={s.pending}>{([["资源冲突", data.summary.resource_conflicts], ["状态更新缺失", data.summary.status_updates_missing], ["小Pai 例外", data.summary.agent_exceptions]] as const).map(([label, metric]) => <span key={label} className={s.unavailable} title={metric.reason}>{label} <b>未接入</b></span>)}</div>
    </div>

    <div className={s.toolbar}>
      <div className={s.views} role="group" aria-label="驾驶舱视图">
        <button type="button" aria-pressed={!filtered} onClick={() => setView(emptyView)}>全部项目</button>
        {views.map(item => <button type="button" key={item.name} aria-pressed={JSON.stringify(item.view) === JSON.stringify(view)} onClick={() => setView(item.view)}>{item.name}</button>)}
      </div>
      <div className={s.filters}>
        <select aria-label="按项目集筛选" value={view.set} onChange={event => setView({ ...view, set: event.target.value })}><option value="">所有项目集</option><option value={UNSET}>未归类</option>{options.sets.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
        <select aria-label="按品类筛选" value={view.category} onChange={event => setView({ ...view, category: event.target.value })}><option value="">所有品类</option>{options.categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
        <select aria-label="按负责人筛选" value={view.owner} onChange={event => setView({ ...view, owner: event.target.value })}><option value="">所有负责人</option>{options.owners.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
        {filtered && !adding && <button type="button" className={s.chip} onClick={() => setAdding(true)}><FloppyDisk size={13} aria-hidden="true"/>另存为视图</button>}
        {adding && <form className={s.save} onSubmit={event => { event.preventDefault(); if (!naming.trim()) return; persist(saveView(views, naming, view)); setNotice(`视图“${naming.trim().slice(0, 40)}”已保存在本浏览器。`); setNaming(""); }}>
          <input autoFocus aria-label="视图名称" placeholder="视图名称" maxLength={40} value={naming} onChange={event => setNaming(event.target.value)} onKeyDown={event => { if (event.key === "Escape") { setNaming(""); setAdding(false); } }}/>
          <button type="submit" className={s.chip} disabled={!naming.trim()}>保存</button>
        </form>}
        {filtered && <button type="button" className={s.chip} onClick={() => setView(emptyView)}><X size={13} aria-hidden="true"/>清除</button>}
        <button type="button" className={s.iconButton} aria-label="刷新驾驶舱" title="刷新" onClick={() => setReload(value => value + 1)}><ArrowClockwise size={14} aria-hidden="true"/></button>
      </div>
    </div>
    {notice && notice !== "__naming__" && <p role="status" className={s.muted}>{notice}</p>}
    {data.unavailable_count > 0 && <p role="status" className={s.muted}>另有 {data.unavailable_count} 个项目的资料暂时读不到，未列入。</p>}

    {dated && <section className={s.timeline} aria-label="节点时间线"><h2 className={s.sectionHead}>节点时间线<small>基线 · 预测 · 承诺 · 实际</small></h2><Swimlanes lanes={lanes} label="各项目下一节点时间" laneHeading="项目"/></section>}

    {!groups.length && <p className={s.empty}>{data.items.length ? "没有符合筛选的项目。" : "暂无可见项目。"}</p>}
    {groups.map(group => <section key={group.state} className={s.group} aria-label={`${group.label}项目`}>
      <h2 className={s.groupHead}><span className={s.dot} data-tone={toneOf(group.state)} aria-hidden="true"/>{group.label}<small>{group.rows.length}</small></h2>
      <ul>{group.rows.map(row => <Row key={row.project.id} row={row} principalId={principalId} onOpenProject={onOpenProject}/>)}</ul>
    </section>)}
  </section>;
}

const stateIcon: Record<string, string> = { met: "✓", unmet: "✕", unknown: "?" };
function conditionTone(state: string) { const value = state.toLowerCase(); return value.includes("ready") || value === "met" || value === "satisfied" || value === "passed" ? "met" : value.includes("block") || value === "unmet" || value === "failed" ? "unmet" : "unknown"; }

function Row({ row, principalId, onOpenProject }: { row: CockpitRow; principalId: string; onOpenProject: Props["onOpenProject"] }) {
  const times = row.next_node.times;
  const outcomeKeys = new Set(row.exit_outcomes.available ? row.exit_outcomes.items.map(item => item.key) : []);
  const conditions = row.exit_conditions.filter(item => !outcomeKeys.has(item.key));
  const checks = [...conditions.map(c => ({ key: c.key, label: c.label, state: c.state, stateLabel: c.state_label })), ...(row.exit_outcomes.available ? row.exit_outcomes.items.map(item => ({ key: item.key, label: item.label, state: item.state, stateLabel: item.state_label })) : [])];
  const met = checks.filter(item => conditionTone(item.state) === "met").length;
  const promised = times.commitments.filter(c => c.promised_at).map(c => dateText(c.promised_at)).join("、") || "未知";
  const slip = row.next_node.slip.state;
  const owner = row.project.owner.id === principalId ? "本人负责" : row.project.owner.name ?? "负责人未知";
  return <li className={s.row}>
    <div className={s.identity}>
      <button type="button" className={s.name} onClick={() => onOpenProject(row.project.category.id, row.project.id)}>{row.project.name}<ArrowUpRight size={12} aria-hidden="true"/></button>
      <small>{row.project.category.name} · {owner}{row.project.set ? ` · ${row.project.set.name ?? "项目集"}` : ""}</small>
      {row.latest_update?.first_sentence ? <p className={s.update} title={`${row.latest_update.actor.name ?? "未知成员"} · ${dateText(row.latest_update.created_at)}`}>{row.latest_update.first_sentence}</p> : <p className={s.muted}>还没有状态更新</p>}
    </div>
    <div className={s.stage}>
      {row.stage.adopted ? <><span className={s.mini} aria-label={`当前阶段：${row.stage.current ?? "已完成"}`}>{row.stage.stages.map(stage => <i key={stage.name} title={stage.name} data-state={stage.status}/>)}</span><span className={s.stageName}>{row.stage.current ?? (row.stage.completed ? "阶段已完成" : "—")}</span></> : <span className={s.muted}>未采用阶段模板</span>}
      <span className={s.health} title={row.health.reason}><span className={s.dot} data-tone={healthTone(row.health.state)} aria-hidden="true"/>{row.health.label}</span>
    </div>
    <div className={s.node}>
      <span className={s.nodeName}>{row.next_node.name ?? "下一节点未知"}<span className={s.slip} data-state={slip} title={row.next_node.slip.reason}>{slip === "late" ? "已滑期" : slip === "on_track" ? "未滑期" : slip === "done" ? "已决定" : "滑期未知"}</span></span>
      <dl className={s.times}><div><dt>基线</dt><dd>{dateText(times.baseline)}</dd></div><div><dt>预测</dt><dd>{dateText(times.forecast)}</dd></div><div><dt>承诺</dt><dd>{promised}</dd></div><div><dt>实际</dt><dd>{dateText(times.actual)}</dd></div></dl>
    </div>
    <details className={s.exit}>
      <summary><span>出口条件</span>{checks.length ? <><span className={s.exitBar}><i style={{ width: `${(met / checks.length) * 100}%` }}/></span><b>{met}/{checks.length}</b></> : <span className={s.muted}>无</span>}</summary>
      <ul>{conditions.map(c => <li key={c.key} data-state={conditionTone(c.state)}><span aria-hidden="true">{stateIcon[conditionTone(c.state)]}</span>{c.label} · {c.state_label}</li>)}
        {row.exit_outcomes.available && row.exit_outcomes.items.map(item => <li key={item.key} data-state={conditionTone(item.state)} title={item.detail}><span aria-hidden="true">{stateIcon[conditionTone(item.state)]}</span>{item.label} · {item.state_label}</li>)}
        {row.exit_outcomes.available && row.exit_outcomes.review_metrics.map(metric => <li key={metric.key} data-state={metric.state}><span aria-hidden="true">{stateIcon[metric.state] ?? "?"}</span>{metric.name}：{{met:"满足",unmet:"未满足",unknown:"未知"}[metric.state]}{metric.percent != null ? `（${metric.percent.toFixed(1)}%，需 ≥ ${metric.minimum_percent}%）` : `（需 ≥ ${metric.minimum_percent}%）`}</li>)}
      </ul>
      {!row.exit_outcomes.available && <p className={s.muted}>出口成果：{row.exit_outcomes.label}</p>}
    </details>
    <div className={s.tail}>
      <span className={s.risk} data-has={row.risk_count > 0 || undefined}>风险 <b>{row.risk_count}</b></span>
      {row.my_decision && <span className={s.decide}>待我决定</span>}
      {!row.my_decision && row.review_pending && <span className={s.muted}>评审待负责人决定</span>}
    </div>
  </li>;
}
