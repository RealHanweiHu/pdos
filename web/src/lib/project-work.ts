/** Project work reads and common-command transport; no business authority is inferred here. */
export type ProjectWorkApi = <T>(path: string, body?: unknown) => Promise<T>;
export type WorkScope = { categoryId: string; productId: string; projectId: string; principalId: string };
export type WorkRef = { id: string; revision: number };
export type WorkG0Ref = { id: string; decision_id: string };
export type WorkTaskState = "proposed" | "assigned" | "accepted" | "in_progress" | "submitted" | "completed" | "cancelled";
export type WorkG0OpenItem = { id: string; decision_id: string; kind: "task" | "risk"; title: string; note: string; owner_id: string; due_date: string; source: { kind: "question" | "spec"; id: string }; task: (WorkRef & { state: WorkTaskState }) | null };
export type WorkSource = WorkRef & { kind: "artifact"; position: string };
export type WorkRead = { artifact_id: string; expected_revision: number };
export type WorkOutcome = { key: string; text: string; required: boolean };
export type MergeOutcomeLink = {task:WorkRef;source_key:string;target_key:string};
export function mergeWorkOutcomes(tasks:Pick<WorkTask,"id"|"revision"|"outcomes">[]) {
  const outcomes=new Map<string,WorkOutcome>(),links:MergeOutcomeLink[]=[];
  for(const task of tasks) for(const [index,item] of task.outcomes.entries()) {
    let key=item.key;
    const old=outcomes.get(key);
    if(old && old.text!==item.text) {
      const candidate=`merged.${task.id}.${index}`;
      key=candidate;
      let serial=0;
      while(outcomes.has(key) && outcomes.get(key)!.text!==item.text)key=`${candidate}.${++serial}`;
      links.push({task:{id:task.id,revision:task.revision},source_key:item.key,target_key:key});
    }
    outcomes.set(key,{...item,key,required:item.required || !!outcomes.get(key)?.required});
  }
  return {outcomes:[...outcomes.values()],links};
}
export type WorkResult = { key: string; text: string; status: "present" | "partial" | "missing"; sources: WorkSource[] };
export type WorkCheck = { key: string; decision: "accepted" | "rejected" | "unknown"; reason: string };
export type NpiTemplate = { manifest_sha256:string; project_type:string; phase_id:string; task_id:string; phase_code:string; phase_name:string };
export type WorkTimeBasis = {
  planned_start:string|null; planned_finish:string|null; baseline_finish:string|null;
  forecast_finish:string|null; forecast_at:string|null; forecast_id:string|null;
  calendar:{calendar_name?:string;calendar_revision?:number;basis_label?:string;label?:string;version?:string;shift_basis?:string}|null;
  /** P258 / D858: dates computed from the task's own schedule ("task") or its plan item ("plan"). */
  schedule_source?:"task"|"plan"; critical?:boolean|null;
};
export type WorkCancellation = {actor_id:string; recorded_at:string; reason:string; superseded_by?:WorkRef;split_into?:WorkRef[]};
/** P258 / D858: a task's own place in the plan; predecessors are task ids of this project. */
export type WorkSchedule = { discipline?: string; depends_on?: string[]; duration_min_minutes?: number; duration_max_minutes?: number; estimate_source?: string; not_before?: string; stage_key?: string; role?: string };
export type WorkTask = { merged_outcome_links?:MergeOutcomeLink[]; split_from?:WorkRef[]; authorship?:{run_id:string;origin:string;writer_id:string;confirmed_by:string|null;receipt_id:string}; merged_from?:WorkRef[]; cancellation?:WorkCancellation|null; time_basis?: WorkTimeBasis|null; blocked?: { wait_id: string; title: string | null } | null; id: string; version_id: string; revision: number; state: WorkTaskState; title: string; goal: string; outcomes: WorkOutcome[]; owner_id: string; assignee_id: string | null; recipient_id: string | null; plan_task: WorkRef | null; checked_plan_source?: { key: string; framework: WorkRef; task: WorkRef }; npi_template?: NpiTemplate | null; g0_open_item?: WorkG0Ref | null; sources: WorkSource[]; due_at?: string | null; schedule?: WorkSchedule | null; actual_start: { at: string; original_timezone: string; calendar_id: string | null } | null; submission: { at: string; original_timezone: string; calendar_id: string | null; results: WorkResult[] } | null; review: { at: string; decision: "accepted" | "returned"; checks: WorkCheck[]; actor_id: string; on_behalf_of?: string } | null; owner_change?: WorkOwnerChange; recipient_unavailable?: boolean; history: { id: string; revision: number; action: string; state: string; actor_id: string; created_at: string; receipt_id: string; reason?: string }[] };
export type WorkStatus = WorkRef & { actor_id: string; fact_summary: string; next_steps: string; task_refs: WorkRef[]; sources: WorkSource[]; created_at: string; receipt_id: string };
export type WorkTaskChange = WorkRef & {
 change_revision:number; state:"pending"|"ready"|"returned"|"withdrawn"|"invalid"|"applied";
 invalid_reason:string|null; owner_id:string; operation:"work.task.assign"|"work.task.revise";
 change:WorkPayload & {task:WorkRef; assignee_id?:string;recipient_id?:string;outcomes?:WorkOutcome[]};
 tasks:{id:string;revision:number;title:string;state:WorkTaskState;assignee_id:string|null}[];
 required_actors:string[]; reads:WorkRead[]; receipt_id:string;applied_receipt_id:string|null;
 history:{actor_id:string;revision:number;decision:string;reason:string;receipt_id:string}[];
};
// D821 (P251 items 7, 9): the owner's direct change of a started task and the executor's objection.
export type WorkObjection = { id: string; task_revision: number; objector_id: string; reason: string; at: string; kept: { reason: string; at: string } | null };
export type WorkOwnerChange = { revision: number; action: "edit" | "cancel" | "split"; at: string; objection: WorkObjection | null };
export type WorkStatusDelegation = { delegate_id: string | null; can_publish: boolean };
export type ProjectWorkView = { status_delegation?: WorkStatusDelegation; change_requests?:WorkTaskChange[]; project: { framework_bound?: boolean; id: string; revision: number; name: string; owner_id: string; visibility: string }; product_revision: number; members: { id: string; name: string; can_write: boolean; team_roles?: string[] | null }[]; task_roles?: Record<string, { key: string; name: string }>; tasks: WorkTask[]; updates: WorkStatus[]; g0_open_items?: WorkG0OpenItem[]; as_of: string };
export const workOperations = ["work.task.create", "work.task.assign", "work.task.revise", "work.task.accept", "work.task.start", "work.task.submit", "work.task.review", "work.status_update.create"] as const;
export type WorkOperation = typeof workOperations[number];
export const workOperationNames: Record<WorkOperation, string> = { "work.task.create": "新建任务", "work.task.assign": "分派任务", "work.task.revise": "修改或取消任务", "work.task.accept": "接受任务", "work.task.start": "开始任务", "work.task.submit": "完成任务", "work.task.review": "验收成果", "work.status_update.create": "发布周报" };
export type WorkPayload = Record<string, unknown> & { project_id: string; sources: WorkSource[]; reason: string; confirmation_token?: string | null };
export type WorkCommand = { command_id: string; idempotency_key: string; operation: WorkOperation; category_id: string; product_id: string; expected_revision: number; source_read_set: WorkRead[]; payload: WorkPayload };
export type WorkInputs = { payload: WorkPayload; required_source_read_set: WorkRead[]; review: Record<string, unknown> };
export type WorkPending = { stage: "inputs" | "preview" | "execute"; command: WorkCommand; inputs?: WorkInputs };
export type WorkPrepared = { command: WorkCommand; review: Record<string, unknown>; expires_at: string };
export type WorkReceipt = { id: string; operation: WorkOperation; subject_id: string; subject_revision: number; subject_type: string };
export type WorkDraft = Record<string, string>;
export type WorkLocal = { schema_version: 1; scope: WorkScope; operation: WorkOperation; taskId: string; draft: WorkDraft; pending: WorkPending | null; receipt: WorkReceipt | null; completed: WorkCommand | null };
export const workRecord = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const text = (v: unknown): v is string => typeof v === "string" && !!v.trim();
const revision = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) > 0;
export const workUuid = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(v);
const ref = (v: unknown): v is WorkRef & Record<string, unknown> => workRecord(v) && workUuid(v.id) && revision(v.revision);
export const workG0Ref = (v: unknown): v is WorkG0Ref => workRecord(v) && Object.keys(v).every(key => ["id", "decision_id"].includes(key)) && workUuid(v.id) && workUuid(v.decision_id);
const checkedPlanSource = (v: unknown, planned: unknown) => workRecord(v)
  && text(v.key) && ref(v.framework) && ref(v.task) && ref(planned)
  && v.task.id === planned.id && v.task.revision === planned.revision;
