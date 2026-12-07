import test from "node:test";
import assert from "node:assert/strict";
import { DISCUSSION_GOAL, directIntake, discussionExcerpt, excerptable, handOverExcerpt, intakeCommand, intakeSkill, intakeSourceCommand, intakeStart, intakeSummary, locatorLabel, MAX_INTAKE_TEXT, type ExcerptMessage, type RegisteredOriginal } from "./progress-intake";
import { segments } from "./discussions";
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

const said = (sequence: number, author_name: string, body: string, extra: Partial<ExcerptMessage> = {}): ExcerptMessage => ({
  id: `m${sequence}`, sequence, author_name, body, created_at: "2026-11-23T06:05:00Z", own: false, retracted: false, author_kind: "human", ...extra });

test("讨论摘录：每行带发送时间和发送人，本人写成“我”，小Pai 的回复和已撤回的不进摘录", () => {
  const people = { "00000000-0000-4000-8000-000000000002": "许晴" };
  const text = discussionExcerpt("项目讨论「供应进度」", [
    said(3, "胡工", "底座图纸今天开始改", { own: true, created_at: "2026-11-23T07:10:00Z" }),
    said(1, "周工", "外壳料改到下周三交，数量不变。\n\n  密封圈明天到  "),
    said(2, "小Pai", "已整理", { author_kind: "agent" }),
    said(4, "周工", "撤回的话", { retracted: true }),
    said(5, "周工", "@[旧名](person:00000000-0000-4000-8000-000000000002) 帮忙看下校准证书", { created_at: "2026-11-24T01:00:00Z" }),
  ], body => segments(body, people));
  assert.deepEqual(text.split("\n"), [
    "项目讨论「供应进度」摘录：3 条消息，按发送顺序排列。行首是发送时间（北京时间）和发送人，“我”是登记这段摘录的本人。",
    "[2026-11-23 14:05] 周工：外壳料改到下周三交，数量不变。",
    "[2026-11-23 14:05] 周工：密封圈明天到",
    "[2026-11-23 15:10] 我（胡工）：底座图纸今天开始改",
    "[2026-11-24 09:00] 周工：@许晴 帮忙看下校准证书",
  ]);
  assert.ok(!excerptable(said(6, "周工", "   ")));
  assert.throws(() => discussionExcerpt("x", [said(1, "小Pai", "a", { author_kind: "agent" })], body => segments(body)), /请先勾选/);
  assert.throws(() => discussionExcerpt("x", [said(1, "周工", "长".repeat(MAX_INTAKE_TEXT))], body => segments(body)), /少选几条/);
});

type Call = { path: string; body?: unknown };
function transport(visibility: string, options: { failStart?: number; skillEnabled?: boolean } = {}) {
  const calls: Call[] = [];
  let starts = 0;
  const send = async <T,>(path: string, body?: unknown): Promise<T> => {
    calls.push({ path, body });
    if (path === "v1/agent-skills") return { items: [{ skill_key: "progress_intake", enabled: options.skillEnabled ?? true, available: true, skill_version: "0.1.7-draft", skill_digest: digest }] } as T;
    if (path.startsWith("v1/products/")) return { project: { id: project, visibility }, product_revision: 9 } as T;
    if (path === "v1/commands") return { subject_id: "77777777-7777-4777-8777-777777777777", subject_revision: 1 } as T;
    if (path === "v1/agent-runs") { starts += 1; if (starts <= (options.failStart ?? 0)) throw new Error("网络中断"); return { run_id: "run-1" } as T; }
    throw new Error(`unexpected ${path}`);
  };
  return { calls, send };
}
const scope = { categoryId: category, productId: product, projectId: project };

test("交给小Pai整理：先按本人资料登记摘录，再带进展技能开始运行", async () => {
  const fake = transport("category");
  let kept: RegisteredOriginal | null = null;
  const runId = await handOverExcerpt(fake.send, scope, "项目讨论「供应进度」", "摘录\n[2026-11-23 14:05] 周工：外壳料改到下周三交", 1, null, value => { kept = value; });
  assert.equal(runId, "run-1");
  assert.deepEqual(fake.calls.map(call => call.path), ["v1/agent-skills", `v1/products/${product}/projects/${project}`, "v1/commands", "v1/agent-runs"]);
  const registered = fake.calls[2].body as ReturnType<typeof intakeSourceCommand>;
  assert.equal(registered.operation, "evidence.artifact.register");
  assert.equal(registered.expected_revision, 9);
  assert.equal(registered.payload.visibility, "category");
  assert.match(registered.payload.title, /^讨论摘录 · 项目讨论「供应进度」 · /);
  assert.equal(registered.payload.source_label, "本人从项目讨论「供应进度」选出的 1 条消息");
  const start = fake.calls[3].body as ReturnType<typeof intakeStart>["body"];
  assert.equal(start.goal, DISCUSSION_GOAL);
  assert.deepEqual(start.sources, [{ artifact_id: "77777777-7777-4777-8777-777777777777", expected_revision: 1 }]);
  assert.deepEqual(start.requested_skills, [{ key: "progress_intake", version: "0.1.7-draft", digest }]);
  assert.equal((kept as RegisteredOriginal | null)?.id, "77777777-7777-4777-8777-777777777777");
});

