import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../../..");
const dependency = createRequire(path.join(webRoot, "package.json"));
const ts = dependency("typescript");
const React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");

if (!globalThis.crypto) globalThis.crypto = webcrypto;
globalThis.window = new EventTarget();
if (!globalThis.CustomEvent) {
  globalThis.CustomEvent = class CustomEvent extends Event {
    constructor(type, init) { super(type); this.detail = init?.detail; }
  };
}

let hooks = null;
/* eslint-disable react-hooks/rules-of-hooks -- Isolated component state driver for node:test. */
const reactShim = {
  ...React,
  useState(initial) {
    if (!hooks) return React.useState(initial);
    const own = hooks, index = own.index++;
    if (!(index in own.values)) own.values[index] = typeof initial === "function" ? initial() : initial;
    return [own.values[index], next => { own.values[index] = typeof next === "function" ? next(own.values[index]) : next; }];
  },
  useEffect(callback) {
    if (!hooks) return React.useEffect(callback);
    hooks.effects.push(callback);
  },
  useCallback(fn) { return fn; },
  useRef(value) {
    if (!hooks) return React.useRef(value);
    const own = hooks, index = own.index++;
    if (!(index in own.values)) own.values[index] = { current: value };
    return own.values[index];
  },
};
/* eslint-enable react-hooks/rules-of-hooks */

const cache = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename); cache.set(filename, loaded);
  loaded.require = specifier => specifier === "react" ? reactShim
    : specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : specifier === "@/components/ui/detail-sheet" ? {
        DetailSheet: ({ title, children }) => React.createElement("div", { "data-sheet": title }, children),
      }
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier))
    : dependency(specifier);
  loaded._compile(
    ts.transpileModule(readFileSync(filename, "utf8"), {
      fileName: filename,
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
        jsx: filename.endsWith(".tsx") ? ts.JsxEmit.ReactJSX : ts.JsxEmit.None,
        esModuleInterop: true,
      },
    }).outputText,
    filename,
  );
  return loaded.exports;
}

const { MarketImportSheet } = load(path.join(directory, "market-import-sheet.tsx"));

function elements(tree, predicate) {
  if (!tree || typeof tree !== "object") return [];
  if (Array.isArray(tree)) return tree.flatMap(item => elements(item, predicate));
  return [...(predicate(tree) ? [tree] : []), ...elements(tree.props?.children, predicate)];
}
function textOf(node) {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (node && typeof node === "object") return textOf(node.props?.children);
  return "";
}
function driver(props) {
  const state = { index: 0, values: [], effects: [] };
  return {
    render() {
      hooks = state; state.index = 0; state.effects = [];
      try { return MarketImportSheet(props); } finally { hooks = null; }
    },
    mount() { return state.effects.map(effect => effect()); },
  };
}
const tick = () => new Promise(resolve => setImmediate(resolve));

const principalId = "11111111-1111-4111-8111-111111111111";
const categoryId = "22222222-2222-4222-8222-222222222222";
const artifactId = "33333333-3333-4333-8333-333333333333";
const originalId = "44444444-4444-4444-8444-444444444444";
const paramId = "55555555-5555-4555-8555-555555555555";
const lineageId = "66666666-6666-4666-8666-666666666666";
const entryId = "77777777-7777-4777-8777-777777777777";
const receiptId = "88888888-8888-4888-8888-888888888888";

const parameters = [
  { parameter_id: paramId, version: 1, key: "max_pressure", name: "最大气压", unit: "psi", value_type: "number" },
];

