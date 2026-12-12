import type { GovernanceSummary } from "./project-governance";
import type { Project, PlanForecast } from "@/lib/project-plan-view";
import type { NamedProjectUpdate } from "@/lib/project-status-update";
import { browserApi, evictBrowserReadCache, readStaleWhileRevalidate } from "@/lib/browser-api";

export type PortfolioApi = <T>(path: string, body?: unknown) => Promise<T>;
export type PortfolioCategory = { id: string; name: string; purpose: string };
export type PortfolioProduct = { id: string; name: string; purpose: string };
export type OpenItem = { id: string; kind: string; title: string; owner_id: string; owner_name?: string | null; due_date: string | null; status: string };
export type PortfolioProject = {
  project: Pick<Project, "id" | "name" | "purpose" | "scope" | "owner_id" | "visibility" | "revision" | "status" | "source_status" | "created_at" | "definition" | "work_packages"> & {
    plan: { id: string; revision: number; status: string; forecast: Pick<PlanForecast, "earliest_finish" | "latest_finish"> } | null;
    governance?: GovernanceSummary;
    plan_state: "available" | "not_created" | "unavailable";
    task_count: number | null;
    can_create_build?: boolean;
    can_ask_pai?: boolean;
    owner_name?: string | null;
    latest_status_update?: NamedProjectUpdate | null;
    status_cadence_configured?: boolean;
    status_update_missing?: boolean;
  };
  category: PortfolioCategory;
  product: PortfolioProduct;
  openItems: OpenItem[];
  openItemsError: string;
};
export type ProjectIndexEntry = {
  category: Pick<PortfolioCategory, "id" | "name">;
  product: Pick<PortfolioProduct, "id" | "name">;
  project: Pick<PortfolioProject["project"], "id" | "name" | "owner_id" | "status">;
};
export const portfolioEntryMaxAgeMs = 15_000;
type RememberedPortfolioProject = { epoch: number; at: number; entry: PortfolioProject };
const projectProducts = new Map<string, string>();
const portfolioEntries = new WeakMap<PortfolioApi, Map<string, Map<string, RememberedPortfolioProject>>>();
let portfolioEntriesEpoch = 0;
const MAX_KNOWN_PRODUCTS = 500;
const attachedPortfolioWindows = new WeakSet<object>();
function ensurePortfolioListeners() {
  if (typeof window === "undefined" || typeof window.addEventListener !== "function" || attachedPortfolioWindows.has(window)) return;
  attachedPortfolioWindows.add(window);
  window.addEventListener("pdos:read-cache-cleared", () => {
    projectProducts.clear();
    portfolioEntriesEpoch += 1;
  });
  // A write marks reads stale (D942): forget remembered list entries as a write used to clear
  // them, so a project opened after a save never renders from a pre-save list row.
  window.addEventListener("pdos:read-cache-stale", () => {
    projectProducts.clear();
    portfolioEntriesEpoch += 1;
  });
}
ensurePortfolioListeners();
function evictSingleProjectReadCache(api: PortfolioApi, projectId: string): void {
  if (api === browserApi && typeof evictBrowserReadCache === "function") {
    evictBrowserReadCache(`v1/personal/projects/${projectId}`);
  }
}
export function rememberProjectProduct(projectId: string, productId: string): void {
  ensurePortfolioListeners();
  if (!projectId || !productId) return;
  if (projectProducts.size >= MAX_KNOWN_PRODUCTS && !projectProducts.has(projectId)) {
    const oldest = projectProducts.keys().next().value;
    if (oldest !== undefined) projectProducts.delete(oldest);
  }
  projectProducts.set(projectId, productId);
}
export function knownProjectProduct(projectId: string): string | undefined {
  ensurePortfolioListeners();
  return projectProducts.get(projectId);
}
export function rememberPortfolioProject(api: PortfolioApi, principalId: string, entry: PortfolioProject, now = Date.now()): void {
  ensurePortfolioListeners();
  if (!api || !principalId || !entry?.project?.id) return;
  if (entry.product?.id) rememberProjectProduct(entry.project.id, entry.product.id);
  let byApi = portfolioEntries.get(api);
  if (!byApi) portfolioEntries.set(api, byApi = new Map());
  let byPrincipal = byApi.get(principalId);
  if (!byPrincipal) byApi.set(principalId, byPrincipal = new Map());
  const projectId = entry.project.id;
  if (byPrincipal.size >= MAX_KNOWN_PRODUCTS && !byPrincipal.has(projectId)) {
    const oldest = byPrincipal.keys().next().value;
    if (oldest !== undefined) byPrincipal.delete(oldest);
  }
  byPrincipal.set(projectId, { epoch: portfolioEntriesEpoch, at: now, entry });
}
/**
 * Replace the remembered portfolio snapshot for `(api, principalId)` after a fresh complete
 * catalog read. Any project absent from `entries` is evicted from the transition cache, product
 * hint map, and browser single-project read cache.
 */
