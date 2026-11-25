import Link from "next/link";
import { Compass, FolderOpen, House } from "@phosphor-icons/react/ssr";
import { buttonVariants } from "@/components/ui/button";

export default function NotFound() {
  return (
    <main className="flex min-h-dvh items-center justify-center bg-background px-6 py-12 text-foreground">
      <section className="panel w-full max-w-md space-y-5">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 inline-flex size-9 shrink-0 items-center justify-center rounded-lg border border-border bg-muted text-muted-foreground">
            <Compass size={20} weight="duotone" aria-hidden="true" />
          </span>
          <div className="min-w-0 space-y-1.5">
            <p className="font-mono text-xs text-muted-foreground">404</p>
            <h1 className="text-base font-semibold tracking-tight text-foreground">
              页面不存在或已移动
            </h1>
            <p className="subtle leading-relaxed">
              未能找到你访问的地址，可能是链接已失效、对应记录已被移除，或当前账号无权查看该路径。
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Link href="/" className={buttonVariants({ variant: "default" })}>
            <House aria-hidden="true" />
            返回工作台
          </Link>
          <Link
            href="/?area=projects"
            className={buttonVariants({ variant: "outline" })}
          >
            <FolderOpen aria-hidden="true" />
            查看项目列表
          </Link>
        </div>
      </section>
    </main>
  );
}
