import assert from "node:assert/strict";
import test from "node:test";
import { adoptRecommendedTemplates, templateNotice } from "./default-process-template";

const preset = (key: string) => ({ key, name: key === "portable_inflator" ? "便携充气泵 / 开模件流程" : "带电 / 智能家电标准流程", description: "", framework: { stages: [], outcomes: [], metrics: [] } });

test("P254: an administrator's new category gets the recommended template for both project types", async () => {
  const calls: { path: string; body?: Record<string, unknown> }[] = [];
  let revision = 0;
  const api = async <T,>(path: string, body?: unknown): Promise<T> => {
    calls.push({ path, body: body as Record<string, unknown> | undefined });
    if (path.endsWith("/settings")) return { category_revision: 3, can_manage: true, items: [], presets: [preset("smart_appliance"), preset("portable_inflator")], recommended: { key: "portable_inflator", name: "便携充气泵 / 开模件流程", reason: "品类名称提到“充气泵”" } } as T;
    revision += 1;
    return { id: `r${revision}`, subject_id: `f${revision}`, subject_revision: 1 } as T;
  };
  const outcome = await adoptRecommendedTemplates(api, "cat");
  assert.deepEqual(outcome.published.map(item => [item.kind, item.name]), [["new_product", "便携充气泵 / 开模件流程"], ["derivative", "便携充气泵 / 开模件流程"]]);
  const commands = calls.filter(call => call.body).map(call => [call.path, call.body!.operation]);
  assert.deepEqual(commands, [
    ["v1/categories/cat/commands", "work.framework.draft"], ["v1/categories/cat/commands", "work.framework.publish"],
    ["v1/categories/cat/commands", "work.framework.draft"], ["v1/categories/cat/commands", "work.framework.publish"],
  ]);
  const publish = calls.find(call => call.body?.operation === "work.framework.publish")!.body!;
  assert.deepEqual((publish.payload as Record<string, unknown>).framework_id, "f1");
  assert.match(templateNotice(outcome), /便携充气泵/);
});

test("P254: a category that already has a version, or a non-administrator, publishes nothing", async () => {
  const existing = async <T,>(path: string, body?: unknown): Promise<T> => {
    assert.equal(body, undefined, "nothing is written");
    return { category_revision: 1, can_manage: true, items: [{}], presets: [preset("smart_appliance")] } as T;
  };
  assert.deepEqual((await adoptRecommendedTemplates(existing, "cat")).published, []);
  const member = async <T,>(_path: string, body?: unknown): Promise<T> => {
    assert.equal(body, undefined, "nothing is written");
    return { category_revision: 1, can_manage: false, items: [], presets: [preset("smart_appliance")] } as T;
  };
  const outcome = await adoptRecommendedTemplates(member, "cat");
  assert.equal(outcome.notManager, true);
  assert.match(templateNotice(outcome), /租户管理员/);
});
