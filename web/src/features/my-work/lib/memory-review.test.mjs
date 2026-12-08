import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const web = path.resolve(here, "../../../..");
const require = createRequire(path.join(web, "package.json"));
const ts = require("typescript");
const source = readFileSync(path.join(here, "memory-review.ts"), "utf8");
const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
const loaded = { exports: {} };
new Function("module", "exports", "require", output)(loaded, loaded.exports, name => {
  if (name === "react") return { useCallback: f => f, useEffect: () => {}, useState: v => [v, () => {}] };
  throw new Error(`unexpected module ${name}`);
});
const { parseReviewPage, routeChoices } = loaded.exports;

const item = (overrides = {}) => ({
  item_id: "11111111-2222-4333-8444-555555555555", source: "correction", kind: "fact", label: "事实错误",
  status: "open", choices: ["resolved", "dismissed"], text: null, proposed_kind: null,
  recorded_at: "2026-11-15T00:00:00+00:00", parent_id: null, run_id: null, reasons: ["wrong_value"],
  scope: { kind: "category", id: "c", category_id: "c" },
  object: { kind: "category", id: "c", title: "汽车充气泵", recorded_version: 1, current_version: 1 },
  ...overrides,
});

test("review page parses only the fixed shape", () => {
  assert.equal(parseReviewPage({ version: "memory-review-items/v1", items: [item()], raised: [], note: "n" }).count, 1);
  assert.equal(parseReviewPage({ version: "other", items: [], raised: [] }), null);
  assert.equal(parseReviewPage({ version: "memory-review-items/v1", items: [{ ...item(), kind: "rewrite" }], raised: [] }), null);
});

test("further routes are offered only on my own first-level corrections", () => {
  assert.deepEqual(routeChoices(item()), ["personal", "team", "forward"]);
  assert.deepEqual(routeChoices(item({ kind: "skill", object: undefined })), ["personal", "team"]);
  assert.deepEqual(routeChoices(item({ scope: { kind: "global", id: null, category_id: null }, object: undefined })), ["personal"]);
  assert.deepEqual(routeChoices(item({ status: "forwarded" })), ["personal", "team"]);
  assert.deepEqual(routeChoices(item({ parent_id: "x" })), []);
  assert.deepEqual(routeChoices(item({ source: "staleness", kind: "object_updated" })), []);
});

test("a lesson prefill parses only with its locked conditions and a T0 draft (P160)", () => {
  const lesson = {
    kind: "case_record", status: "candidate", phenomenon: "跌落后气嘴漏气", root_cause: "O 圈压缩量不足",
    actions: ["纠正：O 圈线径改 2.0"], effectiveness: { result: "effective", text: "复测通过", decided_at: "2026-11-15T00:00:00+00:00" },
    applicability: [{ model: "P-200", build: "EVT-1（EVT，第 2 版）", condition: "测试项 drop-0" }], evidence_count: 1, blocked: null,
    draft: { operation: "knowledge.candidate.create", category_id: "c", product_id: "p", expected_revision: 1, source_read_set: [], payload: { title: "案例", lesson: "现象" } },
  };
  const lessonItem = item({ source: "distillation", kind: "lesson", label: "问题已关闭", choices: ["adopted", "dismissed"], reasons: [], lesson });
  assert.equal(parseReviewPage({ version: "memory-review-items/v1", items: [lessonItem], raised: [] }).count, 1);
  assert.equal(parseReviewPage({ version: "memory-review-items/v1", items: [{ ...lessonItem, lesson: null }], raised: [] }), null);
  const unlocked = { ...lesson, applicability: [{ model: "P-200", build: "EVT-1" }] };
  assert.equal(parseReviewPage({ version: "memory-review-items/v1", items: [{ ...lessonItem, lesson: unlocked }], raised: [] }), null);
  const otherCommand = { ...lesson, draft: { ...lesson.draft, operation: "knowledge.rule.publish" } };
  assert.equal(parseReviewPage({ version: "memory-review-items/v1", items: [{ ...lessonItem, lesson: otherCommand }], raised: [] }), null);
  assert.deepEqual(routeChoices(lessonItem), []);
  const { lessonCommand } = loaded.exports;
  const command = lessonCommand(lesson.draft, { title: " 改过的标题 ", lesson: "改过的内容" });
  assert.equal(command.payload.title, "改过的标题");
  assert.equal(command.operation, "knowledge.candidate.create");
  assert.ok(command.command_id && command.idempotency_key && command.command_id !== command.idempotency_key);
  // P263: the owner may keep a shareable lesson to themself; nothing else in the payload moves.
  const shared = { ...lesson.draft, payload: { ...lesson.draft.payload, visibility: "category" } };
  assert.equal(lessonCommand(shared, { title: "案例", lesson: "现象" }).payload.visibility, "category");
  assert.equal(lessonCommand(shared, { title: "案例", lesson: "现象", visibility: "private" }).payload.visibility, "private");
});
