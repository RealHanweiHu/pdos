import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url)), webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(process.env.PDOS_WEB_DEPENDENCIES ?? webRoot, "package.json"));
const ts = dependency("typescript");
const cache = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return new Proxy({}, { get: (_, key) => String(key) });
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename); cache.set(filename, loaded);
  loaded.require = specifier => specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => null })
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText, filename);
  return loaded.exports;
}
const lib = load(path.join(directory, "lib/run-decisions.ts"));
const { questionOwners } = load(path.join(webRoot, "src/features/categories/preproject/proposal-item-table.tsx"));

const me = "11111111-1111-4111-8111-111111111111", category = "22222222-2222-4222-8222-222222222222", runId = "33333333-3333-4333-8333-333333333333";
const event = n => `${String(n).repeat(8)}-${String(n).repeat(4)}-4${String(n).repeat(3)}-8${String(n).repeat(3)}-${String(n).repeat(12)}`;
const command = (n, operation = "proposal.item.patch") => ({ command_id: event(n), idempotency_key: `agent:${runId}:model:call:${n}`, category_id: category, product_id: null, operation, expected_revision: 2, source_read_set: [], payload: { proposal_id: event(9), prepared_by_run_id: runId, candidate_digest: "a".repeat(64), title: `候选${n}` } });
const candidate = (n, extra = {}) => ({ event_id: event(n), sequence: n, operation: "proposal.item.patch", write_tier: "T0", kind: null, package: true, separate_reason: null, command: command(n), ...extra });
const run = (candidates, extra = {}) => ({ run_id: runId, goal: "整理合成立项书\n【当前页面：立项书】", status: "completed", error_code: null, reading_token: "completed:0", created_at: "2026-11-09T01:00:00Z", scope: "category", category: { id: category, name: "合成品类" }, product_id: null, proposal_id: null, project_id: null, questions: [], question_sequence: null, needs_review: false, candidates, more_candidates: false, ...extra });
const page = (runs, extra = {}) => ({ version: "personal-run-decisions/v1", principal_id: me, as_of: "2026-11-09T02:00:00Z", runs, total_runs: runs.length, candidate_count: runs.reduce((t, r) => t + r.candidates.length, 0), question_count: runs.reduce((t, r) => t + r.questions.length, 0), truncated: false, unavailable_runs: 0, ...extra });

test("the run read refuses a foreign, partial or widened page instead of showing nothing to decide", () => {
  const item = run([candidate(1), candidate(2, { package: false, separate_reason: "named_decision", write_tier: "T2", command: null })]);
  assert.equal(lib.parseRunDecisions(page([item]), me).runs.length, 1);
  assert.throws(() => lib.parseRunDecisions(page([item]), event(7)));
  assert.throws(() => lib.parseRunDecisions(page([item], { candidate_count: 1 }), me));
  assert.throws(() => lib.parseRunDecisions(page([item], { total_runs: 2 }), me));
  // A named (T2) item may never arrive as a package item with a command.
  assert.throws(() => lib.parseRunDecisions(page([run([candidate(1, { write_tier: "T2" })])]), me));
  // A package command must belong to the run's own category.
  assert.throws(() => lib.parseRunDecisions(page([run([candidate(1, { command: { ...command(1), category_id: event(8) } })])]), me));
  assert.equal(lib.runTitle(item.goal), "整理合成立项书");
});

test("all package items are selected by default and a deep link preselects only that version", () => {
  const item = run([candidate(1), candidate(2), candidate(3, { package: false, separate_reason: "separate_entry", command: null })]);
  assert.deepEqual(lib.initialSelection(item, null), [event(1), event(2)]);
  assert.deepEqual(lib.initialSelection(item, event(2)), [event(2)]);
  assert.deepEqual(lib.initialSelection(item, event(3)), []);
  const href = lib.decideHref(runId, event(2));
  assert.deepEqual(lib.decideTarget(href.slice(1)), { runId, eventId: event(2) });
  assert.equal(lib.decideTarget("?area=work&decide=not-a-run"), null);
});

