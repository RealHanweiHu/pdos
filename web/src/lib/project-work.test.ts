import assert from "node:assert/strict";
import test from "node:test";
import { ownTask, blankWorkLocal, mergeWorkOutcomes, newWorkCommand, parseProjectWork, parseWorkPayload, restoreWorkLocal, runProjectWorkRequest, taskActions, validWorkCommand, workPrepared, workSemantic, workStorageKey, type ProjectWorkApi, type WorkCommand, type WorkOperation, type WorkPayload, type WorkPending, type WorkScope, type WorkTask } from "./project-work";

// Transport substitutes establish no actual task, qualification or database fact.
const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const scope: WorkScope = { categoryId: id(1), productId: id(2), projectId: id(3), principalId: id(4) };
const source = { id: id(5), revision: 1, kind: "artifact" as const, position: "line:1;quote_sha256:" + "a".repeat(64) };
const at = "2030-10-17T12:00:00.123456Z";
function payload(operation: WorkOperation): WorkPayload { const common = { project_id: scope.projectId, sources: [source], reason: "本人按实际来源办理", task: { id: id(6), revision: 2 } }; if (operation === "work.task.create") { const { task: _task, ...rest } = common; void _task; return { ...rest, title: "人工任务", goal: "取得可核对的输出", outcomes: [{ key: "report", text: "测试报告", required: true }], plan_task: null }; } if (operation === "work.task.assign") return { ...common, assignee_id: scope.principalId, recipient_id: id(7) }; if (operation === "work.task.accept") return common; if (operation === "work.task.start") return { ...common, actual_at: at, original_timezone: "Asia/Shanghai", calendar_id: null }; if (operation === "work.task.submit") return { ...common, actual_at: at, original_timezone: "Asia/Shanghai", calendar_id: null, results: [{ key: "report", text: "部分结果待补", status: "partial", sources: [source] }] }; if (operation === "work.task.review") return { ...common, decision: "returned", actual_at: at, original_timezone: "Asia/Shanghai", calendar_id: null, checks: [{ key: "report", decision: "unknown", reason: "关键附件尚未收到" }] }; const { task: _task, ...rest } = common; void _task; return { ...rest, fact_summary: "本周完成部分实测", next_steps: "补齐缺失附件", task_refs: [common.task] }; }
const command = (operation: WorkOperation = "work.task.accept") => newWorkCommand(scope, 3, operation, payload(operation));
const inputs = (c: WorkCommand) => ({ payload: workSemantic(c.operation, c.payload), required_source_read_set: c.source_read_set, review: { operation: c.operation, before: { revision: 2 }, after: { note: "实际领域预览" } } });
const preview = (c: WorkCommand) => ({ command: { ...structuredClone(c), payload: { ...structuredClone(c.payload), confirmation_token: "explicit-common-confirmation-substitute" } }, confirmation_token: "explicit-common-confirmation-substitute", expires_at: "2099-01-01T00:00:00Z", review: inputs(c).review });

