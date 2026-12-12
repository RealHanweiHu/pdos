import { skillTitle } from "./agent-skills";
import type { ContextMetrics } from "./run-context-metrics";

export type ContextIssue = { field: string; reason: string };
export type ProcessStep = { id: string; sequence: number; at: string; kind: string; tool: string | null; facade_kind?: string | null; skill: string | null; version: string | null; status: string | null; context_fields?: string[]; context_omitted?: ContextIssue[]; context_issues?: ContextIssue[]; context_metrics?: ContextMetrics };
/** Why a failed run stopped, written by the server for the person who asked (11-19 P0-02). */
export type RunFailureView = {
  run_id?: string | null;
  category: string | null; reason: string | null; stage: string | null; stage_label: string | null;
  cause: string; next_step: string; retry: boolean;
};

export type WorkingStatePlanStep = {
  step_id: string; tool: string; status: "pending" | "in_progress" | "done" | "failed"; turn: number;
};
export type WorkingStateProjection = {
  version: number; work_state_revision: number | null; turn: number | null;
  tools_used: number | null; carried_unfinished_count: number | null;
  remaining_budget: { model_turns: number | null; tool_calls: number | null; tokens: number | null } | null;
  plan_steps: WorkingStatePlanStep[];
};
export type RunProcessData = {
  run_id: string; status: string; reverted: boolean; error_code: string | null;
  started_at: string; observed_at: string; last_recorded_at: string | null; ended_at: string | null; elapsed_seconds: number | null;
  call_counts: { total: number; completed: number; pending: number; failed: number };
  source_count: number; business_receipt_count: number;
  sources: { id: string; title: string; bound_revision: number; current_revision: number }[]; next_source_cursor: string | null;
  receipts: { id: string; operation: string; subject_id: string; subject_revision: number }[];
  next_receipt_cursor: string | null; working_state?: WorkingStateProjection | null;
  steps: ProcessStep[]; next_before: number | null;
};
export const usedSkillName = skillTitle;
export function actionLabel(tool: string | null): string {
  if (!tool) return "已登记处理步骤";
  if (tool === "mcp.tools.list") return "核对已授权的外部工具";
  if (tool === "mcp.read") return "读取已授权的外部资料";
  if (tool.startsWith("research.")) return "搜索、读取并核对公开资料";
  if (tool.startsWith("calc.")) return "按固定口径计算或比较";
  if (tool === "evidence.extract") return "提取所选原件中的事实";
  if (tool.startsWith("category.")) return "核对品类资料";
  // P7: name what is being read or prepared in the person's words; a tool this table does not know still reads plainly.
  const subject = toolSubjects[tool.split(".")[0]];
  if (tool.includes("read") || tool.includes("list") || tool.includes("search")) return subject ? `读取${subject}` : "读取相关资料";
  return subject ? `准备${subject}的修改，等你确认` : "准备修改，等你确认";
}
const toolSubjects: Record<string, string> = {
  work: "项目计划与任务", project: "项目信息", my_work: "我的工作", build: "试制轮次", quality: "问题记录", change: "变更记录",
  proposal: "立项书", product: "产品定义", verification: "验证资料", test: "测试记录", supply: "物料与供方资料", cost: "成本资料",
  field: "现场反馈", release: "发布资料", knowledge: "经验与规则", npi: "NPI 资料", engineering: "工程配置", customer: "客户资料",
  evidence: "已绑定的资料", assistant: "公司资料", memory: "个人记忆", dingtalk: "钉钉里的信息", platform: "工作区设置", workspace: "工作区资料",
  analysis: "分析数据", scope_note: "范围备注", result: "已有结果",
};
export function processStepLabel(step: ProcessStep): string {
  switch (step.kind) {
    case "accepted": return "工作已保存，等待执行";
    case "skill_loaded": return `加载${step.skill ? usedSkillName(step.skill) : "本次工作方法"}${step.version ? ` · ${step.version}` : ""}`;
    case "context_projected": return step.status === "rejected" ? "所需资料合同不匹配，已保留核对原因" : `已按当前方法核对资料范围${step.context_omitted?.length ? ` · 省略 ${step.context_omitted.length} 个字段` : ""}`;
    case "context_observed": return "已记录本次上下文计量";
    case "context_admission_observed": return "必需上下文未装入，本次模型调用已停止";
    case "model_started": return "整理已取得的信息并选择下一步";
    case "model_resent": return "模型回复中断或不可用，已重新请求";
    case "model_failover": return "主模型限流，已按同档位白名单切换备用模型";
    case "tool_started": return conversationAction(step.tool, step.facade_kind);
    case "tool_finished": return `本步处理已返回 · ${conversationAction(step.tool, step.facade_kind)}`;
    case "category_candidate": return "已准备品类草案";
    case "domain_candidate": return "已准备待确认内容";
    case "category_adopted": return "品类已由本人确认创建";
    case "needs_input": return "等待你的答复或确认";
    case "model_unavailable": return "模型暂不可用，已保留原工作";
    case "reconciliation_required": return "原调用结果待核对，不自动重发";
    case "run_reconciled": return "已核对原运行并保留已提交结果";
    case "run_state":
    case "finished": return ({ completed: "本次处理已形成结果", partial: "已形成部分结果，仍有待完成事项", failed: "执行未完成，请核对已保存记录", cancelled: "已停止后续执行，已做结果保留", waiting_input: "等待答复或运行条件恢复" } as Record<string,string>)[step.status ?? ""] ?? "已记录当前执行状态";
    default: return "已登记处理步骤";
  }
}
export function contextIssueLabel(issue: ContextIssue): string {
  const root = issue.field.split("/")[1];
  const field = ({ goal: "本次目标", sources: "绑定来源", category: "品类资料", product: "型号资料", proposal: "当前立项书", conversation: "原工作记忆" } as Record<string,string>)[root] ?? "扩展资料";
  return `${field}：${issue.reason === "outside_skill_context_schema" ? "当前方法未声明使用这一字段，未提供给模型" : issue.reason === "context_required" ? "必要字段尚未提供" : "字段格式与当前方法的资料合同不符"}`;
}
export function processAge(value: RunProcessData, localSeconds = 0): string {
  const terminal = ["completed", "partial", "failed", "cancelled"].includes(value.status);
  if (terminal && value.elapsed_seconds === null) return "结束时刻未记录";
  // While waiting on the person, count from the question that is waiting, not from the run's start.
  const asked = value.status === "waiting_input" ? value.steps.findLast(step => step.kind === "needs_input")?.at : undefined;
  const seconds = terminal ? value.elapsed_seconds! : Math.max(0, (Date.parse(value.observed_at) - Date.parse(asked ?? value.started_at)) / 1000 + localSeconds);
  if (!Number.isFinite(seconds)) return "时间记录暂不可核对";
  const total = Math.floor(seconds);
  return total < 60 ? `${total} 秒` : total < 3600 ? `${Math.floor(total / 60)} 分 ${total % 60} 秒` : `${Math.floor(total / 3600)} 小时 ${Math.floor(total % 3600 / 60)} 分`;
}
export function mergeProcessSteps(older: ProcessStep[], current: ProcessStep[]): ProcessStep[] {
  return [...new Map([...older, ...current].map(row => [row.sequence, row])).values()].sort((a,b) => a.sequence-b.sequence);
}

