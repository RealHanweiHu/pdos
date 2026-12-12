/** 浏览器侧通用 BFF 读取：GET 无体、POST JSON；错误保留服务端 code/status/detail/recovery。 */
import { newRequestId, recordRequest } from "./request-log";
const READ_CACHE_TTL_MS = 15_000;
const LONG_READ_CACHE_TTL_MS = 60_000;
const MAX_STALE_AGE_MS = 5 * 60_000;
const PREFETCH_CONSUME_TTL_MS = 5_000;
const READ_CACHE_MAX_ENTRIES = 120;
// Slow-changing personal profile/guide reads reuse a 60s window (marked stale on writes, cleared on auth failure/manual refresh).
const LONG_TTL_PATHS = /^v1\/personal\/(?:preferences|getting-started(?:\/hints)?)(?:[?#]|$)/i;
// Never serve live/streaming/auth/polling/boards-keyed paths from the generic TTL cache.
const NO_TTL_CACHE =
  /^(?:v1\/session|local-session|auth\/)|\/(?:agent-runs|events|stream|notifications|reconciliation|process|scan|exports|download|workspace)(?:[/?#]|$)|^v1\/personal\/boards(?:[?#]|$)/i;

type CachedRead = { at: number; value: unknown; stale: boolean };
type PrefetchedRead = { at: number; epoch: number; promise: Promise<unknown> };
const readCache = new Map<string, CachedRead>();
const inflightReads = new Map<string, Promise<unknown>>();
// Short-lived consume-once prefetch slots for NO_TTL_CACHE navigation reads (e.g. v1/personal/boards).
const prefetchedReads = new Map<string, PrefetchedRead>();
let cacheEpoch = 0;

export const readCacheClearedEvent = "pdos:read-cache-cleared";
export const readCacheStaleEvent = "pdos:read-cache-stale";

/** Clear all cached GET responses (called on sign-out, 401/403 auth failure, or manual refresh). */
export function clearBrowserReadCache(): void {
  cacheEpoch += 1;
  readCache.clear();
  inflightReads.clear();
  prefetchedReads.clear();
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(readCacheClearedEvent));
  }
}

/** Remove a single path from the browser GET cache and consume-once prefetch slot. */
export function evictBrowserReadCache(path: string): void {
  readCache.delete(path);
  prefetchedReads.delete(path);
}

/**
 * Mark all cached GET responses stale without deleting their values (called before and after writes).
 * Plain `browserApi(path)` calls on stale entries await a single deduped refetch; opt-in SWR
 * callers (`readStaleWhileRevalidate`) may display the stale value immediately while that same
 * refetch runs in flight.
 */
export function markBrowserReadCacheStale(): void {
  cacheEpoch += 1;
  for (const entry of readCache.values()) {
    entry.stale = true;
  }
  inflightReads.clear();
  prefetchedReads.clear();
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(readCacheStaleEvent));
  }
}

function setCachedRead(path: string, value: unknown): void {
  if (readCache.size >= READ_CACHE_MAX_ENTRIES && !readCache.has(path)) {
    const oldest = readCache.keys().next().value;
    if (oldest !== undefined) readCache.delete(oldest);
  }
  readCache.set(path, { at: Date.now(), value, stale: false });
}

function isFreshHit(path: string, hit: CachedRead, now: number): boolean {
  if (hit.stale) return false;
  const ttl = LONG_TTL_PATHS.test(path) ? LONG_READ_CACHE_TTL_MS : READ_CACHE_TTL_MS;
  return now - hit.at < ttl;
}

/**
 * Warm a GET path ahead of component mount (e.g. at route resolution or link hover).
 * Cacheable paths populate `inflightReads` and `readCache`; `NO_TTL_CACHE` paths (such as
 * `v1/personal/boards`) hold a single consume-once slot cleared on writes or 401/403 so the
 * mounted page's first `browserApi(path)` reuses the same in-flight/settled request.
 */
