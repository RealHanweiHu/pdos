import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const directory = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(directory, "../../..");
const dependency = createRequire(path.join(process.env.PDOS_WEB_DEPENDENCIES ?? webRoot, "package.json"));
const ts = dependency("typescript");
const React = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");

let hooks = null;
const same = (a, b) => !!a && !!b && a.length === b.length && a.every((v, i) => Object.is(v, b[i]));
/* eslint-disable react-hooks/rules-of-hooks, react-hooks/exhaustive-deps -- Isolated hook/event harness for KnowledgeIndex. */
const react = {
  ...React,
  useDeferredValue(value) { return hooks ? value : React.useDeferredValue(value); },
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
  if (!path.extname(filename)) filename = [".tsx", ".ts"].map(ext => filename + ext).find(existsSync);
  if (modules.has(filename)) return modules.get(filename).exports;
  const loaded = new Module(filename);
  modules.set(filename, loaded);
  loaded.require = name => name === "react" ? react
    : name === "next/dynamic" ? { __esModule: true, default: () => () => null }
    : name === "./knowledge-library" ? { KnowledgeCandidateReading: () => null, KnowledgeLibrary: () => null, KnowledgeRuleReading: () => null }
    : name === "./verified-answers" ? { VerifiedAnswers: () => null, KnowledgeReviewReminders: () => null }
    : name === "@/components/ui/button" ? { Button: props => React.createElement("button", props) }
    : name === "@/components/ui/detail-sheet" ? { DetailSheet: props => React.createElement("section", props) }
    : name === "@/components/ui/list-states" ? { EmptyState: props => React.createElement("div", null, props.title), ListSkeleton: props => React.createElement("div", null, props.label) }
    : name === "@/components/ui/list-rows" ? { StatusChip: props => React.createElement("span", null, props.children) }
    : name === "@phosphor-icons/react" ? new Proxy({}, { get: () => () => React.createElement("svg") })
    : name.startsWith("@/") ? load(path.join(webRoot, "src", name.slice(2)))
    : name.startsWith(".") ? load(path.resolve(path.dirname(filename), name))
    : dependency(name);
  loaded._compile(
    ts.transpileModule(readFileSync(filename, "utf8"), {
      fileName: filename,
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
    }).outputText,
    filename,
  );
  return loaded.exports;
}

const { KnowledgeIndex } = load(path.join(directory, "knowledge-index.tsx"));
const { browserApi, clearBrowserReadCache, markBrowserReadCacheStale } = load(path.join(webRoot, "src/lib/browser-api.ts"));
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const at = "2026-10-18T12:34:56.000000+08:00";
const principalId = id(1);
const source = () => ({ kind: "artifact", id: id(90), revision: 1, position: `line:1;quote_sha256:${"a".repeat(64)}` });
const emptyCategoryView = () => ({ product_revision: 1, projects: [], configurations: [], candidates: [], rules: [], as_of: at });
function ruleView(seed, title) {
  return {
    product_revision: 2,
    projects: [],
    configurations: [],
    candidates: [],
    rules: [{
      id: id(seed),
      revision: 1,
      version_id: id(seed + 1000),
      project_id: id(30),
      owner_id: principalId,
      visibility: "category",
      title,
      rule_text: "规则正文",
      nature: "synthetic",
      candidate: { id: id(seed + 2000), revision: 1 },
      candidate_version_id: id(seed + 3000),
      applicability: {
        target: { kind: "engineering_configuration", id: id(seed + 4000), revision: 1 },
        purpose: "结构设计",
        differences: [],
        adopted_rule: "按规则执行",
        conditions: [],
        decision: "applicable",
        rationale: "核对依据",
        valid_from: at,
        valid_until: null,
        candidate_version: { id: id(seed + 3000), revision: 1 },
        assessor_id: principalId,
        withdrawal_reason: null,
      },
      usability: { state: "current", reason_codes: [] },
      sources: [source()],
      author_id: principalId,
      created_at: at,
      can_revise: false,
      history: [{ id: id(seed + 1000), revision: 1, actor_id: principalId, created_at: at, receipt_id: id(seed + 5000) }],
    }],
    as_of: at,
  };
}
function candidateView(seed, title) {
  return { ...ruleView(seed, "旧规则"), rules: [], candidates: [{
    id: id(seed), revision: 1, version_id: id(seed + 1000), project_id: id(30), owner_id: principalId, visibility: "category",
    title, lesson: "现象与措施", evidence_summary: "问题记录引用原件 1 份", applicability_hypothesis: "单个案例", sources: [source()],
    result_receipts: [], author_id: principalId, origin: "human", created_at: at, can_revise: true,
    history: [{ id: id(seed + 1000), revision: 1, actor_id: principalId, created_at: at, receipt_id: id(seed + 5000) }],
  }] };
}
function productRow(categoryId, n, name) {
  return { id: id(n), category_id: categoryId, visibility: "category", name, purpose: "型号用途", revision: 1, status: "active" };
}

