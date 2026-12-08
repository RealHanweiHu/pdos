// W19 (P259, D870): the last API calls this tab made, so a problem found while using
// a page can be reported with its request id and reproduced from the server's log and
// the run trace. Kept in memory only; nothing is sent anywhere.
// In the browser console: `__pdosRequests()` lists them, newest last.

export type RequestRecord = {
  at: string;
  method: "GET" | "POST";
  path: string;
  status: number | "network_error";
  ms: number;
  requestId: string;
  serverTiming: string | null;
};

const LIMIT = 50;
const records: RequestRecord[] = [];

export function newRequestId(): string {
  const random = globalThis.crypto?.randomUUID?.();
  return random ? random.replaceAll("-", "") : `${Date.now().toString(16)}${Math.random().toString(16).slice(2, 14)}`;
}

// Path without query values: ids in the path stay (they are what a report needs),
// free-text search terms in the query do not.
export function reportPath(path: string): string {
  const [base, query] = path.split("?", 2);
  if (!query) return base;
  const keys = [...new URLSearchParams(query).keys()];
  return `${base}?${[...new Set(keys)].map(key => `${key}=…`).join("&")}`;
}

export function recordRequest(record: RequestRecord): void {
  records.push({ ...record, path: reportPath(record.path) });
  if (records.length > LIMIT) records.splice(0, records.length - LIMIT);
}

export function recentRequests(): RequestRecord[] {
  return records.map(record => ({ ...record }));
}

export function clearRequestLog(): void {
  records.length = 0;
}

if (typeof window !== "undefined") {
  (window as unknown as { __pdosRequests?: () => RequestRecord[] }).__pdosRequests = recentRequests;
}
