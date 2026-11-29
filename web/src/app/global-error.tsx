"use client";

import { useEffect } from "react";
import { isChunkLoadError } from "@/lib/chunk-load-error";

const fallbackStyles = `
  :root {
    --ge-bg: #ffffff;
    --ge-fg: #232428;
    --ge-subtle: #64656e;
    --ge-surface: #ffffff;
    --ge-muted: #f1f1f3;
    --ge-border: #e6e6e9;
    --ge-primary: #c2410c;
    --ge-primary-fg: #ffffff;
    --ge-danger: #be123c;
    --ge-danger-bg: rgba(190, 18, 60, 0.08);
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --ge-bg: #121316;
      --ge-fg: #e6e6ea;
      --ge-subtle: #a5a6b0;
      --ge-surface: #17191d;
      --ge-muted: #1d2024;
      --ge-border: #2b2d34;
      --ge-primary: #fb923c;
      --ge-primary-fg: #17191d;
      --ge-danger: #fb7185;
      --ge-danger-bg: rgba(251, 113, 133, 0.14);
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    min-height: 100dvh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 24px;
    background: var(--ge-bg);
    color: var(--ge-fg);
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
    font-size: 13px;
    line-height: 1.6;
  }
  .ge-card {
    width: 100%;
    max-width: 448px;
    border: 1px solid var(--ge-border);
    border-radius: 8px;
    background: var(--ge-surface);
    padding: 24px;
  }
  .ge-badge {
    display: inline-block;
    margin-bottom: 12px;
    padding: 2px 8px;
    border-radius: 999px;
    background: var(--ge-danger-bg);
    color: var(--ge-danger);
    font-size: 12px;
    font-weight: 500;
  }
  .ge-title {
    margin: 0 0 8px;
    font-size: 16px;
    font-weight: 600;
  }
  .ge-desc {
    margin: 0 0 16px;
    color: var(--ge-subtle);
    font-size: 12px;
  }
  .ge-digest {
    margin: 0 0 16px;
    padding: 8px 12px;
    border: 1px solid var(--ge-border);
    border-radius: 6px;
    background: var(--ge-muted);
    color: var(--ge-subtle);
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 12px;
  }
  .ge-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .ge-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    height: 32px;
    padding: 0 12px;
    border-radius: 8px;
    border: 1px solid var(--ge-border);
    background: transparent;
    color: var(--ge-fg);
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
  }
  .ge-btn:hover { background: var(--ge-muted); }
  .ge-btn:focus-visible { outline: 2px solid var(--ge-primary); outline-offset: 2px; }
  .ge-btn-primary {
    border-color: transparent;
    background: var(--ge-primary);
    color: var(--ge-primary-fg);
  }
  .ge-btn-primary:hover { opacity: 0.9; background: var(--ge-primary); }
`;

export default function GlobalError({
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
    <html lang="zh-CN">
      <body>
        <style>{fallbackStyles}</style>
        <main role="alert" className="ge-card">
          <span className="ge-badge">应用恢复</span>
          <h1 className="ge-title">应用暂时无法显示</h1>
          <p className="ge-desc">
            {incomplete ? "页面文件没有下载完整，可能是网络较慢、代理中断，或系统刚更新过。已保存的数据不受影响，请重新加载。" : "PDOS 研发工作区在加载页面框架时遇到异常。已保存的数据不受影响，你可以重试当前视图，或重新进入工作台首页。"}
          </p>
          {error.digest && (
            <p className="ge-digest">参考编号：{error.digest}</p>
          )}
          <div className="ge-actions">
            <button
              type="button"
              className="ge-btn ge-btn-primary"
              onClick={() => incomplete ? window.location.reload() : reset()}
            >
              {incomplete ? "重新加载" : "重试"}
            </button>
            <button
              type="button"
              className="ge-btn"
              onClick={() => {
                window.location.href = new URL("/", window.location.origin).href;
              }}
            >
              返回工作台
            </button>
          </div>
        </main>
      </body>
    </html>
  );
}