const nullableId = (v: unknown) => v === null || workUuid(v);
const instant = (v: unknown): v is string => typeof v === "string" && /(?:Z|[+-]\d{2}:\d{2})$/.test(v) && Number.isFinite(Date.parse(v));
const zone = (v: unknown): v is string => { if (!text(v)) return false; try { new Intl.DateTimeFormat("en", { timeZone: v }); return true; } catch { return false; } };
const source = (v: unknown): v is WorkSource => ref(v) && workRecord(v) && v.kind === "artifact" && text(v.position);
const sources = (v: unknown, required = false): v is WorkSource[] => Array.isArray(v) && (!required || v.length > 0) && v.every(source);
const unique = (values: string[]) => new Set(values).size === values.length;
const outcomes = (v: unknown): v is WorkOutcome[] => Array.isArray(v) && v.length > 0 && v.every(row => workRecord(row) && text(row.key) && text(row.text) && typeof row.required === "boolean") && unique(v.map(row => row.key));
const results = (v: unknown): v is WorkResult[] => Array.isArray(v) && v.length > 0 && v.every(row => workRecord(row) && text(row.key) && text(row.text) && ["present", "partial", "missing"].includes(String(row.status)) && sources(row.sources, false)) && unique(v.map(row => row.key));
const checks = (v: unknown): v is WorkCheck[] => Array.isArray(v) && v.length > 0 && v.every(row => workRecord(row) && text(row.key) && ["accepted", "rejected", "unknown"].includes(String(row.decision)) && typeof row.reason === "string") && unique(v.map(row => row.key));
const reads = (v: unknown, required = true): v is WorkRead[] => Array.isArray(v) && (!required || v.length > 0) && v.every(row => workRecord(row) && workUuid(row.artifact_id) && revision(row.expected_revision)) && unique(v.map(row => row.artifact_id));
const clone = <T,>(v: T): T => structuredClone(v);
export function workSame(a: unknown, b: unknown): boolean { const stable = (v: unknown): unknown => Array.isArray(v) ? v.map(stable) : workRecord(v) ? Object.fromEntries(Object.keys(v).sort().map(key => [key, stable(v[key])])) : v; return JSON.stringify(stable(a)) === JSON.stringify(stable(b)); }
function normalizeInstant(v: string) { const fraction = (/\.(\d{1,6})(?:Z|[+-]\d{2}:\d{2})$/.exec(v)?.[1] ?? "").padEnd(6, "0"); return new Date(v).toISOString().slice(0, 19) + (Number(fraction) ? `.${fraction}` : "") + "Z"; }
export function workSemantic(operation: WorkOperation, payload: Record<string, unknown>) {
  const defaults = operation === "work.task.create" ? { plan_task: null, g0_open_item: null } : operation === "work.task.revise" ? {title:null, goal:null, outcomes:null} : ["work.task.start", "work.task.submit", "work.task.review"].includes(operation) ? { calendar_id: null } : {};
  const result: Record<string, unknown> = { ...defaults, ...clone(payload) }; delete result.confirmation_token;
  if (instant(result.actual_at)) result.actual_at = normalizeInstant(result.actual_at);
  return result;
}
export function parseWorkSources(raw: string, required = true): WorkSource[] { let value: unknown; try { value = JSON.parse(raw); } catch { throw new Error("请提供有效的来源引用 JSON。"); } if (!sources(value, required)) throw new Error(required ? "须引用至少一条已登记原件的准确版本和位置。" : "来源须是已登记原件的准确版本和位置；立项固定事项另由服务器核对。"); return value; }
export function parseWorkPayload(raw: unknown, operation: WorkOperation, scope: WorkScope, actualTask?: WorkTask): WorkPayload { return parsePayload(raw, operation, scope, actualTask); }
function parsePayload(raw: unknown, operation: WorkOperation, scope: WorkScope, actualTask?: WorkTask, restoring = false): WorkPayload {
  void actualTask; void restoring;
  let v: unknown; try { v = typeof raw === "string" ? JSON.parse(raw) : clone(raw); } catch { throw new Error("任务材料格式不完整。"); }
  if (!workRecord(v) || v.project_id !== scope.projectId || typeof v.reason !== "string" || !sources(v.sources, false)) throw new Error("须绑定本项目；若填写来源，须引用已登记原件的准确版本和位置。");
  const common = ["project_id", "sources", "reason", "confirmation_token"];
  const fields: Record<WorkOperation, string[]> = { "work.task.create": ["title", "goal", "outcomes", "plan_task", "g0_open_item", "npi_template", "due_at", "schedule"], "work.task.assign": ["task", "assignee_id", "recipient_id", "due_at"], "work.task.revise": ["task", "action", "title", "goal", "outcomes", "merge_from", "superseded_by", "split_into", "outcome_links", "due_at", "schedule"], "work.task.accept": ["task"], "work.task.start": ["task", "actual_at", "original_timezone", "calendar_id"], "work.task.submit": ["task", "actual_at", "original_timezone", "calendar_id", "results"], "work.task.review": ["task", "decision", "actual_at", "original_timezone", "calendar_id", "checks"], "work.status_update.create": ["fact_summary", "next_steps", "task_refs"] };
  if (!workOperations.includes(operation) || Object.keys(v).some(key => ![...common, ...fields[operation]].includes(key))) throw new Error("本操作只接受任务材料，不接受客户端声明的资格、状态或批准事实。");
  if (v.due_at != null && !instant(v.due_at)) throw new Error("截止日期须是完整的日期时间。");
  if (v.schedule != null && !workSchedule(v.schedule)) throw new Error("排期内容不完整：已知工期须写明估计依据，前置任务不能重复。");
  if (operation === "work.task.create") { if (!(v.npi_template == null || validNpiTemplate(v.npi_template)) || !text(v.title) || !text(v.goal) || !outcomes(v.outcomes) || !(v.plan_task == null || ref(v.plan_task)) || !(v.g0_open_item == null || workG0Ref(v.g0_open_item))) throw new Error("请填写任务标题、目标和不重复的成果定义。"); }
  else if (operation === "work.status_update.create") { if (!text(v.fact_summary) || !text(v.next_steps) || !Array.isArray(v.task_refs) || !v.task_refs.every(ref) || !unique(v.task_refs.map(row => row.id))) throw new Error("周报须写明事实、下一步及准确任务版本。"); }
  else {
    if (!ref(v.task)) throw new Error("请选择实际任务的当前版本。");
    if (operation === "work.task.revise") {
      if (!["edit", "cancel", "merge", "split"].includes(String(v.action))) throw new Error("请选择修改或取消。");
      if (v.action === "merge" && (!Array.isArray(v.merge_from) || !v.merge_from.length || v.merge_from.length>20 || !v.merge_from.every(ref) || !unique(v.merge_from.map(row=>row.id)) || v.merge_from.some(row=>row.id === (v.task as WorkRef).id) || !outcomes(v.outcomes))) throw new Error("请指定合并来源任务及双方完整成果。");
      if(v.outcome_links!=null && (!Array.isArray(v.outcome_links) || v.outcome_links.some(link=>!workRecord(link) || !ref(link.task) || !text(link.source_key) || !text(link.target_key) || v.action!=="merge")))throw new Error("合并成果映射须固定来源任务和成果键。");
      if (v.action === "split" && (!Array.isArray(v.split_into) || v.split_into.length<2 || v.split_into.length>20 || !v.split_into.every(ref) || !unique(v.split_into.map(row=>row.id)) || v.split_into.some(row=>row.id === (v.task as WorkRef).id))) throw new Error("请选择至少两个不同的实际接续任务。");
      if (v.action !== "split" && v.split_into != null && (!Array.isArray(v.split_into) || v.split_into.length)) throw new Error("接续任务仅用于本次拆分。");
      if (v.action !== "merge" && v.merge_from != null && (!Array.isArray(v.merge_from) || v.merge_from.length)) throw new Error("合并来源仅用于本次合并。");
      if (v.superseded_by != null && (v.action !== "cancel" || !ref(v.superseded_by))) throw new Error("保留任务须固定实际版本。");
      if (["cancel","split","merge"].includes(String(v.action)) && (v.due_at != null || v.schedule != null)) throw new Error("取消、拆分或合并时不改截止日期和排期。");
      if (["cancel","split"].includes(String(v.action)) && [v.title, v.goal, v.outcomes].some(value=>value!=null)) throw new Error("取消须保留原任务范围。");
      if (v.action === "edit" && ([v.title,v.goal,v.outcomes,v.due_at,v.schedule].every(value=>value==null) || v.title!=null && !text(v.title) || v.goal!=null && !text(v.goal) || v.outcomes!=null && !outcomes(v.outcomes))) throw new Error("请填写本次修改的标题、目标或成果。");
    }
    if (operation === "work.task.assign" && (!workUuid(v.assignee_id) || !workUuid(v.recipient_id))) throw new Error("分派须明确执行人和成果接收人。");
    if (["work.task.start", "work.task.submit", "work.task.review"].includes(operation) && (!instant(v.actual_at) || !zone(v.original_timezone) || !(v.calendar_id == null || workUuid(v.calendar_id)))) throw new Error("实绩须填写带时区的发生时间和有效 IANA 原时区。");
    if (operation === "work.task.submit" && !results(v.results)) throw new Error("请逐项填写成果与完整性状态。");
    if (operation === "work.task.review" && (!["accepted", "returned"].includes(String(v.decision)) || !checks(v.checks) || (v.decision === "returned" && !text(v.reason)))) throw new Error("请逐项核对成果；退回修改须填写明确退回理由。");
  }
  if (v.confirmation_token != null && (typeof v.confirmation_token !== "string" || v.confirmation_token.length < 20)) throw new Error("确认信息不完整，请重新确认。");
  return v as WorkPayload;
}
function payloadReads(payload: WorkPayload): WorkRead[] { const found = new Map<string, number>(); function walk(v: unknown) { if (Array.isArray(v)) v.forEach(walk); else if (workRecord(v)) { if (source(v)) { if (found.has(v.id) && found.get(v.id) !== v.revision) throw new Error("同一来源不能使用两个版本。"); found.set(v.id, v.revision); } else Object.values(v).forEach(walk); } } walk(payload); return [...found].sort(([a], [b]) => a.localeCompare(b)).map(([artifact_id, expected_revision]) => ({ artifact_id, expected_revision })); }
export function newWorkCommand(scope: WorkScope, productRevision: number, operation: WorkOperation, payload: WorkPayload, actualTask?: WorkTask): WorkCommand { parseWorkPayload(payload, operation, scope, actualTask); if (!revision(productRevision) || payload.confirmation_token != null) throw new Error("请使用真实型号版本并先核对本次操作。"); return { command_id: crypto.randomUUID(), idempotency_key: crypto.randomUUID(), operation, category_id: scope.categoryId, product_id: scope.productId, expected_revision: productRevision, source_read_set: payloadReads(payload), payload: clone(payload) }; }
export function validWorkCommand(v: unknown, scope: WorkScope): v is WorkCommand {
  if (!workRecord(v) || !workUuid(v.command_id) || !workUuid(v.idempotency_key) || v.category_id !== scope.categoryId || v.product_id !== scope.productId || !revision(v.expected_revision) || !workOperations.includes(v.operation as WorkOperation)) return false;
  // A retained request is structural evidence only. Its actual Task/G0 link is
  // rechecked by the domain inputs/command path, including unknown-save replay.
  try {
    const payload = parsePayload(v.payload, v.operation as WorkOperation, scope, undefined, true), needed = payloadReads(payload);
    return reads(v.source_read_set, needed.length > 0) && needed.every(read => (v.source_read_set as WorkRead[]).some(actual => workSame(actual, read)));
  } catch { return false; }
}
export const workRoot = (scope: WorkScope) => `v1/categories/${scope.categoryId}/products/${scope.productId}`;
export const workCommandsRoot = (scope: WorkScope) => `v1/categories/${scope.categoryId}/commands`;
export function workInputs(v: unknown, command: WorkCommand, scope: WorkScope): WorkInputs | null { if (!workRecord(v) || !workRecord(v.payload) || !reads(v.required_source_read_set, payloadReads(command.payload).length > 0) || !workRecord(v.review) || !workSame(workSemantic(command.operation, v.payload), workSemantic(command.operation, command.payload)) || !command.source_read_set.every(read => (v.required_source_read_set as WorkRead[]).some(actual => workSame(actual, read)))) return null; try { const payload = parsePayload(v.payload, command.operation, scope, undefined, true); return { payload, required_source_read_set: v.required_source_read_set, review: v.review }; } catch { return null; } }
export function workPrepared(v: unknown, pending: WorkPending, scope: WorkScope, at = Date.now()): WorkPrepared | null {
  if (pending.command.operation === "work.task.create" || !workRecord(v) || !validWorkCommand(v.command, scope) || !workRecord(v.review) || !instant(v.expires_at) || Date.parse(v.expires_at) <= at || typeof v.command.payload.confirmation_token !== "string" || v.command.payload.confirmation_token.length < 20 || (v.confirmation_token != null && v.confirmation_token !== v.command.payload.confirmation_token)) return null;
  const a = pending.command, b = v.command;
  if (!(Object.keys(a).filter(key => key !== "payload") as (keyof WorkCommand)[]).every(key => workSame(a[key], b[key])) || !workSame(workSemantic(a.operation, a.payload), workSemantic(b.operation, b.payload))) return null;
  return { command: b, review: v.review, expires_at: v.expires_at };
}
export function workReceipt(v: unknown, command: WorkCommand): v is WorkReceipt { return workRecord(v) && workUuid(v.id) && workUuid(v.subject_id) && revision(v.subject_revision) && text(v.subject_type) && v.operation === command.operation; }
export function workPreviewCurrent(value: WorkPrepared, at = Date.now()) { return Date.parse(value.expires_at) > at; }
/** `onSaved` hears every verified save, also one whose page moved on while it was in flight (D895). */
export async function runProjectWorkRequest(api: ProjectWorkApi, pending: WorkPending, scope: WorkScope, onStage: (v: WorkPending) => void, active: () => boolean, autoConfirm = false, onSaved?: (receipt: WorkReceipt, command: WorkCommand) => void) {
  if (!validWorkCommand(pending.command, scope) || !["inputs", "preview", "execute"].includes(pending.stage) || (pending.stage !== "execute" && pending.command.payload.confirmation_token != null) || (pending.stage === "execute" && pending.command.operation !== "work.task.create" && typeof pending.command.payload.confirmation_token !== "string")) throw new Error("原任务请求与当前项目、本人或确认阶段不一致。");
  let step = pending; if (!active()) return null;
  if (step.stage === "inputs") { const raw = await api<unknown>(`${workRoot(scope)}/project-work/inputs`, step.command); if (!active()) return null; const inputs = workInputs(raw, step.command, scope); if (!inputs) throw new Error("服务器未返回与原请求一致的任务材料。"); step = { stage: step.command.operation === "work.task.create" ? "execute" : "preview", command: { ...step.command, source_read_set: clone(inputs.required_source_read_set), payload: clone(inputs.payload) }, inputs }; onStage(step); }
  if (step.stage === "preview") {
    const value = await api<unknown>(`${workCommandsRoot(scope)}/preview`, step.command); if (!active()) return null;
    const prepared = workPrepared(value, step, scope); if (!prepared) throw new Error("尚未取得本次真实载荷和版本一致的共同确认。");
    if (!autoConfirm) return { stage: "preview" as const, prepared };
    step = { stage: "execute", command: clone(prepared.command) };
    onStage(step);
  }
  const value = await api<unknown>(workCommandsRoot(scope), step.command); const saved = workReceipt(value, step.command); if (saved) onSaved?.(value, step.command); if (!active()) return null; if (!saved) throw new Error("保存结果尚未核实，请保留原请求。"); return { stage: "saved" as const, receipt: value, command: step.command };
}
export function validNpiTemplate(v: unknown): v is NpiTemplate { return workRecord(v) && /^[a-f0-9]{64}$/.test(String(v.manifest_sha256)) && ["project_type","phase_id","task_id","phase_code","phase_name"].every(key=>text(v[key])) && Object.keys(v).length===6; }
function cancellation(v:unknown):v is WorkCancellation {return workRecord(v) && workUuid(v.actor_id) && instant(v.recorded_at) && text(v.reason) && (v.superseded_by==null || ref(v.superseded_by));}
function taskChange(value:unknown,scope:WorkScope):boolean {
  if(!ref(value) || !workRecord(value) || value.revision!==1 || !revision(value.change_revision)
    || !["pending","ready","returned","withdrawn","invalid","applied"].includes(String(value.state))
    || !workUuid(value.owner_id) || !workUuid(value.receipt_id) || !nullableId(value.applied_receipt_id)
    || !["work.task.assign","work.task.revise"].includes(String(value.operation)) || !reads(value.reads,false)
    || !Array.isArray(value.required_actors) || !value.required_actors.length || !value.required_actors.every(workUuid)
    || !Array.isArray(value.tasks) || !value.tasks.length || !value.tasks.every(item=>ref(item) && workRecord(item) && text(item.title) && nullableId(item.assignee_id))
    || !Array.isArray(value.history) || !value.history.every(item=>workRecord(item) && revision(item.revision) && workUuid(item.actor_id) && workUuid(item.receipt_id) && text(item.reason) && ["accepted","returned","withdrawn"].includes(String(item.decision))))return false;
  try {parsePayload(value.change,value.operation as WorkOperation,scope,undefined,true);return true;}catch{return false;}
}
export function workSchedule(v: unknown): v is WorkSchedule {
  if (!workRecord(v)) return false;
  const minutes = (n: unknown) => n === undefined || (Number.isInteger(n) && Number(n) >= 0 && Number(n) <= 525600);
  const label = (x: unknown) => x === undefined || (typeof x === "string" && x.trim().length > 0 && x.length <= 2000);
  const deps = v.depends_on === undefined || (Array.isArray(v.depends_on) && v.depends_on.every(workUuid) && new Set(v.depends_on).size === v.depends_on.length);
  const known = v.duration_min_minutes !== undefined || v.duration_max_minutes !== undefined;
  return deps && minutes(v.duration_min_minutes) && minutes(v.duration_max_minutes) && label(v.discipline) && label(v.estimate_source) && label(v.stage_key) && label(v.role)
    && (v.not_before === undefined || instant(v.not_before)) && (!known || typeof v.estimate_source === "string")
    && !(typeof v.duration_min_minutes === "number" && typeof v.duration_max_minutes === "number" && v.duration_min_minutes > v.duration_max_minutes);
}
function task(v: unknown): v is WorkTask { return ref(v) && workRecord(v) && (v.npi_template == null || validNpiTemplate(v.npi_template)) && workUuid(v.version_id) && ["proposed", "assigned", "accepted", "in_progress", "submitted", "completed", "cancelled"].includes(String(v.state)) && (v.merged_from==null || Array.isArray(v.merged_from) && v.merged_from.every(ref) && unique(v.merged_from.map(row=>row.id))) && (v.state === "cancelled" ? cancellation(v.cancellation) : v.cancellation == null) && text(v.title) && text(v.goal) && outcomes(v.outcomes) && workUuid(v.owner_id) && nullableId(v.assignee_id) && nullableId(v.recipient_id) && (v.plan_task === null || ref(v.plan_task)) && (v.g0_open_item == null || workG0Ref(v.g0_open_item)) && (v.checked_plan_source == null || checkedPlanSource(v.checked_plan_source, v.plan_task)) && sources(v.sources, false) && (v.due_at == null || instant(v.due_at)) && (v.schedule == null || workSchedule(v.schedule)) && (v.blocked == null || workRecord(v.blocked) && workUuid(v.blocked.wait_id)) && (v.actual_start === null || (workRecord(v.actual_start) && instant(v.actual_start.at) && zone(v.actual_start.original_timezone) && nullableId(v.actual_start.calendar_id))) && (v.submission === null || (workRecord(v.submission) && instant(v.submission.at) && zone(v.submission.original_timezone) && nullableId(v.submission.calendar_id) && results(v.submission.results))) && (v.review === null || (workRecord(v.review) && instant(v.review.at) && ["accepted", "returned"].includes(String(v.review.decision)) && checks(v.review.checks) && workUuid(v.review.actor_id))) && Array.isArray(v.history) && v.history.every(row => ref(row) && workRecord(row) && text(row.action) && text(row.state) && workUuid(row.actor_id) && instant(row.created_at) && workUuid(row.receipt_id)); }
const workStates = ["proposed", "assigned", "accepted", "in_progress", "submitted", "completed", "cancelled"];
const date = (v: unknown): v is string => typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v) && Number.isFinite(Date.parse(v)) && new Date(v).toISOString().slice(0, 10) === v;
function g0Item(v: unknown): v is WorkG0OpenItem { return workRecord(v) && workUuid(v.id) && workUuid(v.decision_id) && ["task", "risk"].includes(String(v.kind)) && text(v.title) && typeof v.note === "string" && workUuid(v.owner_id) && date(v.due_date) && workRecord(v.source) && ["question", "spec"].includes(String(v.source.kind)) && workUuid(v.source.id) && (v.task === null || (ref(v.task) && workStates.includes(String(v.task.state)))); }
export function parseProjectWork(v: unknown, scope: WorkScope): ProjectWorkView {
  if (!workRecord(v) || !(v.change_requests === undefined || Array.isArray(v.change_requests) && v.change_requests.every(item=>taskChange(item,scope))) || !ref(v.project) || !workRecord(v.project) || v.project.id !== scope.projectId || !text(v.project.name) || !workUuid(v.project.owner_id) || !text(v.project.visibility) || !revision(v.product_revision) || !instant(v.as_of) || !Array.isArray(v.members) || !v.members.every(row => workRecord(row) && workUuid(row.id) && text(row.name) && typeof row.can_write === "boolean") || !Array.isArray(v.tasks) || !v.tasks.every(task) || !unique(v.tasks.map(row => row.id)) || !(v.g0_open_items === undefined || (Array.isArray(v.g0_open_items) && v.g0_open_items.every(g0Item) && unique(v.g0_open_items.map(row => row.id)))) || !Array.isArray(v.updates) || !v.updates.every(row => ref(row) && row.revision === 1 && workRecord(row) && workUuid(row.actor_id) && text(row.fact_summary) && text(row.next_steps) && Array.isArray(row.task_refs) && row.task_refs.every(ref) && sources(row.sources, false) && instant(row.created_at) && workUuid(row.receipt_id))) throw new Error("本项目任务资料未完整取得，不能当作空列表。");
  return v as ProjectWorkView;
}
/** D812 (P239): a status update drafted by rules from the period's recorded facts; no model. */
export type StatusDraft = { version: "status-draft/v1"; project_id: string; as_of: string; since: string; first: boolean; can_publish: boolean; fact_summary: string; next_steps: string; task_refs: WorkRef[]; sources: WorkSource[]; basis: string };
export async function readStatusDraft(api: ProjectWorkApi, scope: WorkScope): Promise<StatusDraft> {
  // The dates in the text are written in the reader's own zone, like the rest of their pages (D799).
  let zone = ""; try { zone = Intl.DateTimeFormat().resolvedOptions().timeZone ?? ""; } catch { zone = ""; }
  const value = await api<StatusDraft>(`${workRoot(scope)}/project-work/status-draft?project_id=${encodeURIComponent(scope.projectId)}${zone ? `&timezone=${encodeURIComponent(zone)}` : ""}`);
  if (!value || value.version !== "status-draft/v1" || value.project_id !== scope.projectId || typeof value.fact_summary !== "string" || !value.fact_summary.trim()
    || typeof value.next_steps !== "string" || !value.next_steps.trim() || !Array.isArray(value.task_refs) || !Array.isArray(value.sources)) throw new Error("没能按当前事实起草，请稍后再试或手写。");
  return value;
}
/** The prompt the cadence rule gives 小Pai (P65), for drafting on demand from the form. */
export const statusDraftPrompt = "请按本项目当前事实起草一条项目周报：事实摘要、下一步和引用的任务。只准备一次确认候选，交我确认后发布；不发布，不改任务、计划、预测、承诺或任何状态，不新建任务。";
export async function readProjectWork(api: ProjectWorkApi, scope: WorkScope) { return parseProjectWork(await api<unknown>(`${workRoot(scope)}/project-work?project_id=${encodeURIComponent(scope.projectId)}`), scope); }
export function blankWorkLocal(scope: WorkScope): WorkLocal { return { schema_version: 1, scope: clone(scope), operation: "work.task.create", taskId: "", draft: {}, pending: null, receipt: null, completed: null }; }
export const workStorageKey = (scope: WorkScope) => `pdos.project-work.v1:${scope.principalId}:${scope.categoryId}:${scope.productId}:${scope.projectId}`;
export function restoreWorkLocal(v: unknown, scope: WorkScope): WorkLocal | null { if (!workRecord(v) || v.schema_version !== 1 || !workSame(v.scope, scope) || !workOperations.includes(v.operation as WorkOperation) || typeof v.taskId !== "string" || !workRecord(v.draft) || !Object.values(v.draft).every(item => typeof item === "string")) return null; if (v.pending !== null && (!workRecord(v.pending) || !validWorkCommand(v.pending.command, scope) || !["inputs", "preview", "execute"].includes(String(v.pending.stage)) || v.receipt !== null || v.completed !== null || (v.pending.stage !== "execute" && v.pending.command.payload.confirmation_token != null) || (v.pending.stage === "execute" && v.pending.command.operation !== "work.task.create" && typeof v.pending.command.payload.confirmation_token !== "string"))) return null; if (v.receipt !== null && (!validWorkCommand(v.completed, scope) || !workReceipt(v.receipt, v.completed) || v.pending !== null)) return null; if (v.completed !== null && v.receipt === null) return null; return clone(v as WorkLocal); }
// P253 step 2: a task whose recipient is its own assignee needs no separate check; submitting completes it.
export function ownTask(task: Pick<WorkTask, "assignee_id" | "recipient_id">): boolean { return !!task.assignee_id && task.recipient_id === task.assignee_id; }
// Accepting is folded into starting: the page offers "开始" straight from an assigned task.
export function taskActions(task: WorkTask, principal: string, projectOwner: string): WorkOperation[] { const result: WorkOperation[] = []; if ((principal === projectOwner && ["proposed", "assigned", "accepted", "in_progress"].includes(task.state)) || (task.owner_id === principal && ["proposed", "assigned"].includes(task.state))) result.push("work.task.assign"); if (task.assignee_id === principal) { if (["assigned", "accepted"].includes(task.state)) result.push("work.task.start"); if (task.state === "in_progress") result.push("work.task.submit"); } if (task.state === "submitted" && (task.recipient_id === principal || principal === projectOwner && task.recipient_unavailable === true)) result.push("work.task.review"); if ((principal===projectOwner && ["proposed","assigned","accepted","in_progress"].includes(task.state)) || (principal===task.assignee_id && ["accepted","in_progress"].includes(task.state))) result.push("work.task.revise"); return result; }
// D821: the owner reviews for a recipient who is deactivated or has left the project.
export const proxyReview = (task: WorkTask, principal: string, projectOwner: string) => task.state === "submitted" && principal === projectOwner && task.recipient_id !== principal && task.recipient_unavailable === true;
const reliefPath = (scope: WorkScope, tail: string) => `${workRoot(scope)}/project-work/${tail}?project_id=${encodeURIComponent(scope.projectId)}`;
export const objectToChange = (api: ProjectWorkApi, scope: WorkScope, task: WorkTask, reason: string) => api<{ id: string }>(reliefPath(scope, "objections"), { task_id: task.id, task_revision: task.revision, reason: reason.trim(), request_key: crypto.randomUUID() });
export const keepChange = (api: ProjectWorkApi, scope: WorkScope, objectionId: string, reason: string) => api<{ id: string }>(reliefPath(scope, `objections/${objectionId}/keep`), { reason: reason.trim(), request_key: crypto.randomUUID() });
export const setStatusDelegate = (api: ProjectWorkApi, scope: WorkScope, delegateId: string | null) => api<WorkStatusDelegation>(reliefPath(scope, "status-delegate"), { delegate_id: delegateId, request_key: crypto.randomUUID() });
