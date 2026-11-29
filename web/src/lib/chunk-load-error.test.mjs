import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";

const ts = createRequire(import.meta.url)("typescript");
const source = ts.transpileModule(readFileSync(new URL("./chunk-load-error.ts", import.meta.url), "utf8"), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 } }).outputText;
const { isChunkLoadError } = await import(`data:text/javascript,${encodeURIComponent(source)}`);

test("recognizes script and stylesheet downloads that webpack gave up on", () => {
  const timeout = Object.assign(new Error("Loading chunk 3544 failed.\n(timeout: https://host/_next/static/chunks/3544.js)"), { name: "ChunkLoadError" });
  assert.equal(isChunkLoadError(timeout), true);
  assert.equal(isChunkLoadError(new Error("Loading CSS chunk 812 failed.\n(/_next/static/css/a.css)")), true);
});

test("keeps ordinary rendering and read failures on the in-place retry", () => {
  for (const error of [new TypeError("Cannot read properties of undefined"), new Error("服务暂不可用。"), new Error("Loading chunk list is empty"), null, undefined, "ChunkLoadError"]) assert.equal(isChunkLoadError(error), false);
});
