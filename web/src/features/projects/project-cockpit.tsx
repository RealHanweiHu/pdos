"use client";

import { useEffect, useState } from "react";
import { ArrowClockwise, ArrowLeft } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { ListSkeleton } from "@/components/ui/list-states";
import { findProject, knownProjectProduct, readPortfolio, type Portfolio } from "@/lib/portfolio-reads";
import type { GlobalLocation } from "@/lib/global-navigation";
import { clearBrowserReadCache, type browserApi } from "@/lib/browser-api";
import { readProjectOverview } from "@/lib/project-cockpit";
import type { ProjectViewId } from "@/lib/project-workspace-navigation";
import { ProjectWorkspace } from "./project-workspace";
import { ProjectList } from "./project-list";

import type { PaiContext } from "@/features/xiaopai/pai-rail";
import { writePaiComposerDraft } from "@/features/xiaopai/use-session-draft";

type Api = typeof browserApi;


export function ProjectCockpit({ api, session, location, hintProductId, onOpenProject, onOpenOverview, onOpenWorkbench, onOpenRun, onAskPai, initialView = "now" }: {
  initialView?: ProjectViewId;
  hintProductId?: string;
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
  const entry = found && (!location.categoryId || found.category.id === location.categoryId) ? found : undefined;
  useEffect(() => {
    let active = true;
    if (!location.projectId) return;
    // Warm project overview in parallel with portfolio when productId is known (either from
    // navigation state on normal project clicks or from the URL), so ProjectOverviewView hits
    // the in-flight browserApi cache instead of waiting sequentially.
    if (initialView === "now" && location.categoryId) {
      const urlProductId = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("product") : null;
      const productId = urlProductId || hintProductId || knownProjectProduct(location.projectId) || "";
      if (productId && /^[a-f0-9-]{36}$/i.test(productId)) {
        void readProjectOverview(api, { categoryId: location.categoryId, productId, projectId: location.projectId }).catch(() => undefined);
      }
    }
    void readPortfolio(api, location.projectId).then(next => { if (active) setReading({ scope, place, api, portfolio: next, error: "" }); }).catch(failure => { if (active) setReading({ scope, place, api, portfolio: null, error: (failure as Error).message }); });
    return () => { active = false; };
  }, [api, location.projectId, location.categoryId, initialView, hintProductId, scope, place]);

  const triggerRefresh = () => { clearBrowserReadCache(); setReload(value => value + 1); };
  const refresh = <Button variant="outline" className="mb-4" onClick={triggerRefresh}><ArrowClockwise/>刷新</Button>;
  if (!location.projectId) return <ProjectList api={api} principalId={session.principal_id} onOpenProject={onOpenProject} initialView="驾驶舱"/>;
  if (error) return <><div className="workspace-page-heading flex-col sm:flex-row"><div className="min-w-0"><h1>项目驾驶舱</h1><p>读取失败。</p></div></div><p role="alert" className="workspace-read-error">{error}</p>{refresh}</>;
  if (!portfolio) return <ListSkeleton label="正在读取项目经营总览…" heading rows={4}/>;
  if (location.projectId && !entry) return <>
    <div className="workspace-page-heading flex-col sm:flex-row"><div className="min-w-0"><h1>项目驾驶舱</h1><p>此项目当前不可见或已移除；仅显示本人权限内项目。</p></div></div>
    <Button variant="outline" onClick={onOpenOverview}><ArrowLeft/>返回经营总览</Button>
  </>;
  if (entry) return <ProjectWorkspace initialView={initialView} onAskPai={entry.project.can_ask_pai && onAskPai ? (prompt?: string) => {
    if (typeof prompt === "string" && prompt.trim()) {
      writePaiComposerDraft(session.principal_id, `${entry.category.id}:${entry.product.id}::${entry.project.id}`, null, prompt.trim());
    }
    onAskPai({ categoryId: entry.category.id, productId: entry.product.id, projectId: entry.project.id, projectName: entry.project.name, sources: [], ...(typeof prompt === "string" && prompt.trim() ? { promptRevision: Date.now() } : {}) });
  } : undefined} entry={entry} api={api} session={session} today={today} onBack={onOpenOverview} onOpenWorkbench={onOpenWorkbench} onOpenRun={onOpenRun} readAt={portfolio.asOf} readVersion={reload} onRefresh={triggerRefresh} />;
  return null;
}
