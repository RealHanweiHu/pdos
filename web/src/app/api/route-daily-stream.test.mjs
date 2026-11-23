import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { runInNewContext } from "node:vm";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const source = readFileSync(new URL("./[...path]/route.ts", import.meta.url), "utf8");
const code = ts.transpileModule(source, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
} }).outputText;
const id = "aaaa0000-0000-4000-8000-000000000001";
for (const scope of ["personal", `categories/${id}`]) {
  test(`authenticated ${scope} stream forwards a frame while upstream remains open`, async () => {
    const path = `v1/${scope}/agent-runs/${id}/stream`;
    const request = new Request(`https://ui.invalid/api/${path}`, { headers: {
      "Last-Event-ID": "4", Authorization: "Bearer wrong-client-identity",
    } });
    Object.defineProperty(request, "nextUrl", { value: new URL(request.url) });
    let controller;
    const body = new ReadableStream({ start(sink) { controller = sink; } });
    const loaded = { exports: {} };
    runInNewContext(code, {
      module: loaded, exports: loaded.exports, Response,
      process: { env: { PDOS_NEXT_API_URL: "https://api.invalid" } },
      require: name => name === "next/headers"
        ? { cookies: async () => ({ get: key => key === "pdos-next-session" && { value: "session" } }) }
        : {},
      fetch: async (url, init) => {
        assert.equal(url, `https://api.invalid/${path}?after=4`);
        assert.equal(init.headers.Authorization, "Bearer session");
        assert.equal(init.signal, request.signal);
        return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
      },
    });
    const response = await loaded.exports.GET(request, { params: Promise.resolve({ path: path.split("/") }) });
    assert.equal(response.headers.get("X-Accel-Buffering"), "no");
    const reader = response.body.getReader();
    controller.enqueue(new TextEncoder().encode("id: 5\nevent: process\ndata: 一\n\n"));
    assert.match(new TextDecoder().decode((await reader.read()).value), /data: 一/);
    controller.close();
    assert.equal((await reader.read()).done, true);
  });
}
