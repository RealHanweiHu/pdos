"use client";

import { useCallback, useMemo, useState } from "react";
import { ArrowRight, CaretDown } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { RetainedSheet } from "@/components/ui/detail-sheet";
import { Workspace } from "@/features/shell/workspace";
import { detailViewPanels, moreViewPanels, viewPanels, professionalViews, type ProfessionalView } from "@/lib/project-workspace-navigation";
import type { browserApi } from "@/lib/browser-api";
import { ProjectCertificates } from "./project-certificates";
import { ProjectFiles } from "./project-files";
import { projectWorkspaceHref } from "@/lib/project-workspace-navigation";
import { ProjectIssues } from "./project-tracking";
import { ToolingProgress } from "./tooling-progress";
import { toolingProgressPath } from "./lib/tooling-progress";
import { ProjectBuildSummary } from "./project-build-summary";
import { ProjectBuildEngineering } from "./project-build-engineering";
import { ProjectManufacturingPreparation } from "./project-manufacturing-preparation";
import { ProjectPilots } from "./project-pilots";
import { ProjectReleasePackages } from "./project-release-packages";
import { ProjectExternalHandoffs } from "./project-external-handoffs";
import { categoryTransport } from "@/lib/category-transport";
import { recordPanels, type ProfessionalTarget } from "@/lib/professional-records";
import { ProfessionalTargetContext } from "./professional-target";
import { ProjectProfessionalRecords } from "./project-professional-records";
import styles from "./project-professional.module.css";

const summaries: Partial<Record<string, typeof ProjectBuildEngineering>> = { build: ProjectBuildEngineering, manufacturing: ProjectManufacturingPreparation, pilots: ProjectPilots, packages: ProjectReleasePackages, external: ProjectExternalHandoffs, exceptions: ProjectReleasePackages };

