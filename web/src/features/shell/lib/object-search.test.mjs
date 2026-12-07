import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { runInNewContext } from "node:vm";
const require = createRequire(import.meta.url), ts = require("typescript");
const compiled = { exports: {} };
runInNewContext(ts.transpileModule(readFileSync(new URL("./object-search.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, { module: compiled, exports: compiled.exports, URLSearchParams });
const { searchHref, searchReady, groupedKinds, conversationResults } = compiled.exports;
const category = "11111111-1111-4111-8111-111111111111", id = "22222222-2222-4222-8222-222222222222";
test("actual result scopes map to the existing object pages", () => {
  const base = { id, category_id: category, product_id: id };
  assert.equal(searchHref({ ...base, kind: "proposal" }), `/categories/${category}/proposals/${id}`);
  assert.equal(new URLSearchParams(searchHref({ ...base, kind: "project" })).get("project"), id);
  const product = new URLSearchParams(searchHref({ ...base, kind: "product" }));
  assert.equal(product.get("category"), category); assert.equal(product.get("product"), id);
  assert.equal(product.get("bench"), "products"); assert.equal(product.get("view"), "overview");
  assert.equal(new URLSearchParams(searchHref({ ...base, kind: "category", id: category })).get("category"), category);
});
test("unknown or inconsistent result identities never become executable links", () => {
  const base = { kind: "product", id, category_id: category, product_id: id };
  for (const patch of [{ id: "javascript:bad" }, { category_id: "../other" }, { product_id: category }, { kind: "claim" }, { kind: "category" }]) assert.equal(searchHref({ ...base, ...patch }), null);
});
test("U13: typing searches by itself from one Chinese character or two letters, and groups put projects first", () => {
  assert.equal(searchReady("滤"), true); assert.equal(searchReady("A3"), true);
  assert.equal(searchReady("a"), false); assert.equal(searchReady("  "), false);
  assert.deepEqual([...groupedKinds], ["project", "task", "issue", "file", "conversation", "product", "category", "proposal"]);
});
const project = "33333333-3333-4333-8333-333333333333";
test("F5: tasks, issues and files open where they live; a task or issue without its project is not a link", () => {
  const task = new URLSearchParams(searchHref({ kind: "task", id, category_id: category, product_id: id, project_id: project }));
  assert.equal(task.get("project"), project); assert.equal(task.get("projectView"), "tasks"); assert.equal(task.get("task"), id);
  const issue = new URLSearchParams(searchHref({ kind: "issue", id, category_id: category, product_id: id, project_id: project }));
  assert.equal(issue.get("projectView"), "issues"); assert.equal(issue.get("panel"), "project-issues");
  const file = new URLSearchParams(searchHref({ kind: "file", id, category_id: category, product_id: null, project_id: null }));
  assert.equal(file.get("area"), "knowledge"); assert.equal(file.get("view"), "sources"); assert.equal(file.get("product"), null);
  for (const kind of ["task", "issue"]) assert.equal(searchHref({ kind, id, category_id: category, product_id: id, project_id: null }), null);
  assert.equal(searchHref({ kind: "task", id, category_id: category, product_id: id, project_id: "../x" }), null);
});
test("F5: conversations come from the unified list and open their latest run", () => {
  const page = conversationResults({ as_of: "2026-12-07T00:00:00Z", has_more: false, items: [
    { latest_run: { run_id: id }, first_goal: "比较三家气泵供应商\n第二行", presentation: { title: null }, scope: { category_id: category }, context_label: "便携充气泵" },
    { latest_run: { run_id: project }, first_goal: "我今天有哪些事", presentation: { title: "今日安排" }, scope: { category_id: null } },
    { latest_run: { run_id: "bad" }, first_goal: "忽略" },
  ] }, "气泵");
  assert.deepEqual(page.items.map(item => [item.kind, item.id, item.title, item.category_name]), [
    ["conversation", id, "比较三家气泵供应商", "便携充气泵"], ["conversation", project, "今日安排", "个人对话"],
  ]);
  assert.equal(searchHref(page.items[0]), `/dingtalk/runs/${id}?category=${category}`);
  assert.equal(searchHref(page.items[1]), `/dingtalk/runs/${project}`);
  assert.throws(() => conversationResults({ items: "x" }, "q"));
});
