import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// 11-19 preview P0-02/P1-01: a failed reply said "具体原因可在运行记录中查看" and the
// record held only an id and a timestamp. The reply now carries the server's cause.
const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
const cache = new Map();
function load(filename) {
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename); cache.set(filename, loaded);
  loaded.require = specifier => specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : specifier.endsWith(".module.css") ? { __esModule: true, default: new Proxy({}, { get: (_target, key) => String(key) }) }
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { fileName: filename, compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText, filename);
  return loaded.exports;
}
const { PaiResponse } = load(path.join(directory, "pai-conversation.tsx"));
const failure = (overrides = {}) => ({
  category: "SOURCE_UNAVAILABLE", reason: "PERSONAL_BUDGET_MISSING", stage: "model", stage_label: "调用模型",
  cause: "你还没有可用的个人模型预算。", next_step: "请联系租户管理员为你分配模型预算后再试。", retry: false, ...overrides,
});
const render = (run, onRetry) => renderToStaticMarkup(React.createElement(PaiResponse, { run, onRetry }));

test("a failed reply says why, where it stopped and what to do", () => {
  const html = render({ status: "failed", reverted: false, error_code: "SOURCE_UNAVAILABLE", failure: failure() }, () => {});
  assert.match(html, /这次没能完成回复：你还没有可用的个人模型预算。/);
  assert.match(html, /请联系租户管理员为你分配模型预算后再试。/);
  assert.match(html, /停在“调用模型”这一步/);
  assert.doesNotMatch(html, /具体原因可在运行记录中查看/);
  assert.doesNotMatch(html, /再试一次/); // Sending again cannot help without a budget.
});

test("a retry is offered only when sending again can help", () => {
  const run = { status: "failed", reverted: false, error_code: "RATE_LIMITED",
    failure: failure({ reason: "MODEL_PROVIDER_RATE_LIMITED", stage: null, stage_label: null, cause: "模型服务暂时限流。", retry: true }) };
  assert.match(render(run, () => {}), /再试一次/);
  assert.doesNotMatch(render(run), /再试一次/);
});

test("a failed run without a server description keeps the old fallback", () => {
  assert.match(render({ status: "failed", reverted: false, error_code: "INTERNAL_ERROR" }), /这次没能完成回复/);
});