function makeApi(calls, { sourceVisibility = "category", mode = "competitor" } = {}) {
  return async (route, body) => {
    calls.push({ route, body });
    if (route === "v1/session") return { principal_id: principalId };
    if (route === "v1/categories") return [{ id: categoryId, revision: 4 }];
    if (route.includes("/agent-input-sources")) {
      return {
        version: "agent-input-sources/v1",
        principal_id: principalId,
        scope: { category_id: categoryId, product_id: null, proposal_id: null },
        as_of: "2026-11-27T00:00:00Z",
        items: [
          {
            artifact_id: artifactId,
            artifact_revision: 2,
            title: "竞品与评论导出表",
            product_id: null,
            status: "active",
            original: { id: originalId, revision: 1, filename: "market.csv", parse_status: "parsed", parse_code: null, scan_status: "clean" },
            availability: { available: true, code: null },
          },
        ],
        next_cursor: null,
      };
    }
    if (route.endsWith("/market-imports/preview")) {
      if (body.mode === "voice" || mode === "voice") {
        return {
          converter: "market-import.v1",
          mode: "voice",
          format: "csv",
          sheets: [],
          source_visibility: sourceVisibility,
          artifact_id: artifactId,
          artifact_revision: 2,
          sheet: null,
          header_row: 1,
          headers: { "1": "标签", "2": "评论内容", "3": "评分", "4": "平台" },
          mapping: { label: "标签", quote: "评论内容", rating: "评分", platform: "平台" },
          rows: [{ row: 2, locator: "line:2", label: "噪音偏大", platform: "京东", rating: "2", date: null, model: null }],
          drafts: [
            {
              kind: "voice",
              content: {
                label: "噪音偏大",
                source_platform: "京东",
                representative_refs: [{ type: "artifact", id: artifactId, version: 2, line: 2, quote: "充气时声音有点吵" }],
              },
              regions: ["CN"],
              source_refs: [{ type: "artifact", id: artifactId, version: 2, line: 2, quote: "充气时声音有点吵" }],
            },
          ],
          issues: [],
          summary: {
            total_rows: 1,
            imported_rows: 1,
            skipped_rows: 0,
            group_count: 1,
            groups: [{ label: "噪音偏大", source_platform: "京东", sample_size: 2, rated_count: 2, avg_rating: "2.50" }],
            truncated: false,
          },
        };
      }
      return {
        converter: "market-import.v1",
        mode: "competitor",
        format: "csv",
        sheets: [],
        source_visibility: sourceVisibility,
        artifact_id: artifactId,
        artifact_revision: 2,
        sheet: null,
        header_row: 1,
        headers: { "1": "品牌", "2": "型号", "3": "价格", "4": "最大气压" },
        mapping: { brand: "品牌", model: "型号", price: "价格" },
        rows: [
          { row: 2, locator: "line:2", brand: "小米", model: "充气宝2", price: "199", currency: "CNY", metrics_count: 1 },
        ],
        drafts: [
          {
            kind: "competitor",
            content: {
              brand: "小米",
              model: "充气宝2",
              metrics: [],
              features: [],
              prices: [{ amount: "199", currency: "CNY", observed_on: "2026-11-20", price_type: "retail", includes_tax: null, includes_shipping: null, channel: "京东", region: "CN", source_ref: { type: "artifact", id: artifactId, version: 2, line: 2, quote: "¥199" } }],
            },
            regions: ["CN"],
            source_refs: [{ type: "artifact", id: artifactId, version: 2, line: 2, quote: "充气宝2" }],
          },
        ],
        issues: [{ code: "missing_identity", row: 3, locator: "line:3", message: "第 3 行缺少品牌或型号，已跳过，不捏造身份。" }],
        summary: { total_rows: 2, imported_rows: 1, skipped_rows: 1, truncated: false },
      };
    }
    if (route.endsWith("/commands/preview")) {
      return {
        command: body,
        expires_at: "2099-01-01T00:00:00Z",
        confirmation_token: null,
        review: { operation: body.operation, effect: "追加共享品类资料；保留既有版本。" },
      };
    }
    if (route.endsWith("/commands")) {
      return {
        id: receiptId,
        category_id: categoryId,
        operation: body.operation,
        subject_type: "category_knowledge",
        subject_id: lineageId,
        subject_revision: 1,
        result: { entry_id: entryId, lineage_id: lineageId, version: 1 },
      };
    }
    throw new Error(`Unexpected route: ${route}`);
  };
}

test("competitor preview, two-step confirmation and save complete end-to-end", async () => {
  const calls = [];
  let imported = 0;
  const comp = driver({
    categoryId,
    categoryName: "便携充气泵",
    initialMode: "competitor",
    parameters,
    api: makeApi(calls),
    onClose() {},
    onImported() { imported++; },
  });
  comp.render();
  comp.mount();
  await tick(); await tick();

  let tree = comp.render();
  let html = renderToStaticMarkup(tree);
  assert.match(html, /竞品与评论导出表/);
  assert.match(html, /market\.csv/);

  // Click preview button
  const previewBtn = elements(tree, e => textOf(e).includes("确定性解析并预览") && typeof e.props?.onClick === "function")[0];
  assert.ok(previewBtn);
  previewBtn.props.onClick();
  await tick(); await tick();

  tree = comp.render();
  html = renderToStaticMarkup(tree);
  assert.match(html, /小米 · 充气宝2/);
  assert.match(html, /199 CNY/);
  assert.match(html, /缺少品牌或型号，已跳过/);

  // Step 1 of T1 confirmation: server preview
  const prepareBtn = elements(tree, e => textOf(e).includes("核对并保存已选 1 条") && typeof e.props?.onClick === "function")[0];
  assert.ok(prepareBtn);
  prepareBtn.props.onClick();
  await tick(); await tick();

  tree = comp.render();
  html = renderToStaticMarkup(tree);
  assert.match(html, /一次确认：写入「便携充气泵」共享资料库/);
  assert.match(html, /追加共享品类资料/);

  // Step 2: commit command
  const commitBtn = elements(tree, e => textOf(e).includes("确认写入 1 条记录") && typeof e.props?.onClick === "function")[0];
  assert.ok(commitBtn);
  commitBtn.props.onClick();
  await tick(); await tick();

  tree = comp.render();
  html = renderToStaticMarkup(tree);
  assert.match(html, /已保存 v1/);
  assert.equal(imported, 1);
  assert.equal(calls.filter(c => c.route.endsWith("/commands/preview")).length, 1);
  assert.equal(calls.filter(c => c.route.endsWith("/commands")).length, 1);
});

test("private original warns clearly and blocks writing into shared category knowledge", async () => {
  const calls = [];
  const comp = driver({
    categoryId,
    categoryName: "便携充气泵",
    initialMode: "voice",
    parameters,
    api: makeApi(calls, { sourceVisibility: "private", mode: "voice" }),
    onClose() {},
    onImported() {},
  });
  comp.render();
  comp.mount();
  await tick(); await tick();

  let tree = comp.render();
  const previewBtn = elements(tree, e => textOf(e).includes("确定性解析并预览") && typeof e.props?.onClick === "function")[0];
  previewBtn.props.onClick();
  await tick(); await tick();

  tree = comp.render();
  const html = renderToStaticMarkup(tree);
  assert.match(html, /噪音偏大/);
  assert.match(html, /均分 2\.50/);
  assert.match(html, /仅自己.*仅可用于预览/);
  const prepareBtn = elements(tree, e => textOf(e).includes("核对并保存已选 1 条") && typeof e.props?.onClick === "function")[0];
  assert.equal(prepareBtn.props.disabled, true);
});
