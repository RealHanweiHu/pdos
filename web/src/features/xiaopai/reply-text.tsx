"use client";

import { Children, isValidElement, useState, type ReactNode } from "react";
import { Check, Copy } from "@phosphor-icons/react";
import { compiler, type MarkdownToJSX } from "markdown-to-jsx";
import { formatMoment } from "@/lib/format-time";
import styles from "./pai-conversation.module.css";

function extractText(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractText).join("");
  if (isValidElement<{ children?: ReactNode }>(node)) return extractText(node.props.children);
  return "";
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const [copied, setCopied] = useState(false);
  const child = Children.toArray(children)[0];
  const className = isValidElement<{ className?: string }>(child) ? child.props.className ?? "" : "";
  const lang = className.match(/(?:lang|language)-([\w+-]+)/)?.[1] ?? "";
  const raw = extractText(children);
  const copy = () => {
    if (typeof navigator === "undefined" || !navigator.clipboard) return;
    void navigator.clipboard.writeText(raw).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    }).catch(() => {});
  };
  return (
    <div className={styles.codeBlock}>
      <div className={styles.codeHeader}>
        <span>{lang || "代码"}</span>
        <button type="button" className={styles.codeCopy} onClick={copy} aria-label="复制代码">
          {copied ? <><Check size={12} aria-hidden="true" />已复制</> : <><Copy size={12} aria-hidden="true" />复制</>}
        </button>
      </div>
      <pre>{children}</pre>
    </div>
  );
}

function internalWorkspaceHref(raw?: string): string | null {
  if (!raw) return null;
  const normalized = raw.trim().replace(/^https?:\/\/pdos\.local(?::\d+)?(?=\/|\?|$)/i, "");
  if (normalized.startsWith("/?") || normalized.startsWith("?area=") || /^\/(?:categories|runs|projects)\b/.test(normalized)) {
    return normalized.startsWith("?") ? `/${normalized}` : normalized;
  }
  return null;
}

const options: MarkdownToJSX.Options = {
  wrapper: null,
  forceBlock: true,
  disableParsingRawHTML: true,
  disableAutoLink: true,
  // External citations come from AnswerSources; safe same-origin workspace paths open directly.
  overrides: {
    a: ({ children, href }: { children: ReactNode; href?: string }) => {
      const safe = internalWorkspaceHref(href);
      if (safe) return <a href={safe} className="underline text-primary hover:opacity-80">{children}</a>;
      const cleaned = href?.replace(/^https?:\/\/pdos\.local(?::\d+)?/i, "");
      return <>{children}{cleaned && Children.toArray(children).join("") !== cleaned ? ` (${cleaned})` : ""}</>;
    },
    img: ({ alt }: { alt?: string }) => <>{alt}</>,
    pre: CodeBlock,
    table: ({ children }: { children?: ReactNode }) => (
      <div className="my-2 max-w-full overflow-x-auto rounded-md border border-border">
        <table className="w-full border-collapse text-xs">{children}</table>
      </div>
    ),
  },
};

/**
 * P7: a machine timestamp the model copied from a record ("2026-11-29T15:19:16.364767+00:00") reads as the
 * shared short form in the viewer's time zone. Only complete instants with a zone are touched; code stays as written.
 */
const instant = /\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})(?![\w:])/g;
export function readableInstants(text: string, format: (value: string) => string = formatMoment): string {
  return text.split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/).map((part, index) => index % 2 ? part : part.replace(instant, value => Number.isFinite(Date.parse(value)) ? format(value) : value)).join("");
}

export function ReplyText({ children }: { children: string; compact?: boolean }) {
  const blocks = Children.toArray(compiler(readableInstants(children), options));
  return <div className={styles.replyText}>{blocks}</div>;
}
