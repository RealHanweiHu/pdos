"use client";

import { Children, Fragment, isValidElement, useEffect, useRef, useState, type ReactNode } from "react";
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
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const child = Children.toArray(children)[0];
  const className = isValidElement<{ className?: string }>(child) ? child.props.className ?? "" : "";
  const lang = className.match(/(?:lang|language)-([\w+-]+)/)?.[1] ?? "";
  const raw = extractText(children);
  const copy = () => {
    if (typeof navigator === "undefined" || !navigator.clipboard) return;
    void navigator.clipboard.writeText(raw).then(() => {
      setCopied(true);
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1500);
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
const hasInstant = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;
export function readableInstants(text: string, format: (value: string) => string = formatMoment): string {
  if (!hasInstant.test(text)) return text;
  return text.split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/).map((part, index) => index % 2 ? part : part.replace(instant, value => Number.isFinite(Date.parse(value)) ? format(value) : value)).join("");
}

const REFERENCE_DEF = /^[ \t]{0,3}\[[^\]]+\]:[ \t]*\S/m;
const UNORDERED_ITEM = /^[ \t]*[-*+][ \t]+/;
const ORDERED_ITEM = /^[ \t]*\d+[.)][ \t]+/;
const BLOCKQUOTE_LINE = /^[ \t]*>/;
const TABLE_LINE = /^[ \t]*\|/;
const INDENTED_LINE = /^(?: {2,}|\t)/;
const MAX_CACHED_BLOCKS = 256;
const compiledBlockCache = new Map<string, ReactNode[]>();

/**
 * Split Markdown into independent top-level blocks outside fenced code blocks so growing
 * streaming replies only recompile the live tail block instead of the entire document.
 * Reference-link documents fall back to single-block compilation so cross-block links resolve.
 */
export function splitMarkdownBlocks(source: string): string[] {
  if (!source || REFERENCE_DEF.test(source)) return [source];
  const lines = source.split("\n");
  const rawBlocks: string[] = [];
  let current: string[] = [];
  let fenceChar = "";
  let fenceLen = 0;
  for (const line of lines) {
    const trimmed = line.trimStart();
    const fence = trimmed.match(/^(`{3,}|~{3,})/);
    if (fence) {
      const marker = fence[1];
      if (!fenceChar) {
        fenceChar = marker[0];
        fenceLen = marker.length;
      } else if (marker[0] === fenceChar && marker.length >= fenceLen && trimmed.slice(marker.length).trim() === "") {
        fenceChar = "";
        fenceLen = 0;
      }
      current.push(line);
      continue;
    }
    if (!fenceChar && line.trim() === "") {
      if (current.length) {
        rawBlocks.push(current.join("\n"));
        current = [];
      }
      continue;
    }
    current.push(line);
  }
  if (current.length) rawBlocks.push(current.join("\n"));
  if (rawBlocks.length <= 1) return [source];

  // Keep loose lists (including multi-line/sub-bullet items), blockquotes, tables, and indented continuations together.
  const merged: string[] = [rawBlocks[0]];
  for (let i = 1; i < rawBlocks.length; i++) {
    const prev = merged[merged.length - 1];
    const next = rawBlocks[i];
    const prevLines = prev.split("\n");
    const prevFirst = prevLines[0] ?? "";
    const prevLast = prevLines[prevLines.length - 1] ?? "";
    const nextFirst = next.slice(0, next.indexOf("\n") === -1 ? next.length : next.indexOf("\n"));
    const prevHasUnordered = UNORDERED_ITEM.test(prevFirst) || UNORDERED_ITEM.test(prevLast);
    const prevHasOrdered = ORDERED_ITEM.test(prevFirst) || ORDERED_ITEM.test(prevLast);
    const continues =
      INDENTED_LINE.test(nextFirst)
      || (prevHasUnordered && UNORDERED_ITEM.test(nextFirst))
      || (prevHasOrdered && ORDERED_ITEM.test(nextFirst))
      || (BLOCKQUOTE_LINE.test(prevLast) && BLOCKQUOTE_LINE.test(nextFirst))
      || (TABLE_LINE.test(prevLast) && TABLE_LINE.test(nextFirst));
    if (continues) merged[merged.length - 1] = `${prev}\n\n${next}`;
    else merged.push(next);
  }
  return merged;
}

function compileCachedBlock(block: string, cache: boolean): ReactNode[] {
  // Never cache time-formatted instant blocks indefinitely across year/timezone boundaries.
  const cacheable = cache && !hasInstant.test(block);
  if (cacheable) {
    const hit = compiledBlockCache.get(block);
    if (hit) {
      // Refresh insertion order for LRU eviction.
      compiledBlockCache.delete(block);
      compiledBlockCache.set(block, hit);
      return hit;
    }
  }
  const compiled = Children.toArray(compiler(readableInstants(block), options));
  if (cacheable) {
    if (compiledBlockCache.size >= MAX_CACHED_BLOCKS) {
      const oldest = compiledBlockCache.keys().next().value;
      if (oldest !== undefined) compiledBlockCache.delete(oldest);
    }
    compiledBlockCache.set(block, compiled);
  }
  return compiled;
}

export function ReplyText({ children }: { children: string; compact?: boolean }) {
  const parts = splitMarkdownBlocks(children);
  if (parts.length === 1) {
    const blocks = compileCachedBlock(parts[0], false);
    return <div className={styles.replyText}>{blocks}</div>;
  }
  return (
    <div className={styles.replyText}>
      {parts.map((part, index) => (
        <Fragment key={index}>{compileCachedBlock(part, index < parts.length - 1)}</Fragment>
      ))}
    </div>
  );
}
