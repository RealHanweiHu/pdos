/** Presentation destinations only. Every embedded command retains its server scope. */
// P258 / D858 step 2e: the plan is the tasks — 计划 is part of 任务 (时间线、外部等待、编排计划),
// and the unbuilt 会议 placeholder is gone. Old links with projectView=plan still open 任务.
export const projectViews = [
  { id: "now", label: "概览" }, { id: "tasks", label: "任务" },
  { id: "docs", label: "文件" },
  { id: "team", label: "团队" }, { id: "prep", label: "产品与工程" }, { id: "builds", label: "试制与验证" },
  { id: "issues", label: "问题与变更" }, { id: "review", label: "评审与交付" },
  { id: "gates", label: "阶段与门禁" }, { id: "feedback", label: "现场反馈" },
] as const;
export type ProjectViewId = typeof projectViews[number]["id"];
export function projectView(value: string | null): ProjectViewId {
  if (value === "plan") return "tasks";
  if (value === "meetings") return "now";
  return projectViews.find(item => item.id === value)?.id ?? "now";
}
/** The 任务 tab's sub-view from an address, including the retired 计划 tab's panels. */
export type TaskTabView = "list" | "waits" | "plan";
export function taskTabView(view: string | null, panel: string | null): TaskTabView {
  if (panel === "waits" || panel === "commitments") return "waits";
  if (panel === "plan" || panel === "milestones" || (view === "plan" && panel !== "resources")) return "plan";
  return "list";
}
export const professionalViews = {
  // P274: keep everyday primary sub-tabs compact (27 -> 15 across views); lower-frequency
  // specialist panels sit in `morePanels` (one click away and 100% URL deep-link compatible).
  docs: {
    title: "文件",
    description: "查找项目可用资料，上传原件并核对引用版本。",
    panels: [["files", "文件"], ["originals", "上传与管理"]],
    morePanels: [["sources", "原文与摘录"], ["lifecycle", "保留与停用"]],
  },
  prep: {
    title: "产品与工程",
    description: "规格、配置和制品在同一处核对，正式基线独立保留。",
    panels: [
      ["definition", "产品定义"], ["build", "工程配置与 BOM"],
      ["supply", "物料齐套"], ["cost", "成本"],
    ],
    morePanels: [
      ["variants", "平台与差异"], ["manufacturing", "制造准备"], ["publication", "制造发布"],
    ],
  },
  builds: {
    title: "试制与验证",
    description: "从试制轮次到实物、交接与验证，逐项记录实际进展。",
    panels: [
      ["summary", "试制轮次"], ["tooling", "开模进度"], ["tool-trials", "试模记录"],
      ["customer-acceptances", "客户承认"],
      ["launch", "开测"], ["results", "结果与处置"],
    ],
    morePanels: [
      ["start", "开工条件"], ["execution", "实际产出"],
      ["verification", "验证准备"], ["professional", "验证请求与方法"],
      ["handoff", "交样与接收"], ["pilots", "试产"],
    ],
  },
  // P258: one issue list (问题、风险、质量问题); a quality issue opens its controlled handling
  // (分诊、原因与措施) from the list instead of from tabs of its own.
  issues: {
    title: "问题与变更",
    description: "问题、风险和质量问题在同一个列表里，变更单独跟进。",
    panels: [["project-issues", "问题"], ["changes", "变更"]],
    detailPanels: [["quality", "质量问题：分诊与围堵"], ["followup", "质量问题：原因与措施"]],
  },
  review: {
    title: "评审与交付",
    description: "核对版本、用途、例外与专业结论，完成办理。",
    panels: [["packages", "发布与交付包"], ["external", "外部移交"], ["customer-acceptances", "客户承认"]],
    morePanels: [["exceptions", "例外与决定"], ["certificates", "市场证书"]],
  },
  feedback: {
    title: "现场反馈",
    description: "保留现场现象和原始依据，跟进分诊与后续改进。",
    panels: [["field", "反馈"]],
  },
} as const;
export type ProfessionalView = keyof typeof professionalViews;
/** Specialist panels tucked into the view's “更多办理” menu (P274). */
export function moreViewPanels(view: ProfessionalView): readonly (readonly [string, string])[] {
  const definition = professionalViews[view];
  return "morePanels" in definition ? definition.morePanels : [];
}
/** Record-only drill-down panels reached from a list, never from a tab menu (P258). */
export function detailViewPanels(view: ProfessionalView): readonly (readonly [string, string])[] {
  const definition = professionalViews[view];
  return "detailPanels" in definition ? definition.detailPanels : [];
}
/** All panels a view can open: primary tabs, “更多办理” panels, and list detail panels. */
export function viewPanels(view: ProfessionalView): readonly (readonly [string, string])[] {
  const definition = professionalViews[view];
  return [...definition.panels, ...moreViewPanels(view), ...detailViewPanels(view)];
}
export function isProfessionalView(view: ProjectViewId): view is ProfessionalView { return view in professionalViews; }

export function projectWorkspaceHref(categoryId: string, productId: string, projectId: string, view: ProjectViewId, panel?: string) {
  return `/?${new URLSearchParams({ area: "cockpit", category: categoryId, product: productId, project: projectId, projectView: view, ...(panel ? { panel } : {}) })}`;
}