test("只差开始运行失败时，重试沿用已登记的摘录；非共享项目的摘录只给本人看", async () => {
  const fake = transport("audience", { failStart: 1 });
  let kept: RegisteredOriginal | null = null;
  await assert.rejects(handOverExcerpt(fake.send, scope, "s", "同一段", 2, kept, value => { kept = value; }), /网络中断/);
  assert.equal((fake.calls[2].body as ReturnType<typeof intakeSourceCommand>).payload.visibility, "private");
  assert.equal(await handOverExcerpt(fake.send, scope, "s", "同一段", 2, kept, value => { kept = value; }), "run-1");
  assert.equal(fake.calls.filter(call => call.path === "v1/commands").length, 1);
  await handOverExcerpt(fake.send, scope, "s", "改选后的另一段", 3, kept, value => { kept = value; });
  assert.equal(fake.calls.filter(call => call.path === "v1/commands").length, 2);
});

test("技能未启用时不登记任何原文", async () => {
  const fake = transport("category", { skillEnabled: false });
  await assert.rejects(handOverExcerpt(fake.send, scope, "s", "t", 1, null, () => undefined), /未在本租户启用/);
  assert.ok(!fake.calls.some(call => call.path === "v1/commands"));
});

test("P250 ⑤ only a message that starts with an intake word is spoken progress", async () => {
  const { spokenIntakeText } = await import("./progress-intake");
  assert.equal(spokenIntakeText("进展：A 任务今天开工"), "A 任务今天开工");
  assert.equal(spokenIntakeText("  记一下:  供方说下周三交样\n第二行  "), "供方说下周三交样\n第二行");
  assert.equal(spokenIntakeText("整理："), null);
  assert.equal(spokenIntakeText("这个项目进展怎么样？"), null);
  assert.equal(spokenIntakeText("请帮我整理：文档"), null);
});

test("P250 ⑤ spoken words become a dated original in the person's own voice", async () => {
  const { spokenOriginal, MAX_INTAKE_TEXT: limit } = await import("./progress-intake");
  const text = spokenOriginal("A 任务今天开工\n\n供方说下周三交样", new Date("2026-12-07T02:30:00Z"));
  assert.deepEqual(text.split("\n"), [
    "本人口述：行首是说这句话的时间（北京时间），“我”是本人。",
    "[2026-12-07 10:30] 我：A 任务今天开工",
    "[2026-12-07 10:30] 我：供方说下周三交样",
  ]);
  assert.throws(() => spokenOriginal("字".repeat(limit)), /超过/);
});

test("P250 ⑤ spoken progress is registered with the project's audience and starts intake on it", async () => {
  const { spokenIntakeStart, SPOKEN_GOAL } = await import("./progress-intake");
  const calls: { path: string; body?: unknown }[] = [];
  const transport = (async (path: string, body?: unknown) => {
    calls.push({ path, body });
    if (path === "v1/agent-skills") return { items: [{ skill_key: "progress_intake", skill_version: "1.0", skill_digest: digest, enabled: true, available: true }] };
    if (path.startsWith("v1/products/")) return { project: { id: project, visibility: "category" }, product_revision: 3 };
    if (path === "v1/commands") return { subject_id: "55555555-5555-4555-8555-555555555555", subject_revision: 1 };
    throw new Error(path);
  }) as never;
  const intent = await spokenIntakeStart(transport, { categoryId: category, productId: product, projectId: project }, "A 任务今天开工", new Date("2026-12-07T02:30:00Z"));
  const registered = calls.find(call => call.path === "v1/commands")!.body as { operation: string; expected_revision: number; payload: Record<string, string> };
  assert.equal(registered.operation, "evidence.artifact.register");
  assert.equal(registered.expected_revision, 3);
  assert.equal(registered.payload.visibility, "category");
  assert.equal(registered.payload.source_label, "本人在对话里说的进展");
  assert.ok(registered.payload.title.startsWith("本人口述 · "));
  assert.match(registered.payload.content, /我：A 任务今天开工$/);
  const body = intent.body as { goal: string; project_id: string; sources: { artifact_id: string }[] };
  assert.equal(body.goal, SPOKEN_GOAL);
  assert.equal(body.project_id, project);
  assert.deepEqual(body.sources.map(source => source.artifact_id), ["55555555-5555-4555-8555-555555555555"]);
});
