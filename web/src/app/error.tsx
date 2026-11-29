"use client";

import { useEffect } from "react";
import Link from "next/link";
import { ArrowClockwise, House, WarningCircle } from "@phosphor-icons/react";
import { Button, buttonVariants } from "@/components/ui/button";
import { isChunkLoadError } from "@/lib/chunk-load-error";

export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  const incomplete = isChunkLoadError(error);

  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main
      role="alert"
      className="flex min-h-dvh items-center justify-center bg-background px-6 py-12 text-foreground"
    >
      <section className="panel w-full max-w-md space-y-5">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 inline-flex size-9 shrink-0 items-center justify-center rounded-lg border border-destructive/20 bg-destructive/10 text-destructive">
            <WarningCircle size={20} weight="duotone" aria-hidden="true" />
          </span>
          <div className="min-w-0 space-y-1.5">
            <h1 className="text-base font-semibold tracking-tight text-foreground">
              页面暂时无法显示
            </h1>
            <p className="subtle leading-relaxed">
              {incomplete ? "页面文件没有下载完整，可能是网络较慢、代理中断，或系统刚更新过。已保存的业务数据不受影响，请重新加载。" : "当前页面在渲染时遇到异常。已保存的业务数据不会因此丢失，你可以尝试重新加载，或先返回工作台继续处理其他工作。"}
            </p>
          </div>
        </div>

        {error.digest && (
          <p className="rounded-md border border-border bg-muted/60 px-3 py-2 font-mono text-xs text-muted-foreground">
            参考编号：{error.digest}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Button type="button" onClick={() => incomplete ? window.location.reload() : reset()}>
            <ArrowClockwise aria-hidden="true" />
            {incomplete ? "重新加载" : "重试"}
          </Button>
          <Link href="/" className={buttonVariants({ variant: "outline" })}>
            <House aria-hidden="true" />
            返回工作台
          </Link>
        </div>
      </section>
    </main>
  );
}
