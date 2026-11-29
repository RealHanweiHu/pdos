import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
const dir = path.dirname(fileURLToPath(import.meta.url)), dep = createRequire(path.join(dir, "../../package.json")), ts = dep("typescript");
const filename = path.join(dir, "dingtalk.ts"), loaded = new Module(filename);
loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, filename);
const { parseDingSettings, prepareBindStart, parseBindStart, bindingCallback, removeCallback, dingPaths, validDingBody, validDingQuery, parseDingPreview } = loaded.exports;
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`, at = 1700000000000, origin = "https://pdos.invalid";
function start() { const q = new URLSearchParams({ state: "opaque-256bit-state", redirect_uri: origin + "/?area=settings&dingtalk_callback=1" }); return { authorization_url: "https://login.dingtalk.com/oauth2/auth?" + q, expires_at: new Date(at + 300000).toISOString() }; }
function settings() { return { principal_id: id(1), can_manage: false, configured: false, application: null, group_citations_available: false, has_more_bindings: false, bindings: [] }; }
test("settings verifies self scope and never converts a client role into admin authority", () => { assert.equal(parseDingSettings(settings(), id(1)).configured, false); assert.throws(() => parseDingSettings(settings(), id(2))); const v = settings(); v.bindings = [{ binding_id: id(3), application_id: id(4), owner_id: id(2), epoch: 1, active: true, verified_at: "now" }]; assert.throws(() => parseDingSettings(v, id(1))); });
test("one-use OAuth intent is bound to current login, callback origin and expiry", () => { const intent = prepareBindStart(start(), id(1), id(4), origin, at); assert.equal(intent.pending.applicationId, id(4)); assert.equal(parseBindStart(intent.pending, id(2), at), null); assert.equal(parseBindStart(intent.pending, id(1), at + 300001), null); const v = start(); v.authorization_url = v.authorization_url.replace("login.dingtalk.com", "evil.invalid"); assert.throws(() => prepareBindStart(v, id(1), id(4), origin, at)); assert.throws(() => prepareBindStart(start(), id(1), id(4), "https://other.invalid", at)); });
test("callback duplicate state/code and mismatch cannot finish a binding", () => { const { pending } = prepareBindStart(start(), id(1), id(4), origin, at), q = "?dingtalk_callback=1&state=opaque-256bit-state&authCode=one-code"; assert.deepEqual(bindingCallback(q, pending, at), { application_id: id(4), state: pending.state, auth_code: "one-code" }); for (const search of [q + "&state=other", q + "&authCode=second", q.replace("opaque-256bit-state", "forged"), q + "&error=denied"]) assert.throws(() => bindingCallback(search, pending, at)); assert.throws(() => bindingCallback(q, null, at)); assert.equal(removeCallback(q + "&area=settings"), "/?area=settings"); });
test("BFF only accepts fixed account operations and metadata references, no callback ingress", () => { assert.equal(dingPaths("v1/personal/dingtalk/settings"), true); assert.equal(dingPaths(`v1/dingtalk/applications/${id(4)}/events`), false); const revoke = { binding_id: id(3), expected_epoch: 1, reason: "本人撤绑", request_key: id(5) }; assert.equal(validDingBody("v1/personal/dingtalk/bindings/revoke", revoke), true); for (const key of ["owner_id", "actor_id", "tenant_id", "service_principal_id", "authority", "source_dependencies"]) assert.equal(validDingBody("v1/personal/dingtalk/bindings/revoke", { ...revoke, [key]: id(2) }), false); assert.equal(validDingBody("v1/personal/dingtalk/deliveries/" + id(6) + "/reconcile", { resend: true }), false); });
test("application form accepts a KMS reference and never a credential value", () => { const value = { expected_revision: 0, corp_id: "corp", client_id: "client", robot_code: "robot", secret_arn: "acs:kms:local:0:secret/reference", secret_version: "1", active: false }; assert.equal(validDingBody("v1/dingtalk/application", value), true); assert.equal(validDingBody("v1/dingtalk/application", { ...value, client_secret: "DO_NOT_SUBMIT" }), false); });
test("share preview is exact original group/Run with local deep link, no display as delivery", () => { const value = { run_id: id(7), payload: { target_kind: "group", target_id: "g1", text: "本次预览", url: origin + "/dingtalk/runs/" + id(7) }, preview_digest: "a".repeat(64), withheld_reason: null, citations_included: false }; assert.equal(parseDingPreview(value, id(7), origin).citations_included, false); assert.throws(() => parseDingPreview(value, id(8), origin)); assert.throws(() => parseDingPreview({ ...value, payload: { ...value.payload, url: "https://evil.invalid/dingtalk/runs/" + id(7) } }, id(7), origin)); });
test("workspace read paths allow only bounded filters and todo write enforces preview/confirm shape", () => {
  assert.equal(dingPaths("v1/personal/dingtalk/todos"), true);
  assert.equal(dingPaths("v1/personal/dingtalk/calendar"), true);
  assert.equal(dingPaths("v1/personal/dingtalk/directory"), true);
  assert.equal(validDingQuery("v1/personal/dingtalk/todos", new URLSearchParams("is_done=false")), true);
  assert.equal(validDingQuery("v1/personal/dingtalk/todos", new URLSearchParams("owner_id=" + id(1))), false);
  assert.equal(validDingQuery("v1/personal/dingtalk/settings", new URLSearchParams("is_done=false")), false);
  assert.equal(validDingBody("v1/personal/dingtalk/todos/preview", { action: "create", subject: "核对样件", priority: 20 }), true);
  assert.equal(validDingBody("v1/personal/dingtalk/todos/preview", { action: "create", subject: "核对样件", owner_id: id(1) }), false);
  assert.equal(validDingBody("v1/personal/dingtalk/todos/confirm", { action: "update", task_id: "t1", done: true, preview_digest: "a".repeat(64), request_key: id(9) }), true);
  assert.equal(validDingBody("v1/personal/dingtalk/todos/confirm", { action: "update", task_id: "t1", done: true }), false);
});
