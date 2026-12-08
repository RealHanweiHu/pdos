/**
 * D811 F7: archiving 立项书 from one's own list. It is a personal preference
 * (`archived_proposal_ids`): it hides them for this person only and changes nothing about the
 * 立项书, who can read it, or anyone else's list.
 */
import { newPersonalPreferences, type PersonalPreferences, type PreferenceView } from "@/lib/personal-preferences";

export const ARCHIVE_LIMIT = 500;
type Api = <T>(path: string, body?: unknown) => Promise<T>;

/** The archived set after archiving (or restoring) `ids`; newest archived last, capped at the limit. */
export function nextArchived(current: readonly string[], ids: readonly string[], archive: boolean): string[] {
  const key = (id: string) => id.toLowerCase(), chosen = new Set(ids.map(key));
  const kept = current.filter(id => !chosen.has(key(id)));
  const next = archive ? [...kept, ...ids] : kept;
  return [...new Map(next.map(id => [key(id), id])).values()].slice(-ARCHIVE_LIMIT);
}

/** The archived ids, or null when the server does not keep them yet (the list then offers no archive). */
export async function readArchived(api: Api): Promise<string[] | null> {
  const view = await api<PreferenceView>("v1/personal/preferences");
  return Array.isArray(view?.preferences?.archived_proposal_ids) ? view.preferences.archived_proposal_ids : null;
}

/** Read, change and save; one more try when someone saved preferences in between. */
export async function saveArchived(api: Api, ids: readonly string[], archive: boolean): Promise<string[]> {
  for (let attempt = 0; ; attempt++) {
    const view = await api<PreferenceView>("v1/personal/preferences");
    const preferences: PersonalPreferences = { ...newPersonalPreferences(), ...view.preferences };
    const archived = nextArchived(preferences.archived_proposal_ids ?? [], ids, archive);
    try {
      const saved = await api<PreferenceView>("v1/personal/preferences", { expected_revision: view.revision, preferences: { ...preferences, archived_proposal_ids: archived } });
      return saved.preferences.archived_proposal_ids ?? archived;
    } catch (failure) {
      const status = (failure as { status?: number })?.status;
      if (status !== 409 || attempt > 0) throw failure;
    }
  }
}