test("each selected item is previewed on its own; a failed or altered preview stays out of the package", async () => {
  const item = run([candidate(1), candidate(2), candidate(3), candidate(4, { package: false, separate_reason: "named_decision", write_tier: "T2", command: null })]);
  const calls = [];
  const api = async (route, body) => {
    calls.push([route, body]);
    if (body.command_id === event(2)) throw Object.assign(new Error("立项书版本已变化。"), { status: 409 });
    if (body.command_id === event(3)) return { command: { ...body, payload: { ...body.payload, title: "被改动", confirmation_token: "t3" } }, review: {}, expires_at: "2099-01-01T00:00:00Z" };
    return { command: { ...body, payload: { ...body.payload, confirmation_token: "t1" } }, review: { effect: "保存一条修订" }, expires_at: "2099-01-01T00:00:00Z" };
  };
  const { previews, failures } = await lib.previewPackage(api, item, [event(1), event(2), event(3), event(4)]);
  assert.deepEqual(calls.map(([route]) => route), Array(3).fill(`v1/categories/${category}/commands/preview`));
  assert.deepEqual(calls.map(([, body]) => body), [command(1), command(2), command(3)]);
  assert.deepEqual(previews.map(entry => entry.eventId), [event(1)]);
  assert.equal(previews[0].command.payload.confirmation_token, "t1");
  assert.deepEqual(failures.map(entry => [entry.eventId, entry.message]), [[event(2), "立项书版本已变化。"], [event(3), "预览与原候选不一致，请刷新后重新核对。"]]);
});

test("the package posts each item's own token and accepts only a complete per-item result", async () => {
  const item = run([candidate(1), candidate(2)]);
  const previews = [1, 2].map(n => ({ eventId: event(n), operation: "proposal.item.patch", command: { ...command(n), payload: { ...command(n).payload, confirmation_token: `t${n}` } }, review: {}, expiresAt: "2099-01-01T00:00:00Z" }));
  const sent = [];
  const result = { run_id: runId, items: [{ event_id: event(1), operation: "proposal.item.patch", status: "adopted", receipt: { id: event(5), operation: "proposal.item.patch", subject_id: event(9), subject_type: "proposal" } }, { event_id: event(2), operation: "proposal.item.patch", status: "failed", error: { code: "VERSION_CONFLICT", reason: "base_version_moved", message: "条目版本已变化" } }], adopted: 1, refused: 0, failed: 1, unknown: 0, not_attempted: 0 };
  const value = await lib.confirmPackage(async (route, body) => { sent.push([route, body]); return result; }, item, previews);
  assert.equal(sent[0][0], `v1/categories/${category}/agent-runs/${runId}/candidates/confirm`);
  assert.deepEqual(sent[0][1].items.map(entry => [entry.event_id, entry.command.payload.confirmation_token]), [[event(1), "t1"], [event(2), "t2"]]);
  assert.equal(value.adopted, 1);
  assert.throws(() => lib.parsePackageResult({ ...result, items: [...result.items].reverse() }, runId, previews));
  assert.throws(() => lib.parsePackageResult({ ...result, adopted: 2, failed: 0 }, runId, previews));
  assert.throws(() => lib.parsePackageResult({ ...result, items: [result.items[0]] }, runId, previews));
  await assert.rejects(lib.confirmPackage(async () => result, { ...item, category: null, scope: "personal" }, previews));
});

test("question owners list only people who can read the proposal (D337)", () => {
  const people = [{ id: "a", name: "甲", can_read_proposal: true }, { id: "b", name: "乙", can_read_proposal: false }, { id: "c", name: "丙" }];
  assert.deepEqual(questionOwners(people).map(person => person.id), ["a", "c"]);
});

