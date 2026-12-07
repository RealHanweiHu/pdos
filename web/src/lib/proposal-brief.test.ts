import test from "node:test";
import assert from "node:assert/strict";
import { economics, framing, proposalBrief, weeksUntil } from "./proposal-brief";

const target = (content: Record<string, unknown>) => ({ kind: "commercial_target", content, source_refs: [] });

test("零售价不能直接和出厂成本相减：没有净价就不算毛利并说明原因", () => {
  const result = economics({ target_price: { amount: "199", currency: "CNY" }, cost: { amount: "85", currency: "CNY" } });
  assert.equal(result.unitMargin, null);
  assert.match(result.notes[0], /目标零售价含渠道分成和税/);
});

test("净价、成本、模具和销量齐全时算单台毛利、毛利率、回收台数和总毛利", () => {
  const result = economics({
    net_price: { amount: "130", currency: "CNY" }, cost: { amount: "85", currency: "CNY" },
    tooling: { amount: "450000", currency: "CNY" }, volume: { amount: "20000" },
  });
  assert.deepEqual(result.unitMargin, { amount: 45, currency: "CNY" });
  assert.equal(Math.round((result.marginRate ?? 0) * 1000), 346);
  assert.equal(result.paybackUnits, 10000);
  assert.deepEqual(result.totalMargin, { amount: 900000, currency: "CNY" });
  assert.deepEqual(result.notes, []);
});

test("币种不同不计算，净价不高于成本时提示亏本", () => {
  assert.match(economics({ net_price: { amount: "20", currency: "USD" }, cost: { amount: "85", currency: "CNY" } }).notes[0], /币种不同/);
  const loss = economics({ net_price: { amount: "80", currency: "CNY" }, cost: { amount: "85", currency: "CNY" }, tooling: { amount: "1000", currency: "CNY" } });
  assert.equal(loss.paybackUnits, null);
  assert.match(loss.notes[0], /不赚钱/);
});

test("客户需求用接单口径的叫法", () => {
  assert.equal(framing("customer_request").question, "接不接这单");
  assert.match(economics({ target_price: { amount: "30", currency: "USD" } }, "customer_request").notes[0], /客户目标价.*我方报价后/);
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
