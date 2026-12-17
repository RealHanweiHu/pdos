import assert from "node:assert/strict";
import test from "node:test";
import { policyChanges, type PolicySettings } from "./category-policy-defaults";

const base: PolicySettings = { risk: "medium", independent_verification: true, change_quality_signature: false, release_publication_required: true, capa_minimum_records: 2 };

test("the policy confirmation lists only what changes (walkthrough N5)", () => {
  assert.deepEqual(policyChanges(base, { ...base, risk: "high", change_quality_signature: true }, false), [
    { label: "风险等级", before: "中", after: "高" },
    { label: "变更须质量会签", before: "否", after: "是" },
  ]);
  assert.deepEqual(policyChanges(base, base, false), []);
});

test("a first registration lists every setting without a before value", () => {
  const rows = policyChanges(base, base, true);
  assert.equal(rows.length, 5);
  assert.ok(rows.every(row => row.before === null));
  assert.deepEqual(rows.find(row => row.label === "纠正措施最少记录数"), { label: "纠正措施最少记录数", before: null, after: "2" });
});
