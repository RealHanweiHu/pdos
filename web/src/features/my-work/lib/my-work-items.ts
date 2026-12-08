import { formatMoment } from "@/lib/format-time";
import {
  personalAttentionHref,
  type PersonalAttentionItem,
} from "./personal-attention";
import type { PersonalWorkItem } from "./personal-project-work";
import {
  originalTestStartTime,
  testStartWorkbenchHref,
  type PersonalTestStartPromise,
} from "./personal-test-start-promises";
import type { MyOpenItem } from "@/lib/portfolio-reads";

export type WorkKind =
  | "decide"
  | "receive"
  | "verify"
  | "external"
  | "task"
  | "risk"
  | "pai"
  | "test";
export const workKindNames: Record<WorkKind, string> = {
  decide: "待决定",
  receive: "待接收",
  verify: "待验证",
  external: "等外部",
  task: "任务",
  risk: "风险",
  pai: "小Pai",
  test: "开测承诺",
};
export type WorkRow = {
  id: string;
  title: string;
  project: string;
  projectId?: string;
  productId?: string;
  categoryId?: string;
  duePrompt?: boolean;
  /** Who promised whom, for test-start promise rows. */
  party?: string;
  kind: WorkKind;
  state: string;
  due: string | null;
  /** The original due instant, when the source has one; lateness is judged on it (D879). */
  dueAt?: string | null;
  /** The server's verdict (personal boards), when it placed this row (D879). */
  late?: boolean;
  dateKind: string;
  facts: [string, string][];
  target:
    | { href: string }
    | { projectId: string; categoryId: string }
    | { runId: string; categoryId: string };
};
const stateNames: Record<string, string> = {
  proposed: "待开始",
  assigned: "待开始",
  accepted: "待开始",
  in_progress: "进行中",
  submitted: "待验收",
  completed: "已完成",
  in_review: "待审阅",
  open: "待办理",
  running: "进行中",
  offered: "已交样",
  scheduled: "已安排",
  executing: "执行中",
  authorized: "已授权",
  sent: "已登记发送",
  acknowledged: "已登记接收",
  reconciled: "已登记生效",
};
/** Date-only values keep their calendar meaning; instants use the fact's original zone when available. */
export function workDate(value: string | null, zone?: string): string | null {
  if (!value) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: zone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date(value));
  const part = (type: string) =>
    parts.find((item) => item.type === type)?.value;
  return `${part("year")}-${part("month")}-${part("day")}`;
}
/** 小Pai runs waiting on me are shown per run in 要我决定 (D78), not as rows here. */
export function responsibilityRows(
  attention: PersonalAttentionItem[],
  tasks: PersonalWorkItem[],
  legacy: MyOpenItem[],
): WorkRow[] {
  // A task needing acceptance is one responsibility, even when two authorized projections include it.
  const attentionTasks = new Set(
    attention
      .filter(
        (item) =>
          item.kind === "task" || typeof item.details.task_id === "string",
      )
      .map((item) => String(item.details.task_id ?? item.source.id)),
  );
  const rows: WorkRow[] = attention.flatMap((item) => {
    const href = personalAttentionHref(item);
    return href
      ? [
          {
            id: `attention:${item.id}`,
            title: item.title,
            projectId: item.project?.id,
            productId: item.product?.id,
            categoryId: item.category.id,
            duePrompt: item.details.due_prompt === true,
            project: item.project?.name ?? item.category.name,
            kind: item.queue,
            state: item.details.due_prompt === true ? `到期追问 · ${stateNames[item.state] ?? "待办理"}` : stateNames[item.state] ?? "待办理",
            due: workDate(item.due_at),
            dueAt: item.due_at,
            dateKind: "期限",
            facts: [
              ["办理事项", item.reason],
              ["本人责任", item.responsible.name ?? "本人"],
              ...(item.blocked
                ? [["当前限制", item.blocked.message] as [string, string]]
                : []),
              ...(item.due_at
                ? [["期限", formatMoment(item.due_at, { form: "long" })] as [string, string]]
                : []),
              ...(item.valid_until
                ? [["授权有效至", formatMoment(item.valid_until, { form: "long" })] as [string, string]]
                : []),
            ],
            target: { href },
          } as WorkRow,
        ]
      : [];
  });
  for (const item of tasks) {
    if (item.task.state === "completed" || attentionTasks.has(item.task.id))
      continue;
    rows.push(taskRow(item));
  }
  for (const item of legacy) {
    if (
      tasks.some((task) => task.task.id === item.id) ||
      attentionTasks.has(item.id)
    )
      continue;
    rows.push({
      id: `plan:${item.id}`,
      title: item.title,
      project: item.projectName,
      kind: item.kind === "task" ? "task" : "risk",
      state: item.kind === "task" ? "计划安排" : "待处置",
      due: workDate(item.due_date),
      dateKind: "安排日期",
      facts: [
        [
          "来源",
          item.kind === "task"
            ? "项目计划安排；不代表个人承诺"
            : "本人负责的项目待办",
        ],
      ],
      target: {
        href: `/?${new URLSearchParams({
          area: "cockpit",
          category: item.categoryId,
          project: item.projectId,
          ...(item.kind === "task"
            ? { projectView: "tasks", task: item.id }
            : { projectView: "issues", panel: "project-issues" }),
        })}`,
      },
    });
  }
  return sortWorkRows(rows);
}
export function taskRow(item: PersonalWorkItem): WorkRow {
  return {
    id: `task:${item.id}`,
    title: item.task.title,
    project: item.project.name,
    kind: "task",
    state: stateNames[item.task.state],
    due: null,
    dateKind: "",
    facts: [
      ["任务执行人", item.assignee?.name ?? "尚未指定"],
      ["成果接收人", item.recipient?.name ?? "尚未指定"],
      ["任务版本", `v${item.task.revision}`],
    ],
    target: {
      href: `/?${new URLSearchParams({
        area: "cockpit",
        category: item.category.id,
        project: item.project.id,
        projectView: "tasks",
        task: item.task.id,
      })}`,
    },
  };
}
/** 开测承诺 (D853: internal task commitments are gone; test-start promises remain). */
export function testStartRows(starts: PersonalTestStartPromise[]): WorkRow[] {
  const rows: WorkRow[] = [];
  for (const item of starts)
    rows.push({
      id: `test:${item.id}`,
      title: `${item.build.name} · 开始测试`,
      project: item.project.name,
      projectId: item.project.id,
      kind: "test",
      state: {
        awaiting_start: "尚未登记开测",
        past_due_no_start_record: "期限已过，未登记开测",
        started_on_or_before: "按时开测",
        started_late: "晚于承诺开测",
      }[item.timing],
      due: workDate(item.promise.occurred_at, item.promise.original_timezone),
      // The server's rule for a test-start promise: late only while no start is recorded.
      late: item.timing === "past_due_no_start_record",
      dateKind: "承诺",
      party: "我 → 接收人未记录",
      facts: [
        ["承诺开测", originalTestStartTime(item.promise)],
        [
          "实际开测",
          item.actual_start
            ? originalTestStartTime(item.actual_start)
            : "尚未登记",
        ],
        ["接收人", "尚未记录"],
        [
          "测试范围",
          `样件 ${item.coverage.sample_count} · 测试项 ${item.coverage.item_count} · 配对 ${item.coverage.pair_count}`,
        ],
        [
          "原测试",
          `Build ${item.build.id} · 请求 ${item.request.id} · Run ${item.run.id}`,
        ],
        ["办理", "进入后选择上述轮次、请求与测试。"],
      ],
      target: { href: testStartWorkbenchHref(item) },
    });
  return sortWorkRows(rows);
}
function localDay(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}
/**
 * D879: the one lateness rule of 我的工作, the server's (`boards._late`): its own verdict when it
 * placed the row; else an instant is late once it has passed and a calendar date from the next
 * day on. Work handed in waits on its recipient and is not late.
 */
export function rowLate(row: Pick<WorkRow, "due" | "dueAt" | "late" | "state">, now: Date): boolean {
  if (row.late !== undefined) return row.late;
  if (row.state === stateNames.submitted) return false;
  if (row.dueAt && row.dueAt.length > 10) {
    const at = Date.parse(row.dueAt);
    if (!Number.isNaN(at)) return at < now.getTime();
  }
  return !!row.due && row.due < localDay(now);
}
export function sortWorkRows(rows: WorkRow[]) {
  return rows.sort(
    (a, b) =>
      (a.due ?? "9999").localeCompare(b.due ?? "9999") ||
      a.title.localeCompare(b.title, "zh-CN") ||
      a.id.localeCompare(b.id),
  );
}
