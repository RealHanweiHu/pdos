import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url));
const web = path.resolve(dir, "../../../..");
const dep = createRequire(path.join(web, "package.json"));
const ts = dep("typescript");
const React = dep("react");

let hooks = null;
const same = (a, b) => !!a && !!b && a.length === b.length && a.every((v, i) => Object.is(v, b[i]));
/* eslint-disable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps -- Isolated component state harness; SSR delegates unchanged. */
const reactShim = {
  ...React,
  useState(initial) {
    if (!hooks) return React.useState(initial);
    const own = hooks, index = own.index++;
    if (!(index in own.slots)) own.slots[index] = typeof initial === "function" ? initial() : initial;
    return [own.slots[index], next => {
      if (!own.disposed) {
        own.slots[index] = typeof next === "function" ? next(own.slots[index]) : next;
        own.dirty = true;
      }
    }];
  },
  useEffect(effect, deps) {
    if (!hooks) return React.useEffect(effect, deps);
    const own = hooks, index = own.index++;
    if (!same(own.slots[index]?.deps, deps)) {
      const next = { deps, cleanup: own.slots[index]?.cleanup };
      own.slots[index] = next;
      own.effects.push(() => { next.cleanup?.(); next.cleanup = effect(); });
    }
  },
};
/* eslint-enable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps */

const modules = new Map();
function load(filename) {
  if (filename.endsWith(".css")) return { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) };
  if (!path.extname(filename)) filename = [".ts", ".tsx"].map(ext => filename + ext).find(existsSync);
  if (modules.has(filename)) return modules.get(filename).exports;
  const loaded = new Module(filename);
  modules.set(filename, loaded);
  loaded.require = name => {
    if (name === "react") return reactShim;
    if (name === "@/components/ui/button") return { Button: props => React.createElement("button", props) };
    if (name === "@/components/ui/list-states") return { ListSkeleton: props => React.createElement("div", { "data-skeleton": props.label }) };
    if (name === "./project-workspace") return { ProjectWorkspace: props => React.createElement("div", { "data-workspace": props.entry.project.id, "data-name": props.entry.project.name }) };
    if (name === "./project-list") return { ProjectList: props => React.createElement("div", { "data-project-list": props.initialView }) };
    if (name === "@phosphor-icons/react") return new Proxy({}, { get: () => () => React.createElement("svg") });
    if (name.startsWith("@/")) return load(path.join(web, "src", name.slice(2)));
    if (name.startsWith(".")) return load(path.resolve(path.dirname(filename), name));
    return dep(name);
  };
  loaded._compile(
    ts.transpileModule(readFileSync(filename, "utf8"), {
      fileName: filename,
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
    }).outputText,
    filename,
  );
  return loaded.exports;
}

const { browserApi, clearBrowserReadCache } = load(path.join(web, "src/lib/browser-api.ts"));
const { areaPrefetchPaths, prefetchAreaData } = load(path.join(dir, "area-prefetch.ts"));
const { rememberPortfolioProject, rememberProjectProduct, replacePortfolioProjects, forgetPortfolioProject, knownPortfolioProject, knownProjectProduct, readPortfolio } = load(path.join(web, "src/lib/portfolio-reads.ts"));
const { readPersonalBoards, peekStalePersonalBoards, invalidatePersonalBoards } = load(path.join(web, "src/features/my-work/lib/personal-boards.ts"));
const { ProjectCockpit } = load(path.join(web, "src/features/projects/project-cockpit.tsx"));

const uuid = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const catId = uuid(1), prodId = uuid(2), projId = uuid(3), me = uuid(4);

function setupBrowser(t, fetchImpl) {
  const prevWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  const prevFetch = Object.getOwnPropertyDescriptor(globalThis, "fetch");
  const listeners = new Map();
  const win = {
    location: { search: "" },
    addEventListener(type, fn) { if (!listeners.has(type)) listeners.set(type, new Set()); listeners.get(type).add(fn); },
    removeEventListener(type, fn) { listeners.get(type)?.delete(fn); },
    dispatchEvent(event) { for (const fn of listeners.get(event.type) ?? []) fn(event); },
  };
  Object.defineProperty(globalThis, "window", { configurable: true, writable: true, value: win });
  Object.defineProperty(globalThis, "fetch", { configurable: true, writable: true, value: fetchImpl });
  clearBrowserReadCache();
  invalidatePersonalBoards(browserApi);
  t.after(() => {
    clearBrowserReadCache();
    invalidatePersonalBoards(browserApi);
    if (prevWindow) Object.defineProperty(globalThis, "window", prevWindow);
    else delete globalThis.window;
    if (prevFetch) Object.defineProperty(globalThis, "fetch", prevFetch);
    else delete globalThis.fetch;
  });
  return { win };
}

