import styles from "./task-view.module.css";

/** Task states as the list and detail show them. "planned" is kept for older callers; plan rows now show as "proposed" (P258). */
export type TaskIconState = "planned" | "proposed" | "assigned" | "accepted" | "in_progress" | "blocked" | "submitted" | "completed" | "cancelled";

// An unrecognized state still draws (a ring with a dot); its text label says what it is.
const knownStates = new Set<string>(["planned", "proposed", "assigned", "accepted", "in_progress", "blocked", "submitted", "completed", "cancelled"]);

/**
 * One small status glyph per state, read left to right as the work moves: dashed (not yet anyone's),
 * hollow (waiting), ring (taken on), half (in progress), three quarters (waiting for review),
 * check (completed), cross (cancelled); blocked (held up by an open external wait) is a ring with a bar. The state name always travels with it as its accessible name.
 */
export function TaskStateIcon({ state, label, size = 14 }: { state: string; label: string; size?: number }) {
  return <svg className={styles.stateIcon} data-state={state} width={size} height={size} viewBox="0 0 14 14" role="img" aria-label={label}>
    <title>{label}</title>
    {state === "completed" ? <><circle cx="7" cy="7" r="6.25" fill="currentColor"/><path d="M4.4 7.2 6.2 9l3.4-3.6" fill="none" stroke="var(--surface)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/></>
      : state === "cancelled" ? <><circle cx="7" cy="7" r="6.25" fill="currentColor"/><path d="m5 5 4 4m0-4-4 4" fill="none" stroke="var(--surface)" strokeWidth="1.4" strokeLinecap="round"/></>
      : <>
        <circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeDasharray={state === "planned" || state === "proposed" ? "2.6 1.72" : undefined}/>
        {state === "in_progress" && <path d="M7 7V3.4a3.6 3.6 0 0 1 0 7.2Z" fill="currentColor"/>}
        {state === "blocked" && <path d="M4.6 7h4.8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round"/>}
        {state === "submitted" && <path d="M7 7V3.4a3.6 3.6 0 1 1-3.6 3.6Z" fill="currentColor"/>}
        {!knownStates.has(state) && <circle cx="7" cy="7" r="1.2" fill="currentColor"/>}
      </>}
  </svg>;
}
