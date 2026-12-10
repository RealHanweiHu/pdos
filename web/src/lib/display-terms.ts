/**
 * D849: the one place a stored code becomes words on a page.
 *
 * Each table here replaces several per-component copies that had drifted apart (audit
 * 2026-12-06, root cause A). A code that is not in a table never reaches the page as the
 * raw English value: `labelOf` returns a plain fallback instead (root cause B).
 */

/** Words for `value` from `table`; a missing or unknown code reads as `other`, never as itself. */
export function labelOf(table: Readonly<Record<string, string>>, value: unknown, other = "其他"): string {
  return typeof value === "string" && Object.hasOwn(table, value) ? table[value] : other;
}

// ── 谁能看 ─────────────────────────────────────────────────────────────────────
// Three tiers only. A product-scoped record is read by the category's authorised members,
// because the category is the root of every permission (v1.1 §08).
export const AUDIENCE: Readonly<Record<string, string>> = {
  private: "仅本人",
  audience: "指定的人",
  category: "品类授权成员",
  product: "品类授权成员",
  project: "项目团队",
};
export function audienceText(value: unknown, other = "按授权范围"): string {
  return labelOf(AUDIENCE, value, other);
}

// ── 产品定义 ───────────────────────────────────────────────────────────────────
// 草稿 → 立项定版 → 已发布. A version fixed by a 立项 is not public to the category, but its
// reviewers and the project team read it (P229), so it never reads “仅本人” (walkthrough PM11).
export function definitionState(item: { status: string; sealed: boolean }): string {
  return item.status === "published" ? "已发布" : item.sealed ? "立项定版" : "草稿";
}
export function definitionAudience(item: { visibility: string; sealed: boolean }): string {
  if (item.visibility === "category") return "品类成员可读";
  if (item.visibility === "audience") return "指定评审人可读";
  return item.sealed ? "本人、评审人与项目团队可读" : "仅本人";
}

// ── 小Pai 运行 ─────────────────────────────────────────────────────────────────
export const RUN_STATUS: Readonly<Record<string, string>> = {
  queued: "排队中",
  running: "进行中",
  waiting_input: "等你回复",
  completed: "已完成",
  partial: "部分完成",
  failed: "未完成",
  cancelled: "已取消",
};
export function runStatusText(value: unknown): string {
  return labelOf(RUN_STATUS, value, "状态待核对");
}

// ── 小Pai 起草、本人确认的内容 ──────────────────────────────────────────────────
/** One noun for what 小Pai prepares and a person confirms; one verb on its main button. */
export const DRAFT_NOUN = "草案";
export const CONFIRM_SAVE = "确认保存";

// ── 规格 ───────────────────────────────────────────────────────────────────────
/** The same field reads the same in every spec editor and review (P-8). */
export const SPEC_FIELD: Readonly<Record<string, string>> = {
  parameter: "参数",
  value: "目标值",
  unit: "单位",
  lower: "下限",
  upper: "上限",
  tolerance: "公差",
  text_value: "文字或可选值",
  condition_note: "工况",
  test_conditions: "测试条件",
  acceptance_criterion: "判定标准",
  verification_method: "验证方法",
  modality: "要求强度",
  nature: "要求性质",
  exceptions: "例外",
  availability: "信息情况",
  item_status: "确认情况",
  applicable_variants: "适用变体",
};
export const SPEC_STATUS: Readonly<Record<string, string>> = {
  confirmed: "人工确认",
  ai_draft: "AI 草稿",
  expert_pending: "待专业确认",
  unknown: "待核实",
};
export const SPEC_AVAILABILITY: Readonly<Record<string, string>> = {
  known: "已知",
  unknown: "未知",
  conflicted: "信息冲突",
  not_applicable: "不适用",
};
export const EVIDENCE_NATURE: Readonly<Record<string, string>> = {
  measured: "实测",
  observed: "实测",
  claimed: "厂商标称",
  vendor_claimed: "厂商标称",
  inferred: "推断",
  unknown: "性质未知",
};

// ── 价格 ───────────────────────────────────────────────────────────────────────
export const PRICE_TYPE: Readonly<Record<string, string>> = {
  retail: "零售价",
  promo: "促销价",
  wholesale: "批发价",
  target: "目标价",
  net: "到手净价",
  quote: "报价",
  unknown: "类型未知",
};
export function priceTypeText(value: unknown): string {
  return labelOf(PRICE_TYPE, value, "类型未知");
}
/** “含税” / “不含税” / nothing when the basis was not stated. */
export function taxText(includesTax: unknown): string {
  return includesTax === true ? "含税" : includesTax === false ? "不含税" : "";
}

// ── 变体 ───────────────────────────────────────────────────────────────────────
/** One word, 变体, for a model derived from a definition (P-7). */
export const VARIANT_KIND: Readonly<Record<string, string>> = {
  customer: "客户变体",
  region: "地区变体",
  configuration: "配置变体",
};
export const VARIANT_NOUN = "变体";

// ── 试制与放行 ─────────────────────────────────────────────────────────────────
export const BUILD_ROUND = "试制轮次";
/** M-7: three objects, three names. */
export const RELEASE_TERMS = {
  package: "发布包",
  decision: "放行决定",
  exception: "放行例外",
  handoff: "外部交接与回执",
} as const;
export const RELEASE_DECISION: Readonly<Record<string, string>> = {
  released: "放行",
  release: "放行",
  approved: "放行",
  conditional: "有条件放行",
  blocked: "不放行",
  rejected: "不放行",
  hold: "暂缓",
};

// ── 资料与出处状态（P270） ─────────────────────────────────────────────────────
/** Three-state freshness wording shared across pages; replaces six ad-hoc "需重核" variants. */
export const SOURCE_STATUS: Readonly<Record<string, string>> = {
  current: "有效",
  valid: "有效",
  needs_recheck: "资料已更新",
  stale: "资料已更新",
  invalid: "已失效",
  withdrawn: "已失效",
  superseded: "已失效",
};
export function sourceStatusText(value: unknown): string {
  return labelOf(SOURCE_STATUS, value, "已失效");
}
