// P149 progress intake: the person's pasted text becomes a project source, 小Pai routes each fact
// to a registered command, and every routed fact waits here for the person's own confirmation.
import { formatDay } from "@/lib/format-time";
import type { DomainCandidate, DomainCommand } from "./domain-candidate";
import type { RequestedSkill, RunStartIntent } from "./run-start-intent";
import type { WorkspaceTransport } from "./workspace-api";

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
export function intakeSourceCommand(categoryId: string, productId: string, productRevision: number, text: string, visibility: string, now = new Date(),
  source: { title: string; label: string } = { title: "进展原文", label: "本人贴入的消息或纪要" }) {
  const content = text.trim();
  if (!content) throw new Error("请先贴入要整理的消息、纪要或说明。");
  if (content.length > MAX_INTAKE_TEXT) throw new Error(`内容超过 ${MAX_INTAKE_TEXT} 字，请分段整理。`);
  const stamp = now.toLocaleString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai" });
  return {
    command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), category_id: categoryId, product_id: productId,
    expected_revision: productRevision, operation: "evidence.artifact.register", source_read_set: [],
    payload: { title: `${source.title} · ${stamp}`.slice(0, 200), content, source_label: source.label.slice(0, 200), visibility: visibility === "category" ? "category" : "private" },
  };
}

/** What a discussion excerpt needs from each message; the thread view supplies these as the server wrote them. */
export type ExcerptMessage = { id: string; sequence: number; author_name: string; author_kind?: "human" | "agent"; body: string; created_at: string; own: boolean; retracted: boolean };
type ExcerptPart = { kind: "text"; text: string } | { kind: "mention"; label: string };
/** Only what people wrote can be handed over: 小Pai's own replies and retracted messages are not facts. */
export const excerptable = (message: ExcerptMessage) => !message.retracted && message.author_kind !== "agent" && !!message.body.trim();

