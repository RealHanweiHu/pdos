/**
 * Single-project overview and manager cockpit (D37 ⑦, D76, P34-6, P75-3).
 * Both are server read models; the browser only checks shape, filters and groups.
 * Health, slip and exit conditions are never recomputed here.
 */
import type { ReviewMetric } from "./project-governance";
import { readStaleWhileRevalidate } from "./browser-api";

export type CockpitApi = <T>(path: string, body?: unknown) => Promise<T>;
export type Person = { id: string; name: string | null };
export type Rule = { id: string; version: number; text: string };
export type Health = { state: string; label: string; reason: string; rule?: { id: string; version: number } };
export type Unavailable = { available: false; reason: string };
export type ExitCondition = { key: string; label: string; state: string; state_label: string };
export type ExitOutcomes = { available: false; label: string; reason?: string } | {
  available: true; framework: { id: string; revision: number } | null;
  items: (ExitCondition & { role: string; detail: string; ref: Record<string, unknown> | null })[];
  review_metrics: ReviewMetric[];
};
export type Slip = { state: "late" | "on_track" | "unknown" | "done"; reason: string; against?: string[]; days?: number | null; label?: string };

export type OverviewAction = {
  kind: "blocked" | "receive" | "decide"; kind_label: string; type: string; title: string; reason: string;
  responsible: Person | null; due_at: string | null; target: { view: string; panel: string | null };
  source: { type: string; id: string | null; revision: number | null };
};
export type CostAmount = { amount: string; currency: string | null };
export type ConceptCostView = {
  goals_readable: boolean; can_edit: boolean;
  goals: Partial<Record<"target_price" | "net_price" | "cost" | "volume" | "tooling", CostAmount>> & { launch_window?: string };
  target: CostAmount | null; estimate: string | null; currency: string | null;
  target_override: string | null; basis: string | null; revision: number; delta: string | null;
  delta_note?: string | null; estimate_source?: "build" | "manual" | null; estimate_label?: string | null; includes_tax?: boolean | null; manual_estimate?: string | null;
};
export type TaskProgressPoint = { at: string; planned: number; done: number | null; now?: boolean };
export type TaskProgress = { available: true; rule: string; scope: { kind: "stage" | "project"; key: string | null; name: string | null }; as_of: string; total: number; done: number; planned_by_now: number; behind: number; without_plan_dates: number; points: TaskProgressPoint[] };
export type ProjectOverview = {
  concept_cost?: ConceptCostView;
  version: "project-overview/v1"; as_of: string; rules: Rule[];
  project: { id: string; revision: number; name: string; status: string; visibility: string; owner: Person; product: { id: string; name: string } };
  stage: { available: boolean; reason: string | null; template?: { id: string; name: string } | null; stages: { key?: string; name: string; status: "passed" | "current" | "upcoming" }[]; current?: { key: string; name: string } | null; completed?: boolean };
  health: (Health & { basis: { gate_state: string; conditions: { key: string; label: string; state: string }[]; overdue_tasks: string[]; review_pending: boolean; stage_adopted: boolean } }) | Unavailable;
  next_node: { name: string | null; times: { task_key: string | null; baseline: string | null; forecast: { earliest: string | null; latest: string | null } | null; actual: string | null }; slip: Slip; exit_conditions: ExitCondition[]; exit_outcomes: ExitOutcomes } | Unavailable;
  actions: { available: boolean; items: OverviewAction[]; partial_reasons: string[] };
  next_build: { available: true; build: { id: string; name: string; type: string; purpose: string; planned_quantity: string; unit: string; planned_start: string | null; planned_end: string | null; verification_objectives: string; source_status: string; engineering_configuration: { name: string; revision: number }; manufacturing_configuration: { name: string; revision: number } } | null; not_started: number; unavailable_count: number } | Unavailable;
  risks: {
    risks: { id: string; title: string; responsible: Person | null; due_date: string | null; state: string; severity?: string | null }[];
    issues: { id: string; title: string; status: string; type?: "issue" | "risk" | "quality"; type_label?: string; risk: string | null; risk_label: string; owner: Person | null }[] | Unavailable;
    overdue_waits: { id: string; title: string; target: string; responsible: Person | null; escalation: string; reason: string | null; blocking: boolean }[];
    due_soon: { kind: "task" | "g0_task"; id: string; title: string; responsible: Person | null; due_at: string }[];
    window_days: number;
  };
  team: { available: true; members: { principal_id: string; name: string; is_owner: boolean; roles: string[]; lead_roles: string[]; open_tasks: number }[]; vacant_roles: string[]; roles_without_lead: string[]; load_note: string } | Unavailable;
  status_update: {
    latest: { id: string; actor: Person | null; fact_summary: string; next_steps: string; created_at: string; receipt_id: string; automatic?: { slot_at: string } | null } | null;
    cycle: {
      available: true;
      configured: boolean;
      cadence: {
        /** P290: "publish" when the rule itself publishes on the slot. */
        mode?: "publish" | "draft";
        status: "missing" | "awaiting_publication" | "on_track";
        missing: boolean;
        missing_since: string | null;
        current_deadline_at: string | null;
        next_slot_at: string | null;
        /** The rule's own zone; its slot is named in it, not in the reader's. */
        original_timezone?: string;
      } | null;
    } | Unavailable;
  };
  /** D911: planned versus done, cumulative; the same counts 小Pai reads in project.status.read. */
  progress?: TaskProgress | Unavailable;
  agent_duty: { available: true; window_days: number; items: { operation: string; label: string; count: number; runs: number }[]; total: number; revocable: boolean; revocation_note: string; counts_as_todo: false } | Unavailable;
  /** D401: open automation-rule exceptions of this project under the reader's own access. */
  agent_exceptions?: { available: true; count: number; source: string; counts_as_todo: false; items: AgentException[] } | Unavailable;
};
export type AgentException = { key: string; rule: "task_due" | "external_wait_overdue"; rule_label: string | null; phase: string | null; source_id: string; title: string; at: string | null; rule_owner_id: string | null };

