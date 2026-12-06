import type { NextRequest } from "next/server";
import { paiUnifiedConversationsRead } from "@/lib/server/pai-session-presentation-proxy";

export async function GET(request: NextRequest) {
  return paiUnifiedConversationsRead(request);
}
