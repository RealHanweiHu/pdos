import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url)), webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(webRoot, "package.json")), ts = dependency("typescript");
const modules = new Map();
function load(filename) {
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (modules.has(filename)) return modules.get(filename).exports;
  const loaded = new Module(filename); modules.set(filename, loaded);
  loaded.require = specifier => specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText, filename);
  return loaded.exports;
}
const { batchEligible, batchLabel, previewBatch, confirmBatch, batchCurrent } = load(path.join(directory, "candidate-batch.ts"));

const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const category = id(1), run = id(2);
function snapshot(n, state = "pending") {
  const event = id(100 + n), command = { command_id: id(200 + n), idempotency_key: `agent:${run}:model:${id(300 + n)}:0`, category_id: category, product_id: null, operation: "research.snapshot.register", expected_revision: 1, source_read_set: [], payload: { snapshot_id: id(400 + n), prepared_event_id: event } };
  return { event_id: event, sequence: n, operation: command.operation, command_id: command.command_id, idempotency_key: command.idempotency_key, state, command: state === "pending" ? command : null, receipt: null, summary: { title: `来源 ${n}`, url: "https://maker.example", visibility: "private", retrieved_at: "2026-11-23T00:00:00Z" } };
}
const tokened = (command, token = "t".repeat(24)) => ({ command: { ...command, payload: { ...command.payload, confirmation_token: token } }, expires_at: "2099-01-01T00:00:00Z", review: { effect: "登记本次读取的来源。" } });

test("只有可直接预览的待确认候选进入一次核对；多步、需编辑、已保存和别的品类的都留在原卡片", () => {
  const items = [snapshot(1), snapshot(2), snapshot(3, "adopted"),
    { ...snapshot(4), kind: "work_followup" }, { ...snapshot(5), kind: "verification_preparation" },
    { ...snapshot(9), kind: "progress_intake" },
    { ...snapshot(6), command: { ...snapshot(6).command, operation: "proposal.create" }, operation: "proposal.create" },
    { ...snapshot(7), command: { ...snapshot(7).command, category_id: id(9) } },
    { ...snapshot(8), command: { ...snapshot(8).command, operation: "work.unknown.write" } }];
  const eligible = batchEligible(items, category, run);
  assert.deepEqual(eligible.map(item => item.sequence), [1, 2]);
  assert.equal(batchLabel(eligible[0]), "研究来源登记 · 来源 1");
});

test("逐项预览：预览失败或与原候选不一致的一项不进入保存，其余照常", async () => {
  const items = batchEligible([snapshot(1), snapshot(2), snapshot(3), snapshot(4)], category, run), calls = [];
  const api = async (route, body) => {
    calls.push(route);
    if (body.command_id === id(202)) throw new Error("来源已变化，请重新读取。");
    if (body.command_id === id(203)) return tokened({ ...body, payload: { ...body.payload, snapshot_id: id(999) } });
    if (body.command_id === id(204)) return { ...tokened(body), command: body };
    return tokened(body);
  };
  const { previews, failures } = await previewBatch(api, category, run, items);
  assert.deepEqual(calls, Array(4).fill("v1/commands/preview"));
  assert.deepEqual(previews.map(preview => preview.eventId), [id(101)]);
  assert.equal(previews[0].command.payload.confirmation_token, "t".repeat(24));
  assert.deepEqual(failures.map(failure => [failure.eventId, failure.message]), [[id(102), "来源已变化，请重新读取。"], [id(103), "预览与原候选不一致，请刷新后重新核对。"], [id(104), "预览与原候选不一致，请刷新后重新核对。"]]);
});