function sentAt(value: string, timeZone: string) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
    .formatToParts(new Date(value)).map(part => [part.type, part.value]));
  return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}`;
}

/** P149 “交给小Pai整理”: the chosen messages as one original. Every line starts with its send time and sender,
 * so relative dates (“下周三”) are read from that message's day and 小Pai can tell your own words from others'. */
export function discussionExcerpt(subject: string, messages: ExcerptMessage[], render: (body: string) => ExcerptPart[], timeZone = "Asia/Shanghai"): string {
  const chosen = messages.filter(excerptable).sort((a, b) => a.sequence - b.sequence);
  if (!chosen.length) throw new Error("请先勾选要整理的消息。");
  const lines = chosen.flatMap(message => {
    const speaker = message.own ? `我（${message.author_name}）` : message.author_name;
    const prefix = `[${sentAt(message.created_at, timeZone)}] ${speaker}：`;
    const body = render(message.body).map(part => part.kind === "text" ? part.text : `@${part.label}`).join("");
    return body.split(/\r?\n/).map(line => line.trim()).filter(Boolean).map(line => prefix + line);
  });
  const zone = timeZone === "Asia/Shanghai" ? "北京时间" : timeZone;
  const text = [`${subject}摘录：${chosen.length} 条消息，按发送顺序排列。行首是发送时间（${zone}）和发送人，“我”是登记这段摘录的本人。`, ...lines].join("\n");
  if (text.length > MAX_INTAKE_TEXT) throw new Error(`所选消息超过 ${MAX_INTAKE_TEXT} 字，请少选几条再整理。`);
  return text;
}

const INTAKE_GOAL = "把我刚贴入的这段内容整理进本项目：逐条抽出事实，能对上对象的准备候选，对不上的记为观察。";
export const DISCUSSION_GOAL = "把我从讨论里选出的这几条消息整理进本项目：逐条抽出事实，能对上对象的准备候选，对不上的记为观察。别人说的事只记为观察，等他们本人确认。";

export type RegisteredOriginal = { text: string; id: string; revision: number };
type SkillRead = { items: Skill[] };
type ProjectRead = { project: { id: string; visibility: string }; product_revision: number };

/** Register the excerpt as the person's own source, then start 小Pai on it; returns the run id.
 * `prior` is the excerpt this person already registered when only the start failed, so a retry
 * does not file a second copy; `onRegistered` hands the new one back for that. */
export async function handOverExcerpt(transport: WorkspaceTransport, scope: { categoryId: string; productId: string; projectId: string },
  subject: string, text: string, count: number, prior: RegisteredOriginal | null, onRegistered: (original: RegisteredOriginal) => void, now = new Date()): Promise<string> {
  const [skills, project] = await Promise.all([
    transport<SkillRead>("v1/agent-skills"),
    transport<ProjectRead>(`v1/products/${scope.productId}/projects/${scope.projectId}`),
  ]);
  const { skill, reason } = intakeSkill(Array.isArray(skills.items) ? skills.items : []);
  if (!skill) throw new Error(reason);
  if (project.project?.id !== scope.projectId || !Number.isSafeInteger(project.product_revision)) throw new Error("项目范围暂不可核对，请刷新后再试。");
  let original = prior?.text === text ? prior : null;
  if (!original) {
    const receipt = await transport<{ subject_id: string; subject_revision?: number }>("v1/commands", intakeSourceCommand(
      scope.categoryId, scope.productId, project.product_revision, text, project.project.visibility, now,
      { title: `讨论摘录 · ${subject}`, label: `本人从${subject}选出的 ${count} 条消息` },
    ));
    if (!receipt.subject_id) throw new Error("原文登记结果尚未核对，请刷新后再试。");
    original = { text, id: receipt.subject_id, revision: receipt.subject_revision || 1 };
    onRegistered(original);
  }
  const intent = intakeStart(scope.projectId, scope.productId, original, skill, DISCUSSION_GOAL);
  const started = await transport<{ run_id?: string }>(intent.path, intent.body);
  if (!started.run_id) throw new Error("没能取得小Pai 整理运行的编号，请重试。");
  return started.run_id;
}

export function intakeStart(projectId: string, productId: string, artifact: { id: string; revision: number }, skill: RequestedSkill, goal = INTAKE_GOAL): RunStartIntent {
  return { path: "v1/agent-runs", body: {
    goal,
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
    case "supply.commitment.record": return `${action === "create" ? "登记供方承诺" : "更新供方承诺"}：${text(record.text) || text(payload.statement)}${typeof record.promised_at === "string" ? ` · 承诺 ${formatDay(record.promised_at, { form: "long" })}` : record.promised_at === null ? " · 日期未定" : ""}`;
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

/** P250 ⑤ 本人口述: in a project conversation, a message that starts with an intake word
 * (the same words the DingTalk entry accepts) is the person's own account of progress. */
export const SPOKEN_TRIGGER = /^\s*(?:进展|记一下|整理)\s*[:：]\s*/;
export const SPOKEN_SOURCE = { title: "本人口述", label: "本人在对话里说的进展" } as const;
export const SPOKEN_GOAL = "把我刚在对话里说的进展整理进本项目：逐条抽出事实，能对上对象的准备候选，对不上的记为观察。";

/** The spoken text after its intake word, or null when the message is not an intake message. */
export function spokenIntakeText(goal: string): string | null {
  const match = goal.match(SPOKEN_TRIGGER);
  if (!match) return null;
  const rest = goal.slice(match[0].length).trim();
  return rest ? rest : null;
}

/** The spoken words as an original, one line per non-empty line, each with its time and “我”,
 * so relative dates are read from the day it was said. */
export function spokenOriginal(text: string, now = new Date(), timeZone = "Asia/Shanghai"): string {
  const prefix = `[${sentAt(now.toISOString(), timeZone)}] 我：`;
  const lines = text.split(/\r?\n/).map(line => line.trim()).filter(Boolean).map(line => prefix + line);
  const zone = timeZone === "Asia/Shanghai" ? "北京时间" : timeZone;
  const original = [`本人口述：行首是说这句话的时间（${zone}），“我”是本人。`, ...lines].join("\n");
  if (original.length > MAX_INTAKE_TEXT) throw new Error(`内容超过 ${MAX_INTAKE_TEXT} 字，请分段说。`);
  return original;
}

/** Register the spoken words as the person's own source, then return the intake start.
 * Same audience as pasted text: the project's. A private original may not be cited by a task
 * or status update of a shared project, and spoken progress is meant for the project. */
export async function spokenIntakeStart(transport: WorkspaceTransport, scope: { categoryId: string; productId: string; projectId: string },
  text: string, now = new Date()): Promise<RunStartIntent> {
  const [skills, project] = await Promise.all([
    transport<SkillRead>("v1/agent-skills"),
    transport<ProjectRead>(`v1/products/${scope.productId}/projects/${scope.projectId}`),
  ]);
  const { skill, reason } = intakeSkill(Array.isArray(skills.items) ? skills.items : []);
  if (!skill) throw new Error(reason);
  if (project.project?.id !== scope.projectId || !Number.isSafeInteger(project.product_revision)) throw new Error("项目范围暂不可核对，请刷新后再试。");
  const receipt = await transport<{ subject_id: string; subject_revision?: number }>("v1/commands", intakeSourceCommand(
    scope.categoryId, scope.productId, project.product_revision, spokenOriginal(text, now), project.project.visibility, now, SPOKEN_SOURCE,
  ));
  if (!receipt.subject_id) throw new Error("口述内容登记结果尚未核对，请刷新后再试。");
  return intakeStart(scope.projectId, scope.productId, { id: receipt.subject_id, revision: receipt.subject_revision || 1 }, skill, SPOKEN_GOAL);
}
