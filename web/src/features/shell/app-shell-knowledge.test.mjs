import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Real AppShell and navigation functions with isolated hooks, browser surface
// and child entry components. This is not HTTP, browser or visual acceptance.
const directory = path.dirname(fileURLToPath(import.meta.url)), web = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(web, "package.json")), ts = dependency("typescript"), React = dependency("react");
let hooks = null, currentEnvironment = null;
const same = (a, b) => !!a && !!b && a.length === b.length && a.every((value, index) => Object.is(value, b[index]));
// Isolated hook driver executes actual AppShell, not a replacement shell.
const react = { ...React,
  useState(initial) {
    const own = hooks, index = own.index++;
    if (!(index in own.slots)) own.slots[index] = typeof initial === "function" ? initial() : initial;
    return [own.slots[index], next => {
      if (own.disposed) return;
      const value = typeof next === "function" ? next(own.slots[index]) : next;
      if (!Object.is(value, own.slots[index])) { own.slots[index] = value; own.dirty = true; }
    }];
  },
  useRef(initial) { const own = hooks, index = own.index++; if (!(index in own.slots)) own.slots[index] = { current: initial }; return own.slots[index]; },
  useCallback(callback, deps) { const own = hooks, index = own.index++; if (!same(own.slots[index]?.deps, deps)) own.slots[index] = { callback, deps }; return own.slots[index].callback; },
  useEffect(effect, deps) {
    const own = hooks, index = own.index++;
    if (!same(own.slots[index]?.deps, deps)) {
      const next = { deps, cleanup: own.slots[index]?.cleanup }; own.slots[index] = next;
      own.effects.push(() => { next.cleanup?.(); next.cleanup = effect(); });
    }
  },
};
const child = name => Object.defineProperty(function ChildEntry(props) { return React.createElement("div", { "data-entry": name }, props.children); }, "displayName", { value: name });
const entries = Object.fromEntries(["Button", "MyWork", "Inbox", "ProjectList", "ProjectCockpit", "ProjectSets", "CategoryArea", "KnowledgeIndex", "PlatformSettings", "PaiRail", "ObjectSearch"].map(name => [name, child(name)]));
const browserApi = (...args) => currentEnvironment.api(...args);
const childModules = {
  "@/components/ui/button": { Button: entries.Button },
  "@/features/shell/area-entries": entries,
  "@/features/shell/object-search": { ObjectSearch: entries.ObjectSearch },
};
const modules = new Map();
function load(filename) {
  if (!path.extname(filename)) filename = [".ts", ".tsx"].map(extension => filename + extension).find(existsSync);
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_object, name) => String(name) }) };
  if (modules.has(filename)) return modules.get(filename).exports;
  const runtime = new Module(filename); modules.set(filename, runtime);
  runtime.require = name => {
    if (name === "react") return react;
    if (name === "next-themes") return { useTheme: () => ({ theme: "light", resolvedTheme: "light", setTheme() {} }) };
    if (name === "@phosphor-icons/react") return new Proxy({}, { get: () => child("Icon") });
    if (name === "@/lib/browser-api") return { browserApi };
    if (childModules[name]) return childModules[name];
    return name.startsWith("@/") ? load(path.join(web, "src", name.slice(2))) : name.startsWith(".") ? load(path.resolve(path.dirname(filename), name)) : dependency(name);
  };
  runtime._compile(ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText, filename);
  return runtime.exports;
}
const { AppShell } = load(path.join(directory, "app-shell.tsx"));
const { resolveGlobalLocation } = load(path.join(web, "src/lib/global-navigation.ts"));
const id = n => `00000000-0000-4000-8000-${n.toString(16).padStart(12, "0")}`;
const category = (n, capability = false) => ({ id: id(n), name: `可读品类 ${n}`, purpose: `品类 ${n} 的原用途`, ...(capability === undefined ? {} : { capabilities: { product_management: capability } }) });
const tick = () => new Promise(resolve => setImmediate(resolve));
function elements(tree, predicate) {
  if (!tree || typeof tree !== "object") return [];
  if (Array.isArray(tree)) return tree.flatMap(child => elements(child, predicate));
  return [...(predicate(tree) ? [tree] : []), ...elements(tree.props?.children, predicate)];
}
function text(tree) {
  if (tree === null || tree === undefined || typeof tree === "boolean") return "";
  if (typeof tree === "string" || typeof tree === "number") return String(tree);
  return Array.isArray(tree) ? tree.map(text).join("") : text(tree.props?.children);
}
function environment(t, search, overrides = {}, initialProps = {}) {
  const state = { who: { name: "合成本人", principal_id: id(4) }, categories: [category(1), category(2)], categoryError: null, ...overrides };
  const calls = [], listeners = new Map(), storage = new Map(), globals = {};
  const location = { search, assign() { assert.fail("This shell check must not navigate a real document"); } };
  const window = { location,
    history: { replaceState(_data, _unused, href) { location.search = href; }, pushState(_data, _unused, href) { location.search = href; } },
    addEventListener(name, callback) { if (!listeners.has(name)) listeners.set(name, new Set()); listeners.get(name).add(callback); },
    removeEventListener(name, callback) { listeners.get(name)?.delete(callback); },
    dispatchEvent(event) { for (const callback of listeners.get(event.type) ?? []) callback(event); }, scrollTo() {},
  };
  const replacements = { window, localStorage: { getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) },
    requestAnimationFrame: callback => { callback(); return 0; }, cancelAnimationFrame() {},
    PopStateEvent: class { constructor(type) { this.type = type; } }, document: { querySelector: () => null, getElementById: () => null } };
  for (const [name, value] of Object.entries(replacements)) { globals[name] = Object.getOwnPropertyDescriptor(globalThis, name); Object.defineProperty(globalThis, name, { configurable: true, writable: true, value }); }
  const instance = { index: 0, slots: [], effects: [], dirty: false, disposed: false };
  let tree, props = initialProps;
  const api = async (route, ...body) => {
    calls.push({ route, body });
    if (route === "local-session" && initialProps.localSession) return {};
    assert.equal(body.length, 0, "Shell load is GET only");
    if (route === "v1/session") return structuredClone(state.who);
    if (route === "v1/categories") { if (state.categoryError) throw state.categoryError; return structuredClone(state.categories); }
    if (route === "v1/personal/projects?page_size=6&view=navigation" || route === "v1/personal/projects?page_size=100") return { items: [], next_cursor: null, unavailable_count: 0, as_of: "2026-12-10T00:00:00Z" };
    // Interface settings (D40); reminders off keeps the shell to its own reads here.
    if (route === "v1/personal/preferences") return { revision: 0, preferences: { default_home: "work", pending_reminders: false } };
    assert.fail(`Shell must not choose/read a first model or execute a child request: ${route}`);
  };
  currentEnvironment = { api };
  function render() { instance.index = 0; instance.effects = []; instance.dirty = false; hooks = instance; try { tree = AppShell(props); } finally { hooks = null; } for (const effect of instance.effects) effect(); }
  function dispose() {
    instance.disposed = true; instance.slots.forEach(slot => slot?.cleanup?.());
    for (const [name, descriptor] of Object.entries(globals)) { if (descriptor) Object.defineProperty(globalThis, name, descriptor); else delete globalThis[name]; }
    currentEnvironment = null;
  }
  t.after(dispose); render();
  return { state, calls, tree: () => tree, nodes: name => elements(tree, node => node.type === entries[name]),
    content: () => elements(tree, node => node.type === "main" && node.props.id === "workspace-content")[0],
    location: () => resolveGlobalLocation(location.search),
    async flush() { for (let i = 0; i < 6; i++) { await tick(); if (instance.dirty) render(); } },
    async click(predicate) { const target = elements(tree, node => typeof node.props?.onClick === "function" && predicate(node))[0]; assert.ok(target, "Actual shell control exists"); target.props.onClick(); render(); await this.flush(); },
    async navigate(next) { location.search = next; window.dispatchEvent(new replacements.PopStateEvent("popstate")); render(); await this.flush(); },
    async setProps(next) { props = { ...props, ...next }; render(); await this.flush(); },
  };
}
function library(env) { const nodes = env.nodes("KnowledgeIndex"); assert.equal(nodes.length, 1); return nodes[0]; }
function onlyEntry(env, name) { assert.equal(env.nodes(name).length, 1); assert.equal(env.nodes("KnowledgeIndex").length, 0); }