export type ProgressEntry = { id: string; text: string; kind: "read" | "search" | "write" | "context" | "skill" | "issue" | "note"; returned: number; pending: number; tool?: string; steps: { id: string; at: string; label: string }[] };
export type ProgressPhase = {
  id: string;
  label: string;
  kind: ProgressEntry["kind"];
  entries: ProgressEntry[];
};

const groupableKinds = new Set<ProgressEntry["kind"]>(["read", "search"]);

function summarizePhase(entries: ProgressEntry[]): string {
  const unique = [...new Set(entries.map(entry => entry.text))];
  if (unique.length <= 3) return unique.join("、");
  return `${unique.slice(0, 2).join("、")}等 ${unique.length} 项`;
}

/** Group consecutive read/search actions into concise phase lines (e.g. "读取项目信息、查找公司资料"). */
export function conversationPhases(entries: ProgressEntry[]): ProgressPhase[] {
  const phases: ProgressPhase[] = [];
  for (const entry of entries) {
    const last = phases.at(-1);
    if (last && groupableKinds.has(entry.kind) && groupableKinds.has(last.kind)) {
      last.entries.push(entry);
      last.label = summarizePhase(last.entries);
      if (entry.kind === "search") last.kind = "search";
      continue;
    }
    phases.push({ id: entry.id, label: entry.text, kind: entry.kind, entries: [entry] });
  }
  return phases;
}
const conversationActions: Record<string, string> = {
  "assistant.search": "查找公司资料", "memory.search": "查找个人记忆",
  "assistant.read": "阅读检索结果", "project.read": "读取项目信息",
  "category.read": "读取品类资料", "category.list": "查看可访问品类",
  "category.parameters.list": "读取规格字典", "category.competitors.list": "读取竞品记录",
  "category.knowledge.list": "读取品类资料", "proposal.read": "读取立项书",
  "proposal.items.read": "读取立项书条目", "proposal.create": "准备立项书",
  "proposal.item.patch": "准备立项书修订", "evidence.search": "检索已绑定资料",
  "evidence.artifact.read": "读取选定资料", "research.search": "搜索公开资料",
  "category.create": "起草品类草案", "conversation.history": "回看之前的对话",
  "research.fanout": "分项调研公开资料", "research.read": "阅读公开页面", "skill.load": "加载技能",
  "workspace.inspect": "查看工作区里的资料", "workspace.search": "查找资料",
  "my_work.read": "读取我的工作", "project.status.read": "读取项目状态", "project.team.read": "读取项目团队",
  "project.tooling_progress.read": "读取开模进度",
  "project.changes.read": "读取变更记录",
  "project.cost.read": "读取 Build 成本",
  "work.plan.read": "读取项目计划", "work.task.read": "读取任务",
  "work.external_wait.read": "读取在等的外部回复", "work.specification.read": "读取规格", "build.read": "读取试制轮次",
  "quality.issue.read": "读取问题记录", "dingtalk.todos.read": "读取钉钉待办", "dingtalk.calendar.read": "读取钉钉日程",
  "dingtalk.directory.read": "读取钉钉通讯录",
};
const facadeKindActions: Record<string, string> = {
  enterprise: "查找公司资料",
  web: "搜索公开资料",
  memory: "查找个人记忆",
  evidence: "检索已绑定资料",
  my_work: "读取我的工作",
  categories: "查看可访问品类",
  category: "读取品类资料",
  category_parameters: "读取规格字典",
  category_competitors: "读取竞品记录",
  category_knowledge: "读取品类资料",
  proposal: "读取立项书",
  proposal_items: "读取立项书条目",
  product_baseline: "读取产品定义基线",
  project: "读取项目信息",
  project_status: "读取项目状态",
  project_team: "读取项目团队",
  project_tooling_progress: "读取开模进度",
  project_changes: "读取变更记录",
  project_cost: "读取 Build 成本",
  work_plan: "读取项目计划",
  work_task: "读取项目任务",
  work_external_wait: "读取在等的外部回复",
  work_specification: "读取规格要求",
  build: "读取试制轮次",
  build_lot: "读取试制批次",
  build_sample: "读取样件记录",
  test_run: "读取测试记录",
  quality_issue: "读取问题记录",
  supply_commitment: "读取供方承诺",
  conversation_history: "回看之前的对话",
  assistant_citations: "核对已有引用",
  assistant_materials: "查看已固定资料",
  platform: "读取工作区设置",
  dingtalk_todos: "读取钉钉待办",
  dingtalk_calendar: "读取钉钉日程",
  dingtalk_directory: "读取钉钉通讯录",
  analysis_bom_compare: "比对 BOM 差异",
  analysis_readings_stats: "统计测试读数",
  analysis_cpk_compute: "计算 CPK 与过程能力",
  analysis_tolerance_stackup: "计算公差叠加",
  analysis_what_if_simulate: "进行敏感性推演",
};

