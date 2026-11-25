import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(process.env.PDOS_WEB_DEPENDENCIES ?? webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");

const modules = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (modules.has(filename)) return modules.get(filename).exports;
  const loaded = new Module(filename);
  modules.set(filename, loaded);
  loaded.require = specifier =>
    specifier === "@phosphor-icons/react"
      ? new Proxy({}, { get: (_, key) => (key === "__esModule" ? false : () => React.createElement("svg")) })
      : specifier.startsWith("@/")
        ? load(path.join(webRoot, "src", specifier.slice(2)))
        : specifier.startsWith(".")
          ? load(path.resolve(path.dirname(filename), specifier))
          : dependency(specifier);
  loaded._compile(
    ts.transpileModule(readFileSync(filename, "utf8"), {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2017,
        jsx: ts.JsxEmit.ReactJSX,
        esModuleInterop: true,
      },
    }).outputText,
    filename,
  );
  return loaded.exports;
}

const {
  normalizeFramework,
  serializeFramework,
  removeStageCascade,
  removeOutcomeCascade,
  removeBlueprintCascade,
  allConditionAttributes,
} = load(path.join(directory, "lib/npi-framework-model.ts"));
const { NpiFrameworkSettings } = load(path.join(directory, "npi-frameworks.tsx"));

test("legacy frameworks omit default fields on serialization while category presets preserve stage_gated and blueprints", () => {
  const legacy = {
    stages: [{ key: "planning", name: "产品策划", node: "规格与计划冻结" }],
    outcomes: [{ key: "spec", name: "规格冻结", stage: "planning", role: "product_manager", redline: true, when_any: [] }],
    metrics: [],
  };
  assert.deepEqual(serializeFramework(normalizeFramework(legacy)), legacy);

  const enriched = normalizeFramework({
    activation_mode: "stage_gated",
    custom_attributes: [{ key: "has_motor", name: "含高速电机", affects_full_path: true }],
    stages: [
      { key: "planning", name: "策划", node: "G1" },
      { key: "evt", name: "EVT", node: "G2" },
    ],
    outcomes: [
      { key: "spec", name: "规格书", stage: "planning", role: "product_manager", redline: false, when_any: [] },
      { key: "motor_nv", name: "电机声学报告", stage: "evt", role: "mechanical", redline: false, when_any: ["has_motor"] },
    ],
    metrics: [{ key: "yield", name: "直通率", stage: "evt", minimum_percent: 96 }],
    freeze_points: [
      { key: "fp_mold", name: "开模图纸冻结", stage: "evt", scope: "结构 3D 分型面与公差锁定", when_any: ["has_motor"] },
    ],
    task_blueprints: [
      { key: "t1", title: "规格评审", stage: "planning", discipline: "npi", role: "product_manager", deliverable: "规格书", outcome_keys: ["spec"], depends_on: [], min_days: 2, max_days: 4, when_any: [] },
      { key: "t2", title: "电机声学摸底", stage: "evt", discipline: "engineering", role: "mechanical", deliverable: "声学报告", outcome_keys: ["motor_nv"], depends_on: ["t1"], min_days: 3, max_days: 6, when_any: ["has_motor"] },
    ],
  });
  const attrs = allConditionAttributes(undefined, enriched.custom_attributes);
  assert.ok(attrs.some(a => a.key === "has_motor" && a.custom));
  assert.equal(serializeFramework(enriched).freeze_points.length, 1);

  const withoutOutcome = removeOutcomeCascade(enriched, "motor_nv");
  assert.deepEqual(withoutOutcome.task_blueprints[1].outcome_keys, []);

  const withoutPred = removeBlueprintCascade(enriched, "t1");
  assert.deepEqual(withoutPred.task_blueprints[0].depends_on, []);

  const withoutEvt = removeStageCascade(enriched, "evt");
  assert.equal(withoutEvt.stages.length, 1);
  assert.equal(withoutEvt.outcomes.length, 1);
  assert.equal(withoutEvt.freeze_points.length, 0);
  assert.equal(withoutEvt.task_blueprints.length, 1);
});

test("NpiFrameworkSettings initial SSR renders category deterministic NPI flow header cleanly", () => {
  const html = renderToStaticMarkup(
    React.createElement(NpiFrameworkSettings, {
      api: () => new Promise(() => {}),
      categoryId: "cat-1",
      principalId: "user-1",
    }),
  );
  assert.match(html, /品类 NPI 确定性流程与框架/);
  assert.match(html, /正在读取框架版本/);
});
