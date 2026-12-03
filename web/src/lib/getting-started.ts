import type { PersonalPreferences } from "@/lib/personal-preferences";

/** Role cold-start guide (D90, P230). Steps are server facts; only welcome/dismiss/hints are stored. */
export type GuideStepState = "done" | "ready" | "waiting";
export type GuideTrackKey = "admin" | "product" | "project_owner" | "member" | "management";
export type GuideHintKey = "proposal_editor" | "project_tasks" | "run_decisions" | "settings_admin";
export type GuidePaiStatus = {
  ready: boolean;
  state: "ready" | "model_disabled" | "budget_missing" | "budget_exhausted";
  label: string;
  reason: string | null;
};
export type GuidePai =
  | { kind: "category" | "proposal"; category_id: string; category_name: string; prompt: string }
  | { kind: "work_item"; category_id: string; category_name: string; product_id: string; project_id: string; project_name: string; prompt: string }
  | { kind: "personal"; prompt: string };
export type GuideStep = {
  key: string; title: string; why: string; state: GuideStepState; reason: string | null;
  how?: string[];
  action: { href: string; label: string } | null; pai: GuidePai | null;
};
export type GuideTrack = { key: GuideTrackKey; title: string; steps: GuideStep[]; dismissed: boolean; completed: boolean };
export type GuideAccess = { category_id: string; name: string; level: "product_management" | "edit" | "read"; level_label: string; owner: boolean };
export type GuideView = {
  revision: number;
  welcome: {
    seen: boolean; name: string; administrator: boolean;
    role: PersonalPreferences["role"];
    default_home: PersonalPreferences["default_home"];
    pai_status: GuidePaiStatus;
    access: GuideAccess[];
  };
  tracks: GuideTrack[];
  seen_hints?: GuideHintKey[];
  show_card: boolean;
  updated_at: string | null;
};
export type GuideAction =
  | { expected_revision: number; action: "welcome_seen" | "restore" }
  | { expected_revision: number; action: "dismiss_track"; track: GuideTrackKey }
  | { expected_revision: number; action: "hint_seen"; hint: GuideHintKey };

const tracks = new Set<string>(["admin", "product", "project_owner", "member", "management"]);
const hints = new Set<string>(["proposal_editor", "project_tasks", "run_decisions", "settings_admin"]);
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);

/** BFF gate: exactly one own-state action, nothing that names another person or scope. */
export function validGuideAction(value: unknown): value is GuideAction {
  if (!record(value)) return false;
  const revision = value.expected_revision;
  if (typeof revision !== "number" || !Number.isSafeInteger(revision) || revision < 0 || revision > 2147483646) return false;
  const keys = Object.keys(value).sort().join(",");
  if (value.action === "dismiss_track") return keys === "action,expected_revision,track" && typeof value.track === "string" && tracks.has(value.track);
  if (value.action === "hint_seen") return keys === "action,expected_revision,hint" && typeof value.hint === "string" && hints.has(value.hint);
  return (value.action === "welcome_seen" || value.action === "restore") && keys === "action,expected_revision";
}

/** Only same-app relative links are followed; anything else is dropped rather than opened. */
export function safeGuideHref(href: string): string | null {
  return /^\?[A-Za-z0-9=&%_.-]*$/.test(href) || /^\/categories\/[a-f0-9-]{36}\/proposals\/[a-f0-9-]{36}$/i.test(href) ? href : null;
}

export function firstReadyPrompt(view: GuideView | null | undefined): string | null {
  if (!view || !Array.isArray(view.tracks) || !view.welcome?.pai_status?.ready) return null;
  for (const track of view.tracks) {
    if (track.dismissed || track.completed) continue;
    for (const step of track.steps) {
      if (step.state === "ready" && step.pai?.prompt) return step.pai.prompt;
    }
  }
  return null;
}


/** A second tab may acknowledge a different hint against the same revision. */
export async function saveGuideHint(
  api: (path: string, body?: unknown) => Promise<unknown>, view: Pick<GuideView, "revision" | "seen_hints">, hint: GuideHintKey,
): Promise<GuideView> {
  const path = "v1/personal/getting-started";
  const save = (revision: number) => api(path, { expected_revision: revision, action: "hint_seen", hint });
  let result: unknown;
  try {
    result = await save(view.revision);
  } catch (failure) {
    if ((failure as { status?: number })?.status !== 409) throw failure;
    const current = await api(path) as GuideView;
    result = current.seen_hints?.includes(hint) ? current : await save(current.revision);
  }
  const saved = result as GuideView | null;
  if (!saved?.seen_hints?.includes(hint)) throw new Error("未收到提示保存记录。");
  return saved;
}