export function replacePortfolioProjects(api: PortfolioApi, principalId: string, entries: PortfolioProject[], now = Date.now()): void {
  ensurePortfolioListeners();
  if (!api || !principalId) return;
  const byApi = portfolioEntries.get(api);
  const previous = byApi?.get(principalId);
  const nextIds = new Set<string>();
  for (const entry of entries) {
    if (entry?.project?.id) nextIds.add(entry.project.id);
  }
  if (previous) {
    for (const oldProjectId of previous.keys()) {
      if (!nextIds.has(oldProjectId)) {
        projectProducts.delete(oldProjectId);
        evictSingleProjectReadCache(api, oldProjectId);
      }
    }
  }
  if (nextIds.size === 0) {
    byApi?.delete(principalId);
    return;
  }
  const targetByApi = byApi ?? (() => {
    const created = new Map<string, Map<string, RememberedPortfolioProject>>();
    portfolioEntries.set(api, created);
    return created;
  })();
  const fresh = new Map<string, RememberedPortfolioProject>();
  for (const entry of entries) {
    if (!entry?.project?.id) continue;
    if (fresh.size >= MAX_KNOWN_PRODUCTS && !fresh.has(entry.project.id)) continue;
    if (entry.product?.id) rememberProjectProduct(entry.project.id, entry.product.id);
    fresh.set(entry.project.id, { epoch: portfolioEntriesEpoch, at: now, entry });
  }
  targetByApi.set(principalId, fresh);
}
/** Evict a single project (e.g. after a single-project read returns empty or is refused). */
export function forgetPortfolioProject(api: PortfolioApi, principalId: string, projectId: string): void {
  ensurePortfolioListeners();
  if (!projectId) return;
  projectProducts.delete(projectId);
  if (api && principalId) {
    const byApi = portfolioEntries.get(api);
    const byPrincipal = byApi?.get(principalId);
    byPrincipal?.delete(projectId);
    if (byPrincipal && byPrincipal.size === 0) byApi?.delete(principalId);
  }
  evictSingleProjectReadCache(api, projectId);
}
export function knownPortfolioProject(api: PortfolioApi, principalId: string, projectId: string, now = Date.now()): PortfolioProject | undefined {
  ensurePortfolioListeners();
  if (!api || !principalId || !projectId) return undefined;
  const byApi = portfolioEntries.get(api);
  const byPrincipal = byApi?.get(principalId);
  const held = byPrincipal?.get(projectId);
  if (!held) return undefined;
  if (held.epoch !== portfolioEntriesEpoch || now - held.at >= portfolioEntryMaxAgeMs) {
    byPrincipal?.delete(projectId);
    if (byPrincipal && byPrincipal.size === 0) byApi?.delete(principalId);
    return undefined;
  }
  return held.entry;
}
/** Consume a remembered project transition entry so it is used for at most one navigation. */
export function consumePortfolioProject(api: PortfolioApi, principalId: string, projectId: string, now = Date.now()): PortfolioProject | undefined {
  const entry = knownPortfolioProject(api, principalId, projectId, now);
  if (api && principalId && projectId) {
    const byApi = portfolioEntries.get(api);
    const byPrincipal = byApi?.get(principalId);
    byPrincipal?.delete(projectId);
    if (byPrincipal && byPrincipal.size === 0) byApi?.delete(principalId);
  }
  return entry;
}
type WorkProject = ProjectIndexEntry & { project: { can_ask_pai?: boolean }; openItems: OpenItem[] };
export type WorkPortfolio = ProjectCollection<WorkProject>;
export type Portfolio = ProjectCollection<PortfolioProject>;
type ProjectCollection<T extends ProjectIndexEntry> = {
  projects: T[];
  categories: T["category"][];
  readErrors: { path: string; message: string }[];
  asOf?: string;
};
export type MyOpenItem = OpenItem & { projectId: string; projectName: string; categoryId: string; productId: string };
export type DueState = "overdue" | "soon" | "scheduled" | "none";

type ProjectPage<T> = { items: T[]; next_cursor: string | null; unavailable_count: number; unavailable?: Withheld[]; as_of: string };
type Withheld = { name: string; owner_name: string | null; mine?: boolean };
export type ActivityRun = { reading_token?: string; run_id: string; goal: string; status: string; created_at: string; product_id: string | null; scope: "personal" | "category"; categoryId: string; categoryName: string };
type ActivityPage = { items: ActivityRun[]; next_cursor: string | null; as_of: string };

/** 服务端按当前权限投影，连续读取全部页；单项目直接读取，避免扫描其他项目。 */
export async function readPortfolio(
  api: PortfolioApi,
  projectId?: string,
  options?: { onStale?: (stale: Portfolio) => void },
): Promise<Portfolio> {
  return readProjects<PortfolioProject>(api, "full", projectId, undefined, options?.onStale);
}

