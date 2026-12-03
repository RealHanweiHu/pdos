import { cookies } from "next/headers";

const responseHeaders = { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" };
export const guideError = (message: string, status: number, code = "VALIDATION_FAILED") => Response.json({ code, message }, { status, headers: responseHeaders });

/** Same-session proxy for the self-owned cold-start guide (D90); no identity or scope is forwarded. */
export async function guideProxy(body?: unknown, suffix: "" | "/hints" = "") {
  const token = (await cookies()).get("pdos-next-session")?.value;
  if (!token) return guideError("请进入有效会话。", 401, "UNAUTHENTICATED");
  const base = process.env.PDOS_NEXT_API_URL;
  if (!base) return guideError("服务尚未配置。", 503, "SOURCE_UNAVAILABLE");
  try {
    const response = await fetch(`${base}/v1/personal/getting-started${suffix}`, {
      method: body === undefined ? "GET" : "POST",
      headers: { Authorization: `Bearer ${token}`, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store", redirect: "error", signal: AbortSignal.timeout(30000),
    });
    return new Response(await response.arrayBuffer(), { status: response.status, headers: { ...responseHeaders, "Content-Type": response.headers.get("Content-Type") ?? "application/json" } });
  } catch { return guideError("起步指引暂不可用，请重新读取。", 503, "SOURCE_UNAVAILABLE"); }
}
