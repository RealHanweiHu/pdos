"use client";

import { useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { Button } from "@/components/ui/button";
import { ListSkeleton } from "@/components/ui/list-states";
import { ArrowClockwise, CaretDown, CaretRight, Sparkle } from "@phosphor-icons/react";
import type { PortfolioProject } from "@/lib/portfolio-reads";
import { projectOwner } from "@/features/projects/lib/project-presentation";
import type { browserApi } from "@/lib/browser-api";
import { categoryTransport } from "@/lib/category-transport";
import { useCreateIntent } from "@/features/shell/use-create-intent";
import { ProjectActivity } from "./project-activity";
import { ProjectDiscussions, ProjectNotificationSettings } from "./project-discussions";
import { OverviewFeed, ProjectOverviewView } from "./project-overview";
import { ScopeNotesSection } from "@/features/scope-notes/scope-notes-section";
import { projectViews as tabs, isProfessionalView, type ProjectViewId, type ProfessionalView } from "@/lib/project-workspace-navigation";
import styles from "./project-views.module.css";

const tabLoading = () => <ListSkeleton label="正在载入视图…" rows={4}/>;

// Keep heavy non-overview tabs and professional engineering/build/release views out of the project overview chunk.
const ProjectProfessional = dynamic(
  () => import("./project-professional").then(module => module.ProjectProfessional),
  { loading: () => <ListSkeleton label="正在载入专业工作区…" rows={4}/> },
);
const ProjectGovernance = dynamic(() => import("./project-governance").then(m => m.ProjectGovernance), { loading: tabLoading });
const ProjectPlanResources = dynamic(() => import("./project-plan-resources").then(m => m.ProjectPlanResources), { loading: tabLoading });
const ProjectWork = dynamic(() => import("./project-work").then(m => m.ProjectWork), { loading: tabLoading });
const ConnectedProjectPlanning = dynamic(() => import("./connected-project-planning").then(m => m.ConnectedProjectPlanning), { loading: tabLoading });
const ProjectTeam = dynamic(() => import("./project-team").then(m => m.ProjectTeam), { loading: tabLoading });
const ProjectMeetings = dynamic(() => import("./project-meetings").then(m => m.ProjectMeetings), { loading: tabLoading });

type Props = {
  initialView?: ProjectViewId;
  onAskPai?: (prompt?: string) => void;
  api: typeof browserApi; onRefresh?: () => void; readAt?: string | null; readVersion?: number;
  entry: PortfolioProject; session: { name: string; principal_id: string }; today: string;
  onBack: () => void;
  onOpenWorkbench: (categoryId: string, productId: string, projectId: string) => void;
  onOpenRun?: (runId: string, categoryId: string) => void;
};
type Tab = ProjectViewId;

export function ProjectWorkspace({ entry, api, session, onOpenRun, onAskPai, onRefresh, readVersion = 0, initialView = "now" }: Props) {
  const [tab, setTab] = useState<Tab>(initialView);
  const [lastProfessional, setLastProfessional] = useState<ProfessionalView | null>(isProfessionalView(initialView) ? initialView : null);
  const [routeView, setRouteView] = useState(initialView);
  if (routeView !== initialView) {
    setRouteView(initialView); setTab(initialView);
    if (isProfessionalView(initialView)) setLastProfessional(initialView);
  }
  // P252: “本周项目周报” in 要我决定 links here with panel=status_update and opens the drafted editor.
  const [writingUpdate, setWritingUpdate] = useState(() => typeof window !== "undefined" && new URLSearchParams(window.location.search).get("panel") === "status_update");
  const [autoDraft] = useState(writingUpdate);
  // ⌘K 的“写项目周报”打开同一个具名周报编辑区；是否可写仍由编辑区按服务器成员资格判定。
  useCreateIntent("status_update", "ready", () => setWritingUpdate(true));
  function chooseTab(next: Tab, options?: { panel?: string | null; taskId?: string | null }) {
    setTab(next);
    if (isProfessionalView(next)) setLastProfessional(next);
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      params.set("projectView", next);
      if (options?.panel) params.set("panel", options.panel); else params.delete("panel");
      if (next === "tasks" && options?.taskId) params.set("task", options.taskId);
      else if (next !== "tasks") params.delete("task");
      window.history.replaceState(null, "", `?${params}`);
    }
  }
  // D809 U12: the plan's sub-view is in the address (panel=resources|commitments), so a refresh or a shared link opens it.
  const [planView, setPlanView] = useState<"milestones" | "resources" | "commitments">(() => {
    const panel = typeof window !== "undefined" && initialView === "plan" ? new URLSearchParams(window.location.search).get("panel") : null;
    return panel === "commitments" || panel === "resources" ? panel : "milestones";
  });
  const [visitedMilestones, setVisitedMilestones] = useState(() => planView === "milestones");
  const [visitedPlanWork, setVisitedPlanWork] = useState(() => planView !== "milestones");
  function choosePlanView(next: "milestones" | "resources" | "commitments") {
    setPlanView(next);
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      if (next === "milestones") params.delete("panel"); else params.set("panel", next);
      if (`?${params}` !== window.location.search) window.history.replaceState(null, "", `?${params}`);
    }
    if (next === "milestones") setVisitedMilestones(true);
    else setVisitedPlanWork(true);
  }
  const { project, category, product } = entry;
  const scoped = useMemo(() => categoryTransport(category.id, api), [category.id, api]);
  const governance = project.governance;
  const stage = governance?.current_stage;
  const trialStage = /evt|dvt|pvt|试模|试产|验证|量产/i.test(`${stage?.key ?? ""} ${stage?.name ?? ""}`);
  const primary = tabs.filter(item => ["now", "tasks", "plan", "docs", "issues", trialStage ? "builds" : "prep"].includes(item.id));
  // U22/F8: a view that is not built yet is not offered in 更多; its page stays for old links.
  const more = tabs.filter(item => !primary.includes(item) && (!("planned" in item) || item.id === tab));
  const moreLabel = more.find(item => item.id === tab)?.label ?? "更多";
  const owner = project.owner_id === session.principal_id ? `${session.name}（本人）` : projectOwner(entry);
  // A followed discussion link (?thread=…) opens the overview's 讨论 feed on that thread.
  const linkedThread = typeof window === "undefined" ? null : new URLSearchParams(window.location.search).get("thread");
  // 概览的“去办理/查看”只定位到原记录所在的视图，不在概览执行命令；若带 taskId 则直达对应任务抽屉。
  function openFromOverview(view: string, panel?: string | null, taskId?: string | null) {
    const next = tabs.find(item => item.id === view)?.id ?? "tasks";
    if (next === "plan") choosePlanView(panel === "commitments" ? "commitments" : panel === "resources" ? "resources" : "milestones");
    chooseTab(next, { panel, taskId });
  }

  return <div className={styles.workspace}>
    <header className={styles.workspaceHead}>
      <div className={styles.workspaceTitle}>
        <div className={styles.projectIdentity}>
          <h1>{project.name}</h1>
          <p className={styles.projectMeta}>
            <button type="button" className={styles.stageLink} onClick={() => chooseTab("gates")}>{governance?.current_stage?.name ?? (governance?.completed ? "阶段已完成" : "阶段未设定")}<CaretRight size={11} aria-hidden="true"/></button>
            <span aria-hidden="true">·</span><span>{product.name === category.name || product.name === project.name ? category.name : `${category.name} / ${product.name}`}</span>
            <span aria-hidden="true">·</span><span>负责人 {owner}</span>
          </p>
        </div>
        <div className="workspace-page-actions">
          {onRefresh && <Button size="icon-xs" variant="ghost" aria-label="刷新项目" title="刷新项目" onClick={onRefresh}><ArrowClockwise/></Button>}
          {onAskPai && <Button size="sm" variant="ghost" onClick={() => onAskPai()}><Sparkle/>问小Pai</Button>}
        </div>
      </div>
    </header>
    <div className={styles.tabBar}><div className={styles.tabs} role="tablist" aria-label="项目工作区视图" onKeyDown={event => { if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return; event.preventDefault(); const visible = primary, index = visible.findIndex(item => item.id === tab), next = event.key === "Home" ? visible[0] : event.key === "End" ? visible[visible.length - 1] : visible[(index + (event.key === "ArrowRight" ? 1 : -1) + visible.length) % visible.length]; chooseTab(next.id); requestAnimationFrame(() => document.getElementById(`project-tab-${next.id}`)?.focus()); }}>{primary.map(item => <button type="button" role="tab" key={item.id} id={`project-tab-${item.id}`} aria-controls={`project-panel-${item.id}`} tabIndex={tab === item.id || !primary.some(t => t.id === tab) && item.id === "now" ? 0 : -1} aria-selected={tab === item.id} onClick={() => chooseTab(item.id)}>{item.label}</button>)}</div><details className={styles.more} onKeyDown={event => { if (event.key === "Escape") { event.currentTarget.open = false; event.currentTarget.querySelector("summary")?.focus(); } }} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false; }}><summary aria-label={moreLabel === "更多" ? "更多项目视图" : moreLabel + "，更多项目视图"} id="project-tab-more" data-active={!primary.some(t => t.id === tab)}>{moreLabel}<CaretDown size={12}/></summary><div>{more.map(item => <button type="button" key={item.id} id={`project-tab-${item.id}`} aria-current={tab === item.id ? "page" : undefined} onClick={event => { chooseTab(item.id); const menu = event?.currentTarget.closest("details"); menu?.removeAttribute("open"); if (menu) requestAnimationFrame(() => menu.querySelector("summary")?.focus()); }}>{item.label}{"planned" in item && item.planned && <span className={styles.plannedTag}>规划中</span>}</button>)}</div></details></div>
    <div id={`project-panel-${tab}`} role="tabpanel" aria-labelledby={primary.some(t => t.id === tab) ? `project-tab-${tab}` : "project-tab-more"} className={styles.workspaceBody}>
      {tab === "tasks" && <ProjectWork view="tasks" api={api} categoryId={category.id} productId={product.id} projectId={project.id} principalId={session.principal_id} productRevision={0} readVersion={readVersion} onRefresh={onRefresh} onAskPai={onAskPai} onOpenRun={onOpenRun ? id => onOpenRun(id, category.id) : undefined}/>}
      {tab === "now" && <ProjectOverviewView api={api} scope={{ categoryId: category.id, productId: product.id, projectId: project.id }} principalId={session.principal_id} readVersion={readVersion} onOpen={openFromOverview} onWriteUpdate={() => setWritingUpdate(true)}
        notifications={<ProjectNotificationSettings compact api={api} projectId={project.id}/>} initialFeed={linkedThread ? "discussions" : undefined}>
        <OverviewFeed id="activity" label="动态"><ProjectActivity compact limit={6} api={api} scope={{ categoryId: category.id, productId: product.id, projectId: project.id, principalId: session.principal_id }} readVersion={readVersion} onOpenRun={onOpenRun ? id => onOpenRun(id, category.id) : undefined}/></OverviewFeed>
        <OverviewFeed id="discussions" label="讨论"><ProjectDiscussions embedded notificationSettings={false} api={api} categoryId={category.id} productId={product.id} projectId={project.id} principalId={session.principal_id} readVersion={readVersion} initialThread={linkedThread} onOpenRun={onOpenRun ? id => onOpenRun(id, category.id) : undefined}/></OverviewFeed>
        <OverviewFeed id="notes" label="备忘"><ScopeNotesSection embedded categoryId={category.id} productId={product.id} anchor={{ kind: "project", id: project.id }} readVersion={readVersion}/></OverviewFeed>
      </ProjectOverviewView>}
      {tab === "meetings" && <ProjectMeetings onOpenOverview={() => chooseTab("now")} onOpenTasks={() => chooseTab("tasks")} onWriteUpdate={() => setWritingUpdate(true)}/>}
      {tab === "team" && <ProjectTeam api={api} categoryId={category.id} productId={product.id} projectId={project.id} principalId={session.principal_id} readVersion={readVersion}/>}
      {tab === "gates" && <ProjectGovernance api={api} categoryId={category.id} productId={product.id} projectId={project.id} principalId={session.principal_id} readVersion={readVersion} onSaved={onRefresh} onAskPai={onAskPai}/>}
      {tab === "plan" && <div className={styles.planView}><nav className="workspace-view-tabs" aria-label="计划视图">{([["milestones","里程碑"],["resources","资源需求"],["commitments","外部等待"]] as const).map(([id,label]) => <button key={id} aria-pressed={planView === id} onClick={() => choosePlanView(id)}>{label}</button>)}</nav>{visitedMilestones && <div hidden={planView !== "milestones"}><ConnectedProjectPlanning compact api={api} categoryId={category.id} productId={product.id} projectId={project.id} principalId={session.principal_id} onSaved={() => onRefresh?.()}/></div>}{visitedPlanWork && <div hidden={planView === "milestones"}>{planView === "resources" && <ProjectPlanResources api={scoped} productId={product.id} projectId={project.id} readVersion={readVersion}/>}<ProjectWork view="plan" planSection={planView === "resources" ? "resources" : "commitments"} api={api} categoryId={category.id} productId={product.id} projectId={project.id} principalId={session.principal_id} productRevision={0} readVersion={readVersion} onRefresh={onRefresh}/></div>}</div>}
      {lastProfessional && <div hidden={!isProfessionalView(tab)} className={styles.professionalSlot}><ProjectProfessional canCreateBuild={project.owner_id === session.principal_id} onSaved={onRefresh} onAskPai={onAskPai} productName={product.name} view={lastProfessional} categoryId={category.id} productId={product.id} projectId={project.id} principalId={session.principal_id} api={api} readVersion={readVersion} initialPanel={typeof window === "undefined" ? "" : new URLSearchParams(window.location.search).get("panel") ?? ""}/></div>}

    </div>
    {writingUpdate && <section className={styles.updateEditor} aria-label="写项目周报"><ProjectWork view="updates" autoDraft={autoDraft} onCloseEditor={() => setWritingUpdate(false)} api={api} categoryId={category.id} productId={product.id} projectId={project.id} principalId={session.principal_id} productRevision={0} readVersion={readVersion} onRefresh={onRefresh}/></section>}
  </div>;
}