export function ProjectProfessional({ view, categoryId, productId, projectId, principalId, api, readVersion, productName = "当前型号", canCreateBuild = false, initialPanel = "", active = true, onSaved, onAskPai }: {
  view: ProfessionalView; categoryId: string; productId: string; projectId: string;
  principalId: string; api: typeof browserApi; readVersion: number; productName?: string; canCreateBuild?: boolean; initialPanel?: string; active?: boolean; onSaved?: () => void; onAskPai?: (prompt?: string) => void;
}) {
  const [selected, setSelected] = useState<Record<string, string>>({ [view]: initialPanel });
  const [routePanel, setRoutePanel] = useState(`${view}:${initialPanel}`);
  if (routePanel !== `${view}:${initialPanel}`) {
    setRoutePanel(`${view}:${initialPanel}`);
    if (initialPanel) setSelected(current => ({ ...current, [view]: initialPanel }));
  }
  const scoped = useMemo(() => categoryTransport(categoryId, api), [categoryId, api]);
  const [intent, setIntent] = useState(() => {
    const params = typeof window === "undefined" ? new URLSearchParams() : new URLSearchParams(window.location.search);
    const target: ProfessionalTarget = {};
    for (const key of ["build","request","run","issue","change","feedback","publication"] as const) { const value=params.get(key); if(value && /^[0-9a-f-]{36}$/i.test(value))target[key]=value; }
    return {target,serial:0};
  });
  const routeTargetKey = typeof window === "undefined" ? "" : ["build","request","run","issue","change","feedback","publication"].map(key => new URLSearchParams(window.location.search).get(key) ?? "").join(":");
  const [seenTargetKey, setSeenTargetKey] = useState(routeTargetKey);
  if (seenTargetKey !== routeTargetKey) {
    setSeenTargetKey(routeTargetKey);
    const params = new URLSearchParams(window.location.search), target: ProfessionalTarget = {};
    for (const key of ["build","request","run","issue","change","feedback","publication"] as const) { const value=params.get(key); if(value && /^[0-9a-f-]{36}$/i.test(value))target[key]=value; }
    setIntent(previous=>({target,serial:previous.serial+1}));
  }
  const definition = professionalViews[view];
  const morePanels = moreViewPanels(view);
  const detailPanels = detailViewPanels(view);
  const panels = viewPanels(view);
  const panel = panels.find(([id]) => id === selected[view])?.[0] ?? definition.panels[0][0];
  const panelLabel = panels.find(([id]) => id === panel)?.[1] ?? definition.title;
  const detail = detailPanels.some(([id]) => id === panel);
  const activeMore = morePanels.find(([id]) => id === panel);
  const Summary = summaries[panel as keyof typeof summaries];
  // Panels with a compact summary or record list keep their long professional
  // forms in the shared right-side drawer, opened only on demand (D40).
  const listed = !!Summary || recordPanels.has(panel);
  const inline = panel !== "certificates" && panel !== "project-issues" && panel !== "summary" && panel !== "tooling" && panel !== "files" && !listed;
  const [drawer, setDrawer] = useState<{ open: boolean; panel: string }>(() => ({ open: !!initialPanel && Object.keys(intent.target).length > 0 && (!!summaries[initialPanel as keyof typeof summaries] || recordPanels.has(initialPanel)), panel: initialPanel }));
  const [drawerVisited, setDrawerVisited] = useState(drawer.open);
  if (drawer.open && !drawerVisited) setDrawerVisited(true);
  const [inlineVisited, setInlineVisited] = useState(inline);
  if (inline && !inlineVisited) setInlineVisited(true);
  const [savedVersion, setSavedVersion] = useState(0);
  const saved = useCallback(() => { setSavedVersion(value => value + 1); onSaved?.(); }, [onSaved]);
  const scope = { categoryId, productId, projectId, principalId, api, readVersion: readVersion + savedVersion };
  const drawerLabel = panels.find(([id]) => id === drawer.panel)?.[1] ?? definition.title;
  function choose(value: string) {
    setSelected(current => ({ ...current, [view]: value }));
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      params.set("projectView", view); params.set("panel", value);
      window.history.replaceState(null, "", `?${params}`);
    }
  }
  function createBuild() { setDrawer({ open: true, panel: "build" }); }
  function openDrawer() { setDrawer({ open: true, panel }); }
  function editRecord(target:ProfessionalTarget) {
    setIntent(previous=>({target,serial:previous.serial+1})); setDrawer({ open: true, panel });
    const params=new URLSearchParams(window.location.search);
    for(const key of ["build","request","run","issue","change","feedback","publication"] as const) { params.delete(key); if(target[key])params.set(key,target[key]!); }
    window.history.replaceState(null,"",`?${params}`);
  }
  return <ProfessionalTargetContext.Provider value={intent}><section className={styles.surface} aria-label={definition.title}>
    <header className={`${styles.heading} ${styles.headingRow}`} data-empty={!listed || undefined}><div><h2 className="sr-only">{definition.title}</h2></div>{listed && <Button size="sm" variant="outline" aria-haspopup="dialog" aria-label={`办理${panelLabel}`} onClick={openDrawer}>办理<ArrowRight size={13}/></Button>}</header>
    {detail
      ? <nav className={styles.tabs} aria-label={`${definition.title}视图`}><button type="button" onClick={() => choose(definition.panels[0][0])}>← 返回{definition.panels[0][1]}</button>{detailPanels.map(([id, label]) => <button type="button" key={id} aria-pressed={panel === id} onClick={() => choose(id)}>{label}</button>)}</nav>
      : (definition.panels.length > 1 || morePanels.length > 0) && <nav className={styles.tabs} aria-label={`${definition.title}视图`}>{definition.panels.map(([id, label]) => <button type="button" key={id} aria-pressed={panel === id} onClick={() => choose(id)}>{label}</button>)}{morePanels.length > 0 && <details className={styles.morePanels} onKeyDown={event => { if (event.key === "Escape") { event.currentTarget.open = false; event.currentTarget.querySelector("summary")?.focus(); } }} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false; }}><summary data-active={activeMore ? "true" : undefined} aria-label={activeMore ? `${activeMore[1]}，更多办理` : "更多办理"}>{activeMore ? activeMore[1] : "更多办理"}<CaretDown size={12} aria-hidden="true"/></summary><div>{morePanels.map(([id, label]) => <button type="button" key={id} aria-current={panel === id ? "page" : undefined} onClick={event => { choose(id); const menu = event?.currentTarget.closest("details"); menu?.removeAttribute("open"); }}>{label}</button>)}</div></details>}</nav>}
    {panel === "project-issues" && <ProjectIssues key={JSON.stringify([principalId, categoryId, productId, projectId])} api={scoped} path={`v1/products/${productId}/projects/${projectId}/tracking`} readVersion={scope.readVersion} principalId={principalId} onOpenQuality={issue => { setIntent(previous => ({ target: { issue }, serial: previous.serial + 1 })); const params = new URLSearchParams(window.location.search); params.set("issue", issue); window.history.replaceState(null, "", `?${params}`); choose("quality"); }}/>}
    {panel === "tooling" && <ToolingProgress key={JSON.stringify([principalId, categoryId, productId, projectId])} api={scoped} path={toolingProgressPath(productId, projectId)} readVersion={scope.readVersion} tasksHref={projectWorkspaceHref(categoryId, productId, projectId, "tasks")} waitsHref={projectWorkspaceHref(categoryId, productId, projectId, "tasks", "waits")} buildsHref={projectWorkspaceHref(categoryId, productId, projectId, "builds", "tool-trials")}/>}
    {panel === "certificates" && <ProjectCertificates key={JSON.stringify([principalId, categoryId, productId, projectId, scope.readVersion])} api={scoped} productId={productId} projectId={projectId} onSaved={saved}/>}
    {panel === "files" && <ProjectFiles api={api} categoryId={categoryId} productId={productId} projectId={projectId} productName={productName} manageHref={projectWorkspaceHref(categoryId, productId, projectId, "docs", "originals")} onUpload={() => { const params = new URLSearchParams(window.location.search); params.set("upload", "1"); window.history.replaceState(null, "", `?${params}`); choose("originals"); }}/>}
    {panel === "summary" && <ProjectBuildSummary {...scope} onCreate={canCreateBuild ? createBuild : undefined} initialBuild={intent.target.build}/>}
    {recordPanels.has(panel) && <ProjectProfessionalRecords key={`${projectId}:${panel}`} api={scoped} productId={productId} projectId={projectId} panel={panel} readVersion={readVersion + savedVersion} initialBuild={intent.target.build} onCreateBuild={canCreateBuild ? createBuild : undefined} onEdit={editRecord}/>}
    {Summary && <Summary {...scope}/>}
    {(inlineVisited || inline) && <div className={styles.body} hidden={!inline}>
      <Workspace key={`inline:${principalId}:${categoryId}:${productId}:${projectId}`} categoryId={categoryId} projectId={projectId} fixedProductId={productId} active={active && inline} onSaved={saved} onAskPai={onAskPai} embeddedPanel={inline ? panel : ""}/>
    </div>}
    {(drawerVisited || drawer.open) && <RetainedSheet open={drawer.open} title={drawer.panel === "build" ? "工程配置与试制轮次" : drawerLabel} onClose={() => setDrawer(current => ({ ...current, open: false }))}>
      <div id="project-professional-editor" className={styles.body}>
        <Workspace key={`drawer:${principalId}:${categoryId}:${productId}:${projectId}`} categoryId={categoryId} projectId={projectId} fixedProductId={productId} active={active && drawer.open} onSaved={saved} onAskPai={onAskPai} embeddedPanel={drawer.open ? drawer.panel : ""}/>
      </div>
    </RetainedSheet>}
  </section></ProfessionalTargetContext.Provider>;
}
