import { peekPersonalBoards, peekPersonalReminder, readPersonalBoards, readPersonalReminder } from "@/features/my-work/lib/personal-boards";
import type { GlobalArea } from "@/lib/global-navigation";

/** The two interface settings the shell uses (D40); everything else stays in settings. */
export type ShellPreferences = { default_home: "work" | "inbox" | "projects" | "cockpit"; pending_reminders: boolean };
export const defaultShellPreferences: ShellPreferences = { default_home: "work", pending_reminders: true };
type Api = <T>(path: string) => Promise<T>;

const homes = new Set(["work", "inbox", "projects", "cockpit"]);
const roles = new Set(["product", "engineering", "quality", "manufacturing", "supply", "management", "other"]);
/** A missing or unexpected value falls back to the app default instead of failing the shell. */
export function shellPreferences(value: unknown): ShellPreferences {
  const preferences = value && typeof value === "object" ? (value as { preferences?: Record<string, unknown> }).preferences ?? value : null;
  const record = preferences && typeof preferences === "object" ? preferences as Record<string, unknown> : {};
  return {
    default_home: typeof record.default_home === "string" && homes.has(record.default_home) ? record.default_home as ShellPreferences["default_home"] : "work",
    pending_reminders: typeof record.pending_reminders === "boolean" ? record.pending_reminders : true,
  };
}
/** P243: read the person's declared role without changing ShellPreferences' shape. */
export function preferenceRole(value: unknown): "product" | "engineering" | "quality" | "manufacturing" | "supply" | "management" | "other" | null {
  const preferences = value && typeof value === "object" ? (value as { preferences?: Record<string, unknown> }).preferences ?? value : null;
  const record = preferences && typeof preferences === "object" ? preferences as Record<string, unknown> : {};
  return typeof record.role === "string" && roles.has(record.role)
    ? record.role as "product" | "engineering" | "quality" | "manufacturing" | "supply" | "management" | "other"
    : null;
}

/** A bare entry names no page, category or project; only it opens the chosen home. */
export function bareEntry(search: string): boolean {
  const params = new URLSearchParams(search);
  return !["area", "category", "project", "bench"].some(key => params.has(key));
}
export function defaultHomeArea(search: string, preferences: ShellPreferences): GlobalArea | null {
  if (!bareEntry(search)) return null;
  return preferences.default_home === "work" ? null : preferences.default_home;
}
/** D341: how long a bare entry waits for the saved home before showing the app default. */
export const homeWaitMs = 1500;

/**
 * Items that need me (D341): 要我决定 (named reviews and, per D78, each 小Pai run waiting on
 * my confirmation or answer, counted once per run) + 要我接收 + 要我验证. Waiting on
 * others and my own in-progress tasks are not reminders. Counted on the server together
 * with the 我的工作 boards (D796), so the badge and the page show the same number and a
 * page change reuses the recent read instead of starting four new ones.
 */
export async function readPendingCount(
  api: Api, principalId: string,
  options: { search?: string; settle?: () => Promise<void> } = {},
): Promise<number> {
  const search = options.search ?? (typeof window === "undefined" ? undefined : window.location.search);
  // 我的工作 reads the whole boards anyway: the badge shares that read, as does any page
  // with a recent one.
  const held = peekPersonalBoards(api, principalId);
  if (held) return (await held).counts.reminder;
  if (search === undefined || boardsPage(search)) return (await readPersonalBoards(api, principalId)).counts.reminder;
  // Elsewhere the badge reads only its count (D902) and, since even that is the heaviest
  // read of the page (12-06: started with the page it made a 0.1 s project read take ~1 s),
  // waits until the page's first data is in and the browser is idle.
  const recent = peekPersonalReminder(api, principalId);
  if (recent) return recent;
  await (options.settle ?? pageSettled)();
  const meanwhile = peekPersonalBoards(api, principalId);
  return meanwhile ? (await meanwhile).counts.reminder : readPersonalReminder(api, principalId);
}

/** Pages that read the 我的工作 boards themselves: a bare entry opens 我的工作 by default. */
export function boardsPage(search: string): boolean {
  const area = new URLSearchParams(search).get("area");
  return area === "work" || bareEntry(search);
}
export const badgeSettleMs = 2000;
function pageSettled(): Promise<void> {
  return new Promise(resolve => {
    setTimeout(() => {
      if (typeof requestIdleCallback === "function") requestIdleCallback(() => resolve(), { timeout: badgeSettleMs });
      else resolve();
    }, badgeSettleMs);
  });
}

export const countText = (count: number) => count > 99 ? "99+" : String(count);
