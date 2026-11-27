/* D394 / P64: confirmation cards inside a shared thread, and D395 “交给小Pai 处理”.
   The server decides who may see and confirm each card; the browser only checks the shape,
   previews the frozen command under the reader's own session and sends it back unchanged. */
import type { DiscussionScope } from "@/lib/discussions";
import { sameCandidateCommand, type DomainCommand } from "@/lib/domain-candidate";

export type ThreadCardState = "pending" | "adopted" | "cancelled" | "unavailable";
export type ThreadCard = {
  event_id: string; sequence: number; operation: string | null; label: string; title: string;
  state: ThreadCardState; command: DomainCommand | null; receipt: { id: string; operation: string; subject_id: string; subject_type: string } | null;
  requested_by: string | null; confirmed_by: string | null; confirmed_by_name?: string; confirmed_by_other: boolean;
  handler: "owner" | "assignee" | "recipient" | "writer" | null; handler_label: string | null; handler_id: string | null; handler_name: string | null;
  can_confirm: boolean; blocked_reason: string | null;
};
export type ThreadReceipt = { id: string; operation: string; subject_type: string; subject_id: string; label: string };
export type ThreadCards = {
  request_id: string; run_id: string | null; own: boolean; covered: boolean; note: string;
  items: ThreadCard[]; hidden_count: number | null; t0_receipts: ThreadReceipt[]; t0_more: boolean;
  can_revert: boolean; revert: { operation: "ai.run.revert"; product_id: string | null; expected_revision: number } | null;
  requested_by?: string; reverted?: boolean;
};
type Api = <T>(path: string, body?: unknown) => Promise<T>;

const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const states: ThreadCardState[] = ["pending", "adopted", "cancelled", "unavailable"];
const root = ({ categoryId, productId, projectId }: DiscussionScope) => `v1/categories/${categoryId}/products/${productId}/projects/${projectId}`;

export const threadCardsPath = (scope: DiscussionScope, threadId: string, requestId: string) => {
  if (![threadId, requestId].every(value => uuid.test(value))) throw new Error("讨论或请求标识无效。");
  return `${root(scope)}/discussions/${threadId}/agent-requests/${requestId}/candidates`;
};
export const delegatePath = (scope: DiscussionScope, taskId: string) => {
  if (!uuid.test(taskId)) throw new Error("任务标识无效。");
  return `${root(scope)}/comments/work_task/${taskId}/delegate`;
};

/** Shape check only; a card the reader may not see never arrives, it is only counted. */
export function parseThreadCards(value: unknown, requestId: string): ThreadCards {
  if (!record(value) || value.request_id !== requestId || typeof value.own !== "boolean" || typeof value.covered !== "boolean" || !Array.isArray(value.items) || !Array.isArray(value.t0_receipts))
    throw new Error("确认卡无法核对，请刷新后重试。");
  const seen = new Set<string>();
  for (const item of value.items) {
    if (!record(item) || typeof item.event_id !== "string" || seen.has(item.event_id) || !states.includes(item.state as ThreadCardState) || typeof item.can_confirm !== "boolean")
      throw new Error("确认卡无法核对，请刷新后重试。");
    if (item.state === "pending" && !record(item.command)) throw new Error("待确认的卡缺少原候选内容，请刷新后重试。");
    if (item.can_confirm && item.state !== "pending") throw new Error("确认卡状态不一致，请刷新后重试。");
    seen.add(item.event_id);
  }
  if (value.own !== true && (value.run_id !== null || value.can_revert === true)) throw new Error("确认卡范围不一致，请刷新后重试。");
  return value as unknown as ThreadCards;
}

/** Who a card is for, in the reader's words. */
export function cardFor(card: ThreadCard, principalName?: string): string {
  if (card.state === "adopted") {
    const by = card.confirmed_by_name ?? "成员";
    return card.confirmed_by_other ? `${by} 已确认（应 ${card.requested_by ?? "发起人"} 请求）` : `${by} 已确认`;
  }
  if (card.state === "cancelled") return "所在运行已取消或撤回";
  if (card.state === "unavailable") return "原候选已不能核对";
  if (card.can_confirm) return principalName ? `由你（${principalName}）确认` : "由你确认";
  return card.handler_name ? `等${card.handler_label ?? ""} ${card.handler_name} 确认` : card.blocked_reason ?? "等有权的人确认";
}

/** Preview the frozen command under the reader's own session; the server rechecks everything. */
export async function previewCard(api: Api, scope: DiscussionScope, card: ThreadCard): Promise<{ command: DomainCommand; review: Record<string, unknown> }> {
  if (card.state !== "pending" || !card.command || !card.can_confirm) throw new Error("这张卡当前不能由你确认。");
  const result = await api<{ command: DomainCommand; review: Record<string, unknown> }>(`v1/categories/${scope.categoryId}/commands/preview`, card.command);
  if (!result?.command || !sameCandidateCommand(result.command, card.command) || !result.command.payload.confirmation_token)
    throw new Error("预览与原候选不一致，请刷新后重新核对。");
  return { command: result.command, review: record(result.review) ? result.review : {} };
}

export async function confirmCard(api: Api, scope: DiscussionScope, card: ThreadCard, previewed: DomainCommand): Promise<{ id: string; operation: string }> {
  if (!card.command || !sameCandidateCommand(previewed, card.command)) throw new Error("提交内容与原候选不一致，请重新核对。");
  const receipt = await api<{ id: string; operation: string }>(`v1/categories/${scope.categoryId}/commands`, previewed);
  if (!receipt?.id || receipt.operation !== card.command.operation) throw new Error("确认结果尚未核对，请刷新查看。");
  return receipt;
}

/** The requester's own revert of the run's automatic writes (T1, DC-11): preview first. */
export function revertCommand(cards: ThreadCards, categoryId: string): DomainCommand {
  if (!cards.own || !cards.can_revert || !cards.revert || !cards.run_id) throw new Error("只有发起人可以撤回这次运行的自动写入。");
  return {
    command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), category_id: categoryId, product_id: cards.revert.product_id,
    operation: "ai.run.revert", expected_revision: cards.revert.expected_revision, source_read_set: [], payload: { run_id: cards.run_id },
  };
}

export type DelegationSpec = { kind: "work_task_delegation"; version: 1; subject: { title: string; revision: number }; outcome_spec: { key: string; text: string; required: boolean }[]; authorization: Record<string, string>; budget: { max_actions: number } };
export const DELEGABLE_STATES = ["proposed", "assigned", "accepted", "in_progress", "submitted"];
/** Only the task's owner, on an open task; the server rechecks owner, state and revision. */
export function mayDelegate(task: { owner_id: string; state: string }, principalId: string) {
  return task.owner_id === principalId && DELEGABLE_STATES.includes(task.state);
}
export async function delegateTask(api: Api, scope: DiscussionScope, task: { id: string; revision: number }, instruction: string, requestKey: string) {
  const value = await api<{ delegation?: DelegationSpec }>(delegatePath(scope, task.id), { task_revision: task.revision, instruction: instruction.trim().slice(0, 1000), request_key: requestKey });
  if (value?.delegation?.kind !== "work_task_delegation" || value.delegation.subject.revision !== task.revision) throw new Error("委托结果尚未核对，请刷新任务评论查看。");
  return value.delegation;
}
