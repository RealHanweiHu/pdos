import test from "node:test";
import assert from "node:assert/strict";
import { blankReview, hasCurrentPromptBinding, matchesQualificationReceipt, parseQualificationPending, qualificationPendingKey, type QualificationCommand, type QualificationReceipt } from "./skill-qualification";
const category = "00000000-0000-4000-8000-000000000001", principal = "00000000-0000-4000-8000-000000000002";
const command: QualificationCommand = { category_id: category, product_id: null, command_id: category, idempotency_key: category, operation: "ai.skill.review.record", expected_revision: 1, source_read_set: [], payload: { skill_key: "public_research", skill_digest: "a".repeat(64), tool_digest: "b".repeat(64), model_digest: "c".repeat(64), prompt_digest: "d".repeat(64), personally_reviewed: true, cases: [{ ...blankReview(), source_ref: "合成案例", conclusion: "本人核对未知" }], confirmation_token: "x".repeat(32) } };
const receipt: QualificationReceipt = { id: category, operation: command.operation, category_id: category, writer_id: principal, requester_id: principal, agent_run_id: null, subject_type: "skill_review", subject_revision: 1, result: { skill_key: "public_research", case_count: 1 } };
test("case review defaults keep unknowns and recovery remains person/category scoped", () => {
  assert.ok(Object.values(blankReview().criteria).every(value => value === "unknown"));
  assert.equal(blankReview().severity, "unknown");
  assert.notEqual(qualificationPendingKey(principal, category), qualificationPendingKey(category, principal));
  assert.deepEqual(parseQualificationPending(JSON.stringify(command), category), command);
  assert.throws(() => parseQualificationPending(JSON.stringify(command), principal));
  assert.throws(() => parseQualificationPending(JSON.stringify({ ...command, payload: { ...command.payload, personally_reviewed: false } }), category));
});
test("recovery binds actual receipt operation, author, skill and case count", () => {
  assert.ok(matchesQualificationReceipt(receipt, command, principal, category));
  for (const patch of [{ writer_id: category }, { category_id: principal }, { operation: "ai.skill.qualify" }, { agent_run_id: category }, { subject_revision: 2 }, { result: { skill_key: "other", case_count: 1 } }]) assert.equal(matchesQualificationReceipt({ ...receipt, ...patch }, command, principal, category), false);
});
test("named qualification recovery checks decision and original control revision", () => {
  const original: QualificationCommand = { ...command, operation: "ai.skill.qualify", payload: { skill_key: "public_research", expected_revision: 4, decision: "撤销", reason: "本人决定", case_refs: [], approval_token: "a".repeat(32) } };
  const actual = { ...receipt, operation: original.operation, subject_type: "skill_qualification", result: { skill_key: "public_research", decision: "撤销", next_revision: 5, case_count: 10 } };
  assert.deepEqual(parseQualificationPending(JSON.stringify(original), category), original);
  assert.ok(matchesQualificationReceipt(actual, original, principal, category));
  assert.equal(matchesQualificationReceipt({ ...actual, result: { ...actual.result, decision: "批准" } }, original, principal, category), false);
  assert.ok(hasCurrentPromptBinding(original));
});
test("legacy pending commands recover receipts without being treated as current writes", () => {
  const { prompt_digest: _reviewPrompt, ...reviewPayload } = command.payload;
  assert.equal(_reviewPrompt, "d".repeat(64));
  const legacyReview = { ...command, payload: reviewPayload };
  assert.deepEqual(parseQualificationPending(JSON.stringify(legacyReview), category), legacyReview);
  assert.equal(hasCurrentPromptBinding(legacyReview), false);
  assert.ok(matchesQualificationReceipt(receipt, legacyReview, principal, category));
  const approval: QualificationCommand = { ...command, operation: "ai.skill.qualify", payload: { skill_key: "public_research", expected_revision: 4, decision: "批准", reason: "本人决定", case_refs: Array.from({ length: 10 }, (_, index) => ({ batch_id: category, index })), skill_digest: "a".repeat(64), tool_digest: "b".repeat(64), model_digest: "c".repeat(64), prompt_digest: "d".repeat(64), approval_token: "a".repeat(32) } };
  const { prompt_digest: _approvalPrompt, ...approvalPayload } = approval.payload;
  assert.equal(_approvalPrompt, "d".repeat(64));
  const legacyApproval = { ...approval, payload: approvalPayload };
  assert.deepEqual(parseQualificationPending(JSON.stringify(legacyApproval), category), legacyApproval);
  assert.equal(hasCurrentPromptBinding(legacyApproval), false);
  assert.equal(hasCurrentPromptBinding(approval), true);
  assert.throws(() => parseQualificationPending(JSON.stringify({ ...approval, payload: { ...approval.payload, prompt_digest: "stale" } }), category));
});
test("evaluation case lists are parsed as unique case ids before the server validates fields", async () => {
  const { parseEvalCases } = await import("./skill-qualification");
  assert.equal(parseEvalCases(JSON.stringify([{ case_id: "N-01" }, { case_id: "N-02" }])).length, 2);
  for (const raw of ["{", "[]", JSON.stringify([{ case_id: "" }]), JSON.stringify([{ case_id: "A" }, { case_id: "A" }]), JSON.stringify({ case_id: "A" })]) assert.throws(() => parseEvalCases(raw));
});

test("D415: eval cases are entered field by field under the server's own rules", async () => {
  const { blankEvalCase, evalCasesFromForms, evalFormsFromCases } = await import("./skill-qualification");
  const form = { ...blankEvalCase(0, "auto-tire-inflator"), inputs: "录制的研究快照 v1\n\n 第二份 ", must_cover: "标注未知的工况" };
  const [one] = evalCasesFromForms([form]);
  assert.deepEqual(one, { case_id: "N-01", case_type: "N", category_ref: "auto-tire-inflator", material_kind: "synthetic", inputs: ["录制的研究快照 v1", "第二份"], must_cover: ["标注未知的工况"], must_not: [], keep_unknown: [], traps: [], key_points: [] });
  // Round trip: switching to JSON and back loses nothing.
  assert.deepEqual(evalCasesFromForms(evalFormsFromCases([one])), [one]);
  for (const [bad, message] of [
    [[], /1–60/], [[form, form], /重复/], [[{ ...form, case_id: "-x" }], /编号/], [[{ ...form, category_ref: " " }], /品类标识/],
    [[{ ...form, inputs: "" }], /至少写一项输入/], [[{ ...form, must_cover: "" }], /必须覆盖、不得出现或应保持未知/],
    [[{ ...form, traps: Array.from({ length: 21 }, (_, n) => `t${n}`).join("\n") }], /陷阱最多 20 条/],
  ] as const) assert.throws(() => evalCasesFromForms(bad as never), message);
});