const jsonResponse = body => ({
  ok: true,
  status: 200,
  headers: { get: () => null },
  json: async () => structuredClone(body),
});

test("areaPrefetchPaths resolves primary GET paths for all five areas", () => {
  assert.deepEqual(areaPrefetchPaths("work"), ["v1/personal/boards"]);
  assert.deepEqual(areaPrefetchPaths("inbox"), [
    "v1/personal/inbox/conversations",
    "v1/personal/inbox/states",
    "v1/personal/run-activity?page_size=100&waiting=true",
    "v1/personal/inbox/reminders?page_size=100",
  ]);
  assert.deepEqual(areaPrefetchPaths("projects"), ["v1/personal/projects?page_size=100"]);
  assert.deepEqual(areaPrefetchPaths("projects", { search: "?area=projects&tab=cockpit" }), ["v1/personal/project-cockpit"]);
  assert.deepEqual(areaPrefetchPaths("cockpit"), ["v1/personal/project-cockpit"]);
  assert.deepEqual(
    areaPrefetchPaths("cockpit", { categoryId: catId, projectId: projId, productId: prodId }),
    [
      `v1/personal/projects/${projId}`,
      `v1/categories/${catId}/products/${prodId}/projects/${projId}/overview`,
      `v1/categories/${catId}/products/${prodId}/project-work/activity?project_id=${projId}&page_size=20`,
    ],
  );
  // Knowledge bounds round-1 category reads to at most 4 in addition to personal reminders.
  assert.deepEqual(
    areaPrefetchPaths("knowledge", { categoryIds: [catId, uuid(9)] }),
    [
      "v1/personal/knowledge-review-reminders",
      `v1/categories/${catId}/experience`,
      `v1/categories/${catId}/products`,
      `v1/categories/${catId}/experience/verified-answers`,
      `v1/categories/${uuid(9)}/experience`,
    ],
  );
  // Legacy knowledge workbench does not prefetch KnowledgeIndex reads.
  assert.deepEqual(
    areaPrefetchPaths("knowledge", { search: `?area=knowledge&category=${catId}&bench=knowledge&product=${prodId}`, categoryIds: [catId] }),
    [],
  );
});

test("prefetched area reads are reused by component readers (one network request, not two)", async t => {
  const counts = new Map();
  const boardsBody = {
    version: "personal-boards/v1", principal_id: me, as_of: "2026-12-10T00:00:00Z",
    counts: { decide: 0, do: 0, wait: 0, reminder: 0, late: 0 },
    kinds: { decide: 0, receive: 0, pai: 0, task: 0, verify: 0, risk: 0, external: 0 },
    truncated: [], unavailable_runs: 0,
  };
  const projectPage = { items: [], next_cursor: null, unavailable_count: 0, as_of: "2026-12-10T00:00:00Z" };
  setupBrowser(t, url => {
    counts.set(url, (counts.get(url) ?? 0) + 1);
    if (url === "/api/v1/personal/boards") return Promise.resolve(jsonResponse(boardsBody));
    return Promise.resolve(jsonResponse(projectPage));
  });

  // 1. MyWork: prefetchAreaData("work") + readPersonalBoards => 1 request.
  prefetchAreaData("work");
  const boards = await readPersonalBoards(browserApi, me);
  assert.equal(boards.principal_id, me);
  assert.equal(counts.get("/api/v1/personal/boards"), 1);

  // 2. ProjectList: prefetchAreaData("projects") + readPortfolio => 1 request.
  prefetchAreaData("projects");
  await readPortfolio(browserApi);
  assert.equal(counts.get("/api/v1/personal/projects?page_size=100"), 1);

  // 3. ProjectCockpit: prefetchAreaData("cockpit") + detail/overview/activity => 1 request each.
  rememberProjectProduct(projId, prodId);
  prefetchAreaData("cockpit", { categoryId: catId, projectId: projId });
  await Promise.all([
    readPortfolio(browserApi, projId),
    browserApi(`v1/categories/${catId}/products/${prodId}/projects/${projId}/overview`),
    browserApi(`v1/categories/${catId}/products/${prodId}/project-work/activity?project_id=${projId}&page_size=20`),
  ]);
  assert.equal(counts.get(`/api/v1/personal/projects/${projId}`), 1);
  assert.equal(counts.get(`/api/v1/categories/${catId}/products/${prodId}/projects/${projId}/overview`), 1);
  assert.equal(counts.get(`/api/v1/categories/${catId}/products/${prodId}/project-work/activity?project_id=${projId}&page_size=20`), 1);
});

