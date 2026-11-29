import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
const ts = createRequire(path.join(webRoot, "package.json"))("typescript");
const compiled = file => ts.transpileModule(readFileSync(file, "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
}).outputText;

const routeSource = compiled(path.join(webRoot, "src/app/api/[...path]/route.ts"));
const originSource = compiled(path.join(webRoot, "src/lib/server/request-origin.ts"));
const transportSource = compiled(path.join(webRoot, "src/lib/server/candidate-transport.ts"));
const category = "11111111-1111-4111-8111-111111111111";
const originalId = "22222222-2222-4222-8222-222222222222";
const root = `v1/categories/${category}`;

function harness(options = {}) {
  const calls = [];
  const origin = { exports: {} }, transport = { exports: {} }, route = { exports: {} };
  runInNewContext(originSource, { module: origin, exports: origin.exports, URL });
  runInNewContext(transportSource, {
    module: transport, exports: transport.exports,
    require: name => { assert.equal(name, "undici"); return { Agent: class {} }; },
  });
  runInNewContext(routeSource, {
    module: route, exports: route.exports, URL, URLSearchParams, Response, Headers,
    process: { env: { PDOS_NEXT_API_URL: options.configured === false ? undefined : "http://synthetic-api.invalid" } },
    AbortSignal: { timeout: () => new AbortController().signal },
    require: name => {
      if (name === "@/lib/server/request-origin") return origin.exports;
      if (name === "@/lib/server/candidate-transport") return transport.exports;
      if (name === "next/headers") return { cookies: async () => ({ get: () => options.session === false ? undefined : { value: "synthetic-session" } }) };
      throw Error(`Unexpected import ${name}`);
    },
    fetch: async (url, init) => {
      calls.push({ url, init });
      if (options.transportFailure) throw Error("Synthetic connection failure");
      return Response.json(options.response ?? { converter: "market-import.v1" }, { status: options.status ?? 200 });
    },
  });
  return {
    calls,
    async send(endpoint, { method = "GET", query = "", body, origin = "http://localhost:3000" } = {}) {
      const request = new Request(`http://localhost:3000/api/${endpoint}${query ? `?${query}` : ""}`, {
        method, headers: { host: "localhost:3000", origin }, body,
      });
      Object.defineProperty(request, "nextUrl", { value: new URL(request.url) });
      return route.exports[method === "GET" ? "GET" : "POST"](request, { params: Promise.resolve({ path: endpoint.split("/") }) });
    },
  };
}

test("market import preview forwards a scoped read-only POST with no-store", async () => {
  const h = harness({ response: { converter: "market-import.v1", mode: "competitor", drafts: [] } });
  const body = JSON.stringify({ artifact_id: originalId, expected_revision: 1, mode: "competitor" });
  const response = await h.send(`${root}/market-imports/preview`, { method: "POST", body });
  assert.equal(response.status, 200);
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].url, `http://synthetic-api.invalid/${root}/market-imports/preview`);
  assert.equal(h.calls[0].init.method, "POST");
  assert.equal(h.calls[0].init.body, body);
  assert.equal(h.calls[0].init.cache, "no-store");
  assert.equal(response.headers.get("Cache-Control"), "no-store");
});

test("market import preview rejects unscoped paths, GET, extra query params and cross-origin", async () => {
  const h = harness();
  assert.equal((await h.send("v1/market-imports/preview", { method: "POST", body: "{}" })).status, 404);
  assert.equal((await h.send(`${root}/market-imports/preview`)).status, 405);
  assert.equal((await h.send(`${root}/market-imports/preview`, { method: "POST", query: "tenant_id=other", body: "{}" })).status, 422);
  assert.equal((await h.send(`${root}/market-imports/preview`, { method: "POST", origin: "http://other.invalid", body: "{}" })).status, 403);
  assert.equal(h.calls.length, 0);
});

test("market import preview transport failure reports SOURCE_UNAVAILABLE, not uncertain write", async () => {
  const h = harness({ transportFailure: true });
  const response = await h.send(`${root}/market-imports/preview`, { method: "POST", body: "{}" });
  assert.equal(response.status, 503);
  assert.equal((await response.json()).code, "SOURCE_UNAVAILABLE");
});

test("category original scan forwards scoped POST and rejects GET, queries, unscoped and cross-origin", async () => {
  const h = harness({ response: { status: "queued" } });
  const body = JSON.stringify({ expected_epoch: 1, idempotency_key: originalId });
  const response = await h.send(`${root}/originals/${originalId}/scan`, { method: "POST", body });
  assert.equal(response.status, 200);
  assert.equal(h.calls[0].url, `http://synthetic-api.invalid/${root}/originals/${originalId}/scan`);
  assert.equal((await h.send(`${root}/originals/${originalId}/scan`)).status, 405);
  assert.equal((await h.send(`${root}/originals/${originalId}/scan`, { method: "POST", query: "extra=1", body })).status, 422);
  assert.equal((await h.send(`v1/originals/${originalId}/scan`, { method: "POST", body })).status, 404);
  assert.equal((await h.send(`${root}/originals/${originalId}/scan`, { method: "POST", origin: "http://other.invalid", body })).status, 403);
  assert.equal(h.calls.length, 1);
});
