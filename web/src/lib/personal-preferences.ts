export type PersonalPreferences = {
  answer_language: "auto" | "zh-CN" | "zh-TW" | "en" | "ja";
  response_detail: "brief" | "balanced" | "detailed";
  role: "product" | "engineering" | "quality" | "manufacturing" | "supply" | "management" | "other" | null;
  department: string | null;
  favorite_category_ids: string[];
  favorite_project_ids: string[];
  /** Interface only (D40): where the app opens and whether navigation counts items needing me. */
  default_home: "work" | "inbox" | "projects" | "cockpit";
  pending_reminders: boolean;
  /** D811 F7: 立项书 archived from this person's own list only. */
  archived_proposal_ids: string[];
  /** D405: the project cockpit's saved views (filters only), kept across devices. */
  cockpit_views: { name: string; view: { set: string; category: string; owner: string; customer: string; focus: string } }[];
};
export type PreferenceCandidate = { kind: "category" | "project"; id: string; label: string; category_id: string; product_id: string | null; href: string };
export type PreferenceView = { revision: number; preferences: PersonalPreferences; navigation_candidates: PreferenceCandidate[]; role_defaults: { welcome_examples: string[]; summary_sections: string[] }; updated_at: string | null };
export type PreferenceOptions = { items: PreferenceCandidate[]; next_cursor: string | null };
/** Tells the app shell that home and reminder settings changed; carries only the saved values. */
export const preferencesSavedEvent = "pdos:personal-preferences-saved";
export const newPersonalPreferences = (): PersonalPreferences => ({ answer_language: "auto", response_detail: "balanced", role: null, department: null, favorite_category_ids: [], favorite_project_ids: [], default_home: "work", pending_reminders: true, archived_proposal_ids: [], cockpit_views: [] });
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
export function validPreferenceSave(value: unknown): boolean {
  if (!record(value) || Object.keys(value).length !== 2 || !Object.keys(value).every(key => ["expected_revision", "preferences"].includes(key)) || typeof value.expected_revision !== "number" || !Number.isSafeInteger(value.expected_revision) || value.expected_revision < 0 || value.expected_revision > 2147483646 || !record(value.preferences)) return false;
  const p = value.preferences;
  return Object.keys(p).length === 10 && Object.keys(p).every(key => Object.keys(newPersonalPreferences()).includes(key))
    && typeof p.answer_language === "string" && ["auto", "zh-CN", "zh-TW", "en", "ja"].includes(p.answer_language)
    && typeof p.response_detail === "string" && ["brief", "balanced", "detailed"].includes(p.response_detail)
    && (p.role === null || typeof p.role === "string" && ["product", "engineering", "quality", "manufacturing", "supply", "management", "other"].includes(p.role))
    && (p.department === null || typeof p.department === "string" && [...p.department].length <= 80 && !/[\u0000-\u001f]/.test(p.department))
    && typeof p.default_home === "string" && ["work", "inbox", "projects", "cockpit"].includes(p.default_home)
    && typeof p.pending_reminders === "boolean"
    && [p.favorite_category_ids, p.favorite_project_ids].every(ids => Array.isArray(ids) && ids.length <= 10 && ids.every(id => typeof id === "string" && uuid.test(id)) && new Set(ids.map(id => id.toLowerCase())).size === ids.length)
    && Array.isArray(p.archived_proposal_ids) && p.archived_proposal_ids.length <= 500 && p.archived_proposal_ids.every(id => typeof id === "string" && uuid.test(id)) && new Set(p.archived_proposal_ids.map(id => id.toLowerCase())).size === p.archived_proposal_ids.length
    && validCockpitViews(p.cockpit_views);
}
const singleLine = (value: unknown, max: number) => typeof value === "string" && [...value].length <= max && !/[\u0000-\u001f]/.test(value);
/** D405: at most 20 uniquely named views of the cockpit's five filters, nothing else. */
export function validCockpitViews(value: unknown): boolean {
  if (!Array.isArray(value) || value.length > 20) return false;
  const filters = { set: 64, category: 64, owner: 64, customer: 200, focus: 64 } as const;
  return value.every(item => record(item) && Object.keys(item).length === 2 && singleLine(item.name, 40) && !!String(item.name).trim() && String(item.name) === String(item.name).trim()
    && record(item.view) && Object.keys(item.view).length === 5 && Object.entries(filters).every(([key, max]) => singleLine((item.view as Record<string, unknown>)[key], max)))
    && new Set(value.map(item => (item as { name: string }).name)).size === value.length;
}

export function preferenceOptionsQuery(params: URLSearchParams): URLSearchParams | null {
  const query = new URLSearchParams();
  for (const [key, value] of params) {
    const valid = key === "kind" ? ["category", "project"].includes(value)
      : key === "query" ? [...value].length <= 100
      : key === "cursor" ? uuid.test(value)
      : key === "page_size" && /^[1-9]\d*$/.test(value) && Number(value) <= 100;
    if (!valid || query.has(key)) return null;
    query.set(key, value);
  }
  return query.has("kind") ? query : null;
}
