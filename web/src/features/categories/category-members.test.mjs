import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url)), webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
const filename = path.join(directory, "category-members.tsx");
const loaded = new Module(filename);
loaded.require = specifier => specifier === "react" ? React
  : specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => null })
  : specifier.endsWith(".css") ? new Proxy({}, { get: (_, key) => String(key) })
  : specifier === "@/components/ui/button" ? { Button: () => null }
  : {};
loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 } }).outputText, filename);
const { impactLines, decisionText } = loaded.exports;

test("D674: removal names the shared files that stop being citable and how to recover", () => {
  const lines = impactLines("工程师", { principal_id: "x", shared_originals: ["a.txt", "b.txt", "c.txt", "d.txt"], projects: ["A3"], open_tasks: 2 });
  assert.equal(lines.length, 3);
  assert.match(lines[0], /4 份共享资料（a\.txt、b\.txt、c\.txt 等）/);
  assert.match(lines[0], /重新加入也不会自动恢复/);
  assert.match(lines[0], /重新请求扫描/);
  assert.match(lines[1], /看不到这些项目：A3/);
  assert.match(lines[2], /2 项分派给 工程师/);
});

test("D674: nothing affected is said plainly", () => {
  assert.deepEqual(impactLines("评审人", { principal_id: "x", shared_originals: [], projects: [], open_tasks: 0 }), ["没有受影响的共享资料、项目或进行中的任务。"]);
});

test("removal wording does not assume a pronoun", () => {
  const text = decisionText({ kind: "revoke", member: { id: "x", name: "工程师", owner: false, can_write: true, product_manager: false, expires_at: null } });
  assert.doesNotMatch(text, /[他她]/);
});

test("D673: switching the write flag warns about scans and, for read-only, open tasks", () => {
  const impact = { principal_id: "x", shared_originals: ["a.txt"], projects: ["A3"], open_tasks: 1 };
  const read = impactLines("工程师", impact, "read");
  assert.equal(read.length, 2);
  assert.match(read[0], /1 份共享资料（a\.txt）会对所有人暂时不能引用；/);
  assert.doesNotMatch(read[0], /重新加入/);
  assert.match(read[1], /改为只读后无法继续办理/);
  const write = impactLines("工程师", impact, "write");
  assert.equal(write.length, 1);
  assert.deepEqual(impactLines("工程师", { ...impact, shared_originals: [] }, "write"), ["没有受影响的共享资料或进行中的任务。"]);
  assert.match(decisionText({ kind: "access", member: { id: "x", name: "工程师", owner: false, can_write: true, product_manager: false, expires_at: null }, canWrite: false }), /改为只读/);
});
