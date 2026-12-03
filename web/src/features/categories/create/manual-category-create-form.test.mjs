import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { runInNewContext } from "node:vm";

const require = createRequire(import.meta.url);
const ts = require("typescript");

function loadSuggestKey() {
  const source = readFileSync(new URL("./manual-category-create-form.tsx", import.meta.url), "utf8");
  const compiled = { exports: {} };
  const stubs = {
    react: { useEffect() {}, useRef() { return { current: null }; }, useState(v) { return [v, () => {}]; } },
    "@/components/ui/button": { Button: () => null },
    "@/lib/format-time": { formatMoment: v => String(v) },
    "./contracts": { personalApi: async () => ({}) },
  };
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  runInNewContext(output, {
    module: compiled,
    exports: compiled.exports,
    require: name => (name in stubs ? stubs[name] : { jsx: () => null, jsxs: () => null, Fragment: Symbol("F") }),
  });
  return compiled.exports;
}

const { suggestCategoryKey } = loadSuggestKey();
const keyPattern = /^[a-z0-9]+(-[a-z0-9]+)*$/;

test("suggestCategoryKey normalizes ASCII names and generates stable valid slug for CJK-only names", () => {
  assert.equal(suggestCategoryKey("Portable Tire Inflator"), "portable-tire-inflator");
  assert.equal(suggestCategoryKey("  SUP Pump 2027! "), "sup-pump-2027");
  assert.equal(suggestCategoryKey("   "), "");
  const zhKey = suggestCategoryKey("便携车载充气泵");
  assert.match(zhKey, keyPattern);
  assert.ok(zhKey.startsWith("cat-"));
  assert.equal(zhKey, suggestCategoryKey("便携车载充气泵"));
  assert.notEqual(zhKey, suggestCategoryKey("电动滑板车充气泵"));
});
