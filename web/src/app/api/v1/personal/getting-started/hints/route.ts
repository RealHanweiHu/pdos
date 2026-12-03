import type { NextRequest } from "next/server";
import { guideError, guideProxy } from "@/lib/server/getting-started-proxy";

export async function GET(request: NextRequest) {
  if (request.nextUrl.searchParams.size) return guideError("起步指引不接受其他身份或范围。", 422);
  return guideProxy(undefined, "/hints");
}