test("manual draft creation uses actual inputs then one T0 save without confirmation", async () => { const c = command("work.task.create"), routes: string[] = [], stages: WorkPending[] = []; const result = await runProjectWorkRequest(async <T>(route: string) => { routes.push(route); return (route.endsWith("/inputs") ? inputs(c) : { id: id(20), operation: c.operation, subject_id: id(21), subject_revision: 1, subject_type: "task" }) as T; }, { stage: "inputs", command: c }, scope, value => stages.push(value), () => true); assert.equal(result?.stage, "saved"); assert.deepEqual(routes, [`v1/categories/${scope.categoryId}/products/${scope.productId}/project-work/inputs`, `v1/categories/${scope.categoryId}/commands`]); assert.equal(stages[0].stage, "execute"); });
for (const operation of ["work.task.assign", "work.task.accept", "work.task.start", "work.task.submit", "work.task.review", "work.status_update.create"] as WorkOperation[]) test(`${operation} stops after common T1 preview until a substantive confirmation`, async () => { const c = command(operation), calls: string[] = []; const result = await runProjectWorkRequest(async <T>(route: string) => { calls.push(route); return (route.endsWith("/inputs") ? inputs(c) : preview(c)) as T; }, { stage: "inputs", command: c }, scope, () => {}, () => true); assert.equal(result?.stage, "preview"); assert.equal(calls.length, 2); assert.ok(calls[1].endsWith("/commands/preview")); });
test("acceptance carries no promise (D853)", () => { const accept = parseWorkPayload(payload("work.task.accept"), "work.task.accept", scope); assert.equal("promised_at" in accept, false); assert.equal("promise" in accept, false); });
test("explicit actual time preserves microseconds and cannot be naive or unknown", () => { assert.deepEqual(workSemantic("work.task.start", payload("work.task.start")), workSemantic("work.task.start", { ...payload("work.task.start"), actual_at: "2030-10-17T20:00:00.123456+08:00" })); assert.throws(() => parseWorkPayload({ ...payload("work.task.start"), actual_at: "2030-10-17T12:00" }, "work.task.start", scope)); assert.throws(() => parseWorkPayload({ ...payload("work.task.start"), original_timezone: "made-up-zone" }, "work.task.start", scope)); });
test("exact original source versions and client-injected policy facts are rejected", () => { assert.throws(() => newWorkCommand(scope, 3, "work.task.accept", { ...payload("work.task.accept"), sources: [source, { ...source, revision: 2 }] }), /两个版本/); for (const field of ["ready", "actor_id", "state", "qualified"]) assert.throws(() => parseWorkPayload({ ...payload("work.task.accept"), [field]: true }, "work.task.accept", scope)); });
test("result sources are optional, and a supplied reference must pin an artifact version", () => {
  const submit = (status: string, sources: unknown[]) => parseWorkPayload({
    ...payload("work.task.submit"), results: [{ key: "report", text: "测试报告", status, sources }],
  }, "work.task.submit", scope);
  for (const status of ["present", "partial", "missing"]) assert.doesNotThrow(() => submit(status, []));
  assert.doesNotThrow(() => submit("present", [source]));
  assert.throws(() => submit("present", [{ ...source, revision: 0 }]));
});
test("preview verifies the original key/version/readset and requires the actual T1 token and deadline", () => { const c = command(), pending: WorkPending = { stage: "preview", command: c, inputs: inputs(c) as never }; assert.ok(workPrepared(preview(c), pending, scope)); for (const fault of ["idempotency_key", "expected_revision", "source_read_set"] as const) { const changed = preview(c); (changed.command as Record<string, unknown>)[fault] = fault === "expected_revision" ? 4 : fault === "source_read_set" ? [] : id(90); assert.equal(workPrepared(changed, pending, scope), null); } assert.equal(workPrepared({ ...preview(c), expires_at: null }, pending, scope), null); assert.equal(workPrepared({ ...preview(c), expires_at: "2000-01-01T00:00:00Z" }, pending, scope), null); });
test("unknown execution is never retried automatically; explicit replay preserves exact body/key/token", async () => { const c = preview(command()).command, original = structuredClone(c), calls: unknown[] = []; let first = true; const api: ProjectWorkApi = async <T>(_route: string, body?: unknown) => { calls.push(body); if (first) { first = false; throw new Error("response lost"); } return { id: id(20), operation: c.operation, subject_id: id(21), subject_revision: 3, subject_type: "task" } as T; }; const pending: WorkPending = { stage: "execute", command: c }; await assert.rejects(runProjectWorkRequest(api, pending, scope, () => assert.fail(), () => true)); assert.equal(calls.length, 1); assert.equal((await runProjectWorkRequest(api, pending, scope, () => assert.fail(), () => true))?.stage, "saved"); assert.deepEqual(c, original); assert.deepEqual(calls, [original, original]); });
test("stage persistence failure prevents a T0 or T1 irreversible save", async () => { const c = command("work.task.create"), calls: string[] = []; await assert.rejects(runProjectWorkRequest(async <T>(route: string) => { calls.push(route); return inputs(c) as T; }, { stage: "inputs", command: c }, scope, () => { throw new Error("storage unavailable"); }, () => true), /storage unavailable/); assert.equal(calls.length, 1); });
test("D895: a verified save is reported even when the page moved on while it was in flight", async () => { const c = preview(command()).command, heard: string[] = []; let active = true; const receipt = { id: id(20), operation: c.operation, subject_id: id(21), subject_revision: 3, subject_type: "task" }; assert.equal(await runProjectWorkRequest(async <T>() => { active = false; return receipt as T; }, { stage: "execute", command: c }, scope, () => assert.fail(), () => active, false, (value, saved) => heard.push(`${value.id}:${saved.command_id}`)), null); assert.deepEqual(heard, [`${id(20)}:${c.command_id}`]); heard.length = 0; await runProjectWorkRequest(async <T>() => ({ id: "not-a-receipt" }) as T, { stage: "execute", command: c }, scope, () => assert.fail(), () => false, false, () => heard.push("wrong")); assert.deepEqual(heard, []); });
test("disposing a scope after inputs prevents the later preview", async () => { const c = command(); let active = true, calls = 0; assert.equal(await runProjectWorkRequest(async <T>() => { calls++; active = false; return inputs(c) as T; }, { stage: "inputs", command: c }, scope, () => assert.fail(), () => active), null); assert.equal(calls, 1); });
test("restoration is a pure read and binds principal, category, product and project", () => { const local = blankWorkLocal(scope), c = preview(command()).command; local.pending = { stage: "execute", command: c }; assert.deepEqual(restoreWorkLocal(local, scope), local); for (const field of ["principalId", "categoryId", "productId", "projectId"] as const) { const other = { ...scope, [field]: id(99) }; assert.equal(restoreWorkLocal(local, other), null); assert.notEqual(workStorageKey(scope), workStorageKey(other)); } });
test("P270: the project owner revises a started task and can always review submitted tasks", () => { const t = { id: id(6), state: "in_progress", assignee_id: id(4), recipient_id: id(7), owner_id: id(9) } as WorkTask; assert.ok(taskActions(t, id(9), id(9)).includes("work.task.revise")); assert.ok(taskActions({ ...t, state: "accepted" }, id(9), id(9)).includes("work.task.revise")); assert.equal(taskActions({ ...t, state: "in_progress" }, id(8), id(9)).includes("work.task.revise"), false); const submitted = { ...t, state: "submitted" } as WorkTask; assert.ok(taskActions(submitted, id(9), id(9)).includes("work.task.review")); assert.ok(taskActions(submitted, id(7), id(9)).includes("work.task.review")); assert.equal(taskActions(submitted, id(8), id(9)).includes("work.task.review"), false); });
test("task permissions keep assigner, assignee and recipient actions distinct", () => { const t = { id: id(6), state: "assigned", assignee_id: id(4), recipient_id: id(7), owner_id: id(8) } as WorkTask; assert.deepEqual(taskActions(t, id(4), id(9)), ["work.task.start"]); assert.deepEqual(taskActions({ ...t, state: "in_progress" }, id(4), id(9)), ["work.task.submit", "work.task.revise"]); assert.ok(taskActions({ ...t, state: "in_progress" }, id(9), id(9)).includes("work.task.assign")); assert.equal(taskActions({ ...t, state: "in_progress" }, id(8), id(9)).includes("work.task.assign"), false); assert.equal(ownTask(t), false); assert.equal(ownTask({ ...t, recipient_id: id(4) }), true); assert.deepEqual(taskActions(t, id(7), id(9)), []); assert.deepEqual(taskActions(t, id(8), id(9)), ["work.task.assign"]); assert.deepEqual(taskActions({ ...t, state: "submitted" }, id(7), id(9)), ["work.task.review"]); assert.deepEqual(taskActions({ ...t, state: "completed" }, id(4), id(9)), []); });
test("reading failure or partial shape never becomes an empty success", () => { const view = { project: { id: scope.projectId, revision: 1, name: "实际项目", owner_id: id(4), visibility: "category" }, product_revision: 3, members: [], tasks: [], updates: [], as_of: at }; assert.equal(parseProjectWork(view, scope).tasks.length, 0); assert.throws(() => parseProjectWork({ ...view, tasks: undefined }, scope)); assert.throws(() => parseProjectWork(view, { ...scope, projectId: id(99) })); });

