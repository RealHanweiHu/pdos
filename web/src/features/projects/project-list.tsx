"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { ListSkeleton } from "@/components/ui/list-states";
import { Dot } from "@/components/ui/list-rows";
import { readPortfolio, readProjectIndex, type ProjectIndexEntry, type Portfolio } from "@/lib/portfolio-reads";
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

export function ProjectList({ api, principalId = "", onOpenProject, onOpenPlan = onOpenProject, onStartProposal, initialView: givenView }: {
  api: typeof browserApi; principalId?: string; initialView?: string;
  onOpenProject: (categoryId: string, projectId: string) => void;
  onOpenPlan?: (categoryId: string, projectId: string) => void;
  onStartProposal?: () => void;
}) {
  // U12: a refresh or a shared link reopens the view named in the address.
  const [initialView] = useState(() => givenView ?? (typeof window === "undefined" ? undefined : directoryView(window.location.search)));
  const [needsDirectory, setNeedsDirectory] = useState(initialView !== "驾驶舱");
  const [reading, setReading] = useState<{ api: typeof browserApi; scope: string; portfolio: Portfolio | null; index: ProjectIndexEntry[] | null; error: string; portfolioError: string } | null>(null);
  const [reload, setReload] = useState(0);
  const scope = JSON.stringify([principalId, reload]);
  const current = reading?.api === api && reading.scope === scope ? reading : null;
  const portfolio = current?.portfolio ?? null, error = current?.error ?? "", portfolioError = current?.portfolioError ?? "";
  useEffect(() => {
    let active = true;
    if (!needsDirectory) return;
    async function load() {
      let portfolioDone = false;
      let loadedIndex: ProjectIndexEntry[] | null = null;
      // Start the fast index and full portfolio reads in parallel so full stage/plan details
      // do not wait for an extra round-trip after the quick project list arrives, and render
      // each index page as soon as it arrives so large lists are clickable immediately.
      const indexReq = readProjectIndex(api, "navigation", partial => {
        if (!active || portfolioDone) return;
        loadedIndex = partial.projects;
        setReading({ api, scope, portfolio: null, index: partial.projects, error: "", portfolioError: "" });
      });
      const portfolioReq = readPortfolio(api);
      void portfolioReq.catch(() => undefined);
      let indexError: Error | null = null;
      try {
        const index = await indexReq;
        if (!active) return;
        if (!index.projects.length) {
          portfolioDone = true;
          setReading({ api, scope, portfolio: { ...index, categories: [], projects: [] }, index: null, error: "", portfolioError: "" });
          return;
        }
        loadedIndex = index.projects;
        if (!portfolioDone) {
          setReading({ api, scope, portfolio: null, index: index.projects, error: "", portfolioError: "" });
        }
      } catch (failure) {
        indexError = failure as Error;
      }
      try {
        const portfolio = await portfolioReq;
        portfolioDone = true;
        if (active) setReading({ api, scope, portfolio, index: null, error: "", portfolioError: "" });
      } catch (failure) {
        if (!active) return;
        const message = (failure as Error).message;
        if (loadedIndex?.length) {
          // Keep already-loaded clickable index rows on screen instead of wiping the list on 503.
          setReading({ api, scope, portfolio: null, index: loadedIndex, error: "", portfolioError: message });
        } else {
          setReading({ api, scope, portfolio: null, index: null, error: indexError?.message || message, portfolioError: "" });
        }
      }
    }
    void load();
    return () => { active = false; };
  }, [api, scope, needsDirectory]);

  const source = portfolio?.projects ?? [];
  const entries: ProjectDirectoryEntry[] = source.map(entry => {
    const forecast = projectForecast(entry);
    const governance = entry.project.governance, timeline = governance?.timeline;
    const commitments = timeline?.commitments.filter(c => c.promised_at) ?? [];
    return {
      id: entry.project.id, name: entry.project.name, phase: governance?.current_stage?.name ?? (governance?.completed ? "阶段已完成" : null), health: governance?.health.label ?? null,
      stages: governance?.stages.map(s => s.name), at: governance?.stages.findIndex(s => s.status === "current"),
      lead: projectOwner(entry), next: governance?.next_gate_name ?? null, gateDates: commitments.length || timeline?.forecast?.latest_finish ? [commitments.length ? `承诺 ${commitments.map(c => dateLabel(c.promised_at)).join("、")}` : "", timeline?.forecast?.latest_finish ? `预测 ${dateLabel(timeline.forecast.latest_finish)}` : ""].filter(Boolean).join(" · ") : "日期未定",
      note: entry.project.latest_status_update?.fact_summary || entry.project.purpose,
      statusUpdateMissing: entry.project.status_update_missing === true,
      dates: {
        基线: { label: dateLabel(timeline?.baseline?.latest_finish ?? null) },
        预测: { label: forecast.earliest === forecast.latest ? dateLabel(forecast.latest) : `${dateLabel(forecast.earliest)} — ${dateLabel(forecast.latest)}`,
          description: timeline?.task_key ? "明确关联的门禁里程碑预测" : "项目计划完成时间预测；尚未关联门禁里程碑" },
        承诺: { label: commitments.map(c => dateLabel(c.promised_at)).join("、") || "未提供", description: "各责任人对接收者的原承诺分别保留" }, 实际: { label: dateLabel(timeline?.actual ?? null) },
      },
      // Raw instants for the timeline; each of the four times stays its own mark.
      milestones: { baseline: timeline?.baseline?.latest_finish ?? null, forecastEarliest: forecast.earliest, forecastLatest: forecast.latest, commitments: commitments.map(c => c.promised_at!), actual: timeline?.actual ?? null },
    };
  });
  function open(id: string, action: (categoryId: string, projectId: string) => void) {
    const entry = source.find(item => item.project.id === id);
    if (entry) action(entry.category.id, entry.project.id);
  }
  const retry = <Button size="sm" variant="outline" onClick={() => { clearBrowserReadCache(); setReload(value => value + 1); }}>重新读取</Button>;
  return <ProjectDirectoryView entries={entries}
    onOpenProject={id => open(id, onOpenProject)} onOpenPlan={id => open(id, onOpenPlan)} onStartProposal={onStartProposal}
    timeline={<ProjectTimeline entries={source} onOpen={entry => onOpenProject(entry.category.id, entry.project.id)} onOpenPlan={entry => onOpenPlan(entry.category.id, entry.project.id)}/>}
    initialView={initialView} onViewChange={name => setNeedsDirectory(name !== "驾驶舱")} cockpit={<ProjectManagerCockpit api={api} principalId={principalId} onOpenProject={onOpenProject}/>}>
    {error && <div className="workspace-read-error" role="alert"><p>{error}</p>{retry}</div>}
    {!current && <ListSkeleton label="正在读取项目…" rows={3}/>}
    {current?.index && <div>
      {portfolioError
        ? <div className="workspace-read-error" role="status"><p>项目阶段和计划暂不可读（{portfolioError}），仍可直接打开下列项目。</p>{retry}</div>
        : <p className="subtle" role="status">正在读取项目阶段和计划…</p>}
      <ul className="workspace-rows" aria-label="项目列表">{current.index.map(entry => <li key={entry.project.id}><button type="button" className="workspace-row" onClick={() => onOpenProject(entry.category.id, entry.project.id)}>
        <span className="workspace-row-lead"><Dot tone="hollow"/></span>
        <span className="workspace-row-main"><span className="workspace-row-title">{entry.project.name}</span><span className="workspace-row-sub">{entry.product.name === entry.project.name ? entry.category.name : `${entry.category.name} / ${entry.product.name}`}</span></span>
      </button></li>)}</ul>
    </div>}
    {!!portfolio?.readErrors.length && <div className="workspace-read-error" role="status">{portfolio.readErrors.map(item => <p key={item.path}>部分范围暂不可读：{item.message}</p>)}{retry}</div>}
    {portfolio && !source.length && !portfolio.readErrors.length && <div className="workspace-empty" role="status">
      <p>{onStartProposal ? "还没有项目。提案通过 G0 立项评审后，项目会自动出现在这里。" : "还没有你可见的项目。加入项目团队后，项目会出现在这里；需要加入时请联系项目负责人或管理员。"}</p>
      {onStartProposal && <Button variant="outline" onClick={onStartProposal}>去立项提案</Button>}
    </div>}
  </ProjectDirectoryView>;
}