export type CockpitRow = {
  project: { id: string; name: string; created_at?: string | null; status: string; visibility: string; owner: Person; category: { id: string; name: string }; product: { id: string; name: string }; set: { id: string; name: string | null } | null };
  stage: { adopted: boolean; stages: { name: string; status: "passed" | "current" | "upcoming" }[]; current: string | null; completed: boolean };
  health: Health;
  metrics?: { open_issues: number; cost_delta: string | null; currency: string | null; cost_note?: string | null };
  next_node: { name: string | null; delay_days?: number | null; times: { baseline: string | null; forecast: string | null; actual: string | null }; slip: Slip };
  exit_conditions: ExitCondition[];
  exit_outcomes: ExitOutcomes;
  latest_update: { first_sentence: string | null; actor: Person; created_at: string } | null;
  status_update_missing?: boolean;
  resource_conflict?: boolean;
  agent_exceptions?: number;
  /** B4 (D811): customers named on the project's approved 立项书, when the reader may open it. */
  customers?: string[];
  risk_count: number; review_pending: boolean; my_decision: boolean;
};
export type CockpitCountMetric = { available: true; count: number; project_count?: number; configured_count?: number; source?: string } | Unavailable;

export function weeklyProjectChanges(rows: CockpitRow[], asOf: string) {
  const end = new Date(asOf), start = new Date(end);
  start.setHours(0, 0, 0, 0);
  start.setDate(start.getDate() - (start.getDay() + 6) % 7);
  const changes: { row: CockpitRow; at: string; label: string; summary?: string | null }[] = [];
  for (const row of rows) {
    if (row.project.created_at) changes.push({ row, at: row.project.created_at, label: "立项" });
    if (row.latest_update) changes.push({
      row, at: row.latest_update.created_at, label: "最新项目周报", summary: row.latest_update.first_sentence,
    });
  }
  return changes.filter(({ at }) => Date.parse(at) >= start.getTime() && Date.parse(at) <= end.getTime())
    .sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
}
export type ProjectCockpit = {
  version: "project-cockpit/v1"; as_of: string; rules: Rule[];
  summary: {
    active: number;
    health: { state: string; label: string; count: number }[];
    slipped_nodes: number;
    my_stage_decisions: number;
    resource_conflicts: CockpitCountMetric;
    status_updates_missing: CockpitCountMetric;
    agent_exceptions: CockpitCountMetric;
  };
  items: CockpitRow[]; unavailable_count: number;
};

const uuid = (value: unknown): value is string => typeof value === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const healthShape = (value: unknown): value is Health => record(value) && typeof value.state === "string" && typeof value.label === "string" && typeof value.reason === "string";
function invalid(what: string): never { throw new Error(`${what}无法核对，请刷新后重试。`); }

export function parseOverview(value: unknown, projectId: string): ProjectOverview {
  if (!record(value) || value.version !== "project-overview/v1" || !Array.isArray(value.rules)) invalid("项目概览");
  if (!record(value.project) || value.project.id !== projectId) invalid("项目概览的项目范围");
  if (!record(value.actions) || !Array.isArray(value.actions.items) || !record(value.risks) || !record(value.status_update)) invalid("项目概览");
  for (const item of value.actions.items) {
    if (!record(item) || !["blocked", "receive", "decide"].includes(String(item.kind)) || typeof item.title !== "string" || !record(item.target)) invalid("需要办理事项");
  }
  return value as unknown as ProjectOverview;
}

