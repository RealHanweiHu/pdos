"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { ListSkeleton } from "@/components/ui/list-states";
import { Dot } from "@/components/ui/list-rows";
import { readPortfolio, rememberPortfolioProject, replacePortfolioProjects, type ProjectIndexEntry, type Portfolio } from "@/lib/portfolio-reads";
import { projectForecast, projectOwner } from "@/features/projects/lib/project-presentation";
import { clearBrowserReadCache, type browserApi } from "@/lib/browser-api";
import { ProjectDirectoryView, directoryView, type ProjectDirectoryEntry } from "./project-directory-view";
import { ProjectManagerCockpit } from "./project-manager-cockpit";
import { ProjectTimeline } from "./project-timeline";

function dateLabel(value: string | null): string {
  if (!value) return "未知";
  const date = new Date(value);
  return `${String(date.getUTCMonth() + 1).padStart(2, "0")}月${String(date.getUTCDate()).padStart(2, "0")}日`;
}

export function ProjectList({ api, principalId = "", hintProjects, onOpenProject, onOpenPlan = onOpenProject, onStartProposal, initialView: givenView }: {
  api: typeof browserApi; principalId?: string; initialView?: string;
  /** Already-loaded sidebar navigation projects (if any) shown while the single full read loads. */
  hintProjects?: ProjectIndexEntry[];
  onOpenProject: (categoryId: string, projectId: string) => void;
  onOpenPlan?: (categoryId: string, projectId: string) => void;
  onStartProposal?: () => void;
}) {
  // U12: a refresh or a shared link reopens the view named in the address.
  const [initialView] = useState(() => givenView ?? (typeof window === "undefined" ? undefined : directoryView(window.location.search)));
  const [needsDirectory, setNeedsDirectory] = useState(initialView !== "驾驶舱");
  const [reading, setReading] = useState<{ api: typeof browserApi; scope: string; portfolio: Portfolio | null; error: string } | null>(null);
  const [reload, setReload] = useState(0);
  const scope = JSON.stringify([principalId, reload]);
  const current = reading?.api === api && reading.scope === scope ? reading : null;
  const portfolio = current?.portfolio ?? null, error = current?.error ?? "";
  useEffect(() => {
    let active = true;
    if (!needsDirectory) return;
    // D903: one full portfolio read (v1/personal/projects?page_size=100) instead of separate
    // 6-item, 100-item navigation, and 100-item full reads. Initial mount opts into SWR.
    void readPortfolio(api, undefined, reload === 0 ? {
      onStale: stale => {
        if (!active) return;
        setReading(old => old?.api === api && old.scope === scope && old.portfolio ? old : { api, scope, portfolio: stale, error: "" });
      },
    } : undefined).then(next => {
      if (!active) return;
      replacePortfolioProjects(api, principalId, next.projects);
      setReading({ api, scope, portfolio: next, error: "" });
    }).catch(failure => {
      if (!active) return;
      const status = (failure as Error & { status?: number }).status;
      if (status === 401 || status === 403) replacePortfolioProjects(api, principalId, []);
      setReading({ api, scope, portfolio: null, error: (failure as Error).message });
    });
    return () => { active = false; };
  }, [api, principalId, scope, reload, needsDirectory]);

  const source = portfolio?.projects ?? [];
  const entries: ProjectDirectoryEntry[] = source.map(entry => {
    const forecast = projectForecast(entry);
    const governance = entry.project.governance, timeline = governance?.timeline;
    // Walkthrough N5: a closed project keeps its row as history, without a next gate,
    // a gate risk or a missing weekly update to chase.
    const closed = entry.project.status === "closed";
    return {
      id: entry.project.id, name: entry.project.name, phase: closed ? "已关闭" : governance?.current_stage?.name ?? (governance?.completed ? "阶段已完成" : null), health: closed ? null : governance?.health.label ?? null,
      stages: governance?.stages.map(s => s.name), at: closed ? undefined : governance?.stages.findIndex(s => s.status === "current"),
      lead: projectOwner(entry), next: closed ? null : governance?.next_gate_name ?? null, gateDates: closed ? "已关闭" : timeline?.forecast?.latest_finish ? `预测 ${dateLabel(timeline.forecast.latest_finish)}` : "日期未定",
      note: entry.project.latest_status_update?.fact_summary || entry.project.purpose,
      statusUpdateMissing: !closed && entry.project.status_update_missing === true,
      dates: {
        基线: { label: dateLabel(timeline?.baseline?.latest_finish ?? null) },
        预测: { label: forecast.earliest === forecast.latest ? dateLabel(forecast.latest) : `${dateLabel(forecast.earliest)} — ${dateLabel(forecast.latest)}`,
          description: timeline?.task_key ? "明确关联的门禁里程碑预测" : "项目计划完成时间预测；尚未关联门禁里程碑" },
        实际: { label: dateLabel(timeline?.actual ?? null) },
      },
      // Raw instants for the timeline; each of the four times stays its own mark.
      milestones: { baseline: timeline?.baseline?.latest_finish ?? null, forecastEarliest: forecast.earliest, forecastLatest: forecast.latest, actual: timeline?.actual ?? null },
    };
  });
  function open(id: string, action: (categoryId: string, projectId: string) => void) {
    const entry = source.find(item => item.project.id === id);
    if (entry) {
      rememberPortfolioProject(api, principalId, entry);
      action(entry.category.id, entry.project.id);
    }
  }
  const retry = <Button size="sm" variant="outline" onClick={() => { clearBrowserReadCache(); setReload(value => value + 1); }}>重新读取</Button>;
  const previewRows = !current && hintProjects?.length ? hintProjects : null;
  return <ProjectDirectoryView entries={entries}
    onOpenProject={id => open(id, onOpenProject)} onOpenPlan={id => open(id, onOpenPlan)} onStartProposal={onStartProposal}
    timeline={<ProjectTimeline entries={source} onOpen={entry => { rememberPortfolioProject(api, principalId, entry); onOpenProject(entry.category.id, entry.project.id); }} onOpenPlan={entry => { rememberPortfolioProject(api, principalId, entry); onOpenPlan(entry.category.id, entry.project.id); }}/>}
    initialView={initialView} onViewChange={name => setNeedsDirectory(name !== "驾驶舱")} cockpit={<ProjectManagerCockpit api={api} principalId={principalId} onOpenProject={onOpenProject}/>}>
    {error && <div className="workspace-read-error" role="alert"><p>{error}</p>{retry}</div>}
    {!current && !previewRows && <ListSkeleton label="正在读取项目…" rows={3}/>}
    {previewRows && <div>
      <p className="subtle" role="status">正在读取项目阶段和计划…</p>
      <ul className="workspace-rows" aria-label="项目列表">{previewRows.map(entry => <li key={entry.project.id}><button type="button" className="workspace-row" onClick={() => onOpenProject(entry.category.id, entry.project.id)}>
        <span className="workspace-row-lead"><Dot tone="hollow"/></span>
        <span className="workspace-row-main"><span className="workspace-row-title">{entry.project.name}</span><span className="workspace-row-sub">{entry.product.name === entry.project.name ? entry.category.name : `${entry.category.name} / ${entry.product.name}`}</span></span>
      </button></li>)}</ul>
    </div>}
    {!!portfolio?.readErrors.length && <div className="workspace-read-error" role="status">{portfolio.readErrors.map(item => <p key={item.path}>部分范围暂不可读：{item.message}</p>)}{retry}</div>}
    {portfolio && !source.length && !portfolio.readErrors.length && <div className="workspace-empty" role="status">
      <p>{onStartProposal ? "还没有项目。立项书通过立项评审后，项目会自动出现在这里。" : "还没有你可见的项目。加入项目团队后，项目会出现在这里；需要加入时请联系项目负责人或管理员。"}</p>
      {onStartProposal && <Button variant="outline" onClick={onStartProposal}>去立项书</Button>}
    </div>}
  </ProjectDirectoryView>;
}
