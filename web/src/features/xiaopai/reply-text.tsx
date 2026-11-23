import { Children, isValidElement, type ReactNode } from "react";
import { compiler, type MarkdownToJSX } from "markdown-to-jsx";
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

export function ReplyText({ children, compact = false }: { children: string; compact?: boolean }) {
  const blocks = Children.toArray(compiler(children, options));
  if (compact && children.length > 400 && blocks.length > 1 && isValidElement(blocks[0]) && blocks[0].type === "p") return <>
    <div className={styles.replyText}>{blocks[0]}</div>
    <details className={styles.runDetails}><summary>展开完整回复</summary><div className={styles.replyText}>{blocks.slice(1)}</div></details>
  </>;
  return <div className={styles.replyText}>{blocks}</div>;
}
