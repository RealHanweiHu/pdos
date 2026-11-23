// P149 progress intake: the person's pasted text becomes a project source, 小Pai routes each fact
// to a registered command, and every routed fact waits here for the person's own confirmation.
import type { DomainCandidate, DomainCommand } from "./domain-candidate";
import type { RequestedSkill, RunStartIntent } from "./run-start-intent";

export const INTAKE_SKILL = "progress_intake";
export const INTAKE_KIND = "progress_intake";
// External waits and supply commitments are recorded by a person directly (no preview step);
// the rest are confirmed after the owner's preview.
export const DIRECT_OPERATIONS = ["work.external_wait.record", "supply.commitment.record"] as const;
export const PREVIEW_OPERATIONS = ["work.task.start", "work.task.submit", "build.sample.readiness.record", "scope_note.observation.record"] as const;
export const INTAKE_OPERATIONS: readonly string[] = [...DIRECT_OPERATIONS, ...PREVIEW_OPERATIONS];
export const intakeLabels: Record<string, string> = {
  "work.external_wait.record": "外部等待",
  "supply.commitment.record": "供方承诺",
  "work.task.start": "任务开工",
  "work.task.submit": "任务提交",
  "build.sample.readiness.record": "样件就绪",
  "scope_note.observation.record": "项目观察（未核实）",
};
export const assertionLabels: Record<string, string> = { claimed: "声称", actual: "实到", planned: "计划", unknown: "看不出" };
export const MAX_INTAKE_TEXT = 20000;

export type IntakeFact = { artifact_id: string; revision: number; locator: string; quote: string; kind?: string | null; assertion?: string | null; statement?: string | null };
/** The server adds kind "progress_intake" and the routed facts to an ordinary feed row. */
export const intakeKind = (item: DomainCandidate) => (item.kind as string | undefined) === INTAKE_KIND;
type Skill = { skill_key: string; skill_version?: string; skill_digest?: string; enabled: boolean; available: boolean };

const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
const sealed = /^line:[1-9][0-9]*;quote_sha256:[a-f0-9]{64}$/;
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);

export function directIntake(operation: string) { return (DIRECT_OPERATIONS as readonly string[]).includes(operation); }

/** The enabled, current progress_intake version, or null with the reason to show. */
export function intakeSkill(items: Skill[]): { skill: RequestedSkill | null; reason: string } {
  const row = items.find(item => item.skill_key === INTAKE_SKILL);
  if (!row || !row.available) return { skill: null, reason: "进展整理技能当前不可用。" };
  if (!row.enabled) return { skill: null, reason: "进展整理技能未在本租户启用，请租户管理员在技能设置里启用后再试。" };
  if (typeof row.skill_version !== "string" || typeof row.skill_digest !== "string" || !/^[a-f0-9]{64}$/.test(row.skill_digest)) return { skill: null, reason: "技能版本无法核对，请重新读取。" };
  return { skill: { key: INTAKE_SKILL, version: row.skill_version, digest: row.skill_digest }, reason: "" };
}

/** The person's own registration of the pasted text as a project source. */
export function intakeSourceCommand(categoryId: string, productId: string, productRevision: number, text: string, visibility: string, now = new Date()) {
  const content = text.trim();
  if (!content) throw new Error("请先贴入要整理的消息、纪要或说明。");
  if (content.length > MAX_INTAKE_TEXT) throw new Error(`内容超过 ${MAX_INTAKE_TEXT} 字，请分段整理。`);
  const stamp = now.toLocaleString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai" });
  return {
    command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), category_id: categoryId, product_id: productId,
    expected_revision: productRevision, operation: "evidence.artifact.register", source_read_set: [],
    payload: { title: `进展原文 · ${stamp}`.slice(0, 200), content, source_label: "本人贴入的消息或纪要", visibility: visibility === "category" ? "category" : "private" },
  };
}

export function intakeStart(projectId: string, productId: string, artifact: { id: string; revision: number }, skill: RequestedSkill): RunStartIntent {
  return { path: "v1/agent-runs", body: {
    goal: "把我刚贴入的这段内容整理进本项目：逐条抽出事实，能对上对象的准备候选，对不上的记为观察。",
    idempotency_key: crypto.randomUUID(), product_id: productId, project_id: projectId,
    requested_skills: [skill], sources: [{ artifact_id: artifact.id, expected_revision: artifact.revision }],
  } };
}

/** A feed row is only actionable when its frozen command is an intake command of this run. */
export function intakeCommand(item: DomainCandidate, categoryId: string): item is DomainCandidate & { command: DomainCommand } {
  const value = item.command;
  if (!intakeKind(item) || !object(value) || !INTAKE_OPERATIONS.includes(value.operation)) return false;
  if (value.category_id !== categoryId || typeof value.product_id !== "string" || !uuid.test(value.product_id)
    || !uuid.test(value.command_id) || typeof value.idempotency_key !== "string" || value.idempotency_key.length < 8
    || !Number.isSafeInteger(value.expected_revision) || value.expected_revision < 1 || !Array.isArray(value.source_read_set)
    || !object(value.payload) || value.operation !== item.operation) return false;
  if (value.operation === "scope_note.observation.record") return value.payload.mode === "observation" && typeof value.payload.statement === "string";
  const sources = value.payload.sources;
  return Array.isArray(sources) && sources.length > 0 && sources.every(ref => object(ref) && typeof ref.position === "string" && sealed.test(ref.position));
}

/** One line saying what confirming this candidate records. */
export function intakeSummary(command: DomainCommand): string {
  const payload = command.payload, record = object(payload.record) ? payload.record : {};
  const action = typeof record.action === "string" ? record.action : "";
  const text = (value: unknown) => typeof value === "string" && value.trim() ? value.trim() : "";
  switch (command.operation) {
    case "work.external_wait.record": return `${action === "create" ? "新建等待" : "更新等待"}：${text(record.title) || text(record.text) || text(payload.reason)}`;
    case "supply.commitment.record": return `${action === "create" ? "登记供方承诺" : "更新供方承诺"}：${text(record.text) || text(payload.statement)}${typeof record.promised_at === "string" ? ` · 承诺 ${new Date(record.promised_at).toLocaleDateString("zh-CN")}` : record.promised_at === null ? " · 日期未定" : ""}`;
    case "scope_note.observation.record": return text(payload.statement);
    default: return text(payload.reason) || intakeLabels[command.operation] || "领域候选";
  }
}

/** Where a fact sits in its original, as the person would say it: 第 3 行, 第 2 页, 交期!B4. */
export function locatorLabel(locator: unknown): string {
  if (typeof locator !== "string") return "原文位置待核对";
  const line = /^line:([1-9][0-9]*)$/.exec(locator);
  if (line) return `原文第 ${line[1]} 行`;
  const page = /^page:([1-9][0-9]*)$/.exec(locator);
  if (page) return `原文第 ${page[1]} 页`;
  if (locator.startsWith("cell:")) {
    try {
      const value: unknown = JSON.parse(locator.slice(5));
      if (Array.isArray(value) && value.length === 2 && value.every(item => typeof item === "string")) return `工作表 ${value[0]} 的 ${value[1]} 单元格`;
    } catch { /* Shown as unknown below. */ }
  }
  return "原文位置待核对";
}
