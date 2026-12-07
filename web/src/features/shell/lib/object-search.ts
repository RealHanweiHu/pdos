export const searchKinds = { all: "全部对象", project: "项目", task: "任务", issue: "问题", file: "文件", conversation: "对话", product: "型号", proposal: "立项书", category: "品类" } as const;
export type SearchKind = keyof typeof searchKinds;
/** `category_id` is "" for a conversation outside any category; `project_id` names the project a task or issue belongs to. */
export type SearchItem = { kind: Exclude<SearchKind, "all">; id: string; title: string; category_id: string; category_name: string; product_id: string | null; project_id?: string | null };
export type SearchPage = { query: string; kind: SearchKind; items: SearchItem[]; next_cursor: string | null; as_of: string };
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;

export function searchHref(item: SearchItem): string | null {
  if (!uuid.test(item.id)) return null;
  // F5: a conversation opens its latest run, inside its category when it has one.
  if (item.kind === "conversation") return `/dingtalk/runs/${item.id}${uuid.test(item.category_id) ? `?category=${item.category_id}` : ""}`;
  if (!uuid.test(item.category_id)) return null;
  if (item.kind === "proposal") return `/categories/${item.category_id}/proposals/${item.id}`;
  if (item.kind === "project") return `?${new URLSearchParams({ area: "cockpit", category: item.category_id, project: item.id })}`;
  if (item.kind === "category" && item.id === item.category_id) return `?${new URLSearchParams({ area: "category", category: item.id })}`;
  if (item.kind === "product" && item.product_id === item.id) return `?${new URLSearchParams({ area: "category", category: item.category_id, bench: "products", view: "overview", product: item.id })}`;
  const project = item.project_id && uuid.test(item.project_id) ? item.project_id : null;
  if (item.kind === "task" && project) return `?${new URLSearchParams({ area: "cockpit", category: item.category_id, project, projectView: "tasks", task: item.id })}`;
  if (item.kind === "issue" && project) return `?${new URLSearchParams({ area: "cockpit", category: item.category_id, project, projectView: "issues", panel: "project-issues" })}`;
  if (item.kind === "file") return `?${new URLSearchParams({ area: "knowledge", category: item.category_id, bench: "knowledge", view: "sources", ...(item.product_id && uuid.test(item.product_id) ? { product: item.product_id } : {}) })}`;
  return null;
}

type UnifiedItem = { latest_run?: { run_id?: unknown }; first_goal?: unknown; presentation?: { title?: unknown }; scope?: { category_id?: unknown }; context_label?: unknown };
/** F5: conversations come from the unified conversation list's own title search (P249), shaped as search rows. */
export function conversationResults(value: unknown, query: string): SearchPage {
  const body = value as { items?: unknown; has_more?: unknown; as_of?: unknown };
  if (!body || !Array.isArray(body.items) || typeof body.as_of !== "string") throw new Error("对话搜索结果无法核对，请重试。");
  const items = (body.items as UnifiedItem[]).flatMap(item => {
    const run = typeof item.latest_run?.run_id === "string" ? item.latest_run.run_id : "";
    const custom = typeof item.presentation?.title === "string" ? item.presentation.title : "";
    const goal = typeof item.first_goal === "string" ? item.first_goal : "";
    const title = (custom || goal).split("\n")[0].trim().slice(0, 80);
    if (!uuid.test(run) || !title) return [];
    const category = typeof item.scope?.category_id === "string" ? item.scope.category_id : "";
    const label = typeof item.context_label === "string" && item.context_label ? item.context_label : category ? "品类对话" : "个人对话";
    return [{ kind: "conversation" as const, id: run, title, category_id: category, category_name: label, product_id: null, project_id: null }];
  });
  return { query, kind: "conversation", items, next_cursor: null, as_of: body.as_of };
}

/** U13: with 全部对象 each kind is searched on its own and shown in this order, so one project is not buried under thirty proposals. */
export const groupedKinds = ["project", "task", "issue", "file", "conversation", "product", "category", "proposal"] as const satisfies readonly Exclude<SearchKind, "all">[];
export const groupSize = 5;
/** Typing searches by itself once the text can name something: two characters, or one that is not plain ASCII (一个汉字). */
export function searchReady(query: string): boolean {
  const q = query.trim();
  return q.length >= 2 || /[^\x00-\x7f]/.test(q);
}
