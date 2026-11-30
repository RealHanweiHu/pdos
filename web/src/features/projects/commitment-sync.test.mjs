import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// D671 request library only; HTTP is an explicit substitute. Not browser or PostgreSQL proof.
const directory = path.dirname(fileURLToPath(import.meta.url)), root = path.resolve(directory, "../../.."), dependency = createRequire(path.join(root, "package.json"));
const ts = dependency("typescript");
const modules = new Map();
function load(filename) { if (!path.extname(filename)) filename = [".ts", ".tsx"].map(ext => filename + ext).find(existsSync); if (modules.has(filename)) return modules.get(filename).exports; const loaded = new Module(filename); modules.set(filename, loaded); loaded.require = name => name.startsWith("@/") ? load(path.join(root, "src", name.slice(2))) : name.startsWith(".") ? load(path.resolve(path.dirname(filename), name)) : dependency(name); loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText, filename); return loaded.exports; }
const { syncableCommitments, syncCommitmentFulfillment, syncNotice } = load(path.join(directory, "lib/commitment-sync.ts"));
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const scope = { categoryId: id(1), productId: id(2), projectId: id(3), principalId: id(4) }, source = { kind: "artifact", id: id(5), revision: 1, position: "line:1;quote_sha256:" + "a".repeat(64) }, at = "2030-10-17T12:00:00Z";
const commitment = (over = {}) => ({ id: id(6), revision: 2, task_id: id(7), promisor_id: id(8), recipient_id: scope.principalId, outcome_keys: ["report"], promised_at: null, original_timezone: "Asia/Shanghai", calendar_id: null, replaces: null, status: "current", created_at: at, ...over });
const review = { decision: "accepted", reason: "报告与原件一致", sources: [source], checks: [{ key: "report", decision: "accepted", reason: "已核对报告原件" }] };
function fulfillment(over = {}) { return { project: { id: scope.projectId, revision: 1, name: "合成项目", owner_id: id(8), visibility: "category" }, product_revision: 3, as_of: at, commitments: [{ id: id(6), revision: 2, series_id: id(16), task_id: id(7), promisor_id: id(8), recipient_id: scope.principalId, outcome_keys: ["report"], promised_at: null, original_timezone: "Asia/Shanghai", calendar_id: null, status: "current", task: { id: id(7), version_id: id(17), revision: 6, title: "泵测报告", state: "completed" }, submission: { id: id(9), revision: 4, actor_id: id(8), results: [{ key: "report", text: "报告", status: "present", sources: [source] }], time: { actual_at: at, original_timezone: "Asia/Shanghai", calendar_id: null, actor_id: id(8), recorded_at: at } }, fulfillment: { state: "open", revision: 0, review: null, history: [] }, can_review: true, sources: [source], ...over }] }; }

test("only my current commitments on this task whose every outcome is accepted are offered", () => {
  const task = { id: id(7) };
  assert.equal(syncableCommitments([commitment()], task, scope.principalId, review).length, 1);
  assert.equal(syncableCommitments([commitment()], task, scope.principalId, { ...review, decision: "returned" }).length, 0);
  assert.equal(syncableCommitments([commitment({ recipient_id: id(40) })], task, scope.principalId, review).length, 0);
  assert.equal(syncableCommitments([commitment({ status: "superseded" })], task, scope.principalId, review).length, 0);
  assert.equal(syncableCommitments([commitment({ outcome_keys: ["report", "drawing"] })], task, scope.principalId, review).length, 0);
  assert.equal(syncableCommitments([commitment({ task_id: id(70) })], task, scope.principalId, review).length, 0);
});

test("the commitment review is its own inputs → preview → save, after the task review", async () => {
  const calls = [];
  const api = async (route, body) => {
    calls.push({ route, body: body && structuredClone(body) });
    if (route.includes("/fulfillment?")) return fulfillment();
    if (route.endsWith("/fulfillment/inputs")) return { payload: body.payload, required_source_read_set: body.source_read_set, review: {} };
    if (route.endsWith("/commands/preview")) return { command: { ...body, payload: { ...body.payload, confirmation_token: "fulfillment-confirmation-token" } }, confirmation_token: "fulfillment-confirmation-token", expires_at: "2099-01-01T00:00:00Z", review: {} };
    if (route.endsWith("/commands")) return { id: id(30), operation: "work.commitment.review", subject_id: id(31), subject_revision: 1, subject_type: "commitment_review" };
    throw new Error(route);
  };
  const outcome = await syncCommitmentFulfillment(api, scope, id(7), [id(6)], review);
  assert.deepEqual(outcome.failed, []); assert.equal(outcome.saved.length, 1);
  const routes = calls.map(call => call.route.split("?")[0]);
  assert.equal(routes.length, 4);
  assert.ok(routes[0].endsWith("/project-work/fulfillment") && calls[0].body === undefined);
  assert.ok(routes[1].endsWith("/project-work/fulfillment/inputs"));
  assert.ok(routes[2].endsWith("/commands/preview") && routes[3].endsWith("/commands"));
  const saved = calls[3].body;
  assert.equal(saved.operation, "work.commitment.review");
  assert.equal(saved.payload.decision, "accepted");
  assert.deepEqual(saved.payload.task, { id: id(7), revision: 6 });
  assert.deepEqual(saved.payload.checks, [{ key: "report", decision: "accepted", reason: "已核对报告原件" }]);
  assert.equal(saved.payload.confirmation_token, "fulfillment-confirmation-token");
  assert.match(syncNotice(outcome), /同时确认了 1 项承诺履行；两者各有记录/);
});

test("a commitment that cannot be confirmed is reported and nothing is written for it", async () => {
  const writes = [];
  const api = async (route, body) => { if (route.includes("/fulfillment?")) return fulfillment({ submission: { ...fulfillment().commitments[0].submission, results: [{ key: "report", text: "部分", status: "partial", sources: [source] }] } }); writes.push(route, body); throw new Error("unexpected write"); };
  const outcome = await syncCommitmentFulfillment(api, scope, id(7), [id(6)], review);
  assert.equal(outcome.saved.length, 0); assert.equal(writes.length, 0);
  assert.match(syncNotice(outcome), /1 项承诺履行没有同步保存：还有承诺成果没有提供/);
});
