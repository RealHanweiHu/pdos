import type { NextRequest } from "next/server";
import { sameOrigin } from "@/lib/server/request-origin";
import { validGuideAction } from "@/lib/getting-started";
import { guideError, guideProxy } from "@/lib/server/getting-started-proxy";

export async function GET(request: NextRequest) {
  if (request.nextUrl.searchParams.size) return guideError("起步指引不接受其他身份或范围。", 422);
  return guideProxy();
}

export async function POST(request: NextRequest) {
  if (!sameOrigin(request)) return guideError("请从当前站点保存。", 403, "FORBIDDEN_SCOPE");
  if (request.nextUrl.searchParams.size) return guideError("起步指引不接受其他身份或范围。", 422);
  if (!request.headers.get("content-type")?.toLowerCase().startsWith("application/json")) return guideError("请提交 JSON。", 422);
  let value: unknown;
  try {
    const text = await request.text();
    if (text.length > 1024) return guideError("内容过长。", 422);
    value = JSON.parse(text);
  } catch { return guideError("内容无效。", 422); }
  if (!validGuideAction(value)) return guideError("请只保存本人的起步指引状态。", 422);
  return guideProxy(value);
}