export function readProjectIndex(
  api: PortfolioApi,
  view: "navigation" | "pai" = "navigation",
  onPage?: (partial: ProjectCollection<ProjectIndexEntry>) => void,
) {
  return readProjects<ProjectIndexEntry>(api, view, undefined, onPage);
}

export function workPortfolioFromPage(page: unknown): WorkPortfolio | null {
  if (!page || typeof page !== "object" || Array.isArray(page)) return null;
  const record = page as Partial<ProjectPage<WorkProject>>;
  if (!Array.isArray(record.items) || record.next_cursor !== null || typeof record.unavailable_count !== "number") return null;
  const projects = new Map<string, WorkProject>();
  const categories = new Map<string, WorkProject["category"]>();
  for (const entry of record.items) {
    projects.set(entry.project.id, entry);
    categories.set(entry.category.id, entry.category);
  }
  const unavailable = record.unavailable_count;
  const withheld = Array.isArray(record.unavailable) ? record.unavailable : [];
  return {
    projects: [...projects.values()],
    categories: [...categories.values()],
    asOf: record.as_of,
    readErrors: unavailable ? [{ path: "v1/personal/projects", message: withheldMessage(unavailable, withheld) }] : [],
  };
}

export function readWorkPortfolio(api: PortfolioApi) {
  return readProjects<WorkProject>(api, "work");
}

/** 读得到项目名、读不到型号或立项资料时，写明是哪个项目、找谁（走查 EN2）。 */
function withheldMessage(count: number, withheld: Withheld[]): string {
  if (!withheld.length) return `${count} 个项目的关联资料当前不可读，请核对权限后刷新。`;
  const mine = withheld.filter(row => row.mine), others = withheld.filter(row => !row.mine);
  // 自己负责的项目读不到，只会是立项引用了别人没有开放的原件（确认稿 P231），加入团队解决不了。
  const own = mine.length
    ? `你负责的项目${mine.slice(0, 3).map(row => `“${row.name}”`).join("、")}引用了没有向你开放的原件，暂时打不开，请联系提出这次立项的人。`
    : "";
  if (!others.length) return own;
  const named = others.slice(0, 3).map(row => `“${row.name}”（负责人 ${row.owner_name ?? "未知"}）`).join("、");
  return `${count - mine.length} 个项目你能看到名字，但还读不到型号或立项资料：${named}${others.length > 3 ? " 等" : ""}。请联系项目负责人在“团队”里把你加入。${own}`;
}

function collectionFromPage<T extends ProjectIndexEntry>(page: ProjectPage<T>): ProjectCollection<T> {
  const projects = new Map<string, T>();
  const categories = new Map<string, T["category"]>();
  for (const entry of page.items) {
    projects.set(entry.project.id, entry);
    categories.set(entry.category.id, entry.category);
  }
  const unavailable = page.unavailable_count;
  const withheld = Array.isArray(page.unavailable) ? page.unavailable : [];
  return {
    projects: [...projects.values()],
    categories: [...categories.values()],
    asOf: page.as_of,
    readErrors: unavailable ? [{ path: "v1/personal/projects", message: withheldMessage(unavailable, withheld) }] : [],
  };
}

async function readProjects<T extends ProjectIndexEntry>(
  api: PortfolioApi,
  view: "full" | "navigation" | "work" | "pai",
  projectId?: string,
  onPage?: (partial: ProjectCollection<T>) => void,
  onStale?: (stale: ProjectCollection<T>) => void,
): Promise<ProjectCollection<T>> {
  const projects = new Map<string, T>();
  const categories = new Map<string, T["category"]>();
  const seen = new Set<string>();
  let cursor: string | null = null, unavailable = 0, asOf: string | undefined;
  const withheld: Withheld[] = [];
  const snapshot = (): ProjectCollection<T> => ({
    projects: [...projects.values()], categories: [...categories.values()], asOf,
    readErrors: unavailable ? [{ path: "v1/personal/projects", message: withheldMessage(unavailable, withheld) }] : [],
  });
  do {
    const path: string = projectId ? `v1/personal/projects/${projectId}`
      : `v1/personal/projects?page_size=100${view === "full" ? "" : `&view=${view}`}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`;
    let page: ProjectPage<T>;
    if (!cursor && onStale && typeof readStaleWhileRevalidate === "function") {
      page = await readStaleWhileRevalidate<ProjectPage<T>>(api, path, (value, meta) => {
        if (meta.stale && value && Array.isArray(value.items)) {
          onStale(collectionFromPage(value));
        }
      });
    } else {
      page = await api<ProjectPage<T>>(path);
    }
    asOf = page.as_of;
    for (const entry of page.items) {
      projects.set(entry.project.id, entry);
      categories.set(entry.category.id, entry.category);
      if (entry.product?.id) rememberProjectProduct(entry.project.id, entry.product.id);
    }
    unavailable += page.unavailable_count;
    withheld.push(...(page.unavailable ?? []));
    cursor = projectId ? null : page.next_cursor;
    if (cursor && seen.has(cursor)) throw new Error("项目分页位置未推进，请刷新重试。");
    if (cursor) seen.add(cursor);
    if (onPage && cursor && projects.size) onPage(snapshot());
  } while (cursor);
  return snapshot();
}

