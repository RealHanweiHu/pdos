import type { DefinitionReference, DefinitionSource } from "../../../lib/product-view";
import { sourceLines } from "../../../lib/product-view";

// Must match `Confirmation.decision` in server/pdos_next/domain/builds/test_resources/human.py.
export const resourceDecision = "已核对设备验收、校准及维护，本人与设备在此时段可用";

/** A line picked with SourceLinePicker (id, revision and `line:N;quote_sha256:…`). */
export type PickedLine = { id: string; revision: number; kind: "artifact"; position: string };

export type ResourceDraft = {
  equipmentTag: string;
  start: string | null; // instant with offset, from DateTimeField
  finish: string | null;
  zone: string;
  environment: string;
  conditions: string;
  reason: string;
  agreed: boolean;
  equipment: PickedLine[];
  calibration: PickedLine[];
};

export const blankResourceDraft = (zone: string): ResourceDraft => ({
  equipmentTag: "", start: null, finish: null, zone, environment: "", conditions: "", reason: "", agreed: false, equipment: [], calibration: [],
});

function instant(value: string | null, label: string): Date {
  const parsed = value ? new Date(value) : null;
  if (!parsed || !Number.isFinite(parsed.getTime())) throw new Error(`请填写${label}。`);
  return parsed;
}

function text(value: string, label: string): string {
  const trimmed = value.trim();
  if (!trimmed) throw new Error(`请填写${label}。`);
  return trimmed;
}

/** The confirm endpoint takes a definition-style reference: artifact, version, line and its words. */
export function lineReference(picked: PickedLine[], sources: DefinitionSource[], label: string): DefinitionReference {
  const ref = picked[0];
  if (!ref) throw new Error(`请选择${label}的一行原文。`);
  const line = Number(ref.position.split(";")[0].slice(5));
  const row = sources.find(source => source.id === ref.id && source.revision === ref.revision);
  const quote = row ? sourceLines(row.content)[line - 1] : undefined;
  if (!quote?.trim()) throw new Error(`${label}所选的那一行已读不到，请重新选择。`);
  return { artifact_id: ref.id, expected_revision: ref.revision, line, quote };
}

/** Body for POST .../verification-launch/confirm-resources; throws a readable message when incomplete. */
export function resourceConfirmation(
  request: { request_id: string; revision: number },
  draft: ResourceDraft,
  sources: DefinitionSource[],
  runId: string,
  idempotencyKey: string,
  at: Date,
): Record<string, unknown> {
  const equipmentTag = text(draft.equipmentTag, "设备编号");
  const start = instant(draft.start, "开始时间"), finish = instant(draft.finish, "结束时间");
  if (start.getTime() < at.getTime()) throw new Error("开始时间不能早于现在。");
  if (finish.getTime() <= start.getTime()) throw new Error("结束时间须晚于开始时间。");
  const equipment = lineReference(draft.equipment, sources, "设备验收或台账依据");
  const calibration = lineReference(draft.calibration, sources, "校准证书依据");
  if (!draft.agreed) throw new Error("请勾选本人确认。");
  return {
    request_id: request.request_id,
    expected_request_revision: request.revision,
    run_id: runId,
    window: { start: start.toISOString(), finish: finish.toISOString(), original_timezone: draft.zone || "UTC" },
    equipment_tag: equipmentTag,
    equipment,
    calibration,
    environment: text(draft.environment, "环境"),
    conditions: text(draft.conditions, "测试条件"),
    decision: resourceDecision,
    reason: text(draft.reason, "确认说明"),
    idempotency_key: idempotencyKey,
  };
}
