import { Children, isValidElement, type ReactNode } from "react";
import { compiler, type MarkdownToJSX } from "markdown-to-jsx";
import { formatMoment } from "@/lib/format-time";
import styles from "./pai-conversation.module.css";

const options: MarkdownToJSX.Options = {
  wrapper: null,
  forceBlock: true,
  disableParsingRawHTML: true,
  disableAutoLink: true,
  // Navigable citations come from AnswerSources. Reply text never loads remote media.
  overrides: {
    a: ({ children, href }: { children: ReactNode; href?: string }) => <>{children}{href && Children.toArray(children).join("") !== href ? ` (${href})` : ""}</>,
    img: ({ alt }: { alt?: string }) => <>{alt}</>,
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

export function ReplyText({ children, compact = false }: { children: string; compact?: boolean }) {
  const blocks = Children.toArray(compiler(readableInstants(children), options));
  if (compact && children.length > 400 && blocks.length > 1 && isValidElement(blocks[0]) && blocks[0].type === "p") return <>
    <div className={styles.replyText}>{blocks[0]}</div>
    <details className={styles.runDetails}><summary>展开完整回复</summary><div className={styles.replyText}>{blocks.slice(1)}</div></details>
  </>;
  return <div className={styles.replyText}>{blocks}</div>;
}