test("D903: ProjectCockpit renders immediately from the clicked list entry and requests activity in parallel with project detail", async t => {
  const calls = [];
  let resolveDetail;
  const api = path => {
    calls.push(path);
    if (path === `v1/personal/projects/${projId}`) {
      return new Promise(resolve => { resolveDetail = resolve; });
    }
    return new Promise(() => {});
  };
  const clickedEntry = {
    category: { id: catId, name: "品类一", purpose: "" },
    product: { id: prodId, name: "型号一", purpose: "" },
    project: {
      id: projId, name: "列表点击项目", purpose: "", scope: "", owner_id: me, visibility: "category",
      revision: 1, status: "active", source_status: "current", created_at: "2026-12-01T00:00:00Z",
      definition: { id: uuid(5), title: "定义", revision: 1, status: "frozen", source_status: "current" },
      plan: null, plan_state: "not_created", work_packages: [], task_count: null,
    },
    openItems: [], openItemsError: "",
  };
  rememberPortfolioProject(api, me, clickedEntry);

  const prevWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  Object.defineProperty(globalThis, "window", { configurable: true, writable: true, value: { location: { search: "" } } });
  t.after(() => {
    if (prevWindow) Object.defineProperty(globalThis, "window", prevWindow);
    else delete globalThis.window;
  });

  const state = { index: 0, slots: [], effects: [], dirty: false, disposed: false };
  const render = () => {
    state.index = 0; state.effects = []; hooks = state;
    try {
      return ProjectCockpit({
        api,
        session: { name: "本人", principal_id: me },
        location: { area: "cockpit", categoryId: catId, projectId: projId },
        onOpenProject() {},
        onOpenOverview() {},
        onOpenWorkbench() {},
      });
    } finally { hooks = null; }
  };

  // Frame 1 (before project detail returns): renders ProjectWorkspace from the clicked list entry!
  const firstTree = render();
  assert.equal(firstTree.props.entry.project.name, "列表点击项目");
  assert.equal(firstTree.props.entry.project.id, projId);

  // Mount effects fire overview, activity, AND detail in parallel (before detail resolves!).
  for (const effect of state.effects) effect();
  assert.ok(calls.includes(`v1/personal/projects/${projId}`), "detail requested");
  assert.ok(calls.includes(`v1/categories/${catId}/products/${prodId}/projects/${projId}/overview`), "overview requested in parallel");
  assert.ok(calls.includes(`v1/categories/${catId}/products/${prodId}/project-work/activity?project_id=${projId}&page_size=20`), "activity requested in parallel with detail");

  // Once detail resolves with updated name, ProjectWorkspace seamlessly updates.
  const freshEntry = structuredClone(clickedEntry);
  freshEntry.project.name = "刷新后的项目名";
  resolveDetail({ items: [freshEntry], next_cursor: null, unavailable_count: 0, as_of: "2026-12-10T01:00:00Z" });
  await new Promise(resolve => setImmediate(resolve));
  const updatedTree = render();
  assert.equal(updatedTree.props.entry.project.name, "刷新后的项目名");
});

test("D909: personal-boards keeps stale snapshot across writes for MyWork initial-mount SWR, and wipes on full clear", async t => {
  let version = 1;
  let boardsGets = 0;
  setupBrowser(t, (url, init) => {
    if (init?.method === "POST") {
      version = 2;
      return Promise.resolve(jsonResponse({ ok: true }));
    }
    if (url === "/api/v1/personal/boards") {
      boardsGets += 1;
      return Promise.resolve(jsonResponse({
        version: "personal-boards/v1", principal_id: me, as_of: "2026-12-10T00:00:00Z",
        counts: { decide: version, do: 0, wait: 0, reminder: version, late: 0 },
        kinds: { decide: version, receive: 0, pai: 0, task: 0, verify: 0, risk: 0, external: 0 },
        truncated: [], unavailable_runs: 0,
      }));
    }
    return Promise.resolve(jsonResponse({}));
  });

  const v1 = await readPersonalBoards(browserApi, me);
  assert.equal(v1.counts.decide, 1);
  assert.equal(boardsGets, 1);

  // Write marks stale: last snapshot remains available for opt-in SWR, and next read refetches fresh v2 once.
  await browserApi("v1/commands", { op: "save" });
  assert.equal(peekStalePersonalBoards(browserApi, me)?.counts.decide, 1);
  const v2 = await readPersonalBoards(browserApi, me);
  assert.equal(v2.counts.decide, 2);
  assert.equal(boardsGets, 2);

  // Full clear (e.g. 401/403/sign-out/manual refresh) wipes stale snapshot completely.
  clearBrowserReadCache();
  assert.equal(peekStalePersonalBoards(browserApi, me), null);
});

