import test from "node:test";
import assert from "node:assert/strict";
import { directIntake, intakeCommand, intakeSkill, intakeSourceCommand, intakeStart, intakeSummary, locatorLabel, MAX_INTAKE_TEXT } from "./progress-intake";
import type { DomainCandidate, DomainCommand } from "./domain-candidate";

const category = "11111111-1111-4111-8111-111111111111", product = "22222222-2222-4222-8222-222222222222";
const project = "33333333-3333-4333-8333-333333333333", digest = "a".repeat(64);
const sealed = `line:1;quote_sha256:${"b".repeat(64)}`;

function command(operation = "supply.commitment.record", payload: Record<string, unknown> = {
  sources: [{ id: "44444444-4444-4444-8444-444444444444", revision: 1, kind: "artifact", position: sealed }],
  record: { action: "create", text: "外壳料改到下周三交", promised_at: null },
}): DomainCommand {
  return { command_id: "55555555-5555-4555-8555-555555555555", idempotency_key: "pdos-progress-intake-key", category_id: category,
    product_id: product, operation, expected_revision: 3, source_read_set: [], payload };
}
const row = (value: DomainCommand, kind = "progress_intake") => ({ kind, event_id: "e", sequence: 1, operation: value.operation, command_id: value.command_id,
  idempotency_key: value.idempotency_key, state: "pending", command: value, receipt: null }) as unknown as DomainCandidate;

test("只认已启用且版本可核对的进展整理技能", () => {
  assert.equal(intakeSkill([]).skill, null);
  assert.match(intakeSkill([{ skill_key: "progress_intake", enabled: false, available: true, skill_version: "0.1.0-draft", skill_digest: digest }]).reason, /未在本租户启用/);
  assert.equal(intakeSkill([{ skill_key: "progress_intake", enabled: true, available: true, skill_version: "0.1.0-draft", skill_digest: "short" }]).skill, null);
  assert.deepEqual(intakeSkill([{ skill_key: "progress_intake", enabled: true, available: true, skill_version: "0.1.0-draft", skill_digest: digest }]).skill,
    { key: "progress_intake", version: "0.1.0-draft", digest });
});

test("原文先按本人资料登记，共享项目才登记为品类可见", () => {
  const shared = intakeSourceCommand(category, product, 7, "  王经理：外壳料改到下周三交  ", "category");
  assert.equal(shared.operation, "evidence.artifact.register");
  assert.equal(shared.expected_revision, 7);
  assert.equal(shared.payload.content, "王经理：外壳料改到下周三交");
  assert.equal(shared.payload.visibility, "category");
  assert.equal(intakeSourceCommand(category, product, 7, "x", "private").payload.visibility, "private");
  assert.throws(() => intakeSourceCommand(category, product, 7, "   ", "category"), /请先贴入/);
  assert.throws(() => intakeSourceCommand(category, product, 7, "长".repeat(MAX_INTAKE_TEXT + 1), "category"), /分段/);
});

test("运行只绑定刚登记的原文和所选技能版本", () => {
  const intent = intakeStart(project, product, { id: "a1", revision: 1 }, { key: "progress_intake", version: "0.1.0-draft", digest });
  assert.equal(intent.path, "v1/agent-runs");
  assert.deepEqual(intent.body.sources, [{ artifact_id: "a1", expected_revision: 1 }]);
  assert.deepEqual(intent.body.requested_skills, [{ key: "progress_intake", version: "0.1.0-draft", digest }]);
  assert.equal(intent.body.project_id, project);
});

test("只有本品类、来源已固定到原文行的进展候选可以办理", () => {
  assert.ok(intakeCommand(row(command()), category));
  assert.ok(!intakeCommand(row(command(), "work_followup"), category));
  assert.ok(!intakeCommand(row(command()), "66666666-6666-4666-8666-666666666666"));
  assert.ok(!intakeCommand(row(command("supply.commitment.record", { sources: [{ position: "line:1" }], record: {} })), category));
  assert.ok(!intakeCommand(row(command("work.plan.apply")), category));
  const note = command("scope_note.observation.record", { mode: "observation", statement: "李工说 EVT 样件已到实验室，需本人确认" });
  assert.ok(intakeCommand(row(note), category));
  assert.equal(intakeSummary(note), "李工说 EVT 样件已到实验室，需本人确认");
  assert.equal(intakeSummary(command()), "登记供方承诺：外壳料改到下周三交 · 日期未定");
  assert.ok(directIntake("work.external_wait.record") && !directIntake("work.task.start"));
});

test("候选卡按人话写出原文位置：行、页、工作表单元格", () => {
  assert.equal(locatorLabel("line:3"), "原文第 3 行");
  assert.equal(locatorLabel("page:2"), "原文第 2 页");
  assert.equal(locatorLabel('cell:["交期","B4"]'), "工作表 交期 的 B4 单元格");
  for (const odd of ["cell:[\"交期\"]", "page:0", "sheet!B4", 3, null]) assert.equal(locatorLabel(odd), "原文位置待核对");
});
