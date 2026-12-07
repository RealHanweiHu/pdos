import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Installed compiler only; no Next build, service or external data.
const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
const cache = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const mod = new Module(filename); cache.set(filename, mod);
  mod.require = specifier => specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  mod._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true,
  } }).outputText, filename);
  return mod.exports;
}
const { accessSummary, welcomeNext, stepPaiContext, TrackCard, SystemManual, OnboardingHint, GettingStartedRestore } = load(path.join(directory, "getting-started.tsx"));
const { validGuideAction, safeGuideHref, firstReadyPrompt } = load(path.join(webRoot, "src/lib/getting-started.ts"));
const { coreOperatingGuides, pageHints, roleOperatingManuals } = load(path.join(webRoot, "src/lib/getting-started-manual.ts"));
const category = "11111111-1111-4111-8111-111111111111", proposal = "22222222-2222-4222-8222-222222222222";
const step = (key, state, extra = {}) => ({ key, title: key, why: `${key} 的原因`, state, reason: null, action: null, pai: null, ...extra });
const view = (patch = {}) => ({
  revision: 0,
  welcome: { seen: false, name: "合成产品经理", administrator: false, role: null, default_home: "work",
    pai_status: { ready: true, state: "ready", label: "小Pai 已就绪", reason: null }, access: [] },
  tracks: [], show_card: false, updated_at: null, ...patch,
});

test("only one own-state action passes the BFF gate", () => {
  assert.ok(validGuideAction({ expected_revision: 0, action: "welcome_seen" }));
  for (const track of ["admin", "product", "project_owner", "member", "management"]) {
    assert.ok(validGuideAction({ expected_revision: 2, action: "dismiss_track", track }), track);
  }
  for (const hint of ["proposal_editor", "project_tasks", "run_decisions", "settings_admin"]) {
    assert.ok(validGuideAction({ expected_revision: 2, action: "hint_seen", hint }), hint);
  }
  assert.ok(validGuideAction({ expected_revision: 3, action: "restore" }));
  for (const bad of [
    { expected_revision: 0, action: "dismiss_track" },
    { expected_revision: 0, action: "dismiss_track", track: "owner" },
    { expected_revision: 0, action: "hint_seen" },
    { expected_revision: 0, action: "hint_seen", hint: "unknown_hint" },
    { expected_revision: 0, action: "welcome_seen", track: "product" },
    { expected_revision: 0, action: "welcome_seen", hint: "proposal_editor" },
    { expected_revision: -1, action: "welcome_seen" },
    { expected_revision: 0, action: "welcome_seen", owner_id: category },
    { expected_revision: 0, action: "complete_step" },
    null, [],
  ]) assert.equal(validGuideAction(bad), false, JSON.stringify(bad));
});

test("guide links stay inside the app", () => {
  assert.equal(safeGuideHref(`?area=category&category=${category}`), `?area=category&category=${category}`);
  assert.equal(safeGuideHref(`/categories/${category}/proposals/${proposal}`), `/categories/${category}/proposals/${proposal}`);
  for (const bad of ["https://evil.example", "//evil.example", "javascript:alert(1)", "?a=<b>", `/categories/${category}/members`]) assert.equal(safeGuideHref(bad), null, bad);
});

test("welcome names owned categories, access levels, and all five tracks", () => {
  assert.match(accessSummary(view()), /还没有任何品类的权限/);
  const access = [{ category_id: category, name: "便携充气泵", level: "product_management", level_label: "产品管理", owner: true },
    { category_id: proposal, name: "空气净化器", level: "read", level_label: "只读", owner: false }];
  assert.equal(accessSummary(view({ welcome: { ...view().welcome, access } })),
    "你是「便携充气泵」的负责人。你可以访问：「便携充气泵」（产品管理）、「空气净化器」（只读）。");
  assert.match(welcomeNext(view({ tracks: [{ key: "admin", completed: false, steps: [] }] })), /邀请同事/);
  assert.match(welcomeNext(view({ tracks: [{ key: "product", completed: false, steps: [] }] })), /第一份立项书/);
  assert.match(welcomeNext(view({ tracks: [{ key: "project_owner", completed: false, steps: [] }] })), /采用计划/);
  assert.match(welcomeNext(view({ tracks: [{ key: "member", completed: false, steps: [] }] })), /承接任务/);
  assert.match(welcomeNext(view({ tracks: [{ key: "management", completed: false, steps: [] }] })), /驾驶舱/);
  assert.match(welcomeNext(view()), /要我干活/);
});

test("firstReadyPrompt respects pai_status and skips dismissed or completed tracks", () => {
  const readyStep = step("category_materials", "ready", { pai: { kind: "category", category_id: category, category_name: "充气泵", prompt: "帮我调研充气泵" } });
  const active = view({ tracks: [{ key: "product", title: "产品经理起步", dismissed: false, completed: false, steps: [readyStep] }] });
  assert.equal(firstReadyPrompt(active), "帮我调研充气泵");
  assert.equal(firstReadyPrompt({ ...active, welcome: { ...active.welcome, pai_status: { ready: false, state: "model_disabled", label: "小Pai 暂未开通", reason: "未启用" } } }), null);
  assert.equal(firstReadyPrompt({ ...active, tracks: [{ ...active.tracks[0], dismissed: true }] }), null);
});

