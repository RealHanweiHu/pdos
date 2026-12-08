import assert from "node:assert/strict";
import test from "node:test";
import { offerText, parseQuoteComparison, quoteCompareBody } from "./quote-compare";

test("D325: quotes are named uniquely, the reading must match them, and an offer reads in plain words", () => {
  const id = (n: number) => `${n}`.repeat(8) + "-1111-4111-8111-" + `${n}`.repeat(12);
  const body = quoteCompareBody([{ id: id(1), revision: 2, title: "报价" }, { id: id(2), revision: 1, title: "报价" }, { id: id(3), revision: 1, title: " " }]);
  assert.deepEqual(body.quotes.map(q => q.label), ["报价", "报价（2）", "报价（3）"]);
  assert.deepEqual(body.quotes[0], { label: "报价", artifact_id: id(1), expected_revision: 2 });
  assert.throws(() => quoteCompareBody([{ id: id(1), revision: 1, title: "甲" }]), /2–10/);
  const labels = ["甲", "乙"];
  const offer = { amount: "12.00", currency: "CNY", tax: "inclusive", unit: "pcs", denominator: null, lead_time_days: 15, lowest: true, source: { artifact_id: id(1), line: 2, quote: "12.00" } };
  const reading = { labels, suppliers: [], items: [{ key: "RD-100", name: "Housing", offers: [offer, null], comparable: false, not_comparable_reason: null, spread: null, spread_ratio: null, lead_time_spread_days: null, missing: ["乙"] }], missing_count: 1, note: "" };
  assert.equal(parseQuoteComparison(reading, labels).items.length, 1);
  assert.throws(() => parseQuoteComparison({ ...reading, labels: ["乙", "甲"] }, labels), /未完整取得/);
  assert.throws(() => parseQuoteComparison({ ...reading, items: [{ ...reading.items[0], offers: [offer] }] }, labels), /未完整取得/);
  assert.equal(offerText(offer), "12.00 CNY/pcs · 含税 · 15 天");
  assert.equal(offerText(null), "未报");
});