export function parseCockpit(value: unknown): ProjectCockpit {
  if (!record(value) || value.version !== "project-cockpit/v1" || !Array.isArray(value.items) || !record(value.summary)) invalid("项目驾驶舱");
  const seen = new Set<string>();
  for (const row of value.items) {
    if (!record(row) || !record(row.project) || !uuid(row.project.id) || seen.has(row.project.id) || !healthShape(row.health) || !Array.isArray(row.exit_conditions)) invalid("驾驶舱项目行");
    seen.add(row.project.id);
  }
  return value as unknown as ProjectCockpit;
}

export async function readProjectOverview(api: CockpitApi, scope: { categoryId: string; productId: string; projectId: string }): Promise<ProjectOverview> {
  if (![scope.categoryId, scope.productId, scope.projectId].every(uuid)) invalid("项目范围");
  return parseOverview(await api<unknown>(`v1/categories/${scope.categoryId}/products/${scope.productId}/projects/${scope.projectId}/overview`), scope.projectId);
}

export async function readProjectCockpit(
  api: CockpitApi,
  options?: { onStale?: (stale: ProjectCockpit) => void },
): Promise<ProjectCockpit> {
  if (options?.onStale && typeof readStaleWhileRevalidate === "function") {
    const raw = await readStaleWhileRevalidate<unknown>(api, "v1/personal/project-cockpit", (value, meta) => {
      if (!meta.stale) return;
      try { options.onStale!(parseCockpit(value)); } catch { /* Ignore malformed stale snapshot. */ }
    });
    return parseCockpit(raw);
  }
  return parseCockpit(await api<unknown>("v1/personal/project-cockpit"));
}

export function available<T extends object>(value: T | Unavailable): value is T {
  return !("available" in value && value.available === false);
}

/** Filters a reader can save: project set, category, owner, customer, plus one summary focus. */
export type CockpitFocus = "" | `health:${string}` | "slipped" | "my_decisions" | "missing_updates" | "resource_conflicts" | "agent_exceptions";
export type CockpitView = { set: string; category: string; owner: string; customer: string; focus: CockpitFocus };
export const emptyView: CockpitView = { set: "", category: "", owner: "", customer: "", focus: "" };
export const UNSET = "__none__";

export function filterRows(rows: CockpitRow[], view: CockpitView): CockpitRow[] {
  return rows.filter(row =>
    (!view.set || (view.set === UNSET ? row.project.set === null : row.project.set?.id === view.set))
    && (!view.category || row.project.category.id === view.category)
    && (!view.owner || row.project.owner.id === view.owner)
    && (!view.customer || (row.customers ?? []).includes(view.customer))
    && (!view.focus
      || (view.focus === "slipped" && row.next_node.slip.state === "late")
      || (view.focus === "my_decisions" && row.my_decision)
      || (view.focus === "missing_updates" && row.status_update_missing === true)
      || (view.focus === "resource_conflicts" && row.resource_conflict === true)
      || (view.focus === "agent_exceptions" && (row.agent_exceptions ?? 0) > 0)
      || (view.focus.startsWith("health:") && row.health.state === view.focus.slice(7))));
}

/** D848: summary-bar numbers count the projects a click on them would show, under the
 *  current set / category / owner filters (the focus itself is what the button selects).
 *  The server totals counted cells or events across every category, so they never matched. */
export function summaryCounts(rows: CockpitRow[], view: CockpitView) {
  const scoped = filterRows(rows, { ...view, focus: "" });
  const count = (focus: CockpitFocus) => filterRows(scoped, { ...emptyView, focus }).length;
  return {
    active: scoped.length,
    my_decisions: count("my_decisions"),
    missing_updates: count("missing_updates"),
    resource_conflicts: count("resource_conflicts"),
    agent_exceptions: count("agent_exceptions"),
  };
}

/** Rows grouped by health tier in the server's fixed tier order (same as the list). */
export function groupRows(rows: CockpitRow[], tiers: { state: string; label: string }[]): { state: string; label: string; rows: CockpitRow[] }[] {
  return tiers.map(tier => ({ ...tier, rows: rows.filter(row => row.health.state === tier.state) })).filter(group => group.rows.length);
}

export function filterOptions(rows: CockpitRow[]) {
  const unique = <T extends { id: string }>(items: T[]) => [...new Map(items.map(item => [item.id, item])).values()];
  return {
    sets: unique(rows.flatMap(row => row.project.set ? [{ id: row.project.set.id, name: row.project.set.name ?? "未命名项目集" }] : [])),
    categories: unique(rows.map(row => row.project.category)),
    owners: unique(rows.map(row => ({ id: row.project.owner.id, name: row.project.owner.name ?? "姓名暂不可读" }))),
    customers: [...new Set(rows.flatMap(row => row.customers ?? []))].sort((a, b) => a.localeCompare(b, "zh-CN")),
  };
}

