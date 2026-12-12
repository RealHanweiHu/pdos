import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url)), webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(process.env.PDOS_WEB_DEPENDENCIES ?? webRoot, "package.json"));
const ts = dependency("typescript"), React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");
let hooks = null;
/* eslint-disable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps -- Isolated component state harness; SSR delegates unchanged. */
const reactShim = { ...React, useMemo(factory, dependencies) { return hooks ? factory() : React.useMemo(factory, dependencies); }, useCallback(callback, dependencies) { return hooks ? callback : React.useCallback(callback, dependencies); }, useState(initial) {
  if (!hooks) return React.useState(initial);
  const own = hooks, index = own.index++;
  if (!(index in own.values)) own.values[index] = typeof initial === "function" ? initial() : initial;
  return [own.values[index], next => { own.values[index] = typeof next === "function" ? next(own.values[index]) : next; }];
}, useEffect(callback, dependencies) { if (!hooks) return React.useEffect(callback, dependencies); hooks.effects.push(callback); } };
/* eslint-enable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps */
const cache = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename); cache.set(filename, loaded);
  loaded.require = specifier => specifier === "react" ? reactShim
    : specifier === "next/dynamic" ? { __esModule: true, default: loader => { const m = String(loader).match(/["'](\.[^"']+)["']/); const mod = m ? load(path.resolve(path.dirname(filename), m[1])) : {}; const exp = String(loader).match(/\.([A-Za-z0-9_]+)\s*\)/)?.[1]; return (exp && mod[exp]) || mod.ProjectProfessional || mod.default || Object.values(mod)[0] || (() => null); } }
    : specifier === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : specifier === "./project-build-summary" ? { ProjectBuildSummary: props => React.createElement("div", { "data-project-build-summary": props.projectId }) }
    : specifier === "@/features/shell/workspace" ? { Workspace: props => React.createElement("div", { "data-editor-panel": props.embeddedPanel, "data-product": props.fixedProductId }) }
    : specifier.startsWith("@/") ? load(path.join(webRoot, "src", specifier.slice(2)))
    : specifier.startsWith(".") ? load(path.resolve(path.dirname(filename), specifier)) : dependency(specifier);
  loaded._compile(ts.transpileModule(readFileSync(filename, "utf8"), { fileName: filename, compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2017, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText, filename);
  return loaded.exports;
}
const presentation = load(path.join(webRoot, "src/features/projects/lib/project-presentation.ts"));
const { ProjectList } = load(path.join(directory, "project-list.tsx"));
const { ProjectDirectoryView, healthSegments, directoryView, directoryViewSearch } = load(path.join(directory, "project-directory-view.tsx"));
const { ProjectWorkspace } = load(path.join(directory, "project-workspace.tsx"));
const { projectView, professionalViews, moreViewPanels, viewPanels } = load(path.join(directory, "..", "..", "lib", "project-workspace-navigation.ts"));
const { ProjectCockpit } = load(path.join(directory, "project-cockpit.tsx"));
const { ProjectProfessional } = load(path.join(directory, "project-professional.tsx"));
const { ProjectActivity } = load(path.join(directory, "project-activity.tsx"));
function entry(id, owner = "me", earliest = "2026-10-24T00:00:00Z", latest = "2026-10-28T00:00:00Z") {
  return { category: { id: "cat", name: "合成品类" }, product: { id: "model", name: "合成型号" },
    project: { id, name: `合成项目 ${id}`, owner_id: owner, owner_name: "合成负责人", status: "active", purpose: "用途", scope: "范围", visibility: "category", revision: 1,
      source_status: "current", created_at: "2026-10-17T00:00:00Z", definition: { id: "definition", title: "固定定义", revision: 1 },
      plan_state: "available", plan: { id: "plan", revision: 1, forecast: { earliest_finish: earliest, latest_finish: latest } }, work_packages: [], task_count: 0 }, openItems: [], openItemsError: "" };
}
const entries = [entry("one"), entry("two", "other")];
function elements(tree, predicate) {
  if (!tree || typeof tree !== "object") return [];
  if (Array.isArray(tree)) return tree.flatMap(item => elements(item, predicate));
  return [...(predicate(tree) ? [tree] : []), ...elements(tree.props?.children, predicate)];
}
function driver(Component, props) {
  const state = { index: 0, values: [], effects: [] };
  return { render() { hooks = state; state.index = 0; state.effects = []; try { return Component(props); } finally { hooks = null; } }, setProps(next) { props = { ...props, ...next }; }, mount() { return state.effects.map(effect => effect()); } };
}
const tick = () => new Promise(resolve => setImmediate(resolve));
const markup = tree => renderToStaticMarkup(tree);

test("project filters retain the authorized identity, and ownership is not inferred from visibility", () => {
  assert.deepEqual(presentation.filterProjects(entries, { query: "", categoryId: "", ownerId: "me" }).map(e => e.project.id), ["one"]);
  assert.deepEqual(presentation.filterProjects(entries, { query: "two", categoryId: "cat", ownerId: "" }).map(e => e.project.id), ["two"]);
  assert.equal(presentation.filterProjects(entries, { query: "", categoryId: "other", ownerId: "" }).length, 0);
});
test("missing stage templates do not become a six-stage plan or a health decision", () => {
  const before = structuredClone(entries), groups = presentation.groupProjects(entries, "stage");
  assert.equal(groups.length, 1); assert.equal(groups[0].label, "阶段未采用");
  assert.deepEqual(entries, before);
});
test("unknown, single-sided and reversed finish bounds cannot be drawn as a fabricated interval", () => {
  const axis = presentation.forecastAxis(entries); assert.ok(axis);
  assert.ok(presentation.forecastPosition(entries[0], axis).width > 0);
  assert.equal(presentation.forecastPosition(entry("single", "me", null), axis), null);
  assert.equal(presentation.forecastPosition(entry("reverse", "me", "2026-10-29", "2026-10-24"), axis), null);
  const unavailable = entry("unavailable"); unavailable.project.plan_state = "unavailable";
  assert.equal(presentation.forecastAxis([unavailable]), null);
  assert.deepEqual(presentation.projectForecast(entry("invalid", "me", "bad date", null)), { earliest: null, latest: null });
});
test("the approved three views use one authorized read set and open the correct project or plan", async () => {
  const calls = [], opened = [];
  const component = driver(ProjectList, { principalId: "me", onOpenProject: (...scope) => opened.push(["project", ...scope]), onOpenPlan: (...scope) => opened.push(["plan", ...scope]), api: async (path, body) => { calls.push({ path, body }); return { items: entries, next_cursor: null, unavailable_count: 0, as_of: "2026-10-17T00:00:00Z" }; } });
  component.render(); component.mount(); await tick();
  const page = driver(ProjectDirectoryView, component.render().props);
  let tree = page.render(); assert.match(markup(tree), /合成项目 one/); assert.match(markup(tree), /合成项目 two/);
  assert.doesNotMatch(markup(tree), /我负责的|项目数据说明|读取于/);
  const viewButtons = () => elements(tree, e => e.type === "button" && e.props["aria-pressed"] !== undefined);
  viewButtons()[1].props.onClick(); tree = page.render(); 
  elements(tree, e => e.type === "button" && e.props.className === undefined && elements(e, child => child.type === "h2").length > 0)[0].props.onClick();
  assert.deepEqual(opened.pop(), ["project", "cat", "one"]);
  viewButtons()[2].props.onClick(); tree = page.render();
  for (const label of ["基线", "预测", "实际"]) assert.ok(markup(tree).includes(label));
  // Timeline: one row per project; the project name opens the project and the dates open the plan.
  const { ProjectTimeline, timelineOf } = load(path.join(directory, "project-timeline.tsx"));
  const timeline = elements(tree, e => e.type?.name === "ProjectTimeline")[0].props;
  assert.deepEqual(timeline.entries.map(item => item.project.name), ["合成项目 one", "合成项目 two"]);
  // Only the forecast range was read, so only it is drawn: no baseline or actual is guessed.
  const { marks, spread } = timelineOf(timeline.entries[0]);
  assert.deepEqual(marks.map(mark => mark.kind), ["forecast"]); assert.match(marks[0].label, /10-24 — 10-28/);
  assert.deepEqual(spread, ["2026-10-24", "2026-10-28"]);
  const drawn = ProjectTimeline(timeline), button = start => elements(drawn, e => e.type === "button" && e.props["aria-label"]?.startsWith(start))[0];
  button("查看「合成项目 one」的计划").props.onClick(); assert.deepEqual(opened.pop(), ["plan", "cat", "one"]);
  button("合成项目 two").props.onClick(); assert.deepEqual(opened.pop(), ["project", "cat", "two"]);
  assert.equal(elements(tree, e => e.props?.draggable).length, 0);
  assert.deepEqual(calls.map(call => call.path), ["v1/personal/projects?page_size=100"]);
});
test("the timeline keeps the three times apart and never draws a reversed or missing date", () => {
  const dates = { 基线: { label: "10月20日" }, 预测: { label: "10月24日 — 10月28日" }, 实际: { label: "未知" } };
  const base = { phase: "工程验证", lead: "合成负责人", next: null, gateDates: "", note: "" };
  const page = driver(ProjectDirectoryView, { initialView: "时间轴", onOpenProject() {}, onOpenPlan() {}, entries: [
    { ...base, id: "a", name: "甲", health: "正常", dates, milestones: { baseline: "2026-10-20T00:00:00Z", forecastEarliest: "2026-10-24T00:00:00Z", forecastLatest: "2026-10-28T00:00:00Z", actual: null } },
    { ...base, id: "b", name: "乙", health: null, dates, milestones: { baseline: null, forecastEarliest: "2026-10-29T00:00:00Z", forecastLatest: "2026-10-24T00:00:00Z", actual: null } },
  ] });
  const tree = page.render(), lanes = elements(tree, e => e.type?.name === "Swimlanes")[0].props.lanes;
  assert.deepEqual(lanes[0].items.map(item => [item.id, item.tone]), [["baseline", "neutral"], ["forecast", "info"]]);
  assert.deepEqual(lanes[1].items, []); assert.match(lanes[1].sub, /日期未知/);
  // Health summary counts an unread health as 未知, not 正常.
  const health = elements(tree, e => e.type?.name === "StackedBar")[0].props.segments;
  assert.deepEqual(health.map(item => [item.label, item.value]), [["正常", 1], ["未知", 1]]);
  // U7: the bar and the rows use the project's own health wording, worst first; no second set of names.
  assert.deepEqual(healthSegments([{ health: "正常" }, { health: "有风险" }, { health: "有阻塞" }, { health: "有风险" }, { health: "待核对" }, { health: null }]).map(item => [item.label, item.value, item.tone]),
    [["有阻塞", 1, "danger"], ["有风险", 2, "warning"], ["正常", 1, "success"], ["待核对", 1, "hollow"], ["未知", 1, "hollow"]]);
  // U12: the open view is named in the address; 列表 is the bare address.
  assert.equal(directoryView("?area=projects&tab=board"), "看板"); assert.equal(directoryView("?area=projects"), undefined);
  assert.equal(directoryViewSearch("?area=projects", "驾驶舱"), "?area=projects&tab=cockpit"); assert.equal(directoryViewSearch("?area=projects&tab=cockpit", "列表"), "?area=projects");
  const empty = driver(ProjectDirectoryView, { initialView: "时间轴", onOpenProject() {}, onOpenPlan() {}, entries: [{ ...base, id: "c", name: "丙", health: null, dates }] });
  assert.match(markup(empty.render()), /还没有带日期的里程碑/);
});
test("project names can open while stage details are still loading using one full read", async () => {
  let finish;
  const calls = [], opened = [];
  const page = { items: entries, next_cursor: null, unavailable_count: 0 };
  const component = driver(ProjectList, {
    principalId: "me", hintProjects: entries, onOpenProject: (...ids) => opened.push(ids),
    api: path => { calls.push(path); return new Promise(resolve => { finish = resolve; }); },
  });
  component.render(); component.mount(); await tick();
  const tree = component.render();
  assert.match(markup(tree), /正在读取项目阶段和计划/);
  assert.deepEqual(calls, ["v1/personal/projects?page_size=100"]);
  elements(tree, e => e.type === "button" && e.props.className === "workspace-row" && markup(e).includes(entries[0].project.name))[0].props.onClick();
  assert.deepEqual(opened, [[entries[0].category.id, entries[0].project.id]]);
  finish(page); await tick();
  assert.doesNotMatch(markup(component.render()), /正在读取项目阶段和计划/);
});
test("project read errors retain retry without masquerading as an empty portfolio", async () => {
  let fail = true; const calls = [];
  const component = driver(ProjectList, { onOpenProject() {}, api: async (path, body) => { calls.push({ path, body }); if (fail) throw new Error("合成读取失败"); return { items: entries, next_cursor: null, unavailable_count: 0 }; } });
  component.render(); component.mount(); await tick(); let tree = component.render();
  assert.match(markup(tree), /合成读取失败/); assert.doesNotMatch(markup(tree), /暂无可见项目/);
  fail = false; elements(tree, e => e.props?.children === "重新读取")[0].props.onClick();
  component.render(); component.mount(); await tick(); tree = component.render();
  assert.match(markup(tree), /合成项目 one/); assert.match(markup(tree), /合成项目 two/);
  assert.ok(calls.every(call => call.body === undefined));
});
test("directory identity changes hide prior entries before the next read completes", async () => {
  const component = driver(ProjectList, { principalId: "me", onOpenProject() {}, api: async () => ({ items: entries, next_cursor: null, unavailable_count: 0 }) });
  component.render(); component.mount(); await tick(); assert.match(markup(component.render()), /合成项目 one/);
  component.setProps({ principalId: "other" });
  const html = markup(component.render()); assert.match(html, /正在读取/); assert.doesNotMatch(html, /合成项目 one/);
});
test("P258 / D858: 会议 and 计划 are no tabs of their own — old links open the overview and 任务", () => {
  assert.equal(projectView("meetings"), "now"); assert.equal(projectView("plan"), "tasks");
  const props = { entry: entries[0], api: async () => ({}), session: { name: "合成人员", principal_id: "me" }, today: "2026-10-17", readVersion: 3, initialView: "now", onBack() {}, onOpenWorkbench() {} };
  const html = markup(driver(ProjectWorkspace, props).render());
  assert.doesNotMatch(html, /会议/); assert.doesNotMatch(html, /project-tab-plan/);
});
test("workspace retains Build and commitments, separates maturity, and all execution links keep project scope", () => {
  const props = { entry: entries[0], api: async () => {}, session: { name: "合成人员", principal_id: "me" }, today: "2026-10-17", readVersion: 3, initialView: "now", onBack() {}, onOpenWorkbench() {} };
  const component = driver(ProjectWorkspace, props); let tree = component.render();
  // D37 ⑦: the overview is one server read model; Build and key commitments render from it in the same screen.
  const overview = elements(tree, e => e.type?.name === "ProjectOverviewView")[0]; assert.ok(overview);
  assert.deepEqual(overview.props.scope, { categoryId: "cat", productId: "model", projectId: "one" });
  assert.equal(overview.props.api, props.api); assert.equal(overview.props.readVersion, 3); assert.equal(overview.props.principalId, "me");
  overview.props.onOpen("plan", "commitments"); tree = component.render();
  assert.equal(elements(tree, e => e.props?.id === "project-tab-tasks")[0].props["aria-selected"], true);
  assert.equal(elements(tree, e => e.type === "button" && e.props["aria-pressed"] === true && e.props.children === "外部等待").length, 1);
  overview.props.onOpen("unknown-view"); tree = component.render();
  assert.equal(elements(tree, e => e.props?.id === "project-tab-tasks")[0].props["aria-selected"], true);
  for (const anchor of elements(tree, e => e.type === "a")) {
    const params = new URLSearchParams(anchor.props.href); assert.equal(params.get("project"), "one"); assert.equal(params.get("product"), "model");
  }
  elements(tree, e => e.props?.id === "project-tab-gates")[0].props.onClick(); tree = component.render();
  const governance = elements(tree, e => e.type?.name === "ProjectGovernance")[0]; assert.ok(governance); assert.equal(governance.props.projectId, "one"); assert.equal(governance.props.categoryId, "cat");
  assert.doesNotMatch(markup(tree), /EVT|DVT|PVT|READY|BLOCKED/);
  elements(tree, e => e.props?.id === "project-tab-builds")[0].props.onClick(); tree = component.render();
  const summary = elements(tree, e => e.props?.projectId === "one" && e.props?.principalId === "me")[0]; assert.ok(summary); assert.equal(summary.props.api, props.api); assert.equal(summary.props.categoryId, "cat"); assert.equal(summary.props.productId, "model"); assert.equal(summary.props.readVersion, 3);
});
test("one real activity stream occupies the overview main column and leaves when the tab changes", () => {
  const props = { entry: entries[0], api: async () => {}, session: { name: "本人", principal_id: "me" }, today: "2026-10-18", readVersion: 5, initialView: "now", onBack() {}, onOpenWorkbench() {} };
  const component = driver(ProjectWorkspace, props); let tree = component.render();
  const activity = elements(tree, e => e.type === ProjectActivity); assert.equal(activity.length, 1);
  const overview = elements(tree, e => e.type?.name === "ProjectOverviewView")[0];
  assert.equal(elements(overview.props.children, e => e.type === ProjectActivity).length, 1);
  overview.props.onWriteUpdate(); tree = component.render();
  assert.equal(elements(tree, e => e.props?.["aria-label"] === "写项目周报").length, 1);
  assert.equal(activity[0].props.api, props.api); assert.equal(activity[0].props.readVersion, 5); assert.deepEqual(activity[0].props.scope, { categoryId: "cat", productId: "model", projectId: "one", principalId: "me" });
  assert.doesNotMatch(markup(tree), /项目已建立|更早的更新可进入工作与计划查看/);
  elements(tree, e => e.props?.id === "project-tab-tasks")[0].props.onClick(); tree = component.render(); assert.equal(elements(tree, e => e.type === ProjectActivity).length, 0);
  elements(tree, e => e.props?.id === "project-tab-now")[0].props.onClick();
  const updated = entry("next"); updated.category.id = "next-cat"; updated.product.id = "next-model"; const nextApi = async () => {};
  component.setProps({ entry: updated, api: nextApi, session: { name: "另一人", principal_id: "other" }, readVersion: 6 }); tree = component.render();
  const next = elements(tree, e => e.type === ProjectActivity); assert.equal(next.length, 1); assert.equal(next[0].props.api, nextApi); assert.equal(next[0].props.readVersion, 6); assert.deepEqual(next[0].props.scope, { categoryId: "next-cat", productId: "next-model", projectId: "next", principalId: "other" });
});
test("cockpit delegates activity to the workspace instead of appending a duplicate stream, preserving refresh inputs", async () => {
  const calls = [], api = async (path, body) => { calls.push({ path, body }); return { items: [entries[0]], next_cursor: null, unavailable_count: 0 }; };
  const session = { name: "本人", principal_id: "me" }, onOpenWorkbench = () => {}, component = driver(ProjectCockpit, { api, session, location: { area: "cockpit", categoryId: "cat", projectId: "one" }, onOpenProject() {}, onOpenOverview() {}, onOpenWorkbench });
  component.render(); component.mount(); await tick(); let tree = component.render();
  assert.equal(tree.type, ProjectWorkspace); assert.equal(elements(tree, e => e.type === ProjectActivity).length, 0); assert.equal(tree.props.api, api); assert.equal(tree.props.session, session); assert.equal(tree.props.onOpenWorkbench, onOpenWorkbench); assert.equal(tree.props.readVersion, 0);
  tree.props.onRefresh(); assert.equal(component.render().type, ProjectWorkspace); component.mount(); await tick(); tree = component.render(); assert.equal(tree.type, ProjectWorkspace); assert.equal(tree.props.readVersion, 1); assert.ok(calls.every(call => call.body === undefined));
});
test("professional summaries retain explicit project scope while maintenance is mounted only on demand", () => {
  const scope = { api: async () => {}, categoryId: "cat", productId: "model", projectId: "one", principalId: "me", readVersion: 9 };
  for (const [view, panel, componentName] of [["prep", "build", "ProjectBuildEngineering"], ["prep", "manufacturing", "ProjectManufacturingPreparation"], ["builds", "pilots", "ProjectPilots"], ["review", "packages", "ProjectReleasePackages"], ["review", "external", "ProjectExternalHandoffs"]]) {
    const component = driver(ProjectProfessional, { ...scope, view, initialPanel: panel });
    let tree = component.render();
    const summary = elements(tree, e => e.type?.name === componentName)[0];
    assert.ok(summary); assert.deepEqual(summary.props, scope);
    assert.equal(elements(tree, e => e.props?.embeddedPanel).length, 0);
    // D40: long professional forms open on demand in the shared drawer.
    elements(tree, e => e.props?.["aria-haspopup"] === "dialog")[0].props.onClick();
    tree = component.render();
    const editor = elements(tree, e => e.props?.embeddedPanel === panel)[0];
    assert.ok(editor); assert.equal(editor.props.fixedProductId, scope.productId); assert.equal(editor.props.projectId, scope.projectId); assert.equal(editor.props.categoryId, scope.categoryId);
    editor.props.onSaved(); tree = component.render();
    assert.equal(elements(tree, e => e.type?.name === componentName)[0].props.readVersion, scope.readVersion + 1);
    assert.equal(elements(tree, e => e.props?.embeddedPanel === panel)[0].key, editor.key);
  }
});
test("the main project view delegates professional work without losing scope across tab changes", () => {
  const props = { entry: entries[0], api: async () => {}, session: { name: "本人", principal_id: "me" }, today: "2026-10-18", readVersion: 7, onBack() {}, onOpenWorkbench() {} };
  const component = driver(ProjectWorkspace, props); let tree = component.render();
  assert.equal(elements(tree, e => e.type === ProjectProfessional).length, 0);
  elements(tree, e => e.props?.id === "project-tab-prep")[0].props.onClick(); tree = component.render();
  const pane = elements(tree, e => e.type === ProjectProfessional)[0];
  assert.equal(pane.props.projectId, "one"); assert.equal(pane.props.productId, "model"); assert.equal(pane.props.categoryId, "cat"); assert.equal(pane.props.principalId, "me"); assert.equal(pane.props.api, props.api);
  elements(tree, e => e.props?.id === "project-tab-now")[0].props.onClick(); tree = component.render();
  const retained = elements(tree, e => e.props?.className === "professionalSlot")[0];
  assert.equal(retained.props.hidden, true); assert.equal(elements(retained, e => e.type === ProjectProfessional).length, 1);
});
test("a project issue is one tab away and starting a trial retains the owner's project", () => {
  const api = async () => {};
  const workspace = driver(ProjectWorkspace, {
    entry: entries[0], api, session: { principal_id: "me" }, readVersion: 0,
    today: "2026-11-29", onBack() {}, onOpenWorkbench() {},
  });
  const issuesTab = elements(workspace.render(), e => e.props?.id === "project-tab-issues")[0];
  assert.equal(issuesTab.props.role, "tab");
  issuesTab.props.onClick();
  const professional = elements(workspace.render(), e => e.type === ProjectProfessional)[0];
  const projectIssues = elements(driver(ProjectProfessional, professional.props).render(),
    e => e.type?.name === "ProjectIssues")[0];
  assert.equal(projectIssues.props.path, "v1/products/model/projects/one/tracking");

  for (const owner of [true, false]) {
    const view = driver(ProjectProfessional, { ...professional.props, view: "builds", canCreateBuild: owner });
    const summary = elements(view.render(), e => e.type?.name === "ProjectBuildSummary")[0];
    if (owner) {
      summary.props.onCreate();
      const editor = elements(view.render(), e => e.props?.embeddedPanel === "build")[0];
      assert.deepEqual([editor.props.categoryId, editor.props.fixedProductId, editor.props.projectId],
        ["cat", "model", "one"]);
    } else {
      assert.equal(summary.props.onCreate, undefined);
    }
  }
});
test("without a project the cockpit area opens the 项目 page's 驾驶舱 view instead of count cards", async () => {
  const component = driver(ProjectCockpit, { api: async () => ({ items: [entries[0]], next_cursor: null, unavailable_count: 0 }), session: { name: "本人", principal_id: "me" }, location: { area: "cockpit", categoryId: "", projectId: "" }, onOpenProject() {}, onOpenOverview() {}, onOpenWorkbench() {} });
  component.render(); component.mount(); await tick(); const tree = component.render();
  assert.equal(tree.type, ProjectList); assert.equal(tree.props.initialView, "驾驶舱"); assert.equal(tree.props.principalId, "me");
});
test("cockpit identity, category, project and API changes synchronously hide prior private reads", async () => {
  const pending = [], api = path => new Promise(resolve => pending.push({ path, resolve }));
  const props = { api, session: { name: "本人", principal_id: "me" }, location: { area: "cockpit", categoryId: "cat", projectId: "one" }, onOpenProject() {}, onOpenOverview() {}, onOpenWorkbench() {} };
  const component = driver(ProjectCockpit, props); component.render(); const cleanup = component.mount(); pending[0].resolve({ items: [entries[0]], next_cursor: null, unavailable_count: 0 }); await tick(); assert.match(markup(component.render()), /合成项目 one/);
  component.setProps({ session: { name: "另一人", principal_id: "other" } }); assert.match(markup(component.render()), /正在读取/); cleanup.forEach(fn => fn?.()); component.mount();
  component.setProps({ location: { ...props.location, categoryId: "other-category" } }); assert.doesNotMatch(markup(component.render()), /合成项目 one/);
  pending[1].resolve({ items: [entries[0]], next_cursor: null, unavailable_count: 0 }); await tick(); assert.doesNotMatch(markup(component.render()), /合成项目 one/);
  component.setProps({ api: async () => ({ items: entries, next_cursor: null, unavailable_count: 0 }), location: { ...props.location, projectId: "two" } }); assert.match(markup(component.render()), /正在读取/);
});
test("P258 / D858: 任务 holds the plan — task list, external waits and the plan editor, mounted on demand", () => {
  const props = { entry: entries[0], api: async () => {}, session: { name: "本人", principal_id: "me" }, today: "2026-12-03", readVersion: 1, initialView: "tasks", onBack() {}, onOpenWorkbench() {} };
  const component = driver(ProjectWorkspace, props);
  let tree = component.render();
  assert.equal(elements(tree, e => e.type?.name === "ProjectWork" && e.props.view === "tasks").length, 1);
  assert.equal(elements(tree, e => e.type?.name === "ConnectedProjectPlanning").length, 0);
  elements(tree, e => e.type === "button" && e.props.children === "外部等待")[0].props.onClick();
  tree = component.render();
  assert.equal(elements(tree, e => e.type?.name === "ProjectWork" && e.props.planSection === "commitments").length, 1);
  elements(tree, e => e.type === "button" && e.props.children === "编排计划")[0].props.onClick();
  tree = component.render();
  assert.equal(elements(tree, e => e.type?.name === "ConnectedProjectPlanning").length, 1);
  // Back to the list keeps the plan editor mounted (hidden), so a draft there is not lost.
  elements(tree, e => e.type === "button" && e.props.children === "任务" && "aria-pressed" in e.props)[0].props.onClick();
  tree = component.render();
  assert.equal(elements(tree, e => e.type?.name === "ConnectedProjectPlanning").length, 1);
  assert.equal(elements(tree, e => e.type?.name === "ProjectWork" && e.props.view === "tasks").length, 1);
});
test("试制与验证直接办理试模和客户承认，低频面板通过更多办理与深链可达", () => {
  const totalPrimary = Object.values(professionalViews).reduce((sum, v) => sum + v.panels.length, 0);
  assert.equal(totalPrimary, 18);
  assert.equal(professionalViews.builds.panels.length, 6);
  assert.equal(moreViewPanels("builds").length, 6);
  assert.equal(viewPanels("builds").length, 12);
  assert.equal(moreViewPanels("issues").length, 0);
  const scope = { api: async () => {}, categoryId: "cat", productId: "model", projectId: "one", principalId: "me", readVersion: 1 };
  const builds = driver(ProjectProfessional, { ...scope, view: "builds" });
  let tree = builds.render();
  const primaryButtons = elements(tree, e => e.type === "button" && "aria-pressed" in e.props);
  assert.deepEqual(primaryButtons.map(b => b.props.children), ["试制轮次", "开模进度", "试模记录", "客户承认", "开测", "结果与处置"]);
  const moreMenu = elements(tree, e => e.type === "details")[0];
  assert.ok(moreMenu);
  const pilotBtn = elements(moreMenu, e => e.type === "button" && e.props.children === "试产")[0];
  assert.ok(pilotBtn);
  pilotBtn.props.onClick({ currentTarget: { closest: () => null } });
  tree = builds.render();
  assert.ok(elements(tree, e => e.type?.name === "ProjectPilots")[0]);
  const activeSummary = elements(tree, e => e.type === "summary" && e.props["data-active"] === "true")[0];
  assert.ok(activeSummary);
});
test("D966: an empty complete catalog read evicts old projects so opening the URL does not show stale project details", async () => {
  const projectA = entry("delisted-proj", "me");
  projectA.project.name = "已移除合成项目";
  projectA.project.scope = "旧范围说明";
  projectA.project.owner_name = "旧负责人";
  projectA.project.definition = { id: "def-1", title: "旧固定定义", revision: 1 };
  let catalogItems = [projectA];
  const pendingDetails = [];
  const api = path => {
    if (path.startsWith("v1/personal/projects?page_size=100")) {
      return Promise.resolve({ items: catalogItems, next_cursor: null, unavailable_count: 0, as_of: "2026-12-10T00:00:00Z" });
    }
    if (path === `v1/personal/projects/${projectA.project.id}`) {
      return new Promise((resolve, reject) => pendingDetails.push({ resolve, reject }));
    }
    return new Promise(() => {});
  };

  // 1. ProjectList loads a complete catalog containing projectA.
  const list1 = driver(ProjectList, { principalId: "me", onOpenProject() {}, api });
  list1.render(); list1.mount(); await tick();
  assert.match(markup(list1.render()), /已移除合成项目/);

  // 2. Next complete catalog read succeeds with an empty list.
  catalogItems = [];
  const list2 = driver(ProjectList, { principalId: "me", onOpenProject() {}, api });
  list2.render(); list2.mount(); await tick();
  assert.doesNotMatch(markup(list2.render()), /已移除合成项目/);

  // 3. Opening the old project URL while the single-project read is still pending must NOT show old project details.
  const cockpit = driver(ProjectCockpit, {
    api,
    session: { name: "本人", principal_id: "me" },
    location: { area: "cockpit", categoryId: projectA.category.id, projectId: projectA.project.id },
    onOpenProject() {}, onOpenOverview() {}, onOpenWorkbench() {},
  });
  const firstHtml = markup(cockpit.render());
  assert.match(firstHtml, /正在读取项目经营总览/);
  assert.doesNotMatch(firstHtml, /已移除合成项目|旧范围说明|旧负责人|旧固定定义/);
});
test("D966: single-project refusal/empty evicts cached entry and click transition is limited to one navigation", async () => {
  const projectA = entry("clicked-proj", "me");
  projectA.project.name = "点击过渡项目";
  const pendingDetails = [];
  const api = path => {
    if (path.startsWith("v1/personal/projects?page_size=100")) {
      return Promise.resolve({ items: [projectA], next_cursor: null, unavailable_count: 0, as_of: "2026-12-10T00:00:00Z" });
    }
    if (path === `v1/personal/projects/${projectA.project.id}`) {
      return new Promise((resolve, reject) => pendingDetails.push({ resolve, reject }));
    }
    return new Promise(() => {});
  };

  // Click from ProjectList opens ProjectCockpit #1 immediately from transition entry.
  const opened = [];
  const list = driver(ProjectList, { principalId: "me", onOpenProject: (...args) => opened.push(args), api });
  list.render(); list.mount(); await tick();
  list.render().props.onOpenProject(projectA.project.id);
  assert.deepEqual(opened, [[projectA.category.id, projectA.project.id]]);

  // First navigation uses the transition entry on frame 1, then single-project read returns empty -> evicted.
  const cockpit1 = driver(ProjectCockpit, {
    api,
    session: { name: "本人", principal_id: "me" },
    location: { area: "cockpit", categoryId: projectA.category.id, projectId: projectA.project.id },
    onOpenProject() {}, onOpenOverview() {}, onOpenWorkbench() {},
  });
  assert.equal(cockpit1.render().type, ProjectWorkspace);
  cockpit1.mount();
  pendingDetails.shift().resolve({ items: [], next_cursor: null, unavailable_count: 0, as_of: "2026-12-10T01:00:00Z" });
  await tick();
  assert.match(markup(cockpit1.render()), /此项目当前不可见或已移除/);

  // Re-opening the same URL must NOT reuse the evicted entry.
  const cockpit2 = driver(ProjectCockpit, {
    api,
    session: { name: "本人", principal_id: "me" },
    location: { area: "cockpit", categoryId: projectA.category.id, projectId: projectA.project.id },
    onOpenProject() {}, onOpenOverview() {}, onOpenWorkbench() {},
  });
  assert.match(markup(cockpit2.render()), /正在读取项目经营总览/);

  // Click again -> first navigation resolves with fresh data -> second direct URL navigation must NOT reuse consumed transition entry.
  list.render().props.onOpenProject(projectA.project.id);
  const cockpit3 = driver(ProjectCockpit, {
    api,
    session: { name: "本人", principal_id: "me" },
    location: { area: "cockpit", categoryId: projectA.category.id, projectId: projectA.project.id },
    onOpenProject() {}, onOpenOverview() {}, onOpenWorkbench() {},
  });
  assert.equal(cockpit3.render().type, ProjectWorkspace);
  const cleanups = cockpit3.mount();
  pendingDetails.shift().resolve({ items: [projectA], next_cursor: null, unavailable_count: 0, as_of: "2026-12-10T02:00:00Z" });
  await tick();
  assert.equal(cockpit3.render().type, ProjectWorkspace);
  cleanups.forEach(fn => fn?.());

  const cockpit4 = driver(ProjectCockpit, {
    api,
    session: { name: "本人", principal_id: "me" },
    location: { area: "cockpit", categoryId: projectA.category.id, projectId: projectA.project.id },
    onOpenProject() {}, onOpenOverview() {}, onOpenWorkbench() {},
  });
  assert.match(markup(cockpit4.render()), /正在读取项目经营总览/);

  // Click again -> single-project read refused with 403 -> evicted on subsequent open.
  list.render().props.onOpenProject(projectA.project.id);
  const cockpit5 = driver(ProjectCockpit, {
    api,
    session: { name: "本人", principal_id: "me" },
    location: { area: "cockpit", categoryId: projectA.category.id, projectId: projectA.project.id },
    onOpenProject() {}, onOpenOverview() {}, onOpenWorkbench() {},
  });
  assert.equal(cockpit5.render().type, ProjectWorkspace);
  cockpit5.mount();
  pendingDetails.shift().reject(Object.assign(new Error("无权限读取此项目"), { status: 403 }));
  await tick();
  assert.match(markup(cockpit5.render()), /无权限读取此项目/);

  const cockpit6 = driver(ProjectCockpit, {
    api,
    session: { name: "本人", principal_id: "me" },
    location: { area: "cockpit", categoryId: projectA.category.id, projectId: projectA.project.id },
    onOpenProject() {}, onOpenOverview() {}, onOpenWorkbench() {},
  });
  assert.match(markup(cockpit6.render()), /正在读取项目经营总览/);
});

test("a non-owner engineer can start a build from the project workspace", () => {
  const selected = entry("shared", "owner");
  selected.project.can_create_build = true;
  const workspace = driver(ProjectWorkspace, {
    entry: selected, api: async () => {}, session: { principal_id: "engineer", name: "工程师" },
    today: "2026-12-11", readVersion: 1, initialView: "builds", onBack() {}, onOpenWorkbench() {},
  });
  const panel = elements(workspace.render(), element => element.type === ProjectProfessional)[0];
  assert.equal(panel.props.canCreateBuild, true);
  const professional = driver(ProjectProfessional, panel.props);
  const summary = elements(professional.render(), element => element.type?.name === "ProjectBuildSummary")[0];
  assert.equal(typeof summary.props.onCreate, "function");
});

test("a closed project's certificate can be continued in the model's active sustaining project", async () => {
  const { ProjectCertificates } = load(path.join(directory, "project-certificates.tsx"));
  const cert = { id: "series", revision: 2, project_id: "closed", market: "EU", scheme: "CE",
    state: "applied", effective_state: "applied", issuing_body: "Lab", configurations: [], reports: [] };
  const requests = [];
  const api = async (path, body) => {
    if (path.endsWith("/certificates")) return { items: [cert], active_projects: [{ id: "home", name: "型号持续工程" }] };
    if (path.endsWith("/workspace")) return { product: { id: "model", revision: 1 }, sources: [] };
    if (path.endsWith("/configurations")) return { engineering: [] };
    requests.push(body);
    return {};
  };
  for (const projectId of ["closed", "home"]) {
    const view = driver(ProjectCertificates, { api, productId: "model", projectId, onSaved() {} });
    view.render(); view.mount(); await tick();
    const before = view.render();
    assert.equal(markup(before).includes("登记证书"), projectId === "home");
    elements(before, e => e.props?.variant === "outline")[0].props.onClick();
    const [editor] = elements(view.render(), e => e.type?.name === "CertificateForm");
    const form = driver(editor.type, editor.props);
    const [picker] = elements(form.render(), e => e.type === "select" && e.props.required);
    assert.equal(picker.props.value, projectId === "home" ? "home" : "");
    const options = elements(picker, e => e.type === "option").map(o => o.props.value);
    assert.deepEqual(options, ["", "home"]);
    picker.props.onChange({ target: { value: "home" } });
    await elements(form.render(), e => e.type === "form")[0].props.onSubmit({ preventDefault() {} });
    assert.deepEqual(requests.at(-1).payload.certificate, { id: cert.id, revision: cert.revision });
    assert.equal(requests.at(-1).payload.project_id, "home");
  }
});
