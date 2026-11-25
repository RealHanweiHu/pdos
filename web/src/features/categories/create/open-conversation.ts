/**
 * D746, D747: the personal conversation this browser tab last had open.
 *
 * The panel is rebuilt whenever the page area changes or it is reopened, and the
 * "创建品类" entry always starts a fresh guide. A message typed there used to start a
 * new Session without the earlier questions and answers. The everyday panel now reopens
 * the conversation recorded here, and the guide offers it. Only identifiers are stored,
 * per tab; the server re-reads the Run before anything is shown.
 */
const prefix = "pdos-next:pai-open:";

export type OpenConversation = { runId: string; sessionId: string };

/**
 * D747 余项①: the category panel (`Xiaopai`) keeps its own entry per category, so changing
 * between that category's pages or its projects brings the conversation back. The functions
 * below take this as their owner key; the personal panel keeps the bare principal id.
 */
export const categoryOwner = (principalId: string, categoryId: string) => `${principalId}:category:${categoryId}`;

/** A category run may come back on a page whose own binding it does not contradict. */
export function fitsCategoryPage(run: { proposal_id?: string | null; session_proposal_id?: string | null; project_id?: string | null }, page: { proposalId?: string; projectId?: string }) {
  if (page.proposalId) return run.proposal_id === page.proposalId || run.proposal_id == null && run.session_proposal_id === page.proposalId;
  if (page.projectId) return run.project_id == null || run.project_id === page.projectId;
  return true;
}

export function rememberOpen(principalId: string, value: OpenConversation) {
  try { sessionStorage.setItem(prefix + principalId, JSON.stringify(value)); } catch { /* Optional: a fresh panel still works. */ }
}

export function openConversation(principalId: string): OpenConversation | null {
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem(prefix + principalId) ?? "null");
    if (!value || typeof value !== "object") return null;
    const { runId, sessionId } = value as Record<string, unknown>;
    return typeof runId === "string" && typeof sessionId === "string" ? { runId, sessionId } : null;
  } catch { return null; }
}

/** Without a Session, forget whatever is stored; with one, only if it is that Session. */
export function forgetOpen(principalId: string, sessionId?: string) {
  if (sessionId && openConversation(principalId)?.sessionId !== sessionId) return;
  try { sessionStorage.removeItem(prefix + principalId); } catch { /* Nothing was stored. */ }
}