test("an explicit category material request releases a previously focused run", async t => {
  const env = environment(t, `?area=work&category=${id(1)}`, { categories: [category(1, true)] });
  await env.flush();
  env.nodes("MyWork")[0].props.onOpenRun(id(90), id(1));
  await env.flush();
  assert.ok(env.nodes("PaiRail")[0].props.focusRun);
  await env.navigate(`?area=category&category=${id(1)}`);
  env.nodes("CategoryArea")[0].props.onOpenPai({context:{categoryId:id(1),productId:"",sources:[],material:{kind:"voice",title:"用户声音",request:{id:"new-material-request",prompt:"整理用户声音"}}}});
  await env.flush();
  assert.equal(env.nodes("PaiRail")[0].props.focusRun, null);
  assert.equal(env.nodes("PaiRail")[0].props.paiContext.material.request.prompt, "整理用户声音");
});

test("ordinary opens on My Work ignore a stale category, a previous object and run", async t => {
  const env = environment(t, `?area=work&category=${id(1)}&project=${id(30)}`);
  await env.flush();
  const open = () => env.click(node => node.props["aria-label"] === "打开小Pai工作栏");
  const rail = () => env.nodes("PaiRail")[0];
  await open();
  assert.equal(rail().props.paiContext, null);
  assert.equal(rail().props.categoryName, "");
  assert.equal(rail().props.focusRun, null);
  const object = { categoryId: id(1), productId: id(2), projectId: id(30), projectName: "选中的项目", sources: [] };
  env.nodes("MyWork")[0].props.onAskPai(object); await env.flush();
  assert.equal(rail().props.paiContext, object);
  rail().props.onClose(); await env.flush(); await open();
  assert.equal(rail().props.paiContext, null);
  env.nodes("MyWork")[0].props.onOpenRun(id(91), id(1)); await env.flush();
  assert.equal(rail().props.focusRun.runId, id(91));
  rail().props.onClose(); await env.flush(); await open();
  assert.equal(rail().props.focusRun, null);
});