const tick = () => new Promise(resolve => setImmediate(resolve));
function mount(t, categories, read, { answers = false } = {}) {
  // P268: each category's 问答 are read too; most tests are about the experience reads only.
  const api = answers ? read : (route, ...rest) => route.endsWith("/verified-answers") ? Promise.resolve({ items: [] }) : read(route, ...rest);
  let instance = null, tree = null;
  const dispose = () => {
    if (instance && !instance.disposed) {
      instance.slots.forEach(slot => slot?.cleanup?.());
      instance.disposed = true;
    }
  };
  function render() {
    const wrapper = KnowledgeIndex({ api, categories, principalId });
    if (!instance || instance.key !== wrapper.key) {
      dispose();
      instance = { key: wrapper.key, slots: [], index: 0, effects: [], dirty: false, disposed: false };
    }
    instance.index = 0;
    instance.effects = [];
    instance.dirty = false;
    hooks = instance;
    try { tree = wrapper.type(wrapper.props); } finally { hooks = null; }
    instance.effects.forEach(effect => effect());
  }
  render();
  t.after(dispose);
  return {
    html: () => renderToStaticMarkup(tree),
    tree: () => tree,
    render,
    dispose,
    async flush(steps = 12) {
      for (let i = 0; i < steps; i++) {
        await tick();
        if (instance.dirty && !instance.disposed) render();
      }
    },
  };
}

test("KnowledgeIndex runs reads with bounded concurrency (<= 4) and deterministic output order", async t => {
  const cat1 = { id: id(10), name: "音频类" };
  const cat2 = { id: id(20), name: "穿戴类" };
  let active = 0, peak = 0;
  const pending = [];
  const api = route => new Promise((resolve, reject) => {
    active += 1;
    if (active > peak) peak = active;
    pending.push({
      route,
      resolve(value) { active -= 1; resolve(value); },
      reject(err) { active -= 1; reject(err); },
    });
  });

  const env = mount(t, [cat1, cat2], api);
  await env.flush(2);
  // Both categories' experience + products calls start immediately up to limit 4.
  assert.equal(pending.length, 4);
  assert.equal(peak, 4);

  // Resolve initial category headers & products (3 products per category = 6 product calls queued).
  for (const call of pending.splice(0, 4)) {
    if (call.route === `v1/categories/${cat1.id}/products`) {
      call.resolve([productRow(cat1.id, 11, "A1"), productRow(cat1.id, 12, "A2"), productRow(cat1.id, 13, "A3")]);
    } else if (call.route === `v1/categories/${cat2.id}/products`) {
      call.resolve([productRow(cat2.id, 21, "B1"), productRow(cat2.id, 22, "B2"), productRow(cat2.id, 23, "B3")]);
    } else {
      call.resolve(emptyCategoryView());
    }
  }
  await env.flush(4);
  // 6 product reads exist, but semaphore strictly bounds in-flight to 4.
  assert.equal(pending.length, 4);
  assert.equal(peak, 4);

  // Resolve in REVERSE order to prove output ordering does not depend on response arrival order.
  const views = new Map([
    [`v1/categories/${cat1.id}/products/${id(11)}/experience`, ruleView(101, "规则-A1")],
    [`v1/categories/${cat1.id}/products/${id(12)}/experience`, ruleView(102, "规则-A2")],
    [`v1/categories/${cat1.id}/products/${id(13)}/experience`, ruleView(103, "规则-A3")],
    [`v1/categories/${cat2.id}/products/${id(21)}/experience`, ruleView(201, "规则-B1")],
    [`v1/categories/${cat2.id}/products/${id(22)}/experience`, ruleView(202, "规则-B2")],
    [`v1/categories/${cat2.id}/products/${id(23)}/experience`, ruleView(203, "规则-B3")],
  ]);
  while (pending.length) {
    const batch = pending.splice(0, pending.length).reverse();
    for (const call of batch) call.resolve(views.get(call.route));
    await env.flush(4);
  }

  assert.equal(peak, 4);
  const html = env.html();
  const titles = ["规则-A1", "规则-A2", "规则-A3", "规则-B1", "规则-B2", "规则-B3"];
  const positions = titles.map(title => html.indexOf(title));
  for (let i = 0; i < positions.length; i++) {
    assert.ok(positions[i] >= 0, `missing ${titles[i]}`);
    if (i > 0) assert.ok(positions[i - 1] < positions[i], `out of order: ${titles[i - 1]} before ${titles[i]}`);
  }
});

