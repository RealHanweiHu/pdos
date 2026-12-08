/**
 * D325: supplier quotes compared item by item, read from uploaded quote tables by code.
 * The server reads each table exactly as the price import does; prices are compared only
 * on the same currency, tax basis, unit and price quantity, never converted. Nothing is
 * written and nothing goes out: follow-ups stay with the person.
 */
export type QuoteOffer = { amount: string; currency: string | null; tax: string; unit: string | null; denominator: string | null; lead_time_days: number | null; lowest: boolean; source: { artifact_id: string; line: number; quote: string } };
export type QuoteItem = { key: string; name: string | null; offers: (QuoteOffer | null)[]; comparable: boolean; not_comparable_reason: string | null; spread: string | null; spread_ratio: string | null; lead_time_spread_days: number | null; missing: string[] };
export type QuoteComparison = { labels: string[]; suppliers: { label: string; artifact_id: string; rows: number; issues: { row: number; code: string; message: string }[] }[]; items: QuoteItem[]; missing_count: number; note: string };
export type QuoteChoice = { id: string; revision: number; title: string };

export const quoteComparePath = (productId: string) => `v1/products/${productId}/configurations/quote-comparison`;

/** Each chosen quote named by its title, made unique; 2–10 quotes. */
export function quoteCompareBody(chosen: QuoteChoice[]) {
  if (chosen.length < 2 || chosen.length > 10) throw new Error("请选择 2–10 份报价来比较。");
  const seen = new Map<string, number>();
  return {
    quotes: chosen.map(item => {
      const base = (item.title.trim() || "报价").slice(0, 70), count = (seen.get(base) ?? 0) + 1;
      seen.set(base, count);
      return { label: count > 1 ? `${base}（${count}）` : base, artifact_id: item.id, expected_revision: item.revision };
    }),
  };
}

const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
export function parseQuoteComparison(value: unknown, labels: string[]): QuoteComparison {
  if (!record(value) || !Array.isArray(value.labels) || JSON.stringify(value.labels) !== JSON.stringify(labels) || !Array.isArray(value.items) || !Array.isArray(value.suppliers)
    || !value.items.every(item => record(item) && typeof item.key === "string" && Array.isArray(item.offers) && item.offers.length === labels.length && Array.isArray(item.missing)))
    throw new Error("报价对照未完整取得，请重试。");
  return value as QuoteComparison;
}

export const taxNames: Record<string, string> = { inclusive: "含税", exclusive: "未税", unknown: "税口径未写" };
export function offerText(offer: QuoteOffer | null): string {
  if (!offer) return "未报";
  const price = `${offer.amount}${offer.currency ? ` ${offer.currency}` : ""}${offer.unit ? `/${offer.denominator && offer.denominator !== "1" ? offer.denominator : ""}${offer.unit}` : ""}`;
  return `${price} · ${taxNames[offer.tax] ?? offer.tax}${offer.lead_time_days != null ? ` · ${offer.lead_time_days} 天` : ""}`;
}
