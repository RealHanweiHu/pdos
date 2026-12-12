"use client";

import { useEffect, useState } from "react";
import { ArrowClockwise, ArrowUpRight, FloppyDisk, Newspaper, X } from "@phosphor-icons/react";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { WeeklyBrief } from "./weekly-brief";
import { BarList, Donut, Swimlanes, type Lane, type LaneItem, type VizTone } from "@/components/ui/viz";
import { available, dateText, emptyView, slipLabel, summaryCounts, filterOptions, filterRows, groupRows, healthTone, readCockpitViews, readProjectCockpit, readSavedViews, saveCockpitViews, saveView, UNSET, weeklyProjectChanges, writeSavedViews, type CockpitApi, type CockpitFocus, type CockpitRow, type CockpitView, type ProjectCockpit, type SavedView } from "@/lib/project-cockpit";
import s from "./project-manager-cockpit.module.css";
import { projectWorkspaceHref } from "@/lib/project-workspace-navigation";
import { formatMoment } from "@/lib/format-time";

type Props = { api: CockpitApi; principalId: string; onOpenProject: (categoryId: string, projectId: string) => void };

function storage(): Storage | null { try { return typeof window === "undefined" ? null : window.localStorage; } catch { return null; } }

/** 管理者驾驶舱：按本人可见范围汇总，只下钻，不改期、不改分配（P75-3，B4）。 */
export function ProjectManagerCockpit({ api, principalId, onOpenProject }: Props) {
  const [reload, setReload] = useState(0);
  const key = JSON.stringify([principalId, reload]);
  const [reading, setReading] = useState<{ key: string; api: CockpitApi; data: ProjectCockpit | null; error: string } | null>(null);
  const [view, setView] = useState<CockpitView>(emptyView);
  const [saved, setSaved] = useState<{ owner: string; views: SavedView[] } | null>(null);
  const [naming, setNaming] = useState(""), [notice, setNotice] = useState(""), [adding, setAdding] = useState(false);
  const [brief, setBrief] = useState(false);
  useEffect(() => {
    let active = true;
    void readProjectCockpit(api, reload === 0 ? {
      onStale: data => { if (active) setReading(old => old?.key === key && old.api === api ? old : { key, api, data, error: "" }); },
    } : undefined).then(data => { if (active) setReading({ key, api, data, error: "" }); })
      .catch(failure => { if (active) setReading({ key, api, data: null, error: (failure as Error).message }); });
    return () => { active = false; };
  }, [api, key, reload]);
  // D405: views live in the person's preferences and follow them across devices. Views kept
  // only in this browser before are moved there once; the browser copy stays as a fallback.
  const [synced, setSynced] = useState<{ owner: string; views: SavedView[] | null } | null>(null);
  useEffect(() => {
    let active = true;
    void (async () => {
      let server: SavedView[] | null = null;
      try { server = await readCockpitViews(api); } catch { server = null; }
      const local = readSavedViews(storage(), principalId);
      if (server && !server.length && local.length) {
        try { server = await saveCockpitViews(api, local); } catch { /* keep reading the browser copy */ server = null; }
      }
      if (active) setSynced({ owner: principalId, views: server });
    })();
    return () => { active = false; };
  }, [api, principalId]);
  const kept = synced?.owner === principalId ? synced.views : null;
  const views = saved?.owner === principalId ? saved.views : kept ?? readSavedViews(storage(), principalId);
  const current = reading?.key === key && reading.api === api ? reading : null;
  if (!current) return <p role="status" className={s.muted}>正在读取驾驶舱…</p>;
  if (!current.data) return <div role="alert" className="workspace-read-error"><p>{current.error}</p><button type="button" className={s.chip} onClick={() => setReload(value => value + 1)}>重新读取</button></div>;
  const data = current.data;
  if (!data.items.length) {
    return <section className={s.cockpit} aria-label="管理者驾驶舱">
      <div className="flex flex-wrap items-center justify-between gap-3 py-6">
        <div className="space-y-2">
          <p className={s.empty} style={{ margin: 0, padding: 0, textAlign: "left" }}>
            还没有进行中的项目，立项书通过立项评审后会自动出现在这里。
            {data.unavailable_count > 0 ? `（另有 ${data.unavailable_count} 个项目的资料暂不可读）` : ""}
          </p>
          <a href="?area=category&focus=proposals" className={s.chip}>去立项书<ArrowUpRight size={12} aria-hidden="true"/></a>
        </div>
        <button type="button" className={s.iconButton} aria-label="刷新驾驶舱" title="刷新" onClick={() => setReload(value => value + 1)}><ArrowClockwise size={14} aria-hidden="true"/></button>
      </div>
    </section>;
  }
  const options = filterOptions(data.items);
  const shown = filterRows(data.items, view);
  const counts = summaryCounts(data.items, view);
  const weekly = weeklyProjectChanges(shown, data.as_of);
  const groups = groupRows(shown, data.summary.health);
  const focus = (next: CockpitFocus) => setView(old => ({ ...old, focus: old.focus === next ? "" : next }));
  const persist = (next: SavedView[], label: string) => {
    const before = views;
    setSaved({ owner: principalId, views: next });
    const local = writeSavedViews(storage(), principalId, next);
    if (!kept) { setNotice(local ? `视图“${label}”已保存在本浏览器。` : "本浏览器不能保存视图；筛选仍可用。"); return; }
    setNotice(`正在保存视图“${label}”…`);
    void saveCockpitViews(api, next).then(stored => { setSaved({ owner: principalId, views: stored }); setNotice(`视图“${label}”已保存，换设备登录也能用。`); })
      .catch(() => { if (!local) setSaved({ owner: principalId, views: before }); setNotice(local ? `视图“${label}”只保存在本浏览器，同步到你的账号没有成功。` : "视图没能保存；筛选仍可用。"); });
  };
  const filtered = view.set || view.category || view.owner || view.customer || view.focus;

  const lanes: Lane[] = shown.map(row => {
    const times = row.next_node.times, items: LaneItem[] = [];
    if (times.baseline) items.push({ id: `${row.project.id}:b`, title: "基线", start: times.baseline, tone: "neutral" });
    if (times.forecast) items.push({ id: `${row.project.id}:f`, title: "预测", start: times.forecast, tone: "info" });
    if (times.actual) items.push({ id: `${row.project.id}:a`, title: "实际", start: times.actual, tone: "success" });
    return { id: row.project.id, label: row.project.name, sub: row.next_node.name ?? "下一节点未知", onOpen: () => onOpenProject(row.project.category.id, row.project.id), items };
  });
  const dated = lanes.some(lane => lane.items.length > 0);
  // 整体状态 is computed from the projects shown now, so every chart follows the filters.
  const healthCounts = data.summary.health.map(tier => ({ ...tier, count: shown.filter(row => row.health.state === tier.state).length }));
  const stageOrder = [...new Set(shown.flatMap(row => row.stage.adopted ? row.stage.stages.map(stage => stage.name) : []))];
  const stageKey = (row: CockpitRow) => !row.stage.adopted ? "未采用阶段模板" : row.stage.current ?? (row.stage.completed ? "阶段已完成" : "阶段未知");
  const stageCounts = [...stageOrder, "阶段已完成", "阶段未知", "未采用阶段模板"].map(name => ({ key: name, label: name, value: shown.filter(row => stageKey(row) === name).length, tone: (name === "未采用阶段模板" || name === "阶段未知" ? "neutral" : "primary") as VizTone })).filter(item => item.value > 0);
  const slipCounts = ([["late", "延期", "danger"], ["on_track", "按期", "success"], ["done", "已完成", "info"], ["unknown", "延期未知", "neutral"]] as const).map(([key, label, tone]) => ({ key, label, tone: tone as VizTone, count: shown.filter(row => row.next_node.slip.state === key).length }));
  const riskCounts = shown.filter(row => row.risk_count > 0).sort((a, b) => b.risk_count - a.risk_count).slice(0, 6).map(row => ({ key: row.project.id, label: row.project.name, value: row.risk_count, tone: "warning" as VizTone, onClick: () => onOpenProject(row.project.category.id, row.project.id) }));
  const toneOf = (state: string): VizTone => { const tone = healthTone(state); return tone === "neutral" ? "neutral" : tone; };

  return <section className={s.cockpit} aria-label="管理者驾驶舱">
    {brief && <DetailSheet title="本周一页" size="wide" onClose={() => setBrief(false)}><WeeklyBrief api={api} onOpenProject={line => { const row = data.items.find(item => item.project.id === line.id); if (row) { setBrief(false); onOpenProject(row.project.category.id, row.project.id); } }}/></DetailSheet>}
    <section className={s.overall} aria-label="整体状态">
      <div className={s.panel}>
        <h3>健康度</h3>
        <div className={s.panelBody}>
          <Donut label="健康度分布" segments={healthCounts.map(tier => ({ key: tier.label, value: tier.count, tone: toneOf(tier.state) }))} center={<><b>{shown.length}</b><small>个项目</small></>}/>
          <div className={s.legend}>{healthCounts.map(tier => <button type="button" key={tier.state} className={s.count} title={tier.state === "risk" ? "整体健康度为有风险的项目（阻塞或待完善项目归入对应状态）" : undefined} aria-pressed={view.focus === `health:${tier.state}`} onClick={() => focus(`health:${tier.state}`)}><span className={s.dot} data-tone={toneOf(tier.state)} aria-hidden="true"/>{tier.label}<b>{tier.count}</b></button>)}</div>
        </div>
      </div>
      <div className={s.panel}>
        <h3>阶段分布</h3>
        <BarList label="各阶段项目数" items={stageCounts} empty="还没有项目采用阶段模板。"/>
      </div>
      <div className={s.panel}>
        <h3>下一节点</h3>
        <div className={s.panelBody}>
          <Donut label="下一节点状态" segments={slipCounts.map(item => ({ key: item.label, value: item.count, tone: item.tone }))} center={<><b>{slipCounts[0].count}</b><small>延期</small></>}/>
          <div className={s.legend}>{slipCounts.map(item => item.key === "late" ? <button type="button" key={item.key} className={s.count} title="延期节点：按日计晚于基线" aria-pressed={view.focus === "slipped"} onClick={() => focus("slipped")}><span className={s.dot} data-tone={item.tone} aria-hidden="true"/>{item.label}<b>{item.count}</b></button> : <span key={item.key} className={s.legendItem}><span className={s.dot} data-tone={item.tone} aria-hidden="true"/>{item.label}<b>{item.count}</b></span>)}</div>
        </div>
      </div>
      <div className={s.panel}>
        <h3>风险分布</h3>
        <BarList label="各项目开放风险数" items={riskCounts} empty="当前项目都没有开放风险。"/>
      </div>
    </section>
    <p className={s.summary} aria-label="驾驶舱汇总">
      <span>在办 <b>{counts.active}</b></span>
      <button type="button" className={s.count} aria-pressed={view.focus === "my_decisions"} onClick={() => focus("my_decisions")} data-alert={counts.my_decisions > 0 || undefined}>待我决定的阶段评审 <b>{counts.my_decisions}</b></button>
      <span className={s.pending}>{([["资源冲突", data.summary.resource_conflicts, "resource_conflicts"], ["项目周报缺失", data.summary.status_updates_missing, "missing_updates"], ["小Pai 例外", data.summary.agent_exceptions, "agent_exceptions"]] as const).map(([label, metric, focusKey]) =>
        available(metric)
          ? <button type="button" key={label} className={s.count} aria-pressed={view.focus === focusKey} onClick={() => focus(focusKey)} data-alert={counts[focusKey] > 0 || undefined} title={`按项目计，随筛选变化${metric.source ? `；${metric.source}` : ""}`}>{label} <b>{counts[focusKey]}</b></button>
          : <span key={label} className={s.unavailable} title={metric.reason}>{label} <b>未接入</b></span>
      )}</span>
    </p>

    <div className={s.toolbar}>
      <div className={s.views} role="group" aria-label="驾驶舱视图">
        <button type="button" aria-pressed={!filtered} onClick={() => setView(emptyView)}>全部项目</button>
        {views.map(item => <button type="button" key={item.name} aria-pressed={JSON.stringify(item.view) === JSON.stringify(view)} onClick={() => setView(item.view)}>{item.name}</button>)}
      </div>
      <div className={s.filters}>
        <select aria-label="按项目集筛选" value={view.set} onChange={event => setView({ ...view, set: event.target.value })}><option value="">所有项目集</option><option value={UNSET}>未归类</option>{options.sets.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
        <select aria-label="按品类筛选" value={view.category} onChange={event => setView({ ...view, category: event.target.value })}><option value="">所有品类</option>{options.categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
        <select aria-label="按负责人筛选" value={view.owner} onChange={event => setView({ ...view, owner: event.target.value })}><option value="">所有负责人</option>{options.owners.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>{options.customers.length > 0 && <select aria-label="按客户筛选" value={view.customer} onChange={event => setView({ ...view, customer: event.target.value })}><option value="">所有客户</option>{options.customers.map(name => <option key={name} value={name}>{name}</option>)}</select>}
        {filtered && !adding && <button type="button" className={s.chip} onClick={() => setAdding(true)}><FloppyDisk size={13} aria-hidden="true"/>另存为视图</button>}
        {adding && <form className={s.save} onSubmit={event => { event.preventDefault(); if (!naming.trim()) return; persist(saveView(views, naming, view), naming.trim().slice(0, 40)); setNaming(""); setAdding(false); }}>
          <input autoFocus aria-label="视图名称" placeholder="视图名称" maxLength={40} value={naming} onChange={event => setNaming(event.target.value)} onKeyDown={event => { if (event.key === "Escape") { setNaming(""); setAdding(false); } }}/>
          <button type="submit" className={s.chip} disabled={!naming.trim()}>保存</button>
        </form>}
        {filtered && <button type="button" className={s.chip} onClick={() => setView(emptyView)}><X size={13} aria-hidden="true"/>清除</button>}
        <button type="button" className={s.chip} aria-haspopup="dialog" onClick={() => setBrief(true)}><Newspaper size={13} aria-hidden="true"/>本周一页</button>
        <button type="button" className={s.iconButton} aria-label="刷新驾驶舱" title="刷新" onClick={() => setReload(value => value + 1)}><ArrowClockwise size={14} aria-hidden="true"/></button>
      </div>
    </div>
    {notice && <p role="status" className={s.muted}>{notice}</p>}
    {data.unavailable_count > 0 && <p role="status" className={s.muted}>另有 {data.unavailable_count} 个项目的资料暂时读不到，未列入。</p>}
    <section aria-label="本周项目变化" className={s.panel}>
      <h3>本周新立项与最新进展</h3>
      {weekly.length ? <ul>{weekly.map(({ row, at, label, summary }) =>
        <li key={row.project.id + label}><time dateTime={at}>{formatMoment(at)}</time>{" · "}
          <button type="button" className={s.chip} onClick={() => onOpenProject(row.project.category.id, row.project.id)}>{row.project.name}</button>
          {" · "}{label}{summary && ` · ${summary}`}</li>
      )}</ul> : <p className={s.muted}>当前可见项目本周没有新立项或已发布的项目周报。</p>}
    </section>

    {dated && <section className={s.timeline} aria-label="节点时间线"><h2 className={s.sectionHead}>节点时间线<small>基线 · 预测 · 承诺 · 实际</small></h2><Swimlanes lanes={lanes} label="各项目下一节点时间" laneHeading="项目"/></section>}

    {!groups.length && <p className={s.empty}>{data.items.length ? "没有符合筛选的项目。" : "暂无可见项目。项目在立项书通过立项评审后建立；如果团队已有项目但这里看不到，请联系管理员或品类负责人为你开通品类权限。"}</p>}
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
  const slip = row.next_node.slip.state;
  const owner = row.project.owner.id === principalId ? "本人负责" : row.project.owner.name ?? "负责人未知";
  return <li className={s.row}>
    <div className={s.identity}>
      <button type="button" className={s.name} onClick={() => onOpenProject(row.project.category.id, row.project.id)}>{row.project.name}<ArrowUpRight size={12} aria-hidden="true"/></button>
      <small>{row.project.category.name} · {owner}{row.project.set ? ` · ${row.project.set.name ?? "项目集"}` : ""}</small>
      {row.latest_update?.first_sentence ? <p className={s.update} title={`${row.latest_update.actor.name ?? "未知成员"} · ${dateText(row.latest_update.created_at)}`}>{row.latest_update.first_sentence}</p> : <p className={s.muted}>还没有项目周报</p>}
    </div>
    <div className={s.stage}>
      {row.stage.adopted ? <><span className={s.mini} aria-label={`当前阶段：${row.stage.current ?? "已完成"}`}>{row.stage.stages.map(stage => <i key={stage.name} title={stage.name} data-state={stage.status}/>)}</span><span className={s.stageName}>{row.stage.current ?? (row.stage.completed ? "阶段已完成" : "—")}</span></> : <span className={s.muted}>未采用阶段模板</span>}
      <span className={s.health} title={row.health.reason}><span className={s.dot} data-tone={healthTone(row.health.state)} aria-hidden="true"/>{row.health.label}</span>
    </div>
    <div className={s.node}>
      <span className={s.nodeName}>{row.next_node.name ?? "下一节点未知"}<span className={s.slip} data-state={slip} title={row.next_node.slip.reason}>{slipLabel(row.next_node.slip)}</span></span>
      <dl className={s.times}>
        <div><dt>下一节点日期</dt><dd>{times.forecast ? `预测 ${dateText(times.forecast)}` : times.baseline ? `基线 ${dateText(times.baseline)}（无预测）` : "未知"}</dd></div>
        <div><dt>较基线延期</dt><dd>{row.next_node.delay_days == null ? "待排期" : `${row.next_node.delay_days} 天`}</dd></div>
        <div><dt>单件成本差额</dt><dd>{row.metrics?.cost_delta == null ? row.metrics?.cost_note ?? "待核对" : `${row.metrics.cost_delta} ${row.metrics.currency}${row.metrics.cost_note ? `（${row.metrics.cost_note}）` : ""}`}</dd></div>
        <div><dt>未关问题</dt><dd>{row.metrics?.open_issues ?? "待核对"}</dd></div>
      </dl>
      {times.baseline || times.forecast || times.actual ?
      <details><summary>节点日期明细</summary><dl className={s.times}><div><dt>基线</dt><dd>{dateText(times.baseline)}</dd></div><div><dt>预测</dt><dd>{dateText(times.forecast)}</dd></div><div><dt>实际</dt><dd>{dateText(times.actual)}</dd></div></dl></details>
        : <a className={s.chip} href={projectWorkspaceHref(row.project.category.id, row.project.product.id, row.project.id, "tasks", "plan")}>查看项目计划</a>}

    </div>
    <details className={s.exit}>
      <summary><span>出口条件</span>{checks.length ? <><span className={s.exitBar}><i style={{ transform: `scaleX(${met / checks.length})` }}/></span><b>{met}/{checks.length}</b></> : <span className={s.muted}>无</span>}</summary>
      <ul>{conditions.map(c => <li key={c.key} data-state={conditionTone(c.state)}><span aria-hidden="true">{stateIcon[conditionTone(c.state)]}</span>{c.label} · {c.state_label}</li>)}
        {row.exit_outcomes.available && row.exit_outcomes.items.map(item => <li key={item.key} data-state={conditionTone(item.state)} title={item.detail}><span aria-hidden="true">{stateIcon[conditionTone(item.state)]}</span>{item.label} · {item.state_label}</li>)}
        {row.exit_outcomes.available && row.exit_outcomes.review_metrics.map(metric => <li key={metric.key} data-state={metric.state}><span aria-hidden="true">{stateIcon[metric.state] ?? "?"}</span>{metric.name}：{{met:"满足",unmet:"未满足",unknown:"未知"}[metric.state]}{metric.percent != null ? `（${metric.percent.toFixed(1)}%，需 ≥ ${metric.minimum_percent}%）` : `（需 ≥ ${metric.minimum_percent}%）`}</li>)}
      </ul>
      {!row.exit_outcomes.available && <p className={s.muted}>出口成果：{row.exit_outcomes.label}</p>}
    </details>
    <div className={s.tail}>
      <span className={s.risk} data-has={row.risk_count > 0 || undefined}>开放风险 <b>{row.risk_count}</b></span>
      {row.status_update_missing && <span className={s.decide}>项目周报缺失</span>}
      {row.resource_conflict && <span className={s.muted}>资源冲突</span>}
      {!!row.agent_exceptions && <span className={s.decide} title="任务到期提醒与外部等待升级规则当前触发的事项">小Pai 例外 {row.agent_exceptions}</span>}
      {row.my_decision && <span className={s.decide}>待我决定</span>}
      {!row.my_decision && row.review_pending && <span className={s.muted}>评审待负责人决定</span>}
    </div>
  </li>;
}
