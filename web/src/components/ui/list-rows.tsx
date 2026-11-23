import type { CSSProperties, ReactNode } from "react";

/** Small pieces for row lists (see .workspace-row in globals.css). */
export type Tone = "neutral" | "success" | "warning" | "danger" | "primary" | "hollow";

export function Dot({ tone = "neutral", label }: { tone?: Tone; label?: string }) {
  return <span className="workspace-dot" data-tone={tone} role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true} />;
}

/** A status pill: dot + text. The text always shows, so unknown states stay readable. */
export function StatusChip({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return <span className="workspace-chip"><Dot tone={tone} />{children}</span>;
}

/** A stable hue for a person's name, so the same colleague always gets the same avatar color. */
export function avatarHue(name: string | null | undefined): number {
  let hash = 0;
  for (const char of name?.trim() ?? "") hash = (hash * 31 + char.codePointAt(0)!) >>> 0;
  return name?.trim() ? hash % 360 : 220;
}
export const avatarStyle = (name: string | null | undefined) => ({ "--hue": avatarHue(name) } as CSSProperties);

export function Person({ name }: { name: string | null | undefined }) {
  const shown = name?.trim() || "未指定";
  return <span className="workspace-person" title={shown}><i aria-hidden="true" style={avatarStyle(name)}>{name?.trim() ? shown.slice(0, 1) : "–"}</i><span>{shown}</span></span>;
}