test("403 on a product drops only that category's rows and skips remaining queued products in that category", async t => {
  const cat1 = { id: id(10), name: "失权品类" };
  const cat2 = { id: id(20), name: "正常品类" };
  const requested = [];
  const pending = [];
  const api = route => {
    requested.push(route);
    return new Promise((resolve, reject) => pending.push({ route, resolve, reject }));
  };

  const env = mount(t, [cat1, cat2], api);
  await env.flush(2);
  for (const call of pending.splice(0, pending.length)) {
    if (call.route === `v1/categories/${cat1.id}/products`) {
      call.resolve([
        productRow(cat1.id, 11, "P1"),
        productRow(cat1.id, 12, "P2"),
        productRow(cat1.id, 13, "P3"),
        productRow(cat1.id, 14, "P4"),
        productRow(cat1.id, 15, "P5"),
      ]);
    } else if (call.route === `v1/categories/${cat2.id}/products`) {
      call.resolve([productRow(cat2.id, 21, "Q1")]);
    } else {
      call.resolve(emptyCategoryView());
    }
  }
  await env.flush(4);

  // Fail P1 with 403 while P5 (and Q1) are still queued behind the concurrency=4 semaphore.
  while (pending.length) {
    const batch = pending.splice(0, pending.length);
    for (const call of batch) {
      if (call.route === `v1/categories/${cat1.id}/products/${id(11)}/experience`) {
        call.reject(Object.assign(new Error("forbidden"), { status: 403 }));
      } else if (call.route === `v1/categories/${cat2.id}/products/${id(21)}/experience`) {
        call.resolve(ruleView(201, "正常品类规则"));
      } else {
        call.resolve(ruleView(100 + requested.length, "失权品类残留规则"));
      }
    }
    await env.flush(4);
  }

  const html = env.html();
  assert.match(html, /失权品类 · P1暂不可读/);
  assert.doesNotMatch(html, /失权品类残留规则/);
  assert.match(html, /正常品类规则/);
  // P5 was queued beyond the concurrency limit of 4 and must be skipped once cat1 was dropped.
  assert.equal(requested.includes(`v1/categories/${cat1.id}/products/${id(15)}/experience`), false);
});

test("401 aborts queued reads immediately and clears rendered rows", async t => {
  const cat1 = { id: id(10), name: "品类一" };
  const cat2 = { id: id(20), name: "品类二" };
  const cat3 = { id: id(30), name: "品类三" };
  const requested = [];
  const pending = [];
  const api = route => {
    requested.push(route);
    return new Promise((resolve, reject) => pending.push({ route, resolve, reject }));
  };

  const env = mount(t, [cat1, cat2, cat3], api);
  await env.flush(2);
  // First 4 calls are in-flight (cat1 + cat2); cat3's calls are still queued.
  assert.equal(requested.length, 4);
  const first = pending.shift();
  first.reject(Object.assign(new Error("unauthorized"), { status: 401 }));
  await env.flush(4);

  // Even while remaining in-flight calls resolve, rows stay empty and cat3 is never fetched.
  for (const call of pending.splice(0, pending.length)) {
    call.resolve(call.route.endsWith("/products") ? [] : emptyCategoryView());
  }
  await env.flush(4);

  const html = env.html();
  assert.match(html, /品类一暂不可读/);
  assert.match(html, /还没有经验或规则/);
  assert.equal(requested.some(r => r.includes(cat3.id)), false);
});