test("一次保存只发一个该运行的整包请求，逐项结果按提交顺序核对；过期的预览不发出", async () => {
  const items = batchEligible([snapshot(1), snapshot(2)], category, run);
  const { previews } = await previewBatch(async (_, body) => tokened(body), category, run, items);
  const sent = [];
  const result = await confirmBatch(async (route, body) => {
    sent.push([route, body]);
    return { run_id: run, adopted: 1, refused: 0, failed: 1, unknown: 0, not_attempted: 0, items: [
      { event_id: id(101), operation: "research.snapshot.register", status: "adopted", receipt: { id: "r1", operation: "research.snapshot.register", subject_id: id(401), subject_type: "public_web_snapshot" } },
      { event_id: id(102), operation: "research.snapshot.register", status: "failed", error: { code: "VERSION_CONFLICT", reason: null, message: "对象已变化。" } }] };
  }, run, previews);
  assert.equal(sent.length, 1);
  assert.equal(sent[0][0], `v1/agent-runs/${run}/candidates/confirm`);
  assert.deepEqual(sent[0][1].items.map(item => [item.event_id, item.command.payload.confirmation_token]), [[id(101), "t".repeat(24)], [id(102), "t".repeat(24)]]);
  assert.equal(result.adopted, 1); assert.equal(result.items[1].error.message, "对象已变化。");
  await assert.rejects(confirmBatch(async () => ({ run_id: run, items: [] }), run, previews), /整包确认结果/);
  const expired = previews.map(preview => ({ ...preview, expiresAt: "2020-01-01T00:00:00Z" }));
  assert.equal(batchCurrent(expired), false);
  let called = false;
  await assert.rejects(confirmBatch(async () => { called = true; }, run, expired), /重新核对/);
  assert.equal(called, false);
});

test("对话候选区：两项以上才出现一次核对入口，只有一项时不占位", () => {
  const React = dependency("react"), { renderToStaticMarkup } = dependency("react-dom/server");
  const { RunCandidateBatch } = load(path.join(directory, "run-candidate-batch.tsx"));
  const props = { api: async () => ({}), categoryId: category, runId: run, onChanged() {} };
  assert.equal(renderToStaticMarkup(React.createElement(RunCandidateBatch, { ...props, items: [snapshot(1)] })), "");
  const html = renderToStaticMarkup(React.createElement(RunCandidateBatch, { ...props, items: [snapshot(1), snapshot(2), snapshot(3, "adopted")] }));
  assert.match(html, /有 <!-- -->2<!-- --> 项待你确认|有 2 项待你确认/);
  assert.match(html, /一次核对/);
  assert.match(renderToStaticMarkup(React.createElement(RunCandidateBatch, { ...props, disabled: true, items: [snapshot(1), snapshot(2)] })), /disabled/);
});

const { refreshBatch, lapsedItems, mergeRetry } = load(path.join(directory, "candidate-batch.ts"));
const { reviewChanges, refreshPreview, confirmationLapsed, previewLapsed } = load(path.join(directory, "preview-refresh.ts"));
const { undoCommand, undoNote, taskUndoCommand, issueUndoCommand, undoAnswer } = load(path.join(directory, "candidate-undo.tsx"));
const product = id(7);
function intake(n, operation = "scope_note.observation.record", state = "pending") {
  const event = id(500 + n), sealed = `line:${n};quote_sha256:${"a".repeat(64)}`;
  const payload = operation === "scope_note.observation.record"
    ? { mode: "observation", anchor: { kind: "project", id: id(8) }, statement: `观察 ${n}`, prepared_event_id: event }
    : { project_id: id(8), sources: [{ kind: "artifact", id: id(9), revision: 1, position: sealed }], reason: "供方说下周到", record: { action: "create", title: `等待 ${n}` } };
  const command = { command_id: id(600 + n), idempotency_key: `agent:${run}:model:${id(700 + n)}:0`, category_id: category, product_id: product, operation, expected_revision: 1, source_read_set: [], payload };
  return { event_id: event, sequence: 50 + n, operation, kind: "progress_intake", command_id: command.command_id, idempotency_key: command.idempotency_key, state, command: state === "pending" ? command : null, receipt: null, facts: [] };
}

test("D648/D710：进展摄取里要预览的候选（观察、开工等）进入一次核对；直接登记的外部等待和已保存的留在原卡片", async () => {
  const items = [intake(1), intake(2), intake(3, "work.external_wait.record"), intake(4, "scope_note.observation.record", "adopted"), snapshot(1)];
  const eligible = batchEligible(items, category, run);
  assert.deepEqual(eligible.map(item => item.sequence), [51, 52, 1]);
  assert.equal(batchLabel(eligible[0]), "项目观察（未核实） · 观察 1");
  const { previews, failures } = await previewBatch(async (_, body) => tokened(body), category, run, eligible);
  assert.deepEqual(failures, []);
  assert.deepEqual(previews.map(preview => preview.operation), ["scope_note.observation.record", "scope_note.observation.record", "research.snapshot.register"]);
  // An intake preview that comes back with another statement is not the frozen candidate.
  const changed = await previewBatch(async (_, body) => tokened({ ...body, payload: { ...body.payload, statement: "换了一句" } }), category, run, [eligible[0]]);
  assert.equal(changed.previews.length, 0);
});

