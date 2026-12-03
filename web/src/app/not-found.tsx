"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Button } from "@/components/ui/button";

/**
 * P1-12: An unauthenticated deep link or obsolete path should guide the person to sign in
 * with `?next=` preserved instead of looking like a broken 404 page.
 */
export default function NotFound() {
  const pathname = usePathname();
  const safePath = pathname && pathname.startsWith("/") && !pathname.startsWith("//") ? pathname : "";
  const loginHref = safePath ? `/login?next=${encodeURIComponent(safePath)}` : "/login";

  function openLogin() {
    const full = `${window.location.pathname}${window.location.search}`;
    const target = full.startsWith("/") && !full.startsWith("//")
      ? `/login?next=${encodeURIComponent(full)}`
      : loginHref;
    window.location.assign(target);
  }

  return (
    <main className="mx-auto flex min-h-[70vh] max-w-md flex-col justify-center px-6 py-16">
      <div className="panel space-y-4">
        <p className="text-xs font-medium text-muted-foreground">PDOS 研发工作区</p>
        <h1 className="text-xl font-semibold">无法直接打开此页面</h1>
        <p className="text-sm text-muted-foreground">
          如果你是从钉钉或同事转发的链接进入，可能需要先登录工作区；若已登录，则此地址已失效或无权访问。
        </p>
        <div className="flex flex-wrap gap-2">
          <Button type="button" onClick={openLogin}>
            登录并继续
          </Button>
          <Button asChild variant="outline">
            <Link href="/">返回我的工作</Link>
          </Button>
        </div>
      </div>
    </main>
  );
}