const g0 = { id: id(90), decision_id: id(91) };
test("a G0 task draft binds its fixed item and decision with an empty artifact read set", async () => {
  const c = newWorkCommand(scope, 3, "work.task.create", { ...payload("work.task.create"), sources: [], g0_open_item: g0 });
  assert.deepEqual(c.source_read_set, []); assert.deepEqual(c.payload.g0_open_item, g0); assert.ok(validWorkCommand(c, scope));
  const routes: string[] = [];
  const saved = await runProjectWorkRequest(async <T>(route: string) => { routes.push(route); return (route.endsWith("/inputs") ? inputs(c) : { id: id(92), operation: c.operation, subject_id: id(93), subject_revision: 1, subject_type: "task" }) as T; }, { stage: "inputs", command: c }, scope, () => {}, () => true);
  assert.equal(saved?.stage, "saved"); assert.equal(routes.length, 2); assert.equal(routes.some(route => route.endsWith("/preview")), false);
  assert.deepEqual(newWorkCommand(scope, 3, "work.task.create", { ...payload("work.task.create"), sources: [], g0_open_item: null }).source_read_set, []);
  for (const value of [{ id: g0.id }, { ...g0, approved: true }]) assert.throws(() => newWorkCommand(scope, 3, "work.task.create", { ...payload("work.task.create"), sources: [], g0_open_item: value }));
  assert.deepEqual(workSemantic("work.task.create", payload("work.task.create")), workSemantic("work.task.create", { ...payload("work.task.create"), g0_open_item: null }));
});
test("task commands can omit artifacts and still bind their task version", () => {
  const actualTask = { id: id(6), revision: 2, g0_open_item: g0 } as WorkTask;
  for (const operation of ["work.task.assign", "work.task.accept", "work.task.start", "work.task.submit", "work.task.review"] as WorkOperation[]) {
    const body: WorkPayload = { ...payload(operation), sources: [] };
    if (operation === "work.task.submit") body.results = [{ key: "report", text: "尚缺", status: "missing", sources: [] }];
    assert.doesNotThrow(() => newWorkCommand(scope, 3, operation, body, actualTask));
    const ordinary = newWorkCommand(scope, 3, operation, body);
    assert.deepEqual(ordinary.source_read_set, []);
    assert.deepEqual(ordinary.payload.task, { id: actualTask.id, revision: actualTask.revision });
    assert.throws(() => newWorkCommand(scope, 3, operation, { ...body, task: { id: actualTask.id } }));
  }
  const status = newWorkCommand(scope, 3, "work.status_update.create", { ...payload("work.status_update.create"), sources: [] });
  assert.deepEqual(status.source_read_set, []);
  const submitted = newWorkCommand(scope, 3, "work.task.submit", { ...payload("work.task.submit"), sources: [], results: [{ key: "report", text: "报告已提供", status: "present", sources: [source] }] }, actualTask);
  assert.deepEqual(submitted.source_read_set, [{ artifact_id: source.id, expected_revision: source.revision }]);
});
test("empty-source G0 request restoration is structural and exact unknown-save replay keeps old revision and key", async () => {
  const actualTask = { id: id(6), revision: 2, g0_open_item: g0 } as WorkTask, original = preview(newWorkCommand(scope, 3, "work.task.accept", { ...payload("work.task.accept"), sources: [] }, actualTask)).command;
  const local = blankWorkLocal(scope); local.taskId = actualTask.id; local.draft = { g0OpenItem: JSON.stringify(g0) }; local.pending = { stage: "execute", command: original };
  const restored = restoreWorkLocal(local, scope); assert.deepEqual(restored, local); const calls: unknown[] = [];
  await runProjectWorkRequest(async <T>(_route: string, body?: unknown) => { calls.push(body); return { id: id(92), operation: original.operation, subject_id: actualTask.id, subject_revision: 3, subject_type: "task" } as T; }, restored!.pending!, scope, () => assert.fail(), () => true);
  assert.deepEqual(calls, [original]); assert.deepEqual((original.payload as WorkPayload).task, { id: actualTask.id, revision: 2 });
  const artifact = command(); artifact.source_read_set = []; assert.equal(validWorkCommand(artifact, scope), false);
});
test("G0 project reads validate fixed decisions, date-only deadlines and task links without closing risk", () => {
  const view = { project: { id: scope.projectId, revision: 1, name: "实际项目", owner_id: id(4), visibility: "category" }, product_revision: 3, members: [], tasks: [], updates: [], as_of: at, g0_open_items: [{ ...g0, kind: "risk", title: "保留风险", note: "待独立处置", owner_id: id(4), due_date: "2030-10-20", source: { kind: "question", id: id(94) }, task: { id: id(6), revision: 3, state: "completed" } }] };
  assert.equal(parseProjectWork(view, scope).g0_open_items![0].kind, "risk");
  for (const invalid of [{ ...view.g0_open_items[0], due_date: "2030-02-30" }, { ...view.g0_open_items[0], source: { kind: "artifact", id: id(94) } }, { ...view.g0_open_items[0], task: { id: id(6), revision: 0, state: "completed" } }]) assert.throws(() => parseProjectWork({ ...view, g0_open_items: [invalid] }, scope));
  assert.throws(() => parseProjectWork({ ...view, g0_open_items: [view.g0_open_items[0], view.g0_open_items[0]] }, scope));
});

