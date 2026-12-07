import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { runInNewContext } from "node:vm";

const ts = createRequire(import.meta.url)("typescript");
const loaded = { exports: {} };
const preferences = { exports: {} };
const verification = { exports: {} };
const continuation = { exports: {} };
const continuedSkills = { exports: {} };
const work = { exports: {} }, followup = { exports: {} };
runInNewContext(ts.transpileModule(readFileSync(new URL("./project-work.ts", import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module: work, exports: work.exports });
runInNewContext(ts.transpileModule(readFileSync(new URL("./work-followup.ts", import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module: followup, exports: followup.exports, require: () => work.exports });
runInNewContext(ts.transpileModule(readFileSync(new URL("./verification-action.ts", import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module: verification, exports: verification.exports });
runInNewContext(ts.transpileModule(readFileSync(new URL("./search-preferences.ts", import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module: preferences, exports: preferences.exports });
runInNewContext(ts.transpileModule(readFileSync(new URL("./continued-skills.ts", import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module: continuedSkills, exports: continuedSkills.exports });
runInNewContext(ts.transpileModule(readFileSync(new URL("./run-continuation.ts", import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module: continuation, exports: continuation.exports, require: name => name === "./continued-skills" ? continuedSkills.exports : preferences.exports });
runInNewContext(ts.transpileModule(readFileSync(new URL("./run-start-intent.ts", import.meta.url), "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { module: loaded, exports: loaded.exports, require: name => { if (name === "./work-followup") return followup.exports; if (name === "./run-continuation") return continuation.exports; if (name === "./verification-action") return verification.exports; assert.equal(name, "./search-preferences"); return preferences.exports; } });
const { restoreRunStart } = loaded.exports;
const proposal = "11111111-1111-4111-8111-111111111111";
const original = { path: "v1/agent-runs", body: { goal: "核对立项书未知项", idempotency_key: "original-intent-key", product_id: null, proposal_id: proposal, sources: [] } };

test("verification continuation recovery retains only the exact project selection and original read versions", () => {
  const project = "22222222-2222-4222-8222-222222222222", build = "33333333-3333-4333-8333-333333333333";
  const request = { path: "v1/agent-runs", body: { goal: "准备复验请求", idempotency_key: "original-verification-key", continue_from_run_id: build, sources: [], verification_action: { selection: { id: build, revision: 1, product_id: proposal, project_id: project, engineering_configuration: { id: proposal, revision: 2 }, manufacturing_configuration: { id: build, revision: 3 } }, citation_ids: [proposal] } } };
  assert.equal(restoreRunStart(request, undefined, project), request);
  assert.equal(restoreRunStart(request, undefined, build), null);
  assert.equal(restoreRunStart(request), null);
  for (const patch of [{ product_id: proposal }, { project_id: project }, { session_id: build }, { source_run_id: build }, { requested_skills: [] }, { continue_from_run_id: "unfixed" }]) assert.equal(restoreRunStart({ ...request, body: { ...request.body, ...patch } }, undefined, project), null);
});
test("recovery retains the original human lookup choice and rejects untyped authority fields", () => {
  const value = { ...original, body: { ...original.body, search_preferences: { scope: "current", include_customer_private: false } } };
  assert.equal(restoreRunStart(value, proposal), value);
  for (const search_preferences of [{ scope: "all_tenants", include_customer_private: true }, { scope: "same_category", include_customer_private: "true" }, { scope: "current", include_customer_private: false, approved: true }]) {
    assert.equal(restoreRunStart({ ...value, body: { ...value.body, search_preferences } }, proposal), null);
  }
});
test("short greetings can recover while blank goals stay invalid", () => {
  for (const goal of ["你好", "好", "  你好\n"]) {
    const request = { ...original, body: { ...original.body, goal } };
    assert.equal(restoreRunStart(request, proposal), request);
  }
  for (const goal of ["", " \n\t"]) {
    assert.equal(restoreRunStart({ ...original, body: { ...original.body, goal } }, proposal), null);
  }
});
test("restoring a start preserves the exact goal, intent and proposal without executing", () => {
  assert.equal(restoreRunStart(original, proposal), original);
  assert.equal(restoreRunStart(original), null);
  const category = structuredClone(original); delete category.body.proposal_id;
  assert.equal(restoreRunStart(category), category);
});
test("local recovery cannot substitute another operation, proposal or policy context", () => {
  for (const value of [
    { ...original, path: "v1/commands" },
    { ...original, body: { ...original.body, proposal_id: "other" } },
    { ...original, body: { ...original.body, private_context: false } },
    { ...original, body: { ...original.body, idempotency_key: "" } },
    { ...original, body: { ...original.body, product_id: proposal } },
    { ...original, body: { ...original.body, sources: [{ artifact_id: proposal, expected_revision: 0 }] } },
  ]) assert.equal(restoreRunStart(value, proposal), null);
});

test("project start recovery retains its original project and product and rejects another page", () => {
  const project = "22222222-2222-4222-8222-222222222222";
  const request = { path: "v1/agent-runs", body: { goal: "核对项目当前资料", idempotency_key: "original-project-key", product_id: proposal, project_id: project, sources: [] } };
  assert.equal(restoreRunStart(request, undefined, project), request);
  assert.equal(restoreRunStart(request), null);
  assert.equal(restoreRunStart(request, undefined, proposal), null);
  assert.equal(restoreRunStart({ ...request, body: { ...request.body, product_id: null } }, undefined, project), null);
});

test("unknown skill selection restores its exact version without accepting extra authority", () => {
  const request = structuredClone(original);
  request.body.requested_skills = [{ key: "gap_check", version: "0.1.0", digest: "a".repeat(64) }];
  assert.equal(restoreRunStart(request, proposal), request);
  for (const change of [
    items => { items[0].qualified = true; }, items => { items[0].digest = "bad"; },
    items => { items.push({ ...items[0] }); }, items => { items[0].key = ""; },
  ]) {
    const bad = structuredClone(request); change(bad.body.requested_skills);
    assert.equal(restoreRunStart(bad, proposal), null);
  }
});

test("explicit deep and correction continuation restore their original closed requests", () => {
  const value = { path: "v1/agent-runs", body: { goal: "深入核对同类工况", idempotency_key: proposal, continue_from_run_id: proposal, sources: [], lookup_depth: "deep", context_revision: 7, search_preferences: { scope: "same_category", include_customer_private: false } } };
  assert.equal(restoreRunStart(value, undefined, proposal), value);
  for (const patch of [{ continue_from_run_id: undefined }, { lookup_depth: "quick" }, { context_revision: 0 }, { context_revision: "7" }, { context_revision: 1.5 }, { context_revision: true }, { product_id: proposal }, { project_id: proposal }, { session_id: proposal }, { requested_skills: [{ key: "unbound" }] }, { excluded_continued_skills: ["x", "x"] }]) assert.equal(restoreRunStart({ ...value, body: { ...value.body, ...patch } }, undefined, proposal), null);
  const selected={...value,body:{...value.body,requested_skills:[{key:"public_research",version:"fixed-v1",digest:"a".repeat(64)}],excluded_continued_skills:["gap_check"]}};
  assert.equal(restoreRunStart(selected,undefined,proposal),selected);
});

test("“本轮不记” is restored only as an explicit true, on a first turn and on a continuation", () => {
  const first = { path: "v1/agent-runs", body: { ...original.body, memory_turn_off: true } };
  assert.equal(restoreRunStart(first, proposal), first);
  assert.equal(restoreRunStart({ path: "v1/agent-runs", body: { ...original.body, memory_turn_off: false } }, proposal), null);
  assert.equal(restoreRunStart({ path: "v1/agent-runs", body: { ...original.body, memory_turn_off: "yes" } }, proposal), null);
  const run = "44444444-4444-4444-8444-444444444444", key = "55555555-5555-4555-8555-555555555555";
  const { restoreContinuation } = continuation.exports;
  const pending = { root: "v1/agent-runs", owner_id: "owner", request: { goal: "继续", idempotency_key: key, continue_from_run_id: run, memory_turn_off: true } };
  assert.equal(restoreContinuation(pending, "v1/agent-runs", "owner", run), pending);
  assert.equal(restoreContinuation({ ...pending, request: { ...pending.request, memory_turn_off: false } }, "v1/agent-runs", "owner", run), null);
});
