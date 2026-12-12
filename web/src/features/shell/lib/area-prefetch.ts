import { prefetchBrowserRead } from "@/lib/browser-api";
import type { GlobalArea } from "@/lib/global-navigation";
import { knownProjectProduct } from "@/lib/portfolio-reads";
import { projectView } from "@/lib/project-workspace-navigation";

export type AreaPrefetchContext = {
  search?: string;
  categoryId?: string;
  projectId?: string;
  productId?: string;
  categoryIds?: string[];
  /** Warm primary GET reads in addition to the area JS chunk (true on cold-open/navigation). */
  warmData?: boolean;
};

const UUID = /^[a-f0-9-]{36}$/i;

/**
 * Pure list of primary GET paths to kick off at navigation / cold-open for an area so the
 * component's first `api()` call hits the in-flight or cached request instead of waiting for
 * the area chunk to download and mount.
 */
export function areaPrefetchPaths(area: GlobalArea, context: AreaPrefetchContext = {}): string[] {
  const params = new URLSearchParams(context.search ?? "");
  if (area === "work") {
    return ["v1/personal/boards"];
  }
  if (area === "inbox") {
    return [
      "v1/personal/inbox/conversations",
      "v1/personal/inbox/states",
      "v1/personal/run-activity?page_size=100&waiting=true",
      "v1/personal/inbox/reminders?page_size=100",
    ];
  }
  if (area === "projects") {
    if (params.get("tab") === "cockpit") return ["v1/personal/project-cockpit"];
    return ["v1/personal/projects?page_size=100"];
  }
  if (area === "cockpit") {
    const projectId = context.projectId || params.get("project") || "";
    if (!projectId) return ["v1/personal/project-cockpit"];
    const paths = [`v1/personal/projects/${projectId}`];
    const categoryId = context.categoryId || params.get("category") || "";
    const productId = context.productId || params.get("product") || knownProjectProduct(projectId) || "";
    const view = projectView(params.get("projectView"));
    if (view === "now" && UUID.test(categoryId) && UUID.test(productId) && UUID.test(projectId)) {
      const root = `v1/categories/${categoryId}/products/${productId}`;
      paths.push(`${root}/projects/${projectId}/overview`);
      const activityQuery = new URLSearchParams({ project_id: projectId, page_size: "20" });
      paths.push(`${root}/project-work/activity?${activityQuery}`);
    }
    return paths;
  }
  if (area === "knowledge") {
    if (params.get("bench") === "knowledge" && params.get("product")) return [];
    const paths = ["v1/personal/knowledge-review-reminders"];
    const categoryIds = (context.categoryIds ?? []).filter(id => UUID.test(id));
    // Match KnowledgeIndex's bounded round-1 concurrency (max 4 category reads in flight).
    let budget = 4;
    for (const cid of categoryIds) {
      for (const path of [
        `v1/categories/${cid}/experience`,
        `v1/categories/${cid}/products`,
        `v1/categories/${cid}/experience/verified-answers`,
      ]) {
        if (budget <= 0) break;
        paths.push(path);
        budget -= 1;
      }
      if (budget <= 0) break;
    }
    return paths;
  }
  if (area === "programs") {
    return ["v1/project-sets", "v1/personal/projects?page_size=100"];
  }
  return [];
}

/** Kick off the primary GET reads for an area using `prefetchBrowserRead`. */
export function prefetchAreaData(
  area: GlobalArea,
  context: AreaPrefetchContext = {},
  prefetch: (path: string) => void = prefetchBrowserRead,
): string[] {
  const paths = areaPrefetchPaths(area, context);
  for (const path of paths) prefetch(path);
  return paths;
}