test("checked plan sources remain readable through execution", () => {
  const plan = {id:id(81),revision:1};
  const task:WorkTask = {
    id:id(6),version_id:id(82),revision:2,state:"assigned",title:"泵性能报告",goal:"核对泵性能",
    outcomes:[{key:"report",text:"性能报告",required:true}],owner_id:id(4),assignee_id:id(7),recipient_id:id(4),
    plan_task:plan,checked_plan_source:{key:"pump_performance",framework:{id:id(83),revision:2},task:plan},
    sources:[],actual_start:null,submission:null,review:null,history:[],
  };
  const view = {project:{id:scope.projectId,revision:2,name:"合成泵项目",owner_id:id(4),visibility:"private"},
    product_revision:1,members:[],tasks:[task],updates:[],as_of:at};
  assert.equal(parseProjectWork(view,scope).tasks[0].id,task.id);
  const acceptance = newWorkCommand(scope,1,"work.task.accept",
    {project_id:scope.projectId,task:{id:task.id,revision:2},sources:[],reason:"本人承接"},task);
  assert.deepEqual(acceptance.source_read_set,[]);
  assert.equal(parseProjectWork({...view,tasks:[{...task,checked_plan_source:undefined}]},scope).tasks[0].checked_plan_source, undefined);
  assert.throws(()=>parseProjectWork({...view,tasks:[{...task,checked_plan_source:{...task.checked_plan_source,task:{...plan,revision:2}}}]},scope));
});


