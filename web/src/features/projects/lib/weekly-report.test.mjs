import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url)), webRoot = path.resolve(directory, "../../../..");
const dependency = createRequire(path.join(webRoot, "package.json")), ts = dependency("typescript"), cache = new Map();
function load(filename) {
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename); cache.set(filename, loaded);
  loaded.require = specifier => specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, filename);
  return loaded.exports;
}
const lib = load(path.join(directory, "weekly-report.ts"));
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`, at = "2030-10-17T09:00:00Z", token = "t".repeat(24);
const scope = { categoryId: id(1), productId: id(2), projectId: id(3), principalId: id(4) };
const template = { key: "status_update_publish", name: "自动发周报", summary: "按周发布", mode: "deterministic", model_calls: false, always_on: false, instantiable: true, queue: "decide", scope: "本项目", basis_label: "按周一至周五估算", defaults: { name: "自动发周报", goal: "发布", purpose: "授权", stop_condition: "停用", interval_seconds: 604800, original_timezone: "Asia/Shanghai", cooldown_seconds: 3600 } };
const draftTemplate = { ...template, key: "status_update_draft", mode: "model", model_calls: true };

/** A small server: one rule, saved then activated. */
function server({ rule = null, promise = { does: ["发布周报"], prepares: [], never: ["不改任务"] } } = {}) {
  const state = { rule, sent: [] };
  const receipt = command => ({ id: id(90), operation: command.operation, category_id: scope.categoryId, product_id: null, writer_id: scope.principalId, requester_id: scope.principalId, agent_run_id: null, subject_type: "automation_rule", subject_id: state.rule.id, subject_revision: command.payload.expected_rule_revision + 1, result: { rule_id: state.rule.id } });
  const api = async (url, body) => {
    if (url.endsWith("/automation-templates")) return { version: "automation-templates/v1", templates: [template, draftTemplate] };
    if (url.endsWith("/automation-rules")) return { category_revision: 5, as_of: at, rules: state.rule ? [state.rule] : [], skills: [], budgets: [], event_types: [] };
    if (url.includes("/automation-rules/")) return { rule: state.rule, history: [], runs: [], triggers: [] };
    if (url.endsWith("/commands/preview")) return { command: { ...body, payload: { ...body.payload, confirmation_token: token } }, confirmation_token: token, expires_at: "2099-01-01T00:00:00Z", review: { promise } };
    state.sent.push(structuredClone(body));
    if (body.operation === "ai.automation.draft.save") state.rule = { id: state.rule?.id ?? id(10), revision: body.payload.expected_rule_revision + 1, name: body.payload.spec.name, state: state.rule?.state ?? "draft", draft: { id: id(11), revision: 1, spec: body.payload.spec }, published: state.rule?.published ?? null, admitted_count: 0, last_admitted_at: null, service_grant: null };
    return receipt(body);
  };
  return { api, state };
}

test("switching on saves one weekly rule of this project and waits for the confirmation", async () => {
  const { api, state } = server(), prepared = await lib.prepareReportSwitch(api, scope, { firstAt: at, zone: "Asia/Shanghai" });
  assert.deepEqual(state.sent.map(row => row.operation), ["ai.automation.draft.save"]);
  assert.equal(state.sent[0].payload.spec.trigger_config.project_id, scope.projectId);
  assert.deepEqual(prepared.promise.does, ["发布周报"]);
  await lib.confirmReportSwitch(api, scope, prepared);
  assert.equal(state.sent[1].operation, "ai.automation.activate"); assert.equal(state.sent[1].payload.confirmation_token, token);
  // Sending it again after a lost answer is the same request.
  await lib.confirmReportSwitch(api, scope, prepared);
  assert.deepEqual(state.sent[2], state.sent[1]);
});
test("a rule this project already has is changed, never doubled", async () => {
  const first = server(); await lib.prepareReportSwitch(first.api, scope, { firstAt: at, zone: "Asia/Shanghai" });
  const { api, state } = server({ rule: { ...first.state.rule, revision: 4 } });
  await lib.prepareReportSwitch(api, scope, { firstAt: at, zone: "Asia/Shanghai" });
  assert.equal(state.sent[0].payload.rule_id, id(10)); assert.equal(state.sent[0].payload.expected_rule_revision, 4);
  assert.equal(lib.projectReportRule({ rules: [first.state.rule] }, id(99)), null);
});
test("nothing can be switched on without the server's words for what it will do", async () => {
  await assert.rejects(lib.prepareReportSwitch(server({ promise: null }).api, scope, { firstAt: at, zone: "Asia/Shanghai" }), /启用后会做什么/);
});
test("a partial settings read is an error, not “off”", async () => {
  assert.equal(await lib.readReportCadence(async () => ({ project_id: scope.projectId, cadence: null }), scope), null);
  for (const value of [{ project_id: scope.projectId }, { project_id: id(8), cadence: null }, { project_id: scope.projectId, cadence: { mode: "other" } }]) await assert.rejects(lib.readReportCadence(async () => value, scope), /没有读完整/);
});
test("a withdrawal names the report, the reason and the current product revision", async () => {
  const sent = [], work = { project: { id: scope.projectId, revision: 1, name: "项目", owner_id: id(4), visibility: "category" }, product_revision: 7, members: [], tasks: [], updates: [], as_of: at };
  const api = async (url, body) => {
    if (!body) return work;
    sent.push([url, body]);
    if (url.endsWith("/preview")) return { command: { ...body, payload: { ...body.payload, confirmation_token: token } }, review: { effect: "撤回" }, expires_at: "2099-01-01T00:00:00Z" };
    return { id: id(30), subject_id: id(31), subject_type: "project_status_withdrawal", subject_revision: 1, operation: body.operation };
  };
  await assert.rejects(lib.prepareWithdrawal(api, scope, id(20), "  "), /撤回原因/);
  const prepared = await lib.prepareWithdrawal(api, scope, id(20), " 数量写错 ");
  await lib.submitWithdrawal(api, scope, prepared);
  assert.equal(sent[0][1].expected_revision, 7);
  assert.deepEqual(sent[0][1].payload, { project_id: scope.projectId, status_update_id: id(20), reason: "数量写错" });
  assert.equal(sent[1][1].payload.confirmation_token, token);
  const open = { ownerId: id(4), status: "active" }; assert.equal(lib.mayWithdraw(id(4), id(5), open), true); assert.equal(lib.mayWithdraw(id(5), id(5), open), true); assert.equal(lib.mayWithdraw(id(6), id(5), open), false); assert.equal(lib.mayWithdraw(id(4), id(5), { ...open, status: "closed" }), false);
});
