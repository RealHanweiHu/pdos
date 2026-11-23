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
