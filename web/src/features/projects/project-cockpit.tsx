"use client";

import { useEffect, useState } from "react";
import { ArrowClockwise, ArrowLeft } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { ListSkeleton } from "@/components/ui/list-states";
import { consumePortfolioProject, findProject, forgetPortfolioProject, knownPortfolioProject, knownProjectProduct, readPortfolio, type Portfolio, type PortfolioProject } from "@/lib/portfolio-reads";
import type { GlobalLocation } from "@/lib/global-navigation";
import { clearBrowserReadCache, type browserApi } from "@/lib/browser-api";
import { readProjectOverview } from "@/lib/project-cockpit";
import { projectActivityPath } from "./lib/project-activity";
import type { ProjectViewId } from "@/lib/project-workspace-navigation";
import { ProjectWorkspace } from "./project-workspace";
import { ProjectList } from "./project-list";

import type { PaiContext } from "@/features/xiaopai/pai-rail";
import { writePaiComposerDraft } from "@/features/xiaopai/use-session-draft";

type Api = typeof browserApi;


export function ProjectCockpit({ api, session, location, hintProductId, initialEntry, onOpenProject, onOpenOverview, onOpenWorkbench, onOpenRun, onAskPai, initialView = "now" }: {
  initialView?: ProjectViewId;
  hintProductId?: string;
  /** Clicked list entry rendered immediately while fresh project detail loads (D903). */
  initialEntry?: PortfolioProject;
  api: Api; session: { name: string; principal_id: string }; location: GlobalLocation;
  onOpenProject: (categoryId: string, projectId: string) => void;
  onOpenOverview: () => void;
  onAskPai?: (context: PaiContext) => void;
  onOpenWorkbench: (categoryId: string, productId: string, projectId: string) => void;
  onOpenRun?: (runId: string, categoryId: string) => void;
}) {
  const [reload, setReload] = useState(0);
  const scope = JSON.stringify([session.principal_id, location.categoryId, location.projectId, reload]);
  const place = JSON.stringify([session.principal_id, location.categoryId, location.projectId]);
  const [reading, setReading] = useState<{ scope: string; place: string; api: Api; portfolio: Portfolio | null; error: string } | null>(null);
  const current = reading?.scope === scope && reading.api === api ? reading : null;
  // D669: a refresh of the same project keeps the open page (and its current tab) on
  // screen until the new reading arrives, instead of remounting it at its first tab.
  const refreshing = !current && reading?.place === place && reading.api === api && reading.portfolio ? reading : null;
  const portfolio = current?.portfolio ?? refreshing?.portfolio ?? null, error = current?.error ?? "";
  const now = new Date();
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const found = location.projectId && portfolio ? findProject(portfolio, location.projectId) : undefined;
  const fetchedEntry = found && (!location.categoryId || found.category.id === location.categoryId) ? found : undefined;
  // D903: render immediately from the clicked list entry while project detail loads in parallel.
  const candidateSeed = reload === 0 && location.projectId && !current && !refreshing
    ? (initialEntry && initialEntry.project.id === location.projectId ? initialEntry : knownPortfolioProject(api, session.principal_id, location.projectId))
    : undefined;
  const seedEntry = candidateSeed && (!location.categoryId || candidateSeed.category.id === location.categoryId) ? candidateSeed : undefined;
  const entry = fetchedEntry ?? seedEntry;
  const seedProductId = seedEntry?.product.id;
  useEffect(() => {
    let active = true;
    if (!location.projectId) return;
    // D903: warm project overview AND activity in parallel with project detail whenever productId
    // is known (from clicked list entry, navigation state, or URL), instead of waiting for detail.
    if (initialView === "now" && location.categoryId) {
      const search = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
      const urlProductId = search?.get("product") ?? null;
      const productId = urlProductId || hintProductId || seedProductId || knownProjectProduct(location.projectId) || "";
      if (productId && /^[a-f0-9-]{36}$/i.test(productId) && /^[a-f0-9-]{36}$/i.test(location.categoryId) && /^[a-f0-9-]{36}$/i.test(location.projectId)) {
        void readProjectOverview(api, { categoryId: location.categoryId, productId, projectId: location.projectId }).catch(() => undefined);
        if (!search?.get("thread") && /^[a-f0-9-]{36}$/i.test(session.principal_id)) {
          void api<unknown>(projectActivityPath({ categoryId: location.categoryId, productId, projectId: location.projectId, principalId: session.principal_id })).catch(() => undefined);
        }
      }
    }
    void readPortfolio(api, location.projectId, reload === 0 ? {
      onStale: stale => {
        if (active) setReading(old => old?.scope === scope && old.api === api && old.portfolio ? old : { scope, place, api, portfolio: stale, error: "" });
      },
    } : undefined).then(next => {
      consumePortfolioProject(api, session.principal_id, location.projectId);
      const matched = findProject(next, location.projectId);
      if (!matched || (location.categoryId && matched.category.id !== location.categoryId)) {
        forgetPortfolioProject(api, session.principal_id, location.projectId);
      }
      if (!active) return;
      setReading({ scope, place, api, portfolio: next, error: "" });
    }).catch(failure => {
      forgetPortfolioProject(api, session.principal_id, location.projectId);
      if (active) setReading({ scope, place, api, portfolio: null, error: (failure as Error).message });
    });
    return () => {
      active = false;
      consumePortfolioProject(api, session.principal_id, location.projectId);
    };
  }, [api, location.projectId, location.categoryId, session.principal_id, initialView, hintProductId, seedProductId, scope, place, reload]);

  const triggerRefresh = () => { clearBrowserReadCache(); setReload(value => value + 1); };
  const refresh = <Button variant="outline" className="mb-4" onClick={triggerRefresh}><ArrowClockwise/>刷新</Button>;
  if (!location.projectId) return <ProjectList api={api} principalId={session.principal_id} onOpenProject={onOpenProject} initialView="驾驶舱"/>;
  if (error) return <><div className="workspace-page-heading flex-col sm:flex-row"><div className="min-w-0"><h1>项目驾驶舱</h1><p>读取失败。</p></div></div><p role="alert" className="workspace-read-error">{error}</p>{refresh}</>;
  if (!portfolio && !entry) return <ListSkeleton label="正在读取项目经营总览…" heading rows={4}/>;
  if (location.projectId && !entry) return <>
    <div className="workspace-page-heading flex-col sm:flex-row"><div className="min-w-0"><h1>项目驾驶舱</h1><p>此项目当前不可见或已移除；仅显示本人权限内项目。</p></div></div>
    <Button variant="outline" onClick={onOpenOverview}><ArrowLeft/>返回经营总览</Button>
  </>;
  if (entry) return <ProjectWorkspace initialView={initialView} onAskPai={entry.project.can_ask_pai && onAskPai ? (prompt?: string) => {
    if (typeof prompt === "string" && prompt.trim()) {
      writePaiComposerDraft(session.principal_id, `${entry.category.id}:${entry.product.id}::${entry.project.id}`, null, prompt.trim());
    }
    onAskPai({ categoryId: entry.category.id, productId: entry.product.id, projectId: entry.project.id, projectName: entry.project.name, sources: [], ...(typeof prompt === "string" && prompt.trim() ? { promptRevision: Date.now() } : {}) });
  } : undefined} entry={entry} api={api} session={session} today={today} onBack={onOpenOverview} onOpenWorkbench={onOpenWorkbench} onOpenRun={onOpenRun} readAt={portfolio?.asOf} readVersion={reload} onRefresh={triggerRefresh} />;
  return null;
}
