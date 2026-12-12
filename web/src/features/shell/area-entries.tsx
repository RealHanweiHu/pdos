"use client";

import dynamic from "next/dynamic";
import { ListSkeleton } from "@/components/ui/list-states";
import type { GlobalArea } from "@/lib/global-navigation";
import { prefetchAreaData, type AreaPrefetchContext } from "@/features/shell/lib/area-prefetch";

export type { AreaPrefetchContext };

// Each global area is its own download, so opening PDOS fetches the shell and the area in view
// instead of every page in one file (a single 3.5 MB chunk before 2026-11-29). A failed download
// reaches app/error.tsx, which reloads the document.
const loading = () => <ListSkeleton label="正在打开页面…" heading rows={5}/>;

const loaders: Record<GlobalArea, () => Promise<unknown>> = {
  work: () => import("@/features/my-work/my-work"),
  inbox: () => import("@/features/my-work/inbox"),
  projects: () => import("@/features/projects/project-list"),
  cockpit: () => import("@/features/projects/project-cockpit"),
  programs: () => import("@/features/projects/project-sets"),
  category: () => import("@/features/categories/category-workspace"),
  knowledge: () => import("@/features/knowledge/knowledge-index"),
  settings: () => import("@/features/settings/platform-settings"),
  pai: () => Promise.all([
    import("@/features/xiaopai/pai-rail"),
    import("@/features/categories/create/personal-xiaopai"),
    import("@/features/xiaopai/xiaopai"),
  ]),
};
const prefetched = new Set<GlobalArea>();

/**
 * Warm a dynamic area chunk on hover/focus or route resolution. When `context.warmData` is true
 * (cold-open and navigation), also starts the area's primary GET reads in parallel so the mounted
 * component reuses the in-flight/cached request instead of waiting for chunk download + mount.
 */
export function prefetchArea(area: GlobalArea, context: AreaPrefetchContext = {}): void {
  if (!prefetched.has(area)) {
    prefetched.add(area);
    void loaders[area]().catch(() => { prefetched.delete(area); });
  }
  if (context.warmData) {
    prefetchAreaData(area, context);
  }
}

const paiLoading = () => <aside className="workspace-pai-rail p-4" aria-label="正在载入小Pai"><ListSkeleton label="正在打开小Pai…" rows={4}/></aside>;

export const MyWork = dynamic(() => import("@/features/my-work/my-work").then(module => module.MyWork), { loading });
export const Inbox = dynamic(() => import("@/features/my-work/inbox").then(module => module.Inbox), { loading });
export const ProjectList = dynamic(() => import("@/features/projects/project-list").then(module => module.ProjectList), { loading });
export const ProjectCockpit = dynamic(() => import("@/features/projects/project-cockpit").then(module => module.ProjectCockpit), { loading });
export const ProjectSets = dynamic(() => import("@/features/projects/project-sets").then(module => module.ProjectSets), { loading });
export const CategoryArea = dynamic(() => import("@/features/categories/category-workspace").then(module => module.CategoryArea), { loading });
export const KnowledgeIndex = dynamic(() => import("@/features/knowledge/knowledge-index").then(module => module.KnowledgeIndex), { loading });
export const PlatformSettings = dynamic(() => import("@/features/settings/platform-settings").then(module => module.PlatformSettings), { loading });
export const PaiRail = dynamic(() => import("@/features/xiaopai/pai-rail").then(module => module.PaiRail), { loading: paiLoading });
