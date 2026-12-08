/** 浏览器侧通用 BFF 读取：GET 无体、POST JSON；错误保留服务端 code/status/detail/recovery。 */
import { newRequestId, recordRequest } from "./request-log";
const READ_CACHE_TTL_MS = 15_000;
const LONG_READ_CACHE_TTL_MS = 60_000;
const READ_CACHE_MAX_ENTRIES = 120;
// Slow-changing personal profile/guide reads reuse a 60s window (still cleared on any write or manual refresh).
const LONG_TTL_PATHS = /^v1\/personal\/(?:preferences|getting-started(?:\/hints)?)(?:[?#]|$)/i;
// Never serve live/streaming/auth/polling/boards-keyed paths from the generic TTL cache.
const NO_TTL_CACHE =
  /^(?:v1\/session|local-session|auth\/)|\/(?:agent-runs|events|stream|notifications|reconciliation|process|scan|exports|download|workspace)(?:[/?#]|$)|^v1\/personal\/boards(?:[?#]|$)/i;

type CachedRead = { at: number; value: unknown };
const readCache = new Map<string, CachedRead>();
const inflightReads = new Map<string, Promise<unknown>>();
let cacheEpoch = 0;

export const readCacheClearedEvent = "pdos:read-cache-cleared";

/** Clear all cached GET responses (called on any mutation, sign-out, auth failure, or manual refresh). */
export function clearBrowserReadCache(): void {
  cacheEpoch += 1;
  readCache.clear();
  inflightReads.clear();
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(readCacheClearedEvent));
  }
}

function setCachedRead(path: string, value: unknown): void {
  if (readCache.size >= READ_CACHE_MAX_ENTRIES) {
    const oldest = readCache.keys().next().value;
    if (oldest !== undefined) readCache.delete(oldest);
  }
  readCache.set(path, { at: Date.now(), value });
}

export async function browserApi<T>(path: string, body?: unknown): Promise<T> {
  const isBrowser = typeof window !== "undefined";
  const isGet = body === undefined;
  const cacheable = isBrowser && isGet && !NO_TTL_CACHE.test(path);

  if (cacheable) {
    const ttl = LONG_TTL_PATHS.test(path) ? LONG_READ_CACHE_TTL_MS : READ_CACHE_TTL_MS;
    const hit = readCache.get(path);
    if (hit && Date.now() - hit.at < ttl) {
      return hit.value as T;
    }
    const existing = inflightReads.get(path);
    if (existing) return existing as Promise<T>;
  }

  if (!isGet) {
    clearBrowserReadCache();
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
      clearBrowserReadCache();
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
