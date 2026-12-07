import test from "node:test";
import assert from "node:assert/strict";
import { importedPriceDrafts, type ImportedPrice } from "./build-cost-view";

const build = { engineering_configuration: { bom: { lines: [
  { key: "10", unit: "pcs", part: { id: "part-housing", name: "Housing", internal_number: "RD-100", erp_number: "ERP-100" } },
  { key: "20", unit: "pcs", part: { id: "part-resistor", name: "Resistor 10k", internal_number: "RD-200", erp_number: null } },
  { key: "30", unit: "pcs", part: { id: "part-motor", name: "Motor", internal_number: null, erp_number: null } },
] } } } as never;
const source = (line: number) => ({ artifact_id: "a", expected_revision: 1, line, quote: "1" });
const row = (values: Partial<ImportedPrice>): ImportedPrice => ({ row: 3, key: null, internal_number: null, erp_number: null, name: null,
  amount: "1", currency: "CNY", unit: null, denominator: null, tax: "unknown", source: source(3), ...values });

test("F6: price rows match BOM lines by key, then internal or ERP number, then exact name", () => {
  const { drafts, unmatched } = importedPriceDrafts({ issues: [], rows: [
    row({ row: 3, internal_number: "rd-100", amount: "12.5", tax: "inclusive", source: source(3) }),
    row({ row: 4, key: "20", amount: "0.08", unit: "kpcs", denominator: "1000", source: source(4) }),
    row({ row: 5, name: "motor", amount: "30", currency: null, source: source(5) }),
    row({ row: 6, internal_number: "RD-999", name: "Unknown part" }),
  ] }, build);
  assert.deepEqual(drafts.map(item => [item.subjectId, item.bomKeys[0], item.amount, item.unit, item.denominator, item.currency, item.tax]), [
    ["part-housing", "10", "12.5", "pcs", "", "CNY", "inclusive"],
    ["part-resistor", "20", "0.08", "kpcs", "1000", "CNY", "unknown"],
    ["part-motor", "30", "30", "pcs", "", "", "unknown"],
  ]);
  assert.ok(drafts.every(item => item.kind === "material" && item.stage === "quote" && item.sources.length === 1));
  assert.equal(drafts[1].sources[0].line, 4);
  assert.equal(drafts[0].assumption, "价格表第 3 行");
  assert.deepEqual(unmatched.map(item => item.row), [6]);
});

test("F6: a build without a BOM matches nothing", () => {
  const { drafts, unmatched } = importedPriceDrafts({ issues: [], rows: [row({ key: "10" })] }, undefined);
  assert.equal(drafts.length, 0); assert.equal(unmatched.length, 1);
});