test("D715：过期预览重新核对一次；逐字相同就换上新令牌，不同才列出差异，候选被换掉则拒绝", async () => {
  assert.deepEqual(reviewChanges({ effect: "登记观察", anchor: { id: 1, kind: "project" } }, { anchor: { kind: "project", id: 1 }, effect: "登记观察" }), []);
  assert.deepEqual(reviewChanges({ effect: "登记观察", statement: "A" }, { effect: "登记观察", statement: "B" }), [{ key: "statement", before: "A", after: "B" }]);
  assert.equal(confirmationLapsed(Object.assign(new Error("请重新查看此次操作的实际范围。"), { status: 409, code: "CONFIRMATION_REQUIRED" })), true);
  assert.equal(confirmationLapsed(Object.assign(new Error("对象已变化"), { status: 409, code: "VERSION_CONFLICT" })), false);
  assert.equal(previewLapsed({ expires_at: "2020-01-01T00:00:00Z" }), true);
  assert.equal(previewLapsed({ expires_at: "2099-01-01T00:00:00Z" }), false);
  const seen = { ...tokened(snapshot(1).command, "o".repeat(24)), expires_at: "2020-01-01T00:00:00Z" };
  const sent = [];
  const same = await refreshPreview(async (route, body) => { sent.push([route, body]); return tokened(body, "n".repeat(24)); }, seen);
  assert.equal(sent[0][0], "v1/commands/preview");
  assert.equal("confirmation_token" in sent[0][1].payload, false, "the old token is not sent back");
  assert.deepEqual(same.changes, []);
  assert.equal(same.fresh.command.payload.confirmation_token, "n".repeat(24));
  const moved = await refreshPreview(async (_, body) => ({ ...tokened(body), review: { effect: "登记本次读取的来源。", title: "来源已更新" } }), seen);
  assert.deepEqual(moved.changes.map(change => change.key), ["title"]);
  await assert.rejects(refreshPreview(async (_, body) => tokened({ ...body, payload: { ...body.payload, snapshot_id: id(999) } }), seen), /不一致/);
});

test("D715：整包保存前逐项重新核对；保存时服务器说确认已过期的只取出这些项，第二次结果合并回原顺序", async () => {
  const items = [snapshot(1), snapshot(2)];
  const previews = (await previewBatch(async (_, body) => tokened(body), category, run, batchEligible(items, category, run))).previews.map(preview => ({ ...preview, expiresAt: "2020-01-01T00:00:00Z" }));
  const refreshed = await refreshBatch(async (_, body) => body.command_id === id(202) ? { ...tokened(body, "n".repeat(24)), review: { effect: "范围已变化" } } : tokened(body, "n".repeat(24)), category, run, items, previews);
  assert.deepEqual(refreshed.failures, []);
  assert.deepEqual(Object.keys(refreshed.changed), [id(102)]);
  assert.equal(batchCurrent(refreshed.previews), true);
  assert.ok(refreshed.previews.every(preview => preview.command.payload.confirmation_token === "n".repeat(24)));
  const first = { run_id: run, adopted: 1, refused: 0, failed: 1, unknown: 0, not_attempted: 0, items: [
    { event_id: id(101), operation: "research.snapshot.register", status: "adopted", receipt: { id: "r1", operation: "research.snapshot.register", subject_id: id(401), subject_type: "public_web_snapshot" } },
    { event_id: id(102), operation: "research.snapshot.register", status: "failed", error: { code: "CONFIRMATION_REQUIRED", reason: null, message: "请重新查看此次操作的实际范围。" } }] };
  assert.deepEqual(lapsedItems(first), [id(102)]);
  const retry = { run_id: run, adopted: 1, refused: 0, failed: 0, unknown: 0, not_attempted: 0, items: [
    { event_id: id(102), operation: "research.snapshot.register", status: "adopted", receipt: { id: "r2", operation: "research.snapshot.register", subject_id: id(402), subject_type: "public_web_snapshot" } }] };
  const merged = mergeRetry(first, retry);
  assert.deepEqual(merged.items.map(entry => [entry.event_id, entry.status]), [[id(101), "adopted"], [id(102), "adopted"]]);
  assert.equal(merged.adopted, 2); assert.equal(merged.failed, 0);
});

