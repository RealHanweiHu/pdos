import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url)), webRoot = path.resolve(directory, "../../../..");
const dependency = createRequire(path.join(webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
const cache = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename); cache.set(filename, loaded);
  loaded.require = specifier => specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => null })
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText, filename);
  return loaded.exports;
}
const charts = load(path.join(directory, "material-charts.tsx"));
const parameters = [{ parameter_id: "noise", version: 1, key: "noise", name: "运行噪声", unit: "dB(A)", value_type: "number", standard_condition: null }];
const competitor = (id, model, metrics, prices = []) => ({ id, kind: "competitor", content: { model, metrics, prices } });
const items = [
  competitor("a", "甲", [{ parameter_id: "noise", value: 0, nature: "measured" }, { parameter_id: "noise", value: "32", unit: "dB", nature: "claimed" }], [{ amount: "199", currency: "CNY", price_type: "retail" }, { amount: "29", currency: "USD", price_type: "promo" }]),
  competitor("b", "乙", [{ parameter_id: "noise", value: null, nature: "unknown" }, { parameter_id: "noise", lower: "30", upper: null, nature: "inferred" }], [{ amount: null, currency: "CNY" }]),
];

test("a recorded 0 is drawn, unknown values are counted not plotted, and units never share an axis", () => {
  const series = charts.competitorSeries(items, parameters);
  const base = series.find(entry => entry.unit === "dB(A)"), other = series.find(entry => entry.unit === "dB");
  assert.equal(base.points.length, 2); assert.equal(base.skipped, 1); assert.equal(base.competitors, 2);
  assert.ok(base.points.some(point => point.value === 0)); assert.ok(base.points.some(point => point.lower === 30 && point.upper === undefined));
  assert.equal(other.points.length, 1); assert.equal(other.points[0].value, 32);
});

test("prices split by currency and an unknown amount stays out of the plot", () => {
  const prices = charts.priceSeries(items);
  assert.deepEqual(prices.map(entry => entry.unit).sort(), ["CNY", "USD"]);
  const cny = prices.find(entry => entry.unit === "CNY"); assert.equal(cny.points.length, 1); assert.equal(cny.skipped, 1);
});

test("coverage counts competitors, and the chart names what it left out", () => {
  assert.equal(charts.competitorCoverage(items).get("noise"), 2);
  const html = renderToStaticMarkup(React.createElement(charts.CompetitorCharts, { items, parameters }));
  assert.match(html, /运行噪声/); assert.match(html, /另有 1 条未知或非数值，未画出/); assert.match(html, /实测/); assert.match(html, /推断/);
});

test("our 型号 targets join the matching axis only when they are known numbers in the same unit", () => {
  const spec = (parameter_id, extra) => ({ key: parameter_id, parameter: "p", parameter_id, availability: "known", value_type: "number", value: null, lower: null, upper: null, text: null, unit: "dB(A)", ...extra });
  const definition = (specs, revision = 2) => ({ id: "d" + revision, category_id: "c", product_id: "p", variant_id: null, revision, status: "draft", specs });
  const series = charts.competitorSeries(items, parameters);
  const [base] = charts.withTargets(series.filter(entry => entry.unit === "dB(A)"), [
    { product: { id: "p1", name: "A2" }, definition: definition([spec("noise", { value: "40" })]) },
    { product: { id: "p2", name: "A3" }, definition: definition([spec("noise", { unit: "dB" , value: "41" })]) },
    { product: { id: "p3", name: "A4" }, definition: definition([spec("noise", { availability: "unknown" })]) },
  ]);
  const target = base.points.filter(point => point.mark === "target");
  assert.equal(target.length, 1); assert.equal(target[0].value, 40); assert.equal(target[0].label, "A2");
  assert.ok(base.targetNotes.some(note => note.includes("A3") && note.includes("单位"))); assert.ok(base.targetNotes.some(note => note.includes("A4") && note.includes("未知")));
  assert.ok(base.legend.some(entry => entry.mark === "target"));
});
