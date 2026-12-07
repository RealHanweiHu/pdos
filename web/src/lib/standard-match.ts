/** D850 P-14: the one line that decides “报价还是立项”, computed from a standard-match result. */
export type MatchProduct = {
  name: string; definition_revision: number | null;
  status: "has_differences" | "needs_review" | "selected_specs_meet";
  counts: { meets: number; differs: number; unknown: number };
};

export function matchConclusion(products: MatchProduct[]) {
  const total = products.length, full = products.filter(item => item.status === "selected_specs_meet");
  const noDefinition = products.filter(item => item.definition_revision === null).length;
  const ranked = [...products].sort((a, b) => a.counts.differs - b.counts.differs || a.counts.unknown - b.counts.unknown || b.counts.meets - a.counts.meets);
  const closest = full.length ? null : ranked[0] ?? null;
  const conclusion = !total ? "没有可核对的型号"
    : full.length ? `${total} 款中 ${full.length} 款所选规格全部满足：${full.map(item => item.name).join("、")}`
      : `${total} 款都不能直接满足，最接近的是 ${closest!.name}（差异 ${closest!.counts.differs} 项，待核对 ${closest!.counts.unknown} 项）`;
  const next = !total ? "先选择要核对的型号。"
    : full.length ? "再确认认证、销售地区、客户特殊要求和交付条件；都满足就在 CRM 报价，不用立项。"
      : products.some(item => item.counts.differs > 0) ? "有规格达不到，需要开发时起草立项书；先核对待核对项，可能有型号其实满足。" : "先把待核对项核清，再决定报价还是立项。";
  const basis = noDefinition ? `${total - noDefinition} 款按已发布定义核对，${noDefinition} 款还没有已发布定义，无法判断` : `${total} 款都按已发布定义核对`;
  return { conclusion, next, basis, tone: full.length ? "ok" as const : products.some(item => item.counts.differs > 0) ? "block" as const : "warn" as const };
}
