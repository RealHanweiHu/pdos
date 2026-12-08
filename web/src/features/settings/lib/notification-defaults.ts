/** Settings → 工作日历 → 通知缺省 (D391): the tenant's merge window and 小Pai mention cooldown. */
export type NotificationDefaults = {
  merge_window_minutes: number; mention_cooldown_days: number; revision: number; is_default: boolean;
  reason: string | null; updated_at: string | null; updated_by: { id: string; name: string | null } | null;
  can_manage: boolean; cooldown_basis: string;
};
export type DefaultsDraft = { window: string; days: string; reason: string };

export const WINDOW_RANGE = [1, 1440] as const;
export const COOLDOWN_RANGE = [1, 5] as const;

export const defaultsDraft = (value: NotificationDefaults): DefaultsDraft => ({ window: String(value.merge_window_minutes), days: String(value.mention_cooldown_days), reason: "" });

const whole = (text: string, [low, high]: readonly [number, number]) => /^\d+$/.test(text.trim()) && Number(text) >= low && Number(text) <= high;

export function defaultsProblems(draft: DefaultsDraft, current: NotificationDefaults): string[] {
  const problems: string[] = [];
  if (!whole(draft.window, WINDOW_RANGE)) problems.push(`合并窗口须是 ${WINDOW_RANGE[0]}–${WINDOW_RANGE[1]} 分钟的整数。`);
  if (!whole(draft.days, COOLDOWN_RANGE)) problems.push(`提及冷却须是 ${COOLDOWN_RANGE[0]}–${COOLDOWN_RANGE[1]} 个工作日的整数。`);
  if (!draft.reason.trim()) problems.push("请写明修改原因。");
  else if (draft.reason.trim().length > 200) problems.push("修改原因不超过 200 字。");
  if (!problems.length && Number(draft.window) === current.merge_window_minutes && Number(draft.days) === current.mention_cooldown_days) problems.push("数值与当前相同，无需保存。");
  return problems;
}

export const defaultsBody = (draft: DefaultsDraft, revision: number, requestKey: string) => ({
  merge_window_minutes: Number(draft.window), mention_cooldown_days: Number(draft.days), reason: draft.reason.trim(), expected_revision: revision, request_key: requestKey,
});