/** Preserve action order and pair each return with an observed start, even for interleaved tools. */
export function conversationProgress(steps: ProcessStep[]): ProgressEntry[] {
  const rows: ProgressEntry[] = [];
  const pending = new Map<string, ProgressEntry[]>();
  for (const step of mergeProcessSteps([], steps)) {
    const tool = step.tool ?? "";
    const facadeKind = step.facade_kind ?? "";
    const key = facadeKind ? `${tool}:${facadeKind}` : tool;
    const detail = { id: step.id, at: step.at, label: processStepLabel(step) };
    if (step.kind === "tool_started" || step.kind === "tool_finished") {
      if (tool === "skill.load") continue;
      const text = conversationAction(step.tool, step.facade_kind);
      const queue = pending.get(key) ?? [];
      const returned = step.kind === "tool_finished";
      let row = returned ? queue.shift() : undefined;
      if (!row) {
        const last = rows.at(-1);
        row = last?.text === text && last.tool === key ? last : undefined;
      }
      if (!row) {
        const kind = /search|fanout/.test(tool) ? "search" : /create|patch|prepare|publish|record/.test(tool) ? "write" : "read";
        row = { id: step.id, text, kind, tool: key, returned: 0, pending: 0, steps: [] };
        rows.push(row);
      }
      row.steps.push(detail);
      if (returned) { row.returned++; row.pending = Math.max(0, row.pending-1); }
      else { row.pending++; queue.push(row); }
      pending.set(key, queue);
      continue;
    }
    const skill = step.skill && usedSkillName(step.skill);
    const cleanup = step.kind === "context_observed" && step.context_metrics?.cleanup?.applied;
    const note = ({ category_candidate: "我把品类范围和初始资料整理成了草案，可以打开核对。", domain_candidate: "我已起草好待确认的内容，可以查看详情。", category_adopted: "你已确认创建，品类已保存。", needs_input: "我整理出了需要你决定的问题。" } as Record<string, string>)[step.kind];
    const text = note ?? (step.kind === "skill_loaded" && skill && skill !== step.skill ? `使用「${skill}」`
      : cleanup ? "整理了对话上下文"
      : step.kind === "model_unavailable" ? "模型暂不可用"
      : step.kind === "model_resent" ? "模型回复中断，已重新请求"
      : step.kind === "reconciliation_required" ? "调用结果待核对"
      : step.kind === "context_admission_observed" || step.kind === "context_projected" && step.status === "rejected" ? "所需资料未能载入"
      : null);
    if (text) {
      const last = rows.at(-1);
      if (last?.text === text) { last.steps.push(detail); continue; }
      rows.push({ id: step.id, text, kind: note ? "note" : cleanup ? "context" : step.kind === "skill_loaded" ? "skill" : "issue", returned: 0, pending: 0, steps: [detail] });
    }
  }
  return rows;
}

