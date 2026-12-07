// P256 立项摘要: the few things a reviewer decides on, computed from the document itself
// (no model). Margin and tooling payback use the net price only: a retail target price
// carries channel share and tax and cannot be set against an ex-works cost.

export type EntryKind = "customer_request" | "new_product" | "derivative";
export type BriefItem = { kind: string; content: Record<string, unknown>; origin?: string | null; source_refs: unknown[] };
export type Money = { amount: number; currency: string };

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

function money(value: unknown): Money | null {
  if (!value || typeof value !== "object") return null;
  const raw = (value as { amount?: unknown }).amount, currency = (value as { currency?: unknown }).currency;
  const amount = typeof raw === "number" ? raw : typeof raw === "string" && raw.trim() ? Number(raw) : NaN;
  return Number.isFinite(amount) && typeof currency === "string" && currency ? { amount, currency } : null;
}

function count(value: unknown): number | null {
  const raw = value && typeof value === "object" ? (value as { amount?: unknown }).amount : null;
  const amount = typeof raw === "number" ? raw : typeof raw === "string" && raw.trim() ? Number(raw) : NaN;
  return Number.isFinite(amount) && amount > 0 ? amount : null;
}

export type Economics = {
  unitMargin: Money | null;
  marginRate: number | null;
  paybackUnits: number | null;
  totalMargin: Money | null;
  /** Why something above could not be computed, in the reader's words; empty when all could. */
  notes: string[];
};

export function economics(content: Record<string, unknown> | null | undefined, kind?: unknown): Economics {
  const words = framing(kind);
  const result: Economics = { unitMargin: null, marginRate: null, paybackUnits: null, totalMargin: null, notes: [] };
  if (!content) return { ...result, notes: ["还没有商业目标，算不出毛利和模具回收。"] };
  const net = money(content.net_price), cost = money(content.cost), tooling = money(content.tooling);
  const price = money(content.target_price), volume = count(content.volume);
  if (!net) {
    result.notes.push(price
      ? `${words.price}含渠道分成和税，不能直接和成本相减；填上${words.netPrice.replace(/（.*）/, "")}后才算毛利。`
      : `填上${words.netPrice.replace(/（.*）/, "")}和单件目标成本后才算毛利。`);
    return result;
  }
  if (!cost) { result.notes.push("缺单件目标成本，算不出毛利。"); return result; }
  if (net.currency !== cost.currency) { result.notes.push(`净价是 ${net.currency}、成本是 ${cost.currency}，币种不同，暂不计算。`); return result; }
  const unit = net.amount - cost.amount;
  result.unitMargin = { amount: unit, currency: net.currency };
  result.marginRate = net.amount > 0 ? unit / net.amount : null;
  if (unit <= 0) { result.notes.push("净价不高于成本，每卖一台都不赚钱。"); return result; }
  if (tooling && tooling.amount > 0) {
    if (tooling.currency === net.currency) result.paybackUnits = Math.ceil(tooling.amount / unit);
    else result.notes.push(`模具投入是 ${tooling.currency}，与净价币种不同，未算回收台数。`);
  }
  if (volume) result.totalMargin = { amount: unit * volume, currency: net.currency };
  return result;
}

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
  economics: Economics;
  launch: { date: string; weeks: number | null } | null;
  /** Open questions first, then risks; the three a reviewer should read before deciding. */
  unknowns: string[];
  unknownTotal: number;
  specs: { total: number; confirmed: number; aiDraft: number; pending: number };
  sourced: number;
  items: number;
};

export function proposalBrief(items: BriefItem[], kind: unknown, today?: Date): Brief {
  const commercial = items.find(item => item.kind === "commercial_target")?.content ?? null;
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
    economics: economics(commercial, kind),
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
  const rounded = Math.round(value.amount * 100) / 100;
  return `${rounded.toLocaleString("zh-CN")} ${value.currency}`;
}

export function percentText(value: number | null) {
  return value == null ? "—" : `${Math.round(value * 1000) / 10}%`;
}
