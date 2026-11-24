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