test("P263: the default filter lists experience a person recorded next to published rules", async t => {
  const cat = { id: id(10), name: "音频类" };
  const api = async route => route.endsWith("/products") ? [productRow(cat.id, 11, "A1"), productRow(cat.id, 12, "A2")]
    : route.endsWith(`${id(11)}/experience`) ? candidateView(301, "经验-A1") : route.endsWith(`${id(12)}/experience`) ? ruleView(302, "规则-A2") : emptyCategoryView();
  const env = mount(t, [cat], api); await env.flush(8);
  const html = env.html();
  assert.match(html, /经验-A1/); assert.match(html, /人工记录 · A1/); assert.match(html, /规则-A2/);
  assert.match(html, /<span class="kind">经验<\/span>/); assert.match(html, /<span class="kind">规则<\/span>/);
  assert.match(html, /<option value="current" selected="">当前有效<\/option>/);
});

test("P268: one list holds rules, experience and 问答; type and status filter apart", async t => {
  const cat = { id: id(20), name: "储能类" };
  const answer = (n, title, state) => ({ id: id(n), lineage_id: id(n + 1), version: 1, content: { title, question: `${title}？`, answer: "答案", draft_origin: "ai_draft" }, review: { state, label: state === "needs_review" ? "需复核" : "有效", priority: 1, verified_by: principalId, draft_origin: "ai_draft", responsible_id: principalId, applicability_scope: "PS 全系列", review_due_at: at }, basis_count: 2 });
  const read = async route => route.endsWith("/verified-answers") ? { items: [answer(401, "问答-有效", "verified"), answer(402, "问答-需复核", "needs_review")] }
    : route.endsWith("/products") ? [productRow(cat.id, 21, "P1")] : route.endsWith(`${id(21)}/experience`) ? ruleView(403, "规则-P1") : emptyCategoryView();
  const env = mount(t, [cat], read, { answers: true });
  await env.flush(8);
  const html = env.html();
  assert.match(html, /规则-P1/); assert.match(html, /问答-有效/); assert.match(html, /<span class="kind">问答<\/span>/);
  // 当前有效 leaves out the 问答 that is due for review; it waits under 需复核.
  assert.doesNotMatch(html, /问答-需复核/);
  assert.match(html, /<option value="" selected="">全部类型<\/option>/);
  assert.match(html, /<option value="current" selected="">当前有效<\/option>/);
});

function elements(node, predicate) {
  if (!node || typeof node !== "object") return [];
  if (Array.isArray(node)) return node.flatMap(child => elements(child, predicate));
  return [...(predicate(node) ? [node] : []), ...elements(node.props?.children, predicate)];
}

function categoryCandidateView(seed, title) {
  const base = candidateView(seed, title);
  return { ...base, candidates: [{ ...base.candidates[0], project_id: null }] };
}

function setupBrowserFetch(t, fetchImpl) {
  const prevWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  const prevFetch = Object.getOwnPropertyDescriptor(globalThis, "fetch");
  const listeners = new Map();
  const win = {
    addEventListener(type, fn) { if (!listeners.has(type)) listeners.set(type, new Set()); listeners.get(type).add(fn); },
    removeEventListener(type, fn) { listeners.get(type)?.delete(fn); },
    dispatchEvent(event) { for (const fn of listeners.get(event.type) ?? []) fn(event); },
  };
  Object.defineProperty(globalThis, "window", { configurable: true, writable: true, value: win });
  Object.defineProperty(globalThis, "fetch", { configurable: true, writable: true, value: fetchImpl });
  clearBrowserReadCache();
  t.after(() => {
    clearBrowserReadCache();
    if (prevWindow) Object.defineProperty(globalThis, "window", prevWindow);
    else delete globalThis.window;
    if (prevFetch) Object.defineProperty(globalThis, "fetch", prevFetch);
    else delete globalThis.fetch;
  });
}

const jsonRes = (body, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  headers: { get: () => null },
  json: async () => structuredClone(body),
});

