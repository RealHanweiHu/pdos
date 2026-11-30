import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url)), dep = createRequire(path.resolve(dir, "../../package.json")), ts = dep("typescript");
const mod = new Module(path.join(dir, "goal-title.ts"));
mod._compile(ts.transpileModule(readFileSync(mod.id, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, mod.id);
const { goalTitle } = mod.exports;

test("P6: a conversation is named by the first sentence of the ask, not the whole prompt", () => {
  assert.equal(goalTitle("我还有什么事没处理？哪些项目有风险？", "新对话"), "我还有什么事没处理？");
  assert.equal(goalTitle("帮我看一下 A3 的成本。另外把上周的问题也列出来，按负责人分组，最后给一个建议", "新对话"), "帮我看一下 A3 的成本");
  // A long sentence is cut to one line.
  const long = goalTitle("请把这个季度所有在办项目的延期原因按品类和负责人整理成一张表并标出需要我决定的事项", "新对话");
  assert.equal([...long].length, 31); assert.ok(long.endsWith("…"));
  // Prefilled prompts carry ids for 小Pai; a title does not show them.
  assert.equal(goalTitle("请围绕当前任务「结构 3D 设计」（task_id=00000000-0000-4000-8000-000000000001, revision=2，目标：完成结构）协助拆解具体执行检查项、核对已登记原件证据并准备交付初稿。", "新对话"), "请围绕当前任务「结构 3D 设计」协助拆解具体执行检查项、核…");
  assert.equal(goalTitle("看看这个\n第二行不进标题", "新对话"), "看看这个");
});

test("guided entries keep their entry line with a brief of what was typed; an empty goal falls back", () => {
  assert.equal(goalTitle("创建品类\n便携充气泵，面向车载和户外露营两个场景的中高端产品线，先做国内市场", "新对话"), "创建品类 · 便携充气泵，面向车载和户外露营两个场景的中高端产…");
  assert.equal(goalTitle("创建品类", "新对话"), "创建品类");
  assert.equal(goalTitle("", "新对话"), "新对话");
  assert.equal(goalTitle("  \n ", "小Pai 运行"), "小Pai 运行");
});