test("task cancellation keeps the cancelled task and its record", () => {
  const cancellation={actor_id:id(4),recorded_at:at,reason:"取消"};
  const task:WorkTask={id:id(6),version_id:id(82),revision:3,state:"cancelled",title:"保留任务",goal:"原目标",
    outcomes:[{key:"report",text:"原成果",required:true}],owner_id:id(4),assignee_id:id(7),recipient_id:id(4),
    plan_task:null,sources:[source],actual_start:null,submission:null,review:null,history:[],cancellation};
  const view={project:{id:scope.projectId,revision:1,name:"合成泵",owner_id:id(4),visibility:"category"},
    product_revision:1,members:[],tasks:[task],updates:[],as_of:at};
  assert.equal(parseProjectWork(view,scope).tasks[0].state,"cancelled");
  assert.deepEqual(taskActions(task,id(4),id(4)),[]);
  assert.throws(()=>parseProjectWork({...view,tasks:[{...task,cancellation:null}]},scope));
  const body={project_id:scope.projectId,task:{id:task.id,revision:2},sources:[source],reason:"取消",action:"cancel"};
  assert.ok(parseWorkPayload(body,"work.task.revise",scope));
  assert.throws(()=>parseWorkPayload({...body,title:"修改原任务"},"work.task.revise",scope));
});


test("merge keeps distinct meanings when legacy tasks share a local outcome key",()=>{
  const first={id:id(6),revision:2,outcomes:[{key:"deliverable",text:"Pump operating conditions",required:true}]};
  const second={...first,id:id(70),revision:3,outcomes:[{key:"deliverable",text:"Frozen specification package",required:true}]};
  const result=mergeWorkOutcomes([first,second]);
  assert.equal(result.outcomes.length,2);
  assert.deepEqual(result.outcomes.map(item=>item.text),["Pump operating conditions","Frozen specification package"]);
  assert.equal(new Set(result.outcomes.map(item=>item.key)).size,2);
  assert.deepEqual(result.links,[{task:{id:second.id,revision:3},source_key:"deliverable",target_key:result.outcomes[1].key}]);
});
