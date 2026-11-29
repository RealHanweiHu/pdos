import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const ts = createRequire(path.join(webRoot, "package.json"))("typescript");
if (!globalThis.crypto) globalThis.crypto = webcrypto;
const filename = path.join(webRoot, "src/lib/market-import.ts");
const compiled = ts.transpileModule(readFileSync(filename, "utf8"), {
  fileName: filename,
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
}).outputText;

const mod = new Module(filename);
mod._compile(compiled, filename);
const {
  isMarketTableFilename,
  partitionMarketSources,
  orderedHeaders,
  buildMarketImportRequest,
  isValidMarketPreview,
  buildMarketDraftCommand,
  draftTitle,
  parameterUnitFor,
} = mod.exports;

const catId = "11111111-1111-4111-8111-111111111111";
const artId = "22222222-2222-4222-8222-222222222222";
const paramId = "33333333-3333-4333-8333-333333333333";

test("isMarketTableFilename accepts only CSV and XLSX case-insensitively", () => {
  assert.equal(isMarketTableFilename("competitors.csv"), true);
  assert.equal(isMarketTableFilename("Amazon_Reviews.XLSX"), true);
  assert.equal(isMarketTableFilename("spec.pdf"), false);
  assert.equal(isMarketTableFilename("notes.txt"), false);
});

test("partitionMarketSources separates ready parsed category spreadsheets from pending and ignores product/non-table files", () => {
  const sources = [
    {
      artifact_id: artId, artifact_revision: 2, title: "竞品清册", product_id: null, status: "active",
      original: { id: "o1", revision: 1, filename: "competitors.xlsx", parse_status: "parsed", parse_code: null, scan_status: "clean" },
      availability: { available: true, code: null },
    },
    {
      artifact_id: "22222222-2222-4222-8222-222222222223", artifact_revision: 1, title: "待扫描评论", product_id: null, status: "active",
      original: { id: "o2", revision: 1, filename: "reviews.csv", parse_status: "uploaded", parse_code: null, scan_status: "not_scanned" },
      availability: { available: false, code: "ORIGINAL_SECURITY_BLOCKED" },
    },
    {
      artifact_id: "22222222-2222-4222-8222-222222222224", artifact_revision: 1, title: "型号 BOM", product_id: paramId, status: "active",
      original: { id: "o3", revision: 1, filename: "bom.xlsx", parse_status: "parsed", parse_code: null, scan_status: "clean" },
      availability: { available: true, code: null },
    },
    {
      artifact_id: "22222222-2222-4222-8222-222222222225", artifact_revision: 1, title: "规格书 PDF", product_id: null, status: "active",
      original: { id: "o4", revision: 1, filename: "spec.pdf", parse_status: "parsed", parse_code: null, scan_status: "clean" },
      availability: { available: true, code: null },
    },
  ];
  const { ready, pending } = partitionMarketSources(sources);
  assert.equal(ready.length, 1);
  assert.equal(ready[0].artifact_id, artId);
  assert.equal(pending.length, 1);
  assert.equal(pending[0].original.filename, "reviews.csv");
});

test("buildMarketImportRequest cleans empty fields, uppercases currency, drops parameter columns in voice mode, and clamps max_rows", () => {
  const compReq = buildMarketImportRequest({
    artifactId: artId,
    artifactRevision: 3,
    mode: "competitor",
    sheet: "  Sheet1 ",
    headerRow: 2,
    columnOverrides: { brand: " 品牌 ", model: "" },
    parameterColumns: [
      { column_name: " 最大气压 ", parameter_id: paramId, unit: " psi ", condition_note: " ", nature: "claimed" },
      { column_name: "", parameter_id: paramId, unit: null, condition_note: null, nature: "claimed" },
    ],
    defaultRegion: " US ",
    defaultChannel: " Amazon ",
    defaultCurrency: " usd ",
    defaultObservedOn: " 2026-11-20 ",
    maxRows: 250,
  });
  assert.deepEqual(compReq, {
    artifact_id: artId,
    expected_revision: 3,
    mode: "competitor",
    sheet: "Sheet1",
    header_row: 2,
    column_overrides: { brand: "品牌" },
    parameter_columns: [
      { column_name: "最大气压", parameter_id: paramId, unit: "psi", condition_note: null, nature: "claimed" },
    ],
    default_region: "US",
    default_channel: "Amazon",
    default_currency: "USD",
    default_observed_on: "2026-11-20",
    max_rows: 250,
  });

  const voiceReq = buildMarketImportRequest({
    artifactId: artId,
    artifactRevision: 1,
    mode: "voice",
    parameterColumns: [{ column_name: "X", parameter_id: paramId, unit: "psi", condition_note: null, nature: "claimed" }],
    maxRows: 9999,
  });
  assert.deepEqual(voiceReq.parameter_columns, []);
  assert.equal(voiceReq.max_rows, 100);
});

test("isValidMarketPreview validates response shape and orderedHeaders sorts numerically", () => {
  assert.equal(isValidMarketPreview(null), false);
  assert.equal(isValidMarketPreview({ converter: "market-import.v1", mode: "other" }), false);
  assert.equal(
    isValidMarketPreview({
      converter: "market-import.v1",
      mode: "competitor",
      artifact_id: artId,
      artifact_revision: 1,
      sheet: null,
      header_row: 1,
      headers: { "10": "Notes", "2": "Model", "1": "Brand" },
      mapping: { brand: "Brand", model: "Model" },
      rows: [],
      drafts: [],
      issues: [],
      summary: { total_rows: 0, imported_rows: 0, skipped_rows: 0, truncated: false },
    }),
    true,
  );
  assert.deepEqual(
    orderedHeaders({ "10": "Notes", "2": "Model", "1": "Brand" }),
    [{ column: "1", title: "Brand" }, { column: "2", title: "Model" }, { column: "10", title: "Notes" }],
  );
});

test("buildMarketDraftCommand creates category.knowledge.add command with supersedes=null and fresh keys", () => {
  const draft = {
    kind: "competitor",
    content: { brand: "Xiaomi", model: "MJCQB06QW", metrics: [], features: [], prices: [] },
    regions: ["US"],
    source_refs: [{ type: "artifact", id: artId, version: 2, line: 2, quote: "MJCQB06QW" }],
  };
  const cmd1 = buildMarketDraftCommand(catId, 5, draft);
  const cmd2 = buildMarketDraftCommand(catId, 5, draft);
  assert.equal(cmd1.operation, "category.knowledge.add");
  assert.equal(cmd1.category_id, catId);
  assert.equal(cmd1.product_id, null);
  assert.equal(cmd1.expected_revision, 5);
  assert.deepEqual(cmd1.source_read_set, []);
  assert.equal(cmd1.payload.supersedes, null);
  assert.equal(cmd1.payload.kind, "competitor");
  assert.notEqual(cmd1.command_id, cmd2.command_id);
  assert.notEqual(cmd1.idempotency_key, cmd2.idempotency_key);
  assert.equal(draftTitle(draft), "Xiaomi MJCQB06QW");
  assert.equal(
    draftTitle({ kind: "voice", content: { label: "噪音偏大", source_platform: "京东" }, regions: [], source_refs: [] }),
    "噪音偏大 · 京东",
  );
  assert.equal(parameterUnitFor([{ parameter_id: paramId, version: 1, key: "p", name: "气压", unit: "psi", value_type: "number" }], paramId), "psi");
});