test("knowledge reads all authorized categories without requiring product management", async t => {
  const env = environment(t, `?area=knowledge&category=${id(1)}`); await env.flush(); const entry = library(env);
  assert.deepEqual(entry.props.categories.map(c => c.id), [id(1),id(2)]);
  assert.equal(entry.props.principalId,id(4)); assert.equal(entry.props.api,browserApi);
  assert.equal(env.nodes("CategoryArea").length,0);
});
test("knowledge opens directly without choosing a category or guessing an inaccessible one", async t => {
  const env = environment(t,"?area=knowledge"); await env.flush();
  assert.deepEqual(library(env).props.categories.map(c => c.id),[id(1),id(2)]);
  await env.navigate(`?area=knowledge&category=${id(99)}`);
  assert.equal(library(env).props.categories.some(c => c.id === id(99)),false);
});
test("explicit legacy knowledge bench plus product retains CategoryArea without mounting the new entry", async t => {
  const env = environment(t, `?area=knowledge&category=${id(1)}&bench=knowledge&product=${id(20)}&view=sources`); await env.flush();
  onlyEntry(env, "CategoryArea"); const entry = env.nodes("CategoryArea")[0]; assert.equal(entry.props.area, "knowledge"); assert.equal(entry.props.categoryId, id(1)); assert.equal(entry.props.categories.length, 2);
});
test("knowledge bench without a product still mounts the category library", async t => {
  const env = environment(t, `?area=knowledge&category=${id(1)}&bench=knowledge&view=sources`); await env.flush(); assert.equal(library(env).props.categories[0].id, id(1));
});
test("category read failure mounts neither library nor legacy workbench and retry uses fresh data", async t => {
  const env = environment(t, `?area=knowledge&category=${id(1)}`, { categoryError: new Error("category read unavailable") }); await env.flush();
  assert.equal(env.nodes("KnowledgeIndex").length, 0); assert.equal(env.nodes("CategoryArea").length, 0); assert.ok(text(env.content()).includes("category read unavailable"));
  env.state.categoryError = null; await env.click(node => node.type === entries.Button && text(node) === "重新读取");
  assert.equal(library(env).props.categories[0].id, id(1)); assert.equal(env.calls.filter(call => call.route !== "v1/personal/preferences").length, 6);
});
test("document mode preserves document children and never mounts the library even with knowledge URL", async t => {
  const document = React.createElement("section", { "data-document": "actual-child" }, "已选文档正文");
  const env = environment(t, `?area=knowledge&category=${id(1)}`, {}, { documentPage: { categoryId: id(1) }, children: document }); await env.flush();
  assert.equal(env.nodes("KnowledgeIndex").length, 0); assert.equal(env.nodes("CategoryArea").length, 0); assert.equal(env.content().props.children, document);
});
for (const [area, entry] of [["work", "MyWork"], ["projects", "ProjectList"], ["cockpit", "ProjectCockpit"]]) test(`${area} keeps its own real shell entry instead of the knowledge library`, async t => {
  const env = environment(t, `?area=${area}&category=${id(1)}${area === "cockpit" ? `&project=${id(30)}` : ""}`); await env.flush(); onlyEntry(env, entry);
});
test("category navigation never widens the global authorized set and leaving knowledge removes it", async t => {
  const env = environment(t, `?area=knowledge&category=${id(1)}`); await env.flush();
  await env.navigate(`?area=knowledge&category=${id(2)}`);
  assert.deepEqual(library(env).props.categories.map(c => c.id),[id(1),id(2)]);
  await env.navigate("?area=work"); onlyEntry(env,"MyWork");
});
test("shell refresh rebinds knowledge to the current identity and authorized categories", async t => {
  const env = environment(t,`?area=knowledge&category=${id(1)}`, { categories: [{ id:id(1),name:"原品类",purpose:"原用途" }] }); await env.flush(); const old = library(env);
  env.state.who = { name: "刷新后本人", principal_id: id(44) };
  env.state.categories = [{ id:id(2),name:"仅剩品类",purpose:"原用途" }];
  await env.click(node => node.props["aria-label"] === "重新读取品类权限"); const fresh = library(env);
  assert.notEqual(fresh.key,old.key); assert.equal(fresh.props.principalId,id(44));
  assert.deepEqual(fresh.props.categories.map(c => c.id),[id(2)]);
});

