/* P290: switch the automatic weekly report on or off from the project, and withdraw a
   published report. The rule, its one confirmation and the withdrawal stay server-owned. */
import { automationCommands, automationRecord, automationRoot, automationTemplatesPath, newAutomationCommand, parseAutomationDetail, parseAutomationList, parseAutomationPreview, parseAutomationPromise, parseAutomationTemplates, runAutomationRequest, statusPublishSpec, STATUS_PUBLISH_TEMPLATE, STATUS_UPDATE_TEMPLATE, type AutomationList, type AutomationPending, type AutomationPreview, type AutomationPromise, type AutomationRule, type AutomationSchedule, type WorkspaceApi } from "@/lib/automation-rules";
import { makeCommand, previewCommand, submitPrepared, type PreparedCommand } from "@/lib/named-command";
import { categoryTransport } from "@/lib/category-transport";
import { readProjectWork, type WorkScope } from "@/lib/project-work";

export type ReportCadence = {
  mode: "publish" | "draft"; rule_id: string; owner_id: string; first_at: string; original_timezone: string;
  next_slot_at: string | null; preview_hours: number | null;
  last_outcome: { slot_at: string; state: string; reason: string | null; withdrawn?: boolean; message: string | null; status_update_id: string | null } | null;
};
const time = (value: unknown) => typeof value === "string" && Number.isFinite(Date.parse(value));
/** null = no cadence is on; a partial read is an error, never "off". */
export async function readReportCadence(api: WorkspaceApi, scope: WorkScope): Promise<ReportCadence | null> {
  const value = await api<unknown>(`v1/categories/${scope.categoryId}/products/${scope.productId}/project-work/status-cadence?project_id=${encodeURIComponent(scope.projectId)}`);
  if (!automationRecord(value) || value.project_id !== scope.projectId || !("cadence" in value)) throw new Error("周报设置没有读完整，请重试。");
  const cadence = value.cadence;
  if (cadence === null) return null;
  if (!automationRecord(cadence) || !["publish", "draft"].includes(String(cadence.mode)) || typeof cadence.rule_id !== "string" || !time(cadence.first_at)
    || typeof cadence.original_timezone !== "string" || !(cadence.next_slot_at === null || time(cadence.next_slot_at))
    || !(cadence.last_outcome === null || automationRecord(cadence.last_outcome) && time(cadence.last_outcome.slot_at))) throw new Error("周报设置没有读完整，请重试。");
  return cadence as ReportCadence;
}

/** The project's own weekly rule: the active one first, else one left over from before. */
export function projectReportRule(reading: AutomationList, projectId: string): AutomationRule | null {
  const own = reading.rules.filter(rule => rule.state !== "retired" && [rule.published, rule.draft].some(version =>
    (version?.spec.template === STATUS_PUBLISH_TEMPLATE || version?.spec.template === STATUS_UPDATE_TEMPLATE)
    && (version.spec.trigger_config as AutomationSchedule | undefined)?.project_id === projectId));
  return own.find(rule => rule.state === "active") ?? own.find(rule => rule.published) ?? own[0] ?? null;
}
export type PreparedSwitch = { preview: AutomationPreview; promise: AutomationPromise | null };
const person = (scope: WorkScope) => ({ principalId: scope.principalId, categoryId: scope.categoryId });
const list = async (api: WorkspaceApi, scope: WorkScope) => parseAutomationList(await api<unknown>(automationRoot(person(scope))));

/** Save the weekly rule and read what enabling it authorizes. Nothing is switched on yet. */
export async function prepareReportSwitch(api: WorkspaceApi, scope: WorkScope, at: { firstAt: string; zone: string }): Promise<PreparedSwitch> {
  const own = person(scope);
  const [reading, catalog] = await Promise.all([list(api, scope), api<unknown>(automationTemplatesPath(own)).then(parseAutomationTemplates)]);
  const template = catalog.find(row => row.key === STATUS_PUBLISH_TEMPLATE);
  if (!template) throw new Error("自动发周报暂不可用，请稍后再试。");
  const spec = statusPublishSpec(template, { id: scope.projectId, productId: scope.productId }, at.firstAt, at.zone);
  const rule = projectReportRule(reading, scope.projectId);
  const draft = newAutomationCommand(own, reading.category_revision, "ai.automation.draft.save", { rule_id: rule?.id ?? null, expected_rule_revision: rule?.revision ?? 0, spec, restored_from: null });
  const saved = await runAutomationRequest(api, { kind: "command", stage: "execute", command: draft }, own, () => true);
  if (saved?.kind !== "saved") throw new Error("周报设置没有保存，请重试。");
  const [fresh, detail] = await Promise.all([list(api, scope), api<unknown>(`${automationRoot(own)}/${saved.ruleId}`).then(value => parseAutomationDetail(value, saved.ruleId))]);
  if (!detail.rule.draft) throw new Error("周报设置没有保存完整，请重试。");
  return previewSwitch(api, scope, fresh.category_revision, "ai.automation.activate", detail.rule, detail.rule.draft.id);
}
export async function prepareReportPause(api: WorkspaceApi, scope: WorkScope, ruleId: string): Promise<PreparedSwitch> {
  const reading = await list(api, scope), rule = reading.rules.find(row => row.id === ruleId);
  if (!rule?.published || rule.state !== "active") throw new Error("自动发周报已经不在运行，请刷新。");
  return previewSwitch(api, scope, reading.category_revision, "ai.automation.pause", rule, rule.published.id);
}
async function previewSwitch(api: WorkspaceApi, scope: WorkScope, revision: number, operation: "ai.automation.activate" | "ai.automation.pause", rule: AutomationRule, versionId: string): Promise<PreparedSwitch> {
  const own = person(scope), command = newAutomationCommand(own, revision, operation, { rule_id: rule.id, expected_rule_revision: rule.revision, version_id: versionId });
  const preview = parseAutomationPreview(await api<unknown>(`${automationCommands(own)}/preview`, command), command, own);
  const promise = parseAutomationPromise(preview.review.promise);
  if (operation === "ai.automation.activate" && !promise) throw new Error("没有读到启用后会做什么，请重试。");
  return { preview, promise };
}
/** The one confirmation. The same request can be sent again after a lost answer. */
export async function confirmReportSwitch(api: WorkspaceApi, scope: WorkScope, prepared: PreparedSwitch) {
  const pending: AutomationPending = { kind: "command", stage: "execute", command: prepared.preview.command };
  await runAutomationRequest(api, pending, person(scope), () => true);
}

export const WITHDRAW = "work.status_update.withdraw";
/** P290: the publisher or the current project owner. The server checks again. */
export const mayWithdraw = (principalId: string, actorId: string | undefined, project: { ownerId: string; status?: string }) => project.status !== "closed" && (principalId === actorId || principalId === project.ownerId);
export async function prepareWithdrawal(api: WorkspaceApi, scope: WorkScope, updateId: string, reason: string): Promise<PreparedCommand> {
  if (!reason.trim()) throw new Error("请写明撤回原因。");
  const work = await readProjectWork(api, scope);
  const command = makeCommand({ id: scope.productId, revision: work.product_revision }, WITHDRAW, { project_id: scope.projectId, status_update_id: updateId, reason: reason.trim() });
  return previewCommand(categoryTransport(scope.categoryId, api), command, "T1");
}
export const submitWithdrawal = (api: WorkspaceApi, scope: WorkScope, prepared: PreparedCommand) =>
  submitPrepared(categoryTransport(scope.categoryId, api), prepared, "project_status_withdrawal");