export type SavedView = { name: string; view: CockpitView };
export function savedViewsKey(principalId: string): string { return `pdos:project-cockpit:${principalId}:views:v1`; }
/** Views kept in this browser: before D405, and when the server cannot keep them. Bad data reads as none. */
export function readSavedViews(storage: Pick<Storage, "getItem"> | null, principalId: string): SavedView[] {
  try {
    const value: unknown = JSON.parse(storage?.getItem(savedViewsKey(principalId)) ?? "[]");
    if (!Array.isArray(value)) return [];
    return value.filter((item): item is SavedView => record(item) && typeof item.name === "string" && !!item.name.trim() && record(item.view)
      && ["set", "category", "owner", "focus"].every(key => typeof (item.view as Record<string, unknown>)[key] === "string")
      && ["string", "undefined"].includes(typeof (item.view as Record<string, unknown>).customer)).slice(0, 20)
      // Views saved before B4 have no customer: they read as “all customers”.
      .map(item => ({ ...item, view: { ...item.view, customer: item.view.customer ?? "" } }));
  } catch { return []; }
}
export function writeSavedViews(storage: Pick<Storage, "setItem"> | null, principalId: string, views: SavedView[]): boolean {
  try { storage?.setItem(savedViewsKey(principalId), JSON.stringify(views.slice(0, 20))); return !!storage; } catch { return false; }
}
const PREFERENCES = "v1/personal/preferences";
type PreferenceRead = { revision: number; preferences: Record<string, unknown> };
/** D405: the views kept in the person's preferences, or null when the server keeps none yet. */
export function cockpitViewsFrom(value: unknown): SavedView[] | null {
  const views = record(value) && record(value.preferences) ? value.preferences.cockpit_views : undefined;
  if (!Array.isArray(views)) return null;
  return views.filter((item): item is SavedView => record(item) && typeof item.name === "string" && record(item.view))
    .map(item => ({ name: item.name, view: { ...emptyView, ...item.view } as CockpitView })).slice(0, 20);
}
export async function readCockpitViews(api: CockpitApi): Promise<SavedView[] | null> {
  return cockpitViewsFrom(await api<unknown>(PREFERENCES));
}
/** Read, replace the views and save; one more try when preferences were saved in between. */
export async function saveCockpitViews(api: CockpitApi, views: SavedView[]): Promise<SavedView[]> {
  for (let attempt = 0; ; attempt++) {
    const current = await api<PreferenceRead>(PREFERENCES);
    try {
      const saved = await api<unknown>(PREFERENCES, { expected_revision: current.revision, preferences: { ...current.preferences, cockpit_views: views.slice(-20) } });
      return cockpitViewsFrom(saved) ?? views;
    } catch (failure) {
      if ((failure as { status?: number })?.status !== 409 || attempt > 0) throw failure;
    }
  }
}
export function saveView(views: SavedView[], name: string, view: CockpitView): SavedView[] {
  const label = name.trim().slice(0, 40);
  if (!label) return views;
  return [...views.filter(item => item.name !== label), { name: label, view }];
}

export function dateText(value: string | null | undefined): string {
  if (!value) return "未知";
  const date = new Date(value.length === 10 ? `${value}T00:00:00Z` : value);
  if (!Number.isFinite(date.getTime())) return "未知";
  return `${String(date.getUTCMonth() + 1).padStart(2, "0")}月${String(date.getUTCDate()).padStart(2, "0")}日`;
}

/** D848: the server's own label (counted in days like 较基线延期); the old words are a fallback. */
export function slipLabel(slip: Slip): string {
  return slip.label ?? (slip.state === "late" ? "延期" : slip.state === "on_track" ? "按期" : slip.state === "done" ? "已完成" : "延期未知");
}

export function slipText(slip: Slip): string {
  return slip.state === "late" || slip.state === "unknown" ? `${slipLabel(slip)} · ${slip.reason}` : slipLabel(slip);
}

export function healthTone(state: string): "danger" | "warning" | "success" | "neutral" {
  return state === "blocked" ? "danger" : state === "normal" ? "success" : state === "unknown" ? "neutral" : "warning";
}

/** Where a 需要办理 item is handled; never executes a command from the overview. */
export function actionTarget(item: OverviewAction): { view: string; panel: string | null } {
  return { view: ["tasks", "plan", "gates", "builds", "team"].includes(item.target.view) ? item.target.view : "tasks", panel: item.target.panel };
}
