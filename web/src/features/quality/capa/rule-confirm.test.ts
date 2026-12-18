import test from "node:test";
import assert from "node:assert/strict";
import { blankRuleDraft, readRuleSetup, ruleConfirmation, type RuleDraft, type RuleSetup } from "./rule-confirm";
import type { FactBinding } from "./fact-workflow-contract";

const id = (n: number) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`;
const line = (n: number) => ({ id: id(9), revision: 1, kind: "artifact" as const, position: `line:${n};quote_sha256:${"b".repeat(64)}` });
const setup: RuleSetup = {
  origin: { id: id(5), revision: 4, snapshot_sha256: "c".repeat(64) },
  targets: [{ key: "sample-1", kind: "sample", ref: { id: id(6), revision: 2 }, actual_configuration: { id: id(7), revision: 1 }, label: "失败样件 1" }],
  minimum_records: 3, policy_ready: true, authority: { authorized: true, qualified: true }, missing: [],
};
const binding = { scope: { tenant_id: id(1), product_id: id(2), project_id: id(3) }, caller_id: id(4), issue_id: id(10), current_issue: { id: id(5), revision: 4 },
  capa_id: id(11), purpose: "verification", owner_id: id(4), visibility: "category" } as unknown as FactBinding;
const at = new Date("2026-12-18T00:00:00Z");
const draft: RuleDraft = { ...blankRuleDraft(setup), method: [line(1)], criterion: [line(2)], samplingMethod: [line(3)], acceptance: [line(2)], identity: [line(4)],
  from: "2026-12-19T00:00:00Z", until: "2026-12-26T00:00:00Z", validUntil: "2027-03-01T00:00:00Z", reason: "按 8D 纠正措施确认复验口径" };

test("server offer is read strictly", () => {
  assert.deepEqual(readRuleSetup(setup), setup);
  assert.equal(readRuleSetup({ ...setup, origin: null }), null);
  assert.equal(readRuleSetup({ ...setup, targets: [{ key: "x" }] }), null);
  assert.equal(readRuleSetup(null), null);
});

test("builds the confirm-rule body from the fixed origin and the picked lines", () => {
  const body = ruleConfirmation(binding, setup, draft, "key-12345678", at);
  assert.deepEqual(body.origin, setup.origin);
  assert.equal(body.expected_issue_revision, 4);
  assert.equal(body.visibility, "category");
  const sampling = body.sampling as Record<string, unknown>;
  assert.equal(sampling.minimum_records, 3);
  assert.equal(sampling.require_named_review, true);
  assert.deepEqual((sampling.targets as { identity_sources: unknown[] }[])[0].identity_sources, [line(4)]);
  // Criterion and acceptance cite the same line: the source list carries it once.
  assert.equal((body.sources as unknown[]).length, 4);
});

test("refuses incomplete rules before anything is sent", () => {
  const cases: [Partial<RuleDraft>, RegExp][] = [
    [{ method: [] }, /检验方法/],
    [{ identity: [] }, /识别/],
    [{ targetKeys: [] }, /观察对象/],
    [{ until: "2026-12-18T00:00:00Z" }, /晚于开始/],
    [{ validUntil: "2026-12-17T00:00:00Z" }, /有效期/],
    [{ minimumRecords: "2" }, /不能少于品类规定的 3 条/],
    [{ reason: "  " }, /确认说明/],
  ];
  for (const [patch, message] of cases) assert.throws(() => ruleConfirmation(binding, setup, { ...draft, ...patch }, "key-12345678", at), message);
});