export function conversationAction(tool: string | null, facadeKind?: string | null) {
  if (facadeKind && Object.hasOwn(facadeKindActions, facadeKind)) return facadeKindActions[facadeKind];
  return tool && Object.hasOwn(conversationActions, tool) ? conversationActions[tool] : actionLabel(tool);
}

export function progressCounts(row: ProgressEntry, running: boolean) {
  if (!row.returned && !row.pending) return "";
  const pending = running ? "进行中" : "未见返回";
  if (row.returned + row.pending === 1) return row.returned ? "已返回" : pending;
  return [row.returned && `${row.returned} 次返回`, row.pending && `${row.pending} 次${pending}`].filter(Boolean).join(" · ");
}

export function progressTitle(value: RunProcessData, steps: ProcessStep[]) {
  if (value.reverted) return "撤回已办理";
  if (value.status === "running") {
    const latest = steps.findLast(step => ["model_started", "tool_started", "tool_finished"].includes(step.kind));
    if (latest?.kind === "tool_started") return `${conversationAction(latest.tool, latest.facade_kind)}…`;
    if (latest?.kind === "model_started") return "正在思考并整理回复…";
    return "正在整理回复…";
  }
  if (value.status === "waiting_input") return value.error_code ? "等待恢复" : "等待你答复";
  return ({ completed: "处理完成", queued: "等待处理", partial: "部分完成", failed: "处理未完成", cancelled: "已停止" } as Record<string, string>)[value.status] ?? "处理过程";
}
