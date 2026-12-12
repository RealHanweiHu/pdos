import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import Module, { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const dir = path.dirname(fileURLToPath(import.meta.url));
const web = path.resolve(dir, "../..");
const dep = createRequire(path.join(web, "package.json"));
const ts = dep("typescript");

const cache = new Map();
function load(filename) {
  if (cache.has(filename)) return cache.get(filename).exports;
  const loaded = new Module(filename);
  cache.set(filename, loaded);
  loaded.require = name => {
    if (name.startsWith("./")) return load(path.join(path.dirname(filename), name.slice(2) + ".ts"));
    return dep(name);
  };
  loaded._compile(
    ts.transpileModule(readFileSync(filename, "utf8"), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
    }).outputText,
    filename,
  );
  return loaded.exports;
}

const {
  browserApi,
  clearBrowserReadCache,
  prefetchBrowserRead,
  readCacheClearedEvent,
  readCacheStaleEvent,
  readStaleWhileRevalidate,
} = load(path.join(dir, "browser-api.ts"));

function responseJson(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => null },
    json: async () => structuredClone(body),
  };
}

function setupEnv(t, fetchImpl) {
  const events = [];
  const listeners = new Map();
  const prevWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  const prevFetch = Object.getOwnPropertyDescriptor(globalThis, "fetch");
  const win = {
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) { listeners.get(type)?.delete(fn); },
    dispatchEvent(event) {
      events.push(event.type);
      for (const fn of listeners.get(event.type) ?? []) fn(event);
    },
  };
  Object.defineProperty(globalThis, "window", { configurable: true, writable: true, value: win });
  Object.defineProperty(globalThis, "fetch", { configurable: true, writable: true, value: fetchImpl });
  clearBrowserReadCache();
  events.length = 0;
  t.after(() => {
    clearBrowserReadCache();
    if (prevWindow) Object.defineProperty(globalThis, "window", prevWindow);
    else delete globalThis.window;
    if (prevFetch) Object.defineProperty(globalThis, "fetch", prevFetch);
    else delete globalThis.fetch;
  });
  return { events };
}

test("after a write, plain browserApi awaits a single deduped refetch and returns fresh data", async t => {
  const requests = [];
  let version = 1;
  let releaseSecondGet;
  const env = setupEnv(t, (url, init) => {
    requests.push({ url, method: init.method });
    if (init.method === "POST") {
      version = 2;
      return Promise.resolve(responseJson({ ok: true }));
    }
    if (version === 1) return Promise.resolve(responseJson({ version: 1, title: "before" }));
    return new Promise(resolve => {
      releaseSecondGet = () => resolve(responseJson({ version: 2, title: "after" }));
    });
  });

  // Prime cache with v1.
  const first = await browserApi("v1/personal/projects?page_size=100");
  assert.deepEqual(first, { version: 1, title: "before" });
  // Fresh cache hit makes no extra network request.
  assert.deepEqual(await browserApi("v1/personal/projects?page_size=100"), { version: 1, title: "before" });
  assert.equal(requests.length, 1);

  // Write marks cache stale (does not emit full clear).
  await browserApi("v1/commands", { op: "save" });
  assert.ok(env.events.includes(readCacheStaleEvent));
  assert.ok(!env.events.includes(readCacheClearedEvent));

  // Two concurrent plain reads after write trigger exactly one refetch and both resolve to fresh v2.
  const p1 = browserApi("v1/personal/projects?page_size=100");
  const p2 = browserApi("v1/personal/projects?page_size=100");
  const getsAfterWrite = requests.filter(r => r.method === "GET");
  assert.equal(getsAfterWrite.length, 2);
  releaseSecondGet();
  const [r1, r2] = await Promise.all([p1, p2]);
  assert.deepEqual(r1, { version: 2, title: "after" });
  assert.deepEqual(r2, { version: 2, title: "after" });

  // Subsequent read hits fresh v2 cache with zero extra requests.
  assert.deepEqual(await browserApi("v1/personal/projects?page_size=100"), { version: 2, title: "after" });
  assert.equal(requests.filter(r => r.method === "GET").length, 2);
});

