import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { runInNewContext } from "node:vm";

// W19: the run trace is readable through the BFF, and every forwarded request carries
// one request id and returns the API's own timing.
const require = createRequire(import.meta.url);
const ts = require("typescript");
const compile = file => ts.transpileModule(readFileSync(new URL(file, import.meta.url), "utf8"), { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
} }).outputText;
const code = compile("./[...path]/route.ts");
const origin = { exports: {} }, transport = { exports: {} };
runInNewContext(compile("../../lib/server/request-origin.ts"), { module: origin, exports: origin.exports, URL });
runInNewContext(compile("../../lib/server/candidate-transport.ts"), { module: transport, exports: transport.exports, require: () => ({ Agent: class {} }) });
const id = "aaaa0000-0000-4000-8000-000000000001";

function load(seen) {
  const loaded = { exports: {} };
  runInNewContext(code, {
    module: loaded, exports: loaded.exports, Response, Headers, AbortSignal, URL, URLSearchParams,
    process: { env: { PDOS_NEXT_API_URL: "https://api.invalid" } },
    require: name => {
      if (name === "@/lib/server/request-origin") return origin.exports;
      if (name === "@/lib/server/candidate-transport") return transport.exports;
      if (name === "next/headers") return { cookies: async () => ({ get: () => ({ value: "session" }) }) };
      throw new Error(`Unexpected dependency: ${name}`);
    },
    fetch: async (url, init) => {
      seen.push({ url, init });
      return new Response(JSON.stringify({ version: 1 }), { headers: {
        "Content-Type": "application/json",
        "Server-Timing": 'app;dur=41.5, db;dur=30.2;desc="7 queries", evil;dur=1',
      } });
    },
  });
  return loaded.exports;
}

for (const scope of ["personal", `categories/${id}`]) {
  test(`${scope} run trace is forwarded with a request id and server timing`, async () => {
    const seen = [];
    const path = `v1/${scope}/agent-runs/${id}/trace`;
    const request = new Request(`https://ui.invalid/api/${path}`, { headers: { "X-Request-ID": "page-action-0001" } });
    Object.defineProperty(request, "nextUrl", { value: new URL(request.url) });
    const response = await load(seen).GET(request, { params: Promise.resolve({ path: path.split("/") }) });
    assert.equal(response.status, 200);
    assert.equal(seen.length, 1);
    assert.equal(seen[0].url, `https://api.invalid/${path}`);
    assert.equal(seen[0].init.headers["X-Request-ID"], "page-action-0001");
    assert.equal(response.headers.get("X-Request-ID"), "page-action-0001");
    assert.match(response.headers.get("Server-Timing"), /^app;dur=41\.5, db;dur=30\.2;desc="7 queries", bff;dur=\d+\.\d$/);
  });
}

test("a malformed incoming request id is replaced, never forwarded", async () => {
  const seen = [];
  const path = `v1/personal/agent-runs/${id}/process`;
  const request = new Request(`https://ui.invalid/api/${path}`, { headers: { "X-Request-ID": "bad id with spaces" } });
  Object.defineProperty(request, "nextUrl", { value: new URL(request.url) });
  const response = await load(seen).GET(request, { params: Promise.resolve({ path: path.split("/") }) });
  const forwarded = seen[0].init.headers["X-Request-ID"];
  assert.match(forwarded, /^[A-Za-z0-9]{8,64}$/);
  assert.equal(response.headers.get("X-Request-ID"), forwarded);
});
