import test from "node:test";
import assert from "node:assert/strict";
import { resourceConfirmation, resourceDecision, type ResourceDraft } from "./test-resource-confirm";
import type { DefinitionSource } from "../../../lib/product-view";

const doc = "00000000-0000-0000-0000-000000000009";
const sources = [{ id: doc, revision: 2, title: "台账", content: "设备 TB-03 验收合格\n校准证书 C-77 有效至 2027-06", status: "active" }] as unknown as DefinitionSource[];
const line = (n: number) => ({ id: doc, revision: 2, kind: "artifact" as const, position: `line:${n};quote_sha256:${"a".repeat(64)}` });
const at = new Date("2026-12-18T00:00:00Z");
const draft: ResourceDraft = {
  equipmentTag: " TB-03 ", start: "2026-12-19T09:00:00+08:00", finish: "2026-12-19T17:00:00+08:00", zone: "Asia/Shanghai",
  environment: "23℃", conditions: "额定负载", reason: "按排期", agreed: true, equipment: [line(1)], calibration: [line(2)],
};
const request = { request_id: "00000000-0000-0000-0000-000000000001", revision: 3 };

test("builds the confirm-resources body with the fixed decision text and a UTC window", () => {
  const body = resourceConfirmation(request, draft, sources, "run", "key-123456", at);
  assert.equal(body.decision, resourceDecision);
  assert.equal(body.equipment_tag, "TB-03");
  assert.equal(body.expected_request_revision, 3);
  assert.deepEqual(body.window, { start: "2026-12-19T01:00:00.000Z", finish: "2026-12-19T09:00:00.000Z", original_timezone: "Asia/Shanghai" });
  assert.deepEqual(body.calibration, { artifact_id: doc, expected_revision: 2, line: 2, quote: "校准证书 C-77 有效至 2027-06" });
});

test("refuses incomplete or backwards input before anything is sent", () => {
  const cases: [Partial<ResourceDraft>, RegExp][] = [
    [{ equipmentTag: "  " }, /设备编号/],
    [{ start: null }, /开始时间/],
    [{ finish: "2026-12-19T08:00:00+08:00" }, /晚于开始/],
    [{ start: "2026-12-17T09:00:00+08:00" }, /不能早于现在/],
    [{ equipment: [] }, /设备验收/],
    [{ calibration: [line(9)] }, /读不到/],
    [{ agreed: false }, /本人确认/],
    [{ reason: " " }, /确认说明/],
  ];
  for (const [patch, message] of cases) assert.throws(() => resourceConfirmation(request, { ...draft, ...patch }, sources, "run", "key-123456", at), message);
});