test("after a write, opt-in readStaleWhileRevalidate delivers stale value first, triggers one refetch, then delivers fresh value", async t => {
  const requests = [];
  let version = 1;
  let releaseRefetch;
  setupEnv(t, (url, init) => {
    requests.push({ url, method: init.method });
    if (init.method === "POST") {
      version = 2;
      return Promise.resolve(responseJson({ saved: true }));
    }
    if (version === 1) return Promise.resolve(responseJson({ version: 1, items: ["old"] }));
    return new Promise(resolve => {
      releaseRefetch = () => resolve(responseJson({ version: 2, items: ["new"] }));
    });
  });

  // Prime cache with v1.
  await browserApi("v1/personal/project-cockpit");
  assert.equal(requests.length, 1);

  // Write marks entry stale while retaining v1.
  await browserApi("v1/commands", { op: "edit" });

  // Opt-in SWR delivers stale v1 immediately while starting exactly one refetch.
  const delivered = [];
  const swrPromise = readStaleWhileRevalidate(browserApi, "v1/personal/project-cockpit", (value, meta) => {
    delivered.push({ value, stale: meta.stale });
  });
  // A concurrent read while revalidating shares the same single refetch.
  const concurrentPromise = browserApi("v1/personal/project-cockpit");
  assert.deepEqual(delivered, [{ value: { version: 1, items: ["old"] }, stale: true }]);
  assert.equal(requests.filter(r => r.method === "GET").length, 2);

  releaseRefetch();
  const [swrResult, concurrentResult] = await Promise.all([swrPromise, concurrentPromise]);
  assert.deepEqual(swrResult, { version: 2, items: ["new"] });
  assert.deepEqual(concurrentResult, { version: 2, items: ["new"] });
  assert.deepEqual(delivered, [
    { value: { version: 1, items: ["old"] }, stale: true },
    { value: { version: 2, items: ["new"] }, stale: false },
  ]);

  // Cache now holds fresh v2, so the next read does not emit stale or refetch.
  const nextDelivered = [];
  const cached = await readStaleWhileRevalidate(browserApi, "v1/personal/project-cockpit", (value, meta) => {
    nextDelivered.push({ value, stale: meta.stale });
  });
  assert.deepEqual(cached, { version: 2, items: ["new"] });
  assert.deepEqual(nextDelivered, [{ value: { version: 2, items: ["new"] }, stale: false }]);
  assert.equal(requests.filter(r => r.method === "GET").length, 2);
});

test("401 and 403 responses still perform a full cache clear and never serve stale data", async t => {
  for (const status of [401, 403]) {
    let calls = 0;
    const env = setupEnv(t, (url) => {
      calls += 1;
      if (url.endsWith("/denied")) return Promise.resolve(responseJson({ message: "denied" }, status));
      return Promise.resolve(responseJson({ secret: `v${calls}` }));
    });

    await browserApi("v1/personal/project-cockpit");
    await assert.rejects(browserApi("v1/denied"), { status });
    assert.ok(env.events.includes(readCacheClearedEvent));

    const delivered = [];
    const fresh = await readStaleWhileRevalidate(browserApi, "v1/personal/project-cockpit", (value, meta) => {
      delivered.push({ value, stale: meta.stale });
    });
    assert.deepEqual(delivered, [{ value: fresh, stale: false }]);
    assert.equal(delivered.some(item => item.stale), false);
  }
});

test("prefetchBrowserRead is reused by the component's first read (one request, not two) for both cacheable and boards paths", async t => {
  const requests = [];
  let releaseBoards;
  setupEnv(t, (url, init) => {
    requests.push({ url, method: init.method });
    if (url === "/api/v1/personal/boards") {
      return new Promise(resolve => {
        releaseBoards = () => resolve(responseJson({ version: "personal-boards/v1", ok: true }));
      });
    }
    return Promise.resolve(responseJson({ items: [{ id: "p1" }] }));
  });

  // 1. Cacheable path prefetched before mount -> component hits in-flight/cached read (1 request).
  prefetchBrowserRead("v1/personal/projects?page_size=100");
  const projects = await browserApi("v1/personal/projects?page_size=100");
  assert.deepEqual(projects, { items: [{ id: "p1" }] });
  assert.equal(requests.filter(r => r.url === "/api/v1/personal/projects?page_size=100").length, 1);

  // 2. NO_TTL_CACHE boards path prefetched before mount -> component reuses the single in-flight request.
  prefetchBrowserRead("v1/personal/boards");
  const boardsPromise = browserApi("v1/personal/boards");
  assert.equal(requests.filter(r => r.url === "/api/v1/personal/boards").length, 1);
  releaseBoards();
  assert.deepEqual(await boardsPromise, { version: "personal-boards/v1", ok: true });

  // 3. Prefetch slot is consume-once and cleared by writes: a subsequent write invalidates any unused prefetch.
  prefetchBrowserRead("v1/personal/boards");
  const staleRelease = releaseBoards;
  await browserApi("v1/commands", { op: "mutate" });
  staleRelease();
  const freshBoardsPromise = browserApi("v1/personal/boards");
  assert.equal(requests.filter(r => r.url === "/api/v1/personal/boards").length, 3);
  releaseBoards();
  await freshBoardsPromise;
});