for (const failStatus of [503, 403]) {
  test(`D966: stale Q&A rows are cleared and open detail closes when re-read fails with ${failStatus}`, async t => {
    const cat = { id: id(30), name: "声学类" };
    const oldAnswer = {
      id: id(501), lineage_id: id(502), version: 1,
      content: { title: "旧缓存问答", question: "旧问题？", answer: "旧答案", draft_origin: "ai_draft" },
      review: { state: "verified", label: "有效", priority: 1, verified_by: principalId, draft_origin: "ai_draft", responsible_id: principalId, applicability_scope: "全系列", review_due_at: at },
      basis_count: 1,
    };
    const pending = [];
    let phase = "prime";
    setupBrowserFetch(t, url => {
      if (phase === "prime") {
        if (url.endsWith("/verified-answers")) return Promise.resolve(jsonRes({ items: [oldAnswer] }));
        if (url.endsWith("/products")) return Promise.resolve(jsonRes([productRow(cat.id, 31, "M1")]));
        if (url.endsWith(`${id(31)}/experience`)) return Promise.resolve(jsonRes(ruleView(503, "核对后规则")));
        return Promise.resolve(jsonRes(emptyCategoryView()));
      }
      return new Promise(resolve => pending.push({ url, resolve }));
    });

    // Prime browserApi cache, then mark stale to simulate SWR on next mount.
    await browserApi(`v1/categories/${cat.id}/experience`);
    await browserApi(`v1/categories/${cat.id}/products`);
    await browserApi(`v1/categories/${cat.id}/experience/verified-answers`);
    await browserApi(`v1/categories/${cat.id}/products/${id(31)}/experience`);
    markBrowserReadCacheStale();
    phase = "revalidate";

    const env = mount(t, [cat], browserApi, { answers: true });
    await env.flush(4);
    // While revalidation is in flight, stale Q&A renders; open its detail panel.
    assert.match(env.html(), /旧缓存问答/);
    const answerBtn = elements(env.tree(), el => el.type === "button" && el.props.className === "workspace-row" && renderToStaticMarkup(el).includes("旧缓存问答"))[0];
    assert.ok(answerBtn, "stale Q&A row should be clickable while revalidating");
    answerBtn.props.onClick();
    env.render();
    assert.match(env.html(), /问答详情/);

    // Settle Round 1: category experience & products succeed, Q&A fails with 503 or 403.
    for (const call of pending.splice(0, pending.length)) {
      if (call.url.endsWith("/verified-answers")) call.resolve(jsonRes({ message: "unavailable" }, failStatus));
      else if (call.url.endsWith("/products")) call.resolve(jsonRes([productRow(cat.id, 31, "M1")]));
      else call.resolve(jsonRes(emptyCategoryView()));
    }
    await env.flush(6);
    // Settle Round 2: product experience succeeds.
    for (const call of pending.splice(0, pending.length)) {
      call.resolve(jsonRes(ruleView(503, "核对后规则")));
    }
    await env.flush(8);

    const html = env.html();
    assert.match(html, /声学类的问答暂不可读/);
    assert.match(html, /核对后规则/);
    assert.doesNotMatch(html, /旧缓存问答/);
    assert.doesNotMatch(html, /问答详情/);
  });
}