test("D713：只有项目观察有单条撤回命令（scope_note.retire，撤回）；其余如实说明不能单条撤回", () => {
  const receipt = { id: id(800), operation: "scope_note.observation.record", subject_type: "scope_note", subject_id: id(801), subject_revision: 1, product_id: product, result: {} };
  const command = undoCommand("scope_note.observation.record", receipt, category, receipt.product_id);
  assert.equal(command.operation, "scope_note.retire");
  assert.equal(command.category_id, category); assert.equal(command.product_id, product);
  assert.deepEqual(command.payload, { note: { id: id(801), revision: 1 }, action: "withdraw", reason: "保存后本人就地撤回" });
  assert.equal(undoCommand("scope_note.observation.record", { ...receipt, subject_revision: undefined }, category, product), null);
  assert.equal(undoCommand("work.external_wait.record", { ...receipt, operation: "work.external_wait.record" }, category, product), null);
  // P250 / D816: a team memo saved on the person's own instruction has the same one undo.
  const memo = undoCommand("scope_note.save", { ...receipt, operation: "scope_note.save" }, category, product);
  assert.equal(memo.operation, "scope_note.retire"); assert.equal(memo.payload.action, "withdraw");
  assert.equal(undoCommand("scope_note.save", receipt, category, product), null);
  // P250 / D816: the person's own task accept/start steps back through work.task.revise.
  const accepted = { id: id(810), operation: "work.task.accept", subject_type: "work_task", subject_id: id(811), subject_revision: 3, product_id: product, result: { task_id: id(812), project_id: id(8) } };
  const back = taskUndoCommand("work.task.accept", accepted, category, 7);
  assert.equal(back.operation, "work.task.revise"); assert.equal(back.expected_revision, 7); assert.equal(back.product_id, product);
  assert.deepEqual(back.payload, { project_id: id(8), task: { id: id(812), revision: 3 }, action: "step_back", reason: "保存后本人就地撤回" });
  assert.equal(taskUndoCommand("work.task.submit", { ...accepted, operation: "work.task.submit" }, category, 7), null);
  assert.equal(taskUndoCommand("work.task.start", accepted, category, 7), null);
  assert.equal(taskUndoCommand("work.task.accept", { ...accepted, result: {} }, category, 7), null);
  assert.match(undoNote("work.external_wait.record"), /不能单条撤回/);
  // P292: an issue the person recorded (on their own instruction too) is withdrawn by its reporter.
  const issue = { id: id(820), operation: "work.issue.record", subject_type: "project_issue", subject_id: id(821), subject_revision: 1, product_id: product, result: { issue_id: id(821), project_id: id(8) } };
  const withdraw = issueUndoCommand("work.issue.record", issue, category);
  assert.equal(withdraw.operation, "work.issue.withdraw"); assert.equal(withdraw.product_id, product);
  assert.deepEqual(withdraw.payload, { project_id: id(8), issue: { id: id(821), revision: 1 }, reason: "保存后本人就地撤回" });
  assert.equal(issueUndoCommand("work.issue.record", { ...issue, subject_revision: 2 }, category), null);
  assert.equal(issueUndoCommand("work.issue.record", { ...issue, subject_type: "scope_note" }, category), null);
  assert.equal(issueUndoCommand("work.external_wait.record", { ...issue, operation: "work.external_wait.record" }, category), null);
  assert.match(undoAnswer("work.issue.record"), /有人跟进之前都可以撤回/);
  assert.match(undoNote("research.snapshot.register"), /公开网页快照是不可变的公开引用.*整次撤回运行时保留快照/);
});

test("D713：保存后的项目观察卡显示“撤回这一项”，没有撤回命令的显示说明而不是按钮", () => {
  const React = dependency("react"), { renderToStaticMarkup } = dependency("react-dom/server");
  const { CandidateUndo } = load(path.join(directory, "candidate-undo.tsx"));
  const receipt = { id: id(800), operation: "scope_note.observation.record", subject_type: "scope_note", subject_id: id(801), subject_revision: 1, product_id: product, result: {} };
  const api = async () => { throw new Error("rendering must not call the server"); };
  const observation = renderToStaticMarkup(React.createElement(CandidateUndo, { api, categoryId: category, operation: receipt.operation, receipt }));
  assert.match(observation, /撤回这一项/);
  const wait = renderToStaticMarkup(React.createElement(CandidateUndo, { api, categoryId: category, operation: "work.external_wait.record", receipt: { ...receipt, operation: "work.external_wait.record" } }));
  assert.doesNotMatch(wait, /<button/); assert.match(wait, /不能单条撤回/);
});
