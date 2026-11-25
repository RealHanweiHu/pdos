import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../../..");
const dependency = createRequire(path.join(process.env.PDOS_WEB_DEPENDENCIES ?? webRoot, "package.json"));
const ts = dependency("typescript");
const cache = new Map();

function load(filename) {
  if (!path.extname(filename)) filename = [".ts", ".tsx"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename); cache.set(filename, loaded);
  loaded.require = specifier => specifier.startsWith("@/")
    ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".")
      ? load(path.resolve(path.dirname(filename), specifier))
      : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), {
    fileName: filename,
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
  }).outputText, filename);
  return loaded.exports;
}

const { prefillSupplyCommitment, prefillResultsSelections, prefillResultsEventsFromSource, prefillHandoffFromSource, extractIsoWithZone } = load(path.join(directory, "smart-prefill.ts"));
const { blankHandoffWork } = load(path.join(webRoot, "src/lib/build-handoff-view.ts"));
const { blankResultsWork } = load(path.join(webRoot, "src/lib/build-results-view.ts"));

test("prefillSupplyCommitment matches material, supplier, quantity, unit and date without fabricating unknowns", () => {
  const materials = [
    { id: "m-shell", name: "前壳铝合金件", unit: "ea" },
    { id: "m-pcba", name: "主控 PCBA", unit: "pcs" },
  ];
  const res = prefillSupplyCommitment(
    "ACME-01：前壳铝合金件 2026-11-28 14:30 前先交 120 件，余量后续补。",
    materials,
    [],
    { referenceNow: new Date("2026-11-20T00:00:00Z") },
  );
  assert.equal(res.draft.materialId, "m-shell");
  assert.equal(res.draft.supplierRef, "ACME-01");
  assert.equal(res.draft.quantity, "120");
  assert.equal(res.draft.unit, "件");
  assert.equal(res.draft.promisedLocal, "2026-11-28T14:30");
  assert.match(res.draft.statement, /预填/);

  // Unknown date and quantity stay empty rather than inventing 0 or today.
  const unknown = prefillSupplyCommitment("供方：华兴五金 说主控 PCBA 交期和数量明天再回复", materials, []);
  assert.equal(unknown.draft.materialId, "m-pcba");
  assert.equal(unknown.draft.supplierRef, "华兴五金");
  assert.equal(unknown.draft.quantity, "");
  assert.equal(unknown.draft.promisedLocal, "");
});

test("prefillResultsSelections maps unique original report lines to sample x item pairs", () => {
  const report = {
    artifact_id: "rep-1", artifact_revision: 1, title: "EVT 温升跌落报告", source_status: "current",
    original_id: "orig-1", original_revision: 1, security_epoch: 1,
    verification: "original_bytes_integrity_checked_format_not_verified", derived_line_not_assumed: true, has_more: false,
    lines: [
      { original_line: 1, fragment: "sample,feature,raw_value,unit" },
      { original_line: 2, fragment: "S-01,温升测试,41.2,C" },
      { original_line: 5, fragment: "S-02,跌落冲击,PASS," },
    ],
  };
  const pairs = [
    { sample_id: "sid-1", item_id: "iid-temp" },
    { sample_id: "sid-2", item_id: "iid-drop" },
  ];
  const names = new Map([
    ["sid-1", "S-01"], ["sid-2", "S-02"],
    ["iid-temp", "温升测试"], ["iid-drop", "跌落冲击"],
  ]);
  const res = prefillResultsSelections(report, pairs, names);
  assert.equal(res.matchedCount, 2);
  assert.deepEqual(res.selections, [
    { line: 2, sample_id: "sid-1", item_id: "iid-temp" },
    { line: 5, sample_id: "sid-2", item_id: "iid-drop" },
  ]);
});

test("prefillResultsEventsFromSource and prefillHandoffFromSource bind exact line citations and timestamps", () => {
  assert.deepEqual(extractIsoWithZone("2026-10-03T10:30:00+08:00 Asia/Shanghai 报告返回"), {
    occurredAt: "2026-10-03T10:30:00+08:00",
    timezone: "Asia/Shanghai",
    inferredZone: false,
  });

  const labSource = {
    id: "art-lab", title: "实验室通知", revision: 2, visibility: "category", status: "active",
    content: "2026-10-03T09:00:00+08:00 Asia/Shanghai 测试完成结束\n2026-10-03T10:30:00+08:00 Asia/Shanghai 最终返回测试报告",
  };
  const ev = prefillResultsEventsFromSource(labSource, blankResultsWork(), "Asia/Shanghai");
  assert.equal(ev.patch.final, true);
  assert.equal(ev.patch.ended?.occurredAt, "2026-10-03T09:00:00+08:00");
  assert.equal(ev.patch.ended?.reference?.line, 1);
  assert.equal(ev.patch.returned?.occurredAt, "2026-10-03T10:30:00+08:00");
  assert.equal(ev.patch.returned?.reference?.line, 2);

  const handoffSource = {
    id: "art-ho", title: "产线交样记录", revision: 1, visibility: "category", status: "active",
    content: "2026-10-02T14:00:00+08:00 Asia/Shanghai 样件 S-01 已就绪并提出交样测试温升",
  };
  const samples = [{ id: "sid-1", revision: 1, build_id: "b1", lot_id: "l1", actual_configuration_id: "ac1", actual_configuration_revision: 1, label: "S-01", cavity: "1#", availability: "ready", observation_nature: "real", source_status: "current", required_source_read_set: [] }];
  const request = { id: "rv1", request_id: "r1", revision: 1, build: { id: "b1", revision: 1 }, title: "EVT 验证", purpose: "EVT 温升核验", items: [{ id: "iid-temp", feature: "温升" }], documents: [], request_snapshot: {}, source_status: "current", is_current: true, required_source_read_set: [], capabilities: { handoff_offer: true }, document_gaps: [], coverage_gaps: [] };
  const ho = prefillHandoffFromSource(handoffSource, blankHandoffWork(), samples, request, { "sid-1": { ready: true } }, [], () => true, "Asia/Shanghai");
  assert.equal(ho.patch.readiness?.sampleId, "sid-1");
  assert.equal(ho.patch.readiness?.state, "ready");
  assert.equal(ho.patch.readiness?.event.reference?.quote, handoffSource.content);
  assert.equal(ho.patch.action, "offer");
  assert.deepEqual(ho.patch.pairs, [{ sample_id: "sid-1", item_id: "iid-temp" }]);
});