test("project timeline opens the formal plan tab and ordinary project navigation returns to overview", async t => {
  const env = environment(t, "?area=projects"); await env.flush();
  env.nodes("ProjectList")[0].props.onOpenPlan(id(1), id(30)); await env.flush();
  assert.equal(env.location().projectId, id(30));
  // P258 / D858: the plan is part of 任务; the old 计划 link opens it there.
  assert.equal(env.nodes("ProjectCockpit")[0].props.initialView, "tasks");
  env.nodes("ProjectCockpit")[0].props.onOpenOverview(); await env.flush();
  env.nodes("ProjectList")[0].props.onOpenProject(id(1), id(30)); await env.flush();
  assert.equal(env.nodes("ProjectCockpit")[0].props.initialView, "now");
});

test("starting a proposal is shown only with product management capability", async t => {
  const env = environment(t, "?area=projects", { categories: [category(1, false)] }); await env.flush();
  assert.equal(env.nodes("ProjectList")[0].props.onStartProposal, undefined);
});

test("issue history selection opens Pai with both exact versions and never starts a Run", async t => {
  const env = environment(t, `?area=cockpit&category=${id(1)}&project=${id(30)}`); await env.flush();
  const { SimilarHistoryPaiContext } = load(path.join(directory, "../xiaopai/similar-history/similar-history-pai.tsx"));
  const provider = env.tree(); assert.equal(provider.type, SimilarHistoryPaiContext.Provider);
  const anchor = { category_id: id(1), product_id: id(20), project_id: id(30), issue_id: id(40), version_id: id(41), revision: 2, title: "当前问题" };
  const candidate = { kind: "issue", object_id: id(50), source_id: id(51), source_revision: 3, title: "历史问题" };
  provider.props.value({ anchor, candidate }); await env.flush();
  const rail = env.nodes("PaiRail")[0]; assert.equal(rail.props.open, true); assert.equal(rail.props.focusRun, null);
  assert.equal(rail.props.paiContext.categoryId, id(1)); assert.equal(rail.props.paiContext.productId, id(20)); assert.equal(rail.props.paiContext.projectId, id(30));
  assert.deepEqual(rail.props.paiContext.sources, []); assert.equal(rail.props.paiContext.material.draft.selection_kind, "unverified_object_metadata");
  assert.deepEqual(rail.props.paiContext.material.draft.current, { kind: "issue", object_id: id(40), version_id: id(41), revision: 2 });
  assert.deepEqual(rail.props.paiContext.material.draft.candidate, { kind: "issue", object_id: id(50), version_id: id(51), revision: 3 });
  for (const value of [id(40), id(41), id(50), id(51)]) assert.ok(!rail.props.paiContext.material.request.prompt.includes(value));
  assert.equal(rail.key, rail.props.paiContext.material.request.id);
});