/** 最近运行取明确的前 12 次；等待答复连续翻页，不会被最近记录挤掉。 */
export async function readRunActivity(
  api: PortfolioApi,
  waiting = false,
  options?: { onStale?: (stale: ActivityRun[]) => void },
): Promise<ActivityRun[]> {
  const runs = new Map<string, ActivityRun>(), seen = new Set<string>();
  let cursor: string | null = null;
  do {
    const path = `v1/personal/run-activity?page_size=${waiting ? 100 : 12}&waiting=${waiting}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`;
    let page: ActivityPage;
    if (!cursor && options?.onStale && typeof readStaleWhileRevalidate === "function") {
      page = await readStaleWhileRevalidate<ActivityPage>(api, path, (value, meta) => {
        if (meta.stale && value && Array.isArray(value.items)) {
          options.onStale!(value.items);
        }
      });
    } else {
      page = await api<ActivityPage>(path);
    }
    for (const run of page.items) runs.set(run.run_id, run);
    cursor = waiting ? page.next_cursor : null;
    if (cursor && seen.has(cursor)) throw new Error("运行分页位置未推进，请刷新重试。");
    if (cursor) seen.add(cursor);
  } while (cursor);
  return [...runs.values()];
}

export function findProject(portfolio: Portfolio, projectId: string): PortfolioProject | undefined {
  return portfolio.projects.find(entry => entry.project.id === projectId);
}

const closedItemStatuses = new Set(["done", "closed", "cancelled"]);

export function myOpenItems(portfolio: WorkPortfolio, principalId: string): MyOpenItem[] {
  const mine: MyOpenItem[] = [];
  for (const entry of portfolio.projects) {
    for (const item of entry.openItems) {
      if (item.owner_id !== principalId || closedItemStatuses.has(item.status)) continue;
      mine.push({ ...item, projectId: entry.project.id, projectName: entry.project.name, categoryId: entry.category.id, productId: entry.product.id });
    }
  }
  return mine.sort((a, b) => (a.due_date ?? "9999").localeCompare(b.due_date ?? "9999"));
}

export function openRisks(entry: PortfolioProject): OpenItem[] {
  return entry.openItems.filter(item => item.kind === "risk" && item.status === "open");
}

/** 到期状态按日期字符串比较；now 为 YYYY-MM-DD。逾期与 7 天内到期需要处置。 */
export function dueState(item: Pick<OpenItem, "due_date" | "status">, now: string): DueState {
  if (!item.due_date || closedItemStatuses.has(item.status)) return "none";
  if (item.due_date < now) return "overdue";
  const soon = new Date(`${now}T00:00:00Z`);
  soon.setUTCDate(soon.getUTCDate() + 7);
  if (item.due_date <= soon.toISOString().slice(0, 10)) return "soon";
  return "scheduled";
}

export function openTasks(entry: PortfolioProject, now: string): { overdue: OpenItem[]; soon: OpenItem[] } {
  const tasks = entry.openItems.filter(item => item.kind === "task");
  return {
    overdue: tasks.filter(item => dueState(item, now) === "overdue"),
    soon: tasks.filter(item => dueState(item, now) === "soon"),
  };
}

/** 与品类工作台项目行一致的状态口径：来源需重核优先于计划状态。 */
export function projectStateLabel(entry: PortfolioProject): string {
  if (entry.project.source_status !== "current") return "需重核";
  return entry.project.plan_state === "unavailable" ? "计划暂不可读" : entry.project.plan ? "已有计划" : "待建计划";
}

export type CategoryGroup = { category: PortfolioCategory; products: { product: PortfolioProduct; entries: PortfolioProject[] }[] };

export function groupByCategory(portfolio: Portfolio): CategoryGroup[] {
  const groups: CategoryGroup[] = [];
  for (const entry of portfolio.projects) {
    let group = groups.find(item => item.category.id === entry.category.id);
    if (!group) { group = { category: entry.category, products: [] }; groups.push(group); }
    let productGroup = group.products.find(item => item.product.id === entry.product.id);
    if (!productGroup) { productGroup = { product: entry.product, entries: [] }; group.products.push(productGroup); }
    productGroup.entries.push(entry);
  }
  return groups;
}