for (const failStatus of [403, 503]) {
  test(`D966: stale category rows are cleared and open detail closes when category re-read fails with ${failStatus}`, async t => {
    const cat1 = { id: id(40), name: "失权品类" };
    const cat2 = { id: id(41), name: "保留品类" };
    const cat1Answer = {
      id: id(601), lineage_id: id(602), version: 1,
      content: { title: "失权品类问答", question: "问题？", answer: "答案", draft_origin: "ai_draft" },
      review: { state: "verified", label: "有效", priority: 1, verified_by: principalId, draft_origin: "ai_draft", responsible_id: principalId, applicability_scope: "全系列", review_due_at: at },
      basis_count: 1,
    };
    const pending = [];
    let phase = "prime";
    setupBrowserFetch(t, url => {
      if (phase === "prime") {
        if (url.includes(cat1.id) && url.endsWith("/experience")) return Promise.resolve(jsonRes(categoryCandidateView(610, "旧品类经验")));
        if (url.includes(cat1.id) && url.endsWith("/verified-answers")) return Promise.resolve(jsonRes({ items: [cat1Answer] }));
        if (url.includes(cat2.id) && url.endsWith("/experience")) return Promise.resolve(jsonRes(categoryCandidateView(611, "保留品类经验")));
        if (url.endsWith("/products")) return Promise.resolve(jsonRes([]));
        return Promise.resolve(jsonRes({ items: [] }));
      }
      return new Promise(resolve => pending.push({ url, resolve }));
    });

    await browserApi(`v1/categories/${cat1.id}/experience`);
    await browserApi(`v1/categories/${cat1.id}/products`);
    await browserApi(`v1/categories/${cat1.id}/experience/verified-answers`);
    await browserApi(`v1/categories/${cat2.id}/experience`);
    await browserApi(`v1/categories/${cat2.id}/products`);
    await browserApi(`v1/categories/${cat2.id}/experience/verified-answers`);
    markBrowserReadCacheStale();
    phase = "revalidate";

    const env = mount(t, [cat1, cat2], browserApi, { answers: true });
    await env.flush(4);
    assert.match(env.html(), /旧品类经验/);
    const candBtn = elements(env.tree(), el => el.type === "button" && el.props.className === "workspace-row" && renderToStaticMarkup(el).includes("旧品类经验"))[0];
    assert.ok(candBtn, "stale category candidate row should be clickable while revalidating");
    candBtn.props.onClick();
    env.render();
    assert.match(env.html(), /经验详情/);

    while (pending.length) {
      for (const call of pending.splice(0, pending.length)) {
        if (call.url.includes(cat1.id) && call.url.endsWith("/experience")) {
          call.resolve(jsonRes({ message: "denied" }, failStatus));
        } else if (call.url.includes(cat1.id) && call.url.endsWith("/verified-answers")) {
          call.resolve(jsonRes({ items: [cat1Answer] }));
        } else if (call.url.includes(cat2.id) && call.url.endsWith("/experience")) {
          call.resolve(jsonRes(categoryCandidateView(611, "保留品类经验")));
        } else if (call.url.endsWith("/products")) {
          call.resolve(jsonRes([]));
        } else {
          call.resolve(jsonRes({ items: [] }));
        }
      }
      await env.flush(6);
    }

    const html = env.html();
    assert.match(html, /失权品类暂不可读/);
    assert.doesNotMatch(html, /旧品类经验/);
    assert.doesNotMatch(html, /经验详情/);
    if (failStatus === 403) assert.doesNotMatch(html, /失权品类问答/);
    assert.match(html, /保留品类经验/);
  });
}

test("D966: stale product rule rows are cleared and open detail closes when product re-read fails with 503", async t => {
  const cat = { id: id(50), name: "电机类" };
  const pending = [];
  let phase = "prime";
  setupBrowserFetch(t, url => {
    if (phase === "prime") {
      if (url.endsWith("/products")) return Promise.resolve(jsonRes([productRow(cat.id, 51, "P-Old")]));
      if (url.endsWith(`${id(51)}/experience`)) return Promise.resolve(jsonRes(ruleView(701, "旧型号缓存规则")));
      if (url.endsWith("/verified-answers")) return Promise.resolve(jsonRes({ items: [] }));
      return Promise.resolve(jsonRes(emptyCategoryView()));
    }
    return new Promise(resolve => pending.push({ url, resolve }));
  });

  await browserApi(`v1/categories/${cat.id}/experience`);
  await browserApi(`v1/categories/${cat.id}/products`);
  await browserApi(`v1/categories/${cat.id}/experience/verified-answers`);
  await browserApi(`v1/categories/${cat.id}/products/${id(51)}/experience`);
  markBrowserReadCacheStale();
  phase = "revalidate";

  const env = mount(t, [cat], browserApi, { answers: true });
  await env.flush(4);
  // Settle Round 1 so product experience starts and emits stale rule row.
  for (const call of pending.splice(0, pending.length)) {
    if (call.url.endsWith("/products")) call.resolve(jsonRes([productRow(cat.id, 51, "P-Old")]));
    else if (call.url.endsWith("/verified-answers")) call.resolve(jsonRes({ items: [] }));
    else call.resolve(jsonRes(emptyCategoryView()));
  }
  await env.flush(6);
  assert.match(env.html(), /旧型号缓存规则/);
  const ruleBtn = elements(env.tree(), el => el.type === "button" && el.props.className === "workspace-row" && renderToStaticMarkup(el).includes("旧型号缓存规则"))[0];
  assert.ok(ruleBtn, "stale product rule should be clickable while revalidating");
  ruleBtn.props.onClick();
  env.render();
  assert.match(env.html(), /规则详情/);

  // Product experience re-read fails with 503.
  for (const call of pending.splice(0, pending.length)) {
    call.resolve(jsonRes({ message: "unavailable" }, 503));
  }
  await env.flush(8);

  const html = env.html();
  assert.match(html, /电机类 · P-Old暂不可读/);
  assert.doesNotMatch(html, /旧型号缓存规则/);
  assert.doesNotMatch(html, /规则详情/);
});
