import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url)), web = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(web, "package.json")), ts = dependency("typescript"), React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
function load(relative, require = dependency) {
  const filename = path.join(web, "src", relative), loaded = new Module(filename); loaded.require = require;
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX } }).outputText, filename);
  return loaded.exports;
}
const values = load("features/xiaopai/lib/work-products.ts");
const { WorkProductActions } = load("features/xiaopai/work-product-actions.tsx", name => name === "@/features/xiaopai/lib/work-products" ? values : name === "@/components/ui/button" ? { Button: "button" } : name === "@phosphor-icons/react" ? { FileText: "svg", Table: "svg" } : dependency(name));
const run = { run_id: "run", status: "completed", result: { summary: "已整理以下结果，仍有条件待核对。" } };
const task = { version: 1, format: "cases", title: "案例表", columns: [{ key: "measures", label: "措施" }], rows: [{ cells: { measures: { status: "recorded", text: "更换密封圈" } } }], verified: true, unknown_count: 0 };
const comparison = { version: 1, format: "comparison", rows: [], complete: true, stats: { changes: 0 }, unmatched: [] };
const structured = assistant => ({ ...run, result: { ...run.result, result: { assistant } } });
const render = props => renderToStaticMarkup(React.createElement(WorkProductActions, { run, items: [], busy: false, onOpen() {}, ...props }));
const children = tree => !tree || typeof tree !== "object" ? [] : Array.isArray(tree) ? tree.flatMap(children) : [tree, ...children(tree.props?.children)];
const text = tree => typeof tree === "string" ? tree : Array.isArray(tree) ? tree.map(text).join("") : tree && typeof tree === "object" ? text(tree.props?.children) : "";

test("plain answers and unsaved tables have no output buttons", () => {
  assert.equal(render({ run }), "");
  for (const assistant of [{ task_result: task }, { comparison }]) assert.equal(render({ run: structured(assistant) }), "");
});

test("only existing results from this turn open, using the latest saved revision", () => {
  const document = { id: "doc", run_id: run.run_id, kind: "document", title: "规格草案", revision: 2 };
  const table = { id: "table", run_id: run.run_id, kind: "table", title: "比较表", revision: 1 };
  const items = [{ ...document, title: "旧版", revision: 1 }, document, table, { ...table, run_id: "another", title: "其他回答" }];
  const opened = [];
  const tree = WorkProductActions({ run, items, busy: false, onOpen: value => opened.push(value) });
  const buttons = children(tree).filter(node => node.type === "button");
  assert.deepEqual(buttons.map(node => text(node)), ["规格草案", "比较表"]);
  assert.deepEqual(opened, []);
  buttons.forEach(node => node.props.onClick());
  assert.deepEqual(opened, [document, table]);
  assert.equal(render({ run: { ...run, reverted: true }, items }), "");
  assert.match(render({ run, items, busy: true }), /disabled/);
});