test("问小Pai prefills category, project, and personal scopes without sending", () => {
  const pai = { kind: "proposal", category_id: category, category_name: "便携充气泵", prompt: "起草立项书" };
  const context = stepPaiContext(step("first_proposal", "ready", { pai }));
  assert.equal(context.categoryId, category);
  assert.equal(context.material.kind, "proposal");
  assert.equal(context.material.request.prompt, "起草立项书");
  const projectPai = { kind: "work_item", category_id: category, category_name: "便携充气泵", product_id: proposal, project_id: proposal, project_name: "A3 充气泵", prompt: "整理进展" };
  const projectCtx = stepPaiContext(step("first_progress_update", "ready", { pai: projectPai }));
  assert.equal(projectCtx.projectId, proposal);
  assert.equal(projectCtx.projectName, "A3 充气泵");
  assert.equal(projectCtx.material.request.prompt, "整理进展");
  const personalCtx = stepPaiContext(step("first_pai_question", "ready", { pai: { kind: "personal", prompt: "我手上有哪些任务？" } }));
  assert.equal(personalCtx.categoryId, "");
  assert.equal(personalCtx.material.request.prompt, "我手上有哪些任务？");
  assert.equal(stepPaiContext(step("x", "ready")), null);
});

test("the card shows state words, admin optional links, waiting reasons and no action on finished steps", () => {
  const track = { key: "product", title: "产品经理起步", dismissed: false, completed: false, steps: [
    step("category_materials", "done", { how: ["不应显示"], action: { href: `?area=category&category=${category}`, label: "打开品类" } }),
    step("first_proposal", "ready", { how: ["点新建立项书", "一次确认保存"], action: { href: `?area=category&category=${category}&focus=proposals`, label: "新建立项书" },
      pai: { kind: "proposal", category_id: category, category_name: "便携充气泵", prompt: "起草" } }),
    step("first_g0_submit", "waiting", { reason: "先起草一份立项书。" }),
  ] };
  const html = renderToStaticMarkup(React.createElement(TrackCard, { track, busy: false, onDismiss() {}, onAskPai() {}, onToggleManual() {} }));
  assert.match(html, /1 \/ 3/);
  assert.match(html, /帮助/);
  assert.match(html, /操作步骤/);
  assert.match(html, /点新建立项书/);
  assert.doesNotMatch(html, /不应显示/);
  assert.match(html, /已完成/); assert.match(html, /可以做/); assert.match(html, /等别人/);
  assert.match(html, /先起草一份立项书。/);
  assert.match(html, /新建立项书/); assert.match(html, /问小Pai/);
  assert.doesNotMatch(html, /打开品类/);
  assert.equal((html.match(/问小Pai/g) ?? []).length, 1);
  assert.equal(typeof GettingStartedRestore, "function");
  assert.equal(typeof OnboardingHint, "function");

  const adminTrack = { key: "admin", title: "工作区管理员起步", dismissed: false, completed: false, steps: [
    step("pai_ready", "ready", { action: { href: "?area=settings&settings=pai", label: "配置小Pai" } }),
  ] };
  const adminHtml = renderToStaticMarkup(React.createElement(TrackCard, { track: adminTrack, busy: false, onDismiss() {}, onAskPai() {} }));
  assert.match(adminHtml, /以后再说/);
  assert.match(adminHtml, /工作日历/);
});

test("system operating manual and page hints cover all roles with plain wording (no T0/T1/T2)", () => {
  const html = renderToStaticMarkup(React.createElement(SystemManual, { trackKeys: ["product", "project_owner", "member"] }));
  assert.match(html, /帮助与操作指南/);
  assert.match(html, /一次确认/); assert.match(html, /本人签批/);
  assert.match(html, /产品经理 · 从品类到立项/);
  assert.match(html, /项目负责人 · 开局四步/);
  assert.match(html, /项目成员 \/ 工程师 · 接活与交付/);
  const allCopy = [
    ...coreOperatingGuides.map(item => `${item.title} ${item.body}`),
    ...Object.values(roleOperatingManuals).flatMap(item => [item.title, item.summary, ...item.steps]),
    ...Object.values(pageHints).map(item => `${item.label} ${item.text}`),
  ].join("\n");
  assert.doesNotMatch(allCopy, /\bT[012]\b/);
  assert.doesNotMatch(allCopy, /具名决定|办理说明|候选确认/);
});


test("acknowledging a hint uses the latest revision on conflict and only accepts persisted state", async () => {
  const { saveGuideHint } = load(path.join(webRoot, "src/lib/getting-started.ts"));
  const original = view({ seen_hints: [] });
  const revisions = [];
  async function api(_path, body) {
    if (!body) return { ...original, revision: 1, seen_hints: ["settings_admin"] };
    revisions.push(body.expected_revision);
    if (!body.expected_revision) throw Object.assign(new Error("conflict"), { status: 409 });
    return { ...original, revision: 2, seen_hints: ["settings_admin", body.hint] };
  }
  assert.deepEqual((await saveGuideHint(api, original, "project_tasks")).seen_hints,
    ["settings_admin", "project_tasks"]);
  assert.deepEqual(revisions, [0, 1]);
  await assert.rejects(saveGuideHint(async () => original, original, "project_tasks"));
  await assert.rejects(saveGuideHint(async () => { throw new Error("offline"); }, original, "project_tasks"), /offline/);
});
