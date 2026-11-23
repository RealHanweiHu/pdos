// Task view state for the project task list: filters, display options and saved views.
// Saved views are a per-person, per-project convenience kept only in this browser.

export type TaskFilterKey = "phase" | "source" | "state" | "owner";
export type TaskFilters = Record<TaskFilterKey, string>;
export type TaskGroupBy = "none" | "phase" | "state" | "owner" | "source";
export type TaskSortBy = "default" | "date" | "state" | "title";
export type TaskProperty = "source" | "phase" | "owner" | "date";
export type TaskDisplay = { groupBy: TaskGroupBy; sortBy: TaskSortBy; hidden: TaskProperty[] };
export type TaskViewState = { filters: TaskFilters; display: TaskDisplay };
export type SavedTaskView = TaskViewState & { id: string; name: string };
export type FilterOption = { value: string; label: string };
export type FilterField = { key: TaskFilterKey; label: string; options: FilterOption[] };

export const filterKeys: TaskFilterKey[] = ["phase", "source", "state", "owner"];
export const filterLabels: Record<TaskFilterKey, string> = { phase: "阶段", source: "来源", state: "状态", owner: "负责人" };
export const emptyFilters: TaskFilters = { phase: "", source: "", state: "", owner: "" };
export const groupOptions: { value: TaskGroupBy; label: string }[] = [
  { value: "none", label: "不分组" }, { value: "phase", label: "NPI 阶段" }, { value: "state", label: "状态" }, { value: "owner", label: "负责人" }, { value: "source", label: "来源" },
];
export const sortOptions: { value: TaskSortBy; label: string }[] = [
  { value: "default", label: "默认" }, { value: "date", label: "截止日期" }, { value: "state", label: "状态" }, { value: "title", label: "标题" },
];
export const propertyOptions: { value: TaskProperty; label: string }[] = [
  { value: "source", label: "来源" }, { value: "phase", label: "阶段" }, { value: "owner", label: "负责人" }, { value: "date", label: "日期" },
];
// Grouped by NPI framework stage by default, in framework order; a saved view keeps whatever grouping it was saved with.
export const defaultDisplay: TaskDisplay = { groupBy: "phase", sortBy: "default", hidden: [] };
export const defaultTaskView: TaskViewState = { filters: emptyFilters, display: defaultDisplay };

export const activeFilterCount = (filters: TaskFilters) => filterKeys.filter(key => filters[key]).length;
export const sameDisplay = (a: TaskDisplay, b: TaskDisplay) =>
  a.groupBy === b.groupBy && a.sortBy === b.sortBy && a.hidden.length === b.hidden.length && a.hidden.every(key => b.hidden.includes(key));
export const sameTaskView = (a: TaskViewState, b: TaskViewState) => filterKeys.every(key => a.filters[key] === b.filters[key]) && sameDisplay(a.display, b.display);

export const savedViewsKey = (scope: { principalId: string; categoryId: string; projectId: string }) =>
  `pdos:task-views:v1:${scope.principalId}:${scope.categoryId}:${scope.projectId}`;

const MAX_VIEWS = 12, MAX_NAME = 24;
export const cleanViewName = (name: string) => name.trim().replace(/\s+/g, " ").slice(0, MAX_NAME);

function restoreView(raw: unknown): SavedTaskView | null {
  if (!raw || typeof raw !== "object") return null;
  const value = raw as Record<string, unknown>, filters = value.filters as Record<string, unknown> | undefined, display = value.display as Record<string, unknown> | undefined;
  const name = typeof value.name === "string" ? cleanViewName(value.name) : "";
  if (typeof value.id !== "string" || !value.id || !name || !filters || !display) return null;
  const groupBy = groupOptions.find(option => option.value === display.groupBy)?.value, sortBy = sortOptions.find(option => option.value === display.sortBy)?.value;
  if (!groupBy || !sortBy || !Array.isArray(display.hidden)) return null;
  const hidden = propertyOptions.map(option => option.value).filter(key => (display.hidden as unknown[]).includes(key));
  const restored = { ...emptyFilters };
  for (const key of filterKeys) { const v = filters[key]; if (v != null && typeof v !== "string") return null; restored[key] = v ?? ""; }
  return { id: value.id, name, filters: restored, display: { groupBy, sortBy, hidden } };
}

/** Reads saved views; any storage or parse failure yields `ok: false` and an empty list. */
export function readSavedViews(key: string): { views: SavedTaskView[]; ok: boolean } {
  try {
    const raw = globalThis.localStorage?.getItem(key);
    if (!raw) return { views: [], ok: true };
    const parsed: unknown = JSON.parse(raw);
    return { views: Array.isArray(parsed) ? parsed.map(restoreView).filter((view): view is SavedTaskView => !!view).slice(0, MAX_VIEWS) : [], ok: true };
  } catch { return { views: [], ok: false }; }
}

/** Returns false when this browser would not keep the views; the caller keeps them in memory. */
export function writeSavedViews(key: string, views: SavedTaskView[]): boolean {
  try { if (views.length) globalThis.localStorage.setItem(key, JSON.stringify(views.slice(0, MAX_VIEWS))); else globalThis.localStorage.removeItem(key); return true; } catch { return false; }
}

export const newViewId = () => `v${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
export const viewLimitReached = (views: SavedTaskView[]) => views.length >= MAX_VIEWS;

/** A short default name built from the active filters, e.g. "状态：进行中"; falls back to a numbered name. */
export function suggestViewName(filters: TaskFilters, fields: FilterField[], views: SavedTaskView[]) {
  const parts = filterKeys.filter(key => filters[key]).map(key => fields.find(field => field.key === key)?.options.find(option => option.value === filters[key])?.label).filter(Boolean) as string[];
  const base = cleanViewName(parts.join(" · "));
  if (base && !views.some(view => view.name === base)) return base;
  for (let n = views.length + 1; ; n++) { const name = `视图 ${n}`; if (!views.some(view => view.name === name)) return name; }
}