test("status update candidate (D480 / P144) validates bound command and carries Chinese label", () => {
  const { boundCandidateCommand, candidateLabels } = load(path.join(webRoot, "src/lib/domain-candidate.ts"));
  assert.equal(candidateLabels["work.status_update.create"], "项目周报");
  const statusCmd = {
    command_id: event(6),
    idempotency_key: `agent:${runId}:model:${event(7)}:0`,
    category_id: category,
    product_id: event(8),
    operation: "work.status_update.create",
    expected_revision: 3,
    source_read_set: [{ artifact_id: event(9), expected_revision: 1 }],
    payload: {
      project_id: event(5),
      sources: [{ kind: "artifact", id: event(9), revision: 1, position: "line:1;quote_sha256:" + "a".repeat(64) }],
      reason: "汇总本周进展",
      fact_summary: "EVT 首轮样机上电正常",
      next_steps: "推进高低温测试",
      task_refs: [],
    },
  };
  assert.equal(boundCandidateCommand(statusCmd, category, runId, event(6), "status_update"), true);
  assert.equal(boundCandidateCommand({ ...statusCmd, idempotency_key: "manual-key-1234" }, category, runId, event(6), "status_update"), false);
});

test("D797: a card is titled by its proposal or project and how much waits there, not by the shared prompt", () => {
  const goal = "请抽取这份客户原件里的全部需求，并写入立项书的需求清单。";
  const run = (subject, candidates = 3, questions = 0) => ({ goal, subject, candidates: Array(candidates).fill({}), questions: Array(questions).fill({}) });
  assert.equal(lib.decisionTitle(run({ kind: "proposal", id: "p", title: "[资格评测] RFQ-A2" })), "[资格评测] RFQ-A2 · 3 项待确认");
  assert.equal(lib.decisionTitle(run({ kind: "project", id: "p", title: "A3" }, 1, 2)), "A3 · 3 项待确认");
  // A personal run, an older server, or a run that only needs review keeps the goal.
  for (const item of [run(null), run(undefined), run({ kind: "proposal", id: "p", title: "  " }), run({ kind: "proposal", id: "p", title: "RFQ" }, 0, 0)])
    assert.equal(lib.decisionTitle(item), lib.runTitle(goal));
});

test("D798: 忽略 writes the inbox's own run state, and folded packages are listed but not counted", () => {
  const item = { run_id: "33333333-3333-4333-8333-333333333333", reading_token: "completed:0", inbox: { revision: 2, followed: true } };
  assert.deepEqual(lib.setAsideBody(item, true, "key"), { kind: "run", target_id: item.run_id, expected_revision: 2, observed_token: "completed:0", mark_read: true, archived: true, followed: true, request_key: "key" });
  // 恢复 keeps 关注 as it was; a run that never had a state starts from revision 0.
  assert.equal(lib.setAsideBody(item, false, "key").archived, false);
  assert.deepEqual(lib.setAsideBody({ run_id: item.run_id, reading_token: "waiting_input:1" }, true, "k"), { kind: "run", target_id: item.run_id, expected_revision: 0, observed_token: "waiting_input:1", mark_read: true, archived: true, followed: false, request_key: "k" });
  assert.equal(lib.inboxStatesPath, "v1/personal/inbox/states");
  assert.deepEqual([{}, { aged: false, superseded_by: null }, { aged: true }, { superseded_by: item.run_id }].map(lib.listedRun), [true, true, false, false]);

  const React = dependency("react"), { renderToStaticMarkup } = dependency("react-dom/server");
  const { RunDecisions } = load(path.join(directory, "run-decisions.tsx"));
  const run = (id, title, extra = {}) => ({ run_id: id, goal: "请抽取这份客户原件里的全部需求", subject: { kind: "proposal", id: "p-" + title, title }, status: "completed", error_code: null, reading_token: "completed:0", created_at: "2026-11-28T08:00:00Z", scope: "category", category: { id: "c", name: "合成品类" }, product_id: null, proposal_id: null, project_id: null, questions: [{ id: "q", question: "合成问题", why: "", options: [], allow_free_text: true }], question_sequence: 1, needs_review: false, candidates: [], more_candidates: false, inbox: { revision: 0, followed: false }, aged: false, superseded_by: null, ...extra });
  const html = renderToStaticMarkup(React.createElement(RunDecisions, { api: async () => ({}), focus: null, onOpenRun() {}, onChanged() {}, agedDays: 14, setAsideCount: 3,
    runs: [run("a", "RFQ-A"), run("b", "RFQ-B"), run("a-old", "RFQ-A 旧包", { superseded_by: "a" }), run("z", "RFQ-Z 很早", { aged: true })],
    setAside: [{ run_id: "s", goal: "已收起的那一包", created_at: "2026-11-27T08:00:00Z", category: null, reading_token: "completed:0", inbox: { revision: 1, followed: false } }] }));
  assert.match(html, /全部忽略/);
  assert.match(html, /同一立项书还有 1 包较早的候选/);
  assert.match(html, /超过 14 天未处理的候选（1 包，不计入待决定）/);
  assert.match(html, /已忽略（3 包）/);
  assert.match(html, /只列出最近 1 包，其余可在收件箱的“已归档”里找到。/);
  assert.match(html, /恢复/);
  // The earlier package sits inside the fold right after its lead card, not among the cards.
  assert.ok(html.indexOf("RFQ-A 旧包") > html.indexOf("同一立项书还有 1 包较早的候选"));
  assert.ok(html.indexOf("RFQ-B ·") > html.indexOf("RFQ-A 旧包"));
  // Nothing waiting but something set aside: the section still shows so it can be restored.
  const onlyAside = renderToStaticMarkup(React.createElement(RunDecisions, { api: async () => ({}), focus: null, onOpenRun() {}, onChanged() {}, runs: [],
    setAside: [{ run_id: "s", goal: "已收起的那一包", created_at: "2026-11-27T08:00:00Z", category: null, reading_token: "completed:0", inbox: { revision: 1, followed: false } }] }));
  assert.match(onlyAside, /已忽略（1 包）/);
  assert.doesNotMatch(onlyAside, /全部忽略/);
});