test("D942 sync: writes (pdos:read-cache-stale) clear remembered project product and list entry", async t => {
  setupBrowser(t, () => Promise.resolve(jsonResponse({ ok: true })));
  const sampleEntry = {
    category: { id: catId, name: "品类一", purpose: "" },
    product: { id: prodId, name: "型号一", purpose: "" },
    project: {
      id: projId, name: "保存前项目", purpose: "", scope: "", owner_id: me, visibility: "category",
      revision: 1, status: "active", source_status: "current", created_at: "2026-12-01T00:00:00Z",
      definition: { id: uuid(5), title: "定义", revision: 1, status: "frozen", source_status: "current" },
      plan: null, plan_state: "not_created", work_packages: [], task_count: null,
    },
    openItems: [], openItemsError: "",
  };
  rememberPortfolioProject(browserApi, me, sampleEntry);
  assert.equal(knownProjectProduct(projId), prodId);
  assert.equal(knownPortfolioProject(browserApi, me, projId)?.project.name, "保存前项目");

  await browserApi("v1/commands", { op: "save" });
  assert.equal(knownProjectProduct(projId), undefined);
  assert.equal(knownPortfolioProject(browserApi, me, projId), undefined);
});

test("D966: replacing catalog with empty or forgetting a project also evicts browserApi single-project read cache", async t => {
  let detailCalls = 0;
  let items = [{
    category: { id: catId, name: "品类一", purpose: "" },
    product: { id: prodId, name: "型号一", purpose: "" },
    project: {
      id: projId, name: "缓存项目", purpose: "", scope: "", owner_id: me, visibility: "category",
      revision: 1, status: "active", source_status: "current", created_at: "2026-12-01T00:00:00Z",
      definition: { id: uuid(5), title: "定义", revision: 1, status: "frozen", source_status: "current" },
      plan: null, plan_state: "not_created", work_packages: [], task_count: null,
    },
    openItems: [], openItemsError: "",
  }];
  setupBrowser(t, url => {
    if (url === `/api/v1/personal/projects/${projId}`) {
      detailCalls += 1;
      return Promise.resolve(jsonResponse({ items, next_cursor: null, unavailable_count: 0, as_of: "2026-12-10T00:00:00Z" }));
    }
    return Promise.resolve(jsonResponse({ items: [], next_cursor: null, unavailable_count: 0, as_of: "2026-12-10T00:00:00Z" }));
  });

  replacePortfolioProjects(browserApi, me, items);
  assert.equal((await readPortfolio(browserApi, projId)).projects.length, 1);
  assert.equal(detailCalls, 1);

  // Catalog confirms empty -> evicts remembered project AND single-project browserApi read cache.
  items = [];
  replacePortfolioProjects(browserApi, me, []);
  assert.equal(knownPortfolioProject(browserApi, me, projId), undefined);
  assert.equal(knownProjectProduct(projId), undefined);
  assert.equal((await readPortfolio(browserApi, projId)).projects.length, 0);
  assert.equal(detailCalls, 2);

  // Forget single project also evicts cached detail read.
  rememberPortfolioProject(browserApi, me, {
    category: { id: catId, name: "品类一", purpose: "" },
    product: { id: prodId, name: "型号一", purpose: "" },
    project: {
      id: projId, name: "再次缓存", purpose: "", scope: "", owner_id: me, visibility: "category",
      revision: 1, status: "active", source_status: "current", created_at: "2026-12-01T00:00:00Z",
      definition: { id: uuid(5), title: "定义", revision: 1, status: "frozen", source_status: "current" },
      plan: null, plan_state: "not_created", work_packages: [], task_count: null,
    },
    openItems: [], openItemsError: "",
  });
  forgetPortfolioProject(browserApi, me, projId);
  assert.equal(knownPortfolioProject(browserApi, me, projId), undefined);
  assert.equal((await readPortfolio(browserApi, projId)).projects.length, 0);
  assert.equal(detailCalls, 3);
});