test("history selection from another category or project cannot replace current Pai context", async t => {
  const env = environment(t, `?area=cockpit&category=${id(1)}&project=${id(30)}`); await env.flush();
  for (const [category_id, project_id] of [[id(2), id(30)], [id(1), id(31)]]) {
    env.tree().props.value({ anchor: { category_id, project_id, product_id: id(20), issue_id: id(40), version_id: id(41), revision: 2, title: "其他范围" }, candidate: { kind: "issue", object_id: id(50), source_id: id(51), source_revision: 3, title: "历史问题" } });
    await env.flush(); assert.equal(env.nodes("PaiRail").length, 0);
  }
});

for (const [name, props, administrator, search, expected] of [
  ["personal preview administrator can open the empty directory", {localSession:true}, true, "?area=category", true],
  ["personal preview administrator cannot open an ungranted category", {localSession:true}, true, "?area=category&category="+id(1), false],
  ["personal preview administrator cannot open proposals without scope", {localSession:true}, true, "?area=category&focus=proposals", false],
  ["ordinary signed-in administrator keeps the product management gate", {}, true, "?area=category", false],
  ["non-administrator has no local preview setup entry", {localSession:true}, false, "?area=category", false],
]) {
  test(name, async t => {
    const env = environment(t, search, { who: { name:"本人", principal_id:id(4), administrator }, categories: [] }, props);
    await env.flush();
    assert.equal(env.nodes("CategoryArea").length, Number(expected));
    const links = elements(env.tree(), node => node.type === "a").map(node => node.props["aria-label"]);
    assert.equal(links.includes("产品"), props.localSession === true && administrator);
    assert.equal(links.includes("立项书"), false);
  });
}
test("P260: a member without product management sees 产品, the category list and a read-only home, but not a model bench", async t => {
  const env = environment(t, "?area=category", { categories: [category(1, true), category(2)] }); await env.flush();
  assert.ok(elements(env.tree(), node => node.props?.["aria-label"] === "产品").length > 0);
  let area = env.nodes("CategoryArea")[0]; assert.deepEqual(area.props.categories.map(item => item.id), [id(1)]); assert.deepEqual(area.props.readableCategories.map(item => item.id), [id(1), id(2)]);
  await env.navigate(`?area=category&category=${id(2)}`);
  area = env.nodes("CategoryArea")[0]; assert.equal(area.props.categoryId, id(2));
  await env.navigate(`?area=category&category=${id(2)}&bench=products&product=${id(20)}`);
  assert.equal(env.nodes("CategoryArea").length, 0); assert.match(text(env.content()), /没有产品管理权限/);
});
test("P260: with only readable categories the 产品 entry and list still appear", async t => {
  const env = environment(t, "?area=category", { categories: [category(2)] }); await env.flush();
  assert.ok(elements(env.tree(), node => node.props?.["aria-label"] === "产品").length > 0);
  assert.equal(env.nodes("CategoryArea").length, 1);
});
test("D903: cold-open of ?area=projects fetches full page_size=100 once instead of page_size=6&view=navigation", async t => {
  const projectsEnv = environment(t, "?area=projects"); await projectsEnv.flush();
  const projectRoutes = projectsEnv.calls.map(c => c.route).filter(r => r.startsWith("v1/personal/projects"));
  assert.deepEqual(projectRoutes, ["v1/personal/projects?page_size=100"]);
});
test("D903: cold-open of ?area=work keeps lightweight page_size=6&view=navigation for sidebar shortcuts", async t => {
  const workEnv = environment(t, "?area=work"); await workEnv.flush();
  const workRoutes = workEnv.calls.map(c => c.route).filter(r => r.startsWith("v1/personal/projects"));
  assert.deepEqual(workRoutes, ["v1/personal/projects?page_size=6&view=navigation"]);
});
test("D909: keyboard shortcut listener does not rebind on unrelated shell re-renders", async t => {
  const env = environment(t, "?area=work"); await env.flush();
  let keydownAdds = 0;
  const origAdd = globalThis.window.addEventListener;
  globalThis.window.addEventListener = function (name, callback) {
    if (name === "keydown") keydownAdds += 1;
    return origAdd.call(this, name, callback);
  };
  await env.click(node => node.props?.["aria-label"] === "收起侧栏");
  assert.equal(keydownAdds, 0, "collapsing sidebar must not re-attach keydown listener");
});