export function prefetchBrowserRead(path: string): void {
  if (typeof window === "undefined") return;
  if (!NO_TTL_CACHE.test(path)) {
    void browserApi<unknown>(path).catch(() => undefined);
    return;
  }
  const now = Date.now();
  const existing = prefetchedReads.get(path);
  if (existing && existing.epoch === cacheEpoch && now - existing.at < PREFETCH_CONSUME_TTL_MS) return;
  const epoch = cacheEpoch;
  const promise = browserApi<unknown>(path);
  const slot: PrefetchedRead = { at: now, epoch, promise };
  prefetchedReads.set(path, slot);
  // Drop failed prefetches immediately so the mounted component retries cleanly.
  void promise.catch(() => {
    if (prefetchedReads.get(path) === slot) prefetchedReads.delete(path);
  });
}

/**
 * Opt-in stale-while-revalidate GET for initial-mount / navigation reads ONLY.
 * Never use in save handlers or for reads that supply `expected_revision` or idempotency inputs.
 *
 * If a stale cached value exists (marked stale by a write or past TTL within MAX_STALE_AGE_MS),
 * `onUpdate(cached, { stale: true })` runs immediately while a single deduped refetch executes
 * via `api(path)`. When the refetch resolves, `onUpdate(fresh, { stale: false })` runs once and
 * the returned promise resolves with the fresh value.
 */
export async function readStaleWhileRevalidate<T>(
  api: <R>(path: string, body?: unknown) => Promise<R>,
  path: string,
  onUpdate: (value: T, meta: { stale: boolean }) => void,
): Promise<T> {
  if (api === browserApi && typeof window !== "undefined" && !NO_TTL_CACHE.test(path)) {
    const hit = readCache.get(path);
    const now = Date.now();
    if (hit && !isFreshHit(path, hit, now) && now - hit.at < MAX_STALE_AGE_MS) {
      onUpdate(hit.value as T, { stale: true });
    }
  }
  const fresh = await api<T>(path);
  onUpdate(fresh, { stale: false });
  return fresh;
}

export async function browserApi<T>(path: string, body?: unknown): Promise<T> {
  const isBrowser = typeof window !== "undefined";
  const isGet = body === undefined;
  const cacheable = isBrowser && isGet && !NO_TTL_CACHE.test(path);

  if (isBrowser && isGet && !cacheable) {
    const warmed = prefetchedReads.get(path);
    if (warmed) {
      prefetchedReads.delete(path);
      if (warmed.epoch === cacheEpoch && Date.now() - warmed.at < PREFETCH_CONSUME_TTL_MS) {
        return warmed.promise as Promise<T>;
      }
    }
  }

  if (cacheable) {
    const hit = readCache.get(path);
    if (hit && isFreshHit(path, hit, Date.now())) {
      return hit.value as T;
    }
    const existing = inflightReads.get(path);
    if (existing) return existing as Promise<T>;
  }

  if (!isGet) {
    markBrowserReadCacheStale();
  }

  const requestEpoch = cacheEpoch;
  const run = (async (): Promise<T> => {
    // W19: one id per call, shared with the BFF, the API log and any run it starts.
    const requestId = newRequestId();
    const started = Date.now();
    const method = isGet ? "GET" : "POST";
    let response: Response;
    try {
      response = await fetch(`/api/${path}`, {
        method,
        headers: { "Content-Type": "application/json", "X-Request-ID": requestId },
        body: isGet ? undefined : JSON.stringify(body),
        cache: "no-store",
      });
    } catch (failure) {
      recordRequest({ at: new Date(started).toISOString(), method, path, status: "network_error", ms: Date.now() - started, requestId, serverTiming: null });
      throw failure;
    }
    recordRequest({ at: new Date(started).toISOString(), method, path, status: response.status, ms: Date.now() - started, requestId: response.headers.get("X-Request-ID") ?? requestId, serverTiming: response.headers.get("Server-Timing") });
    const value = await response.json();
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) clearBrowserReadCache();
      throw Object.assign(new Error(value.message ?? "服务暂不可用。"), {
        code: value.code,
        status: response.status,
        detail: value.detail,
        recovery: value.recovery,
        requestId: response.headers.get("X-Request-ID") ?? requestId,
      });
    }
    if (!isGet) {
      markBrowserReadCacheStale();
    } else if (cacheable && cacheEpoch === requestEpoch) {
      setCachedRead(path, value);
    }
    return value as T;
  })();

  if (cacheable) {
    inflightReads.set(path, run);
    const cleanup = () => {
      if (inflightReads.get(path) === run) inflightReads.delete(path);
    };
    run.then(cleanup, cleanup);
  }
  return run;
}
