// D849: see display-hygiene.ts for the rules. A file's count may only go down; a new file starts
// at zero. When you clear hits, lower or delete its entry in display-hygiene-baseline.json.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { RULES, scan } from "./display-hygiene";
import {
  AUDIENCE,
  BUILD_ROUND,
  CONFIRM_SAVE,
  DRAFT_NOUN,
  EVIDENCE_NATURE,
  PRICE_TYPE,
  RELEASE_DECISION,
  RELEASE_TERMS,
  RUN_STATUS,
  SOURCE_STATUS,
  SPEC_AVAILABILITY,
  SPEC_FIELD,
  SPEC_STATUS,
  VARIANT_KIND,
  VARIANT_NOUN,
  sourceStatusText,
} from "./display-terms";

test("页面正文不再新增原始 JSON、编码兜底、记录版本号和编号", () => {
  const baseline = JSON.parse(readFileSync(new URL("./display-hygiene-baseline.json", import.meta.url), "utf8")) as Record<string, Record<string, number>>;
  const found = scan(), grown: string[] = [];
  for (const [rule, files] of Object.entries(found)) {
    for (const [file, count] of Object.entries(files)) {
      const allowed = baseline[rule]?.[file] ?? 0;
      if (count > allowed) grown.push(`${rule}: ${file} has ${count}, allowed ${allowed}`);
    }
  }
  assert.deepEqual(grown, []);
});

test("扫描规则认得出各类直出写法，也不误伤属性和接口路径", () => {
  const hits = (rule: string, text: string) => text.match(RULES[rule])?.length ?? 0;
  assert.equal(hits("json-in-text", "<pre>{JSON.stringify(plan, null, 2)}</pre>"), 1);
  assert.equal(hits("json-in-text", "<Panel key={JSON.stringify([a, b])}/>"), 0);
  assert.equal(hits("pretty-json", "setDraft(JSON.stringify(value, null, 2))"), 1);
  assert.equal(hits("raw-fallback", "{labels[item.status] ?? item.status}"), 1);
  assert.equal(hits("raw-fallback", "{labels[item.status] ?? \"其他\"}"), 0);
  assert.equal(hits("record-revision", "<h3>发布包 v{detail.revision}</h3>"), 1);
  assert.equal(hits("record-revision", "第 {detail.revision} 版"), 0);
  assert.equal(hits("id-in-text", "<p>{receipt.id}</p>"), 1);
  assert.equal(hits("id-in-text", "<p>{set.cases_sha256.slice(0, 12)}</p>"), 1);
  assert.equal(hits("id-in-text", "<option value={item.id}>"), 0);
  assert.equal(hits("id-in-text", "api(`v1/products/${product.id}`)"), 0);
});

test("P270: 资料状态统一为三态文案", () => {
  assert.equal(sourceStatusText("current"), "有效");
  assert.equal(sourceStatusText("needs_recheck"), "资料已更新");
  assert.equal(sourceStatusText("stale"), "资料已更新");
  assert.equal(sourceStatusText("withdrawn"), "已失效");
  assert.equal(sourceStatusText("unknown_code"), "已失效");
});

test("P274: display-terms.ts 与跨端单一真相词表 contracts/terms.json 保持 1:1 一致", () => {
  const ssot = JSON.parse(readFileSync(new URL("../../../contracts/terms.json", import.meta.url), "utf8")) as {
    nouns: Record<string, string>;
    tables: Record<string, Record<string, string>>;
  };
  assert.equal(DRAFT_NOUN, ssot.nouns.draft);
  assert.equal(CONFIRM_SAVE, ssot.nouns.confirm_save);
  assert.equal(VARIANT_NOUN, ssot.nouns.variant);
  assert.equal(BUILD_ROUND, ssot.nouns.build_round);
  assert.deepEqual(AUDIENCE, ssot.tables.audience);
  assert.deepEqual(RUN_STATUS, ssot.tables.run_status);
  assert.deepEqual(SPEC_FIELD, ssot.tables.spec_field);
  assert.deepEqual(SPEC_STATUS, ssot.tables.spec_status);
  assert.deepEqual(SPEC_AVAILABILITY, ssot.tables.spec_availability);
  assert.deepEqual(EVIDENCE_NATURE, ssot.tables.evidence_nature);
  assert.deepEqual(PRICE_TYPE, ssot.tables.price_type);
  assert.deepEqual(VARIANT_KIND, ssot.tables.variant_kind);
  assert.deepEqual(RELEASE_TERMS, ssot.tables.release_terms);
  assert.deepEqual(RELEASE_DECISION, ssot.tables.release_decision);
  assert.deepEqual(SOURCE_STATUS, ssot.tables.source_status);
});
