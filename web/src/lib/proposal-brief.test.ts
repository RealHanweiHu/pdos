import test from "node:test";
import assert from "node:assert/strict";
import { framing, moneyText, proposalBrief, weeksUntil } from "./proposal-brief";

const target = (content: Record<string, unknown>) => ({ kind: "commercial_target", content, source_refs: [] });

test("服务器给的金额按两位小数显示，没有就显示横线", () => {
  assert.equal(moneyText({ amount: "1.2", currency: "CNY" }), "1.2 CNY");
  assert.equal(moneyText({ amount: "900000", currency: "CNY" }), "900,000 CNY");
  assert.equal(moneyText(null), "—");
});

test("客户需求用接单口径的叫法", () => {
  assert.equal(framing("customer_request").question, "接不接这单");
  assert.equal(framing("unknown-kind").worthIt, "为什么值得做");
});

test("摘要列出未决问题、风险和没有目标值的规格，并按状态数规格", () => {
  const brief = proposalBrief([
    target({ net_price: { amount: "130", currency: "CNY" }, cost: { amount: "85", currency: "CNY" } }),
    { kind: "section", content: { key: "launch_window", text: "2027-06-01" }, source_refs: [] },
    { kind: "question", content: { question: "客户是否接受 H13", status: "open" }, source_refs: [] },
    { kind: "question", content: { question: "已答复的问题", status: "answered" }, source_refs: [] },
    { kind: "risk", content: { statement: "外壳模具周期偏紧" }, source_refs: [{}] },
    { kind: "spec", content: { parameter: "CADR", availability: "unknown", item_status: "ai_draft" }, source_refs: [{}] },
    { kind: "spec", content: { parameter: "噪声", availability: "known", item_status: "confirmed" }, source_refs: [] },
    { kind: "spec", content: { parameter: "滤网", availability: "known", item_status: "expert_pending" }, source_refs: [] },
  ], "new_product", new Date(2026, 11, 6));
  assert.deepEqual(brief.unknowns, ["客户是否接受 H13", "外壳模具周期偏紧", "CADR：还没有目标值"]);
  assert.equal(brief.unknownTotal, 3);
  assert.deepEqual(brief.specs, { total: 3, confirmed: 1, aiDraft: 1, pending: 1 });
  assert.equal(brief.sourced, 2);
  assert.deepEqual(brief.launch, { date: "2027-06-01", weeks: 25 });
});

test("上市日期格式不对时不算周数", () => {
  assert.equal(weeksUntil("2027 年 6 月"), null);
  assert.equal(weeksUntil("2026-12-20", new Date(2026, 11, 6)), 2);
});