test("D426: an older page carries where the next one starts, and the list offers it", () => {
  const item = run([candidate(1)]);
  assert.equal(lib.olderRunDecisionsPath("2026-11-09T01:00:00+00:00"), "v1/personal/run-decisions?before=2026-11-09T01%3A00%3A00%2B00%3A00");
  const more = lib.parseOlderRunDecisions(page([item], { truncated: true, next_before: "2026-11-09T01:00:00Z" }));
  assert.deepEqual([more.runs.length, more.nextBefore], [1, "2026-11-09T01:00:00Z"]);
  assert.equal(lib.parseOlderRunDecisions(page([item], { truncated: false, next_before: "2026-11-09T01:00:00Z" })).nextBefore, null);
  for (const bad of [null, page([item], { version: "x" }), page([item], { next_before: "昨天" }), page([item, item])])
    assert.throws(() => lib.parseOlderRunDecisions(bad), /更早的待决定运行未完整取得/);

  const React = dependency("react"), { renderToStaticMarkup } = dependency("react-dom/server");
  const { RunDecisions } = load(path.join(directory, "run-decisions.tsx"));
  const props = { api: async () => ({}), focus: null, onOpenRun() {}, onChanged() {}, runs: [item] };
  assert.match(renderToStaticMarkup(React.createElement(RunDecisions, { ...props, older: "2026-11-09T01:00:00Z" })), /已列出最近 1 个需要你决定的运行，还有更早的。[\s\S]*查看更早/);
  // P290: every card on the first page may have been replaced by a later one; the rest stays reachable.
  assert.match(renderToStaticMarkup(React.createElement(RunDecisions, { ...props, runs: [], older: "2026-11-09T01:00:00Z" })), /最近的运行里没有需要你决定的，还有更早的。[\s\S]*查看更早/);
  assert.doesNotMatch(renderToStaticMarkup(React.createElement(RunDecisions, props)), /查看更早/);
});

