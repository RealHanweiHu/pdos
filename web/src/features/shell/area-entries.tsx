"use client";

import dynamic from "next/dynamic";
import { ListSkeleton } from "@/components/ui/list-states";

// Each global area is its own download, so opening PDOS fetches the shell and the area in view
// instead of every page in one file (a single 3.5 MB chunk before 2026-11-29). A failed download
// reaches app/error.tsx, which reloads the document.
const loading = () => <ListSkeleton label="正在打开页面…" heading rows={5}/>;

export const MyWork = dynamic(() => import("@/features/my-work/my-work").then(module => module.MyWork), { loading });
export const Inbox = dynamic(() => import("@/features/my-work/inbox").then(module => module.Inbox), { loading });
export const ProjectList = dynamic(() => import("@/features/projects/project-list").then(module => module.ProjectList), { loading });
export const ProjectCockpit = dynamic(() => import("@/features/projects/project-cockpit").then(module => module.ProjectCockpit), { loading });
export const ProjectSets = dynamic(() => import("@/features/projects/project-sets").then(module => module.ProjectSets), { loading });
export const CategoryArea = dynamic(() => import("@/features/categories/category-workspace").then(module => module.CategoryArea), { loading });
export const KnowledgeIndex = dynamic(() => import("@/features/knowledge/knowledge-index").then(module => module.KnowledgeIndex), { loading });
export const PlatformSettings = dynamic(() => import("@/features/settings/platform-settings").then(module => module.PlatformSettings), { loading });
export const PaiRail = dynamic(() => import("@/features/xiaopai/pai-rail").then(module => module.PaiRail));
