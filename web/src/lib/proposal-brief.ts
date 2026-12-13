// P256 立项摘要: the few things a reviewer decides on, read from the document itself (no
// model). Margin and tooling payback come from the server; only wording and counts are here.

export type EntryKind = "customer_request" | "new_product" | "derivative";
export type BriefItem = { kind: string; content: Record<string, unknown>; origin?: string | null; source_refs: unknown[] };
export type Money = { amount: string; currency: string };

/** Wording that follows where the 立项书 came from; one template no longer fits all three. */
export const entryFraming: Record<EntryKind, { question: string; worthIt: string; worthItHint: string; features: string; price: string; netPrice: string }> = {
  customer_request: {
    question: "接不接这单",
    worthIt: "为什么接这单",
    worthItHint: "客户是谁、要多少、给什么价，我们能不能做、做了赚不赚。评审时这是第一段要看的内容。",
    features: "客户要什么",
    price: "客户目标价",
    netPrice: "我方报价（不含税）",
  },
  new_product: {
    question: "值不值得做",
    worthIt: "为什么值得做",
    worthItHint: "要解决的问题、机会和依据。评审时这是第一段要看的内容。",
    features: "做成什么样",
    price: "目标零售价",
    netPrice: "到手净价（不含税）",
  },
  derivative: {
    question: "改得值不值",
    worthIt: "为什么要改",
    worthItHint: "原型号哪里不够、改了能多卖或省多少、能复用多少。评审时这是第一段要看的内容。",
    features: "改成什么样",
    price: "目标零售价",
    netPrice: "到手净价（不含税）",
  },
};

export function framing(kind: unknown) {
  return entryFraming[(kind as EntryKind)] ?? entryFraming.new_product;
}

/** Computed once on the server (preproject/economics.py), so 小Pai reports the same numbers. */
export type Economics = {
  unit_margin: Money | null;
  margin_percent: string | null;
  payback_units: number | null;
  total_margin: Money | null;
  /** Why something above could not be computed, in the reader's words; empty when all could. */
  notes: string[];
};

export function weeksUntil(date: unknown, today: Date = new Date()): number | null {
  if (typeof date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(date.trim())) return null;
  const target = Date.UTC(Number(date.slice(0, 4)), Number(date.slice(5, 7)) - 1, Number(date.slice(8, 10)));
  const start = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.floor((target - start) / (7 * 24 * 3600 * 1000));
}

const itemText = (content: Record<string, unknown>) =>
  String(content.question ?? content.statement ?? content.text ?? content.name ?? content.summary ?? "").trim();

export type Brief = {
  question: string;
  launch: { date: string; weeks: number | null } | null;
  /** Open questions first, then risks; the three a reviewer should read before deciding. */
  unknowns: string[];
  unknownTotal: number;
  specs: { total: number; confirmed: number; aiDraft: number; pending: number };
  sourced: number;
  items: number;
};

export function proposalBrief(items: BriefItem[], kind: unknown, today?: Date): Brief {
  const launchText = items.find(item => item.kind === "section" && item.content.key === "launch_window")?.content.text;
  const specs = items.filter(item => item.kind === "spec");
  const status = (item: BriefItem) => String(item.content.item_status ?? "unknown");
  const openQuestions = items.filter(item => item.kind === "question" && (item.content.status ?? "open") === "open");
  const risks = items.filter(item => item.kind === "risk");
  const unknownSpecs = specs.filter(item => item.content.availability === "unknown" || item.content.availability === "conflicted");
  const unknowns = [
    ...openQuestions.map(item => itemText(item.content)),
    ...risks.map(item => itemText(item.content)),
    ...unknownSpecs.map(item => `${String(item.content.parameter ?? item.content.key ?? "规格")}：还没有目标值`),
  ].filter(Boolean);
  return {
    question: framing(kind).question,
    launch: typeof launchText === "string" && launchText.trim() ? { date: launchText.trim(), weeks: weeksUntil(launchText, today) } : null,
    unknowns: unknowns.slice(0, 3),
    unknownTotal: unknowns.length,
    specs: {
      total: specs.length,
      confirmed: specs.filter(item => status(item) === "confirmed").length,
      aiDraft: specs.filter(item => status(item) === "ai_draft").length,
      pending: specs.filter(item => status(item) === "expert_pending" || status(item) === "unknown").length,
    },
    sourced: items.filter(item => item.source_refs.length > 0).length,
    items: items.length,
  };
}

export function moneyText(value: Money | null) {
  if (!value) return "—";
  const rounded = Math.round(Number(value.amount) * 100) / 100;
  return `${rounded.toLocaleString("zh-CN")} ${value.currency}`;
}
