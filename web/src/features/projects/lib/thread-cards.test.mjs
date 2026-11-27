import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Real card parser, path builders and confirm helpers (D394 / P64, D395). The substitute api does not authorize.
const directory = path.dirname(fileURLToPath(import.meta.url)), webRoot = path.resolve(directory, "../../../..");
const dependency = createRequire(path.join(process.env.PDOS_WEB_DEPENDENCIES ?? webRoot, "package.json")), ts = dependency("typescript"), modules = new Map();
function load(filename) { if (!path.extname(filename)) filename = [".ts", ".tsx"].map(ext => filename + ext).find(existsSync); if (modules.has(filename)) return modules.get(filename).exports; const loaded = new Module(filename); modules.set(filename, loaded); loaded.require = name => name.startsWith("@/") ? load(path.join(webRoot, "src", name.slice(2))) : name.startsWith(".") ? load(path.resolve(path.dirname(filename), name)) : dependency(name); loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, filename); return loaded.exports; }
const cards = load(path.join(directory, "thread-cards.ts"));
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const scope = { categoryId: id(1), productId: id(2), projectId: id(3) };
const command = { command_id: id(9), idempotency_key: "agent:" + id(10), category_id: id(1), product_id: id(2), operation: "work.task.accept", expected_revision: 3, source_read_set: [], payload: { task: { id: id(11), revision: 3 }, confirmation_token: null } };
const card = (extra = {}) => ({ event_id: id(20), sequence: 4, operation: "work.task.accept", label: "承接任务", title: "泵测报告", state: "pending", command, receipt: null, requested_by: "王工", confirmed_by: null, confirmed_by_other: false, handler: "assignee", handler_label: "受派人", handler_id: id(5), handler_name: "李工", can_confirm: true, blocked_reason: null, ...extra });
const page = (extra = {}) => ({ request_id: id(30), run_id: null, own: false, covered: true, note: "n", items: [card()], hidden_count: 0, t0_receipts: [], t0_more: false, can_revert: false, revert: null, ...extra });

test("paths are built only from real identities", () => {
  assert.equal(cards.threadCardsPath(scope, id(40), id(30)), `v1/categories/${id(1)}/products/${id(2)}/projects/${id(3)}/discussions/${id(40)}/agent-requests/${id(30)}/candidates`);
  assert.equal(cards.delegatePath(scope, id(11)), `v1/categories/${id(1)}/products/${id(2)}/projects/${id(3)}/comments/work_task/${id(11)}/delegate`);
  assert.throws(() => cards.threadCardsPath(scope, "../x", id(30)));
  assert.throws(() => cards.delegatePath(scope, "x"));
});

test("parser rejects another request, confirmable non-pending cards and leaked run ids", () => {
  assert.equal(cards.parseThreadCards(page(), id(30)).items.length, 1);
  assert.throws(() => cards.parseThreadCards(page(), id(31)));
  assert.throws(() => cards.parseThreadCards(page({ items: [card({ state: "adopted", can_confirm: true })] }), id(30)));
  assert.throws(() => cards.parseThreadCards(page({ items: [card({ command: null })] }), id(30)));
  assert.throws(() => cards.parseThreadCards(page({ run_id: id(50) }), id(30)));
  assert.throws(() => cards.parseThreadCards(page({ can_revert: true }), id(30)));
  assert.throws(() => cards.parseThreadCards(page({ items: [card(), card()] }), id(30)));
});

test("who a card is for reads from the server's handler and confirmer", () => {
  assert.equal(cards.cardFor(card(), "李工"), "由你（李工）确认");
  assert.equal(cards.cardFor(card({ can_confirm: false })), "等受派人 李工 确认");
  assert.equal(cards.cardFor(card({ state: "adopted", can_confirm: false, confirmed_by_name: "李工", confirmed_by_other: true })), "李工 已确认（应 王工 请求）");
  assert.equal(cards.cardFor(card({ state: "cancelled", can_confirm: false })), "所在运行已取消或撤回");
});

test("preview and confirm send the frozen command unchanged under the reader's session", async () => {
  const calls = [];
  const api = async (route, body) => { calls.push([route, body]); return route.endsWith("/preview") ? { command: { ...body, payload: { ...body.payload, confirmation_token: "tok" } }, review: {} } : { id: id(60), operation: body.operation }; };
  const { command: previewed } = await cards.previewCard(api, scope, card());
  const receipt = await cards.confirmCard(api, scope, card(), previewed);
  assert.equal(receipt.id, id(60));
  assert.deepEqual(calls.map(([route]) => route), [`v1/categories/${id(1)}/commands/preview`, `v1/categories/${id(1)}/commands`]);
  assert.equal(calls[1][1].payload.confirmation_token, "tok");
  await assert.rejects(cards.previewCard(api, scope, card({ can_confirm: false })));
  const changed = { ...previewed, payload: { ...previewed.payload, reason: "改过" } };
  await assert.rejects(cards.confirmCard(api, scope, card(), changed));
  const drifting = async (route, body) => ({ command: { ...body, expected_revision: 4, payload: { ...body.payload, confirmation_token: "t" } }, review: {} });
  await assert.rejects(cards.previewCard(drifting, scope, card()));
});

test("revert is the requester's own; delegation is the owner's on an open task", async () => {
  assert.throws(() => cards.revertCommand(page(), id(1)));
  const own = page({ own: true, run_id: id(50), can_revert: true, revert: { operation: "ai.run.revert", product_id: id(2), expected_revision: 2 } });
  const revert = cards.revertCommand(own, id(1));
  assert.deepEqual([revert.operation, revert.expected_revision, revert.payload.run_id], ["ai.run.revert", 2, id(50)]);
  assert.equal(cards.mayDelegate({ owner_id: id(5), state: "assigned" }, id(5)), true);
  assert.equal(cards.mayDelegate({ owner_id: id(5), state: "completed" }, id(5)), false);
  assert.equal(cards.mayDelegate({ owner_id: id(5), state: "assigned" }, id(6)), false);
  const sent = [];
  const api = async (route, body) => { sent.push([route, body]); return { delegation: { kind: "work_task_delegation", version: 1, subject: { title: "泵测报告", revision: 3 } } }; };
  const spec = await cards.delegateTask(api, scope, { id: id(11), revision: 3 }, "  先核对缺什么 ", "key-1");
  assert.equal(spec.subject.revision, 3);
  assert.deepEqual(sent[0][1], { task_revision: 3, instruction: "先核对缺什么", request_key: "key-1" });
  await assert.rejects(cards.delegateTask(api, scope, { id: id(11), revision: 4 }, "", "key-2"));
});
