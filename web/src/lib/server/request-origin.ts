import type { NextRequest } from "next/server";

/** Effective client protocol, respecting X-Forwarded-Proto overwritten by reverse proxies (D210/P227). */
export function requestProtocol(request: NextRequest): string {
  const forwarded = request.headers.get("x-forwarded-proto")?.split(",")[0]?.trim().toLowerCase();
  if (forwarded === "https" || forwarded === "http") return `${forwarded}:`;
  return request.nextUrl.protocol;
}

export function sameOrigin(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");
  if (!origin || !host) return false;
  try {
    const parsed = new URL(origin);
    // Next's internal URL may use localhost/http when the browser reaches Nginx over HTTPS.
    return parsed.host === host && parsed.protocol === requestProtocol(request);
  } catch { return false; }
}