test("D424: a run waiting on this round is answered in place, through the conversation's entry", () => {
  const questions = [
    { id: "market", question: "目标市场？", why: "决定认证", options: [{ value: "eu", label: "欧洲" }, { value: "other", label: "其他" }], allow_free_text: true },
    { id: "volume", question: "年量？", why: "", options: [], allow_free_text: true },
  ];
  const waiting = run([], { status: "waiting_input", questions, question_sequence: 7 });
  assert.equal(lib.answerableHere(waiting), true);
  for (const extra of [{ status: "completed" }, { question_sequence: null }, { questions: [{ ...questions[0], id: "" }] }])
    assert.equal(lib.answerableHere({ ...waiting, ...extra }), false);
  // A free-text question drops the generic "other" choice; typing is the other answer.
  assert.deepEqual(lib.answerOptions(questions[0]).map(option => option.value), ["eu"]);
  const { path: sent, body } = lib.answerRequest(waiting, { market: "eu", volume: " 5万 " }, "key-1");
  assert.equal(sent, `v1/categories/${category}/agent-runs/${runId}/answers`);
  assert.deepEqual(body, { answers: { market: "eu", volume: "5万" }, question_sequence: 7, idempotency_key: "key-1" });
  assert.equal(lib.answerRequest({ ...waiting, category: null }, { market: "eu", volume: "1" }, "k").path, `v1/personal/agent-runs/${runId}/answers`);
  assert.throws(() => lib.answerRequest(waiting, { market: "eu" }, "k"), /请回答全部问题/);

  const React = dependency("react"), { renderToStaticMarkup } = dependency("react-dom/server");
  const { RunDecisions } = load(path.join(directory, "run-decisions.tsx"));
  const props = { api: async () => ({}), focus: null, onOpenRun() {}, onChanged() {} };
  const here = renderToStaticMarkup(React.createElement(RunDecisions, { ...props, runs: [waiting] }));
  assert.match(here, /欧洲/);
  assert.match(here, /aria-label="回答：年量？"/);
  assert.match(here, /提交回答/);
  assert.doesNotMatch(here, />其他</);
  const elsewhere = renderToStaticMarkup(React.createElement(RunDecisions, { ...props, runs: [{ ...waiting, question_sequence: null }] }));
  assert.match(elsewhere, /回答问题/);
  assert.doesNotMatch(elsewhere, /提交回答/);
});

test("P290: cards of several runs are previewed and confirmed run by run; one lost answer does not stop the rest", async () => {
  const other = "00000000-0000-4000-8000-000000000777", otherEvent = "00000000-0000-4000-8000-000000000778";
  const first = run([candidate(1)]), base = candidate(2);
  const second = { ...run([{ ...base, event_id: otherEvent }]), run_id: other };
  const firstId = first.candidates[0].event_id, calls = [];
  const api = async (url, body) => {
    calls.push(url);
    if (url.endsWith("/preview")) return { command: { ...body, payload: { ...body.payload, confirmation_token: "t".repeat(24) } }, review: { effect: "保存" }, expires_at: "2099-01-01T00:00:00Z" };
    if (url.includes(first.run_id)) throw new Error("Failed to fetch");
    return { run_id: other, adopted: 1, refused: 0, failed: 0, unknown: 0, not_attempted: 0, items: body.items.map(item => ({ event_id: item.event_id, operation: item.command.operation, status: "adopted", receipt: { id: "r", operation: item.command.operation } })) };
  };
  const groups = await lib.previewTogether(api, [first, second], [firstId, otherEvent]);
  assert.deepEqual(groups.map(group => group.previews.length), [1, 1]);
  const results = await lib.confirmTogether(api, groups);
  assert.equal(results[0].result, null); assert.match(results[0].error, /连接中断/);
  assert.equal(results[1].result.adopted, 1);
  assert.equal(calls.filter(url => url.endsWith("/candidates/confirm")).length, 2);
  // A run with nothing selected is not asked at all.
  assert.equal((await lib.previewTogether(api, [first, second], [otherEvent])).length, 1);
  await assert.rejects(lib.previewTogether(api, [first], Array.from({ length: lib.TOGETHER_LIMIT + 1 }, (_, n) => String(n))), /最多/);
});
