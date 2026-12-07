import type { ReactNode } from "react";

/**
 * D850: what a person needs before deciding, at the top of every confirm, release, approval and
 * start dialog: the conclusion, the few numbers that matter, the first things still open, and
 * — for a write — what changes, who sees it and whether it can be taken back. The full content
 * stays below it; this only puts the answer first (the 立项摘要 pattern, P256).
 * Tailwind only, like the other ui components, so page tests can load it without a CSS loader.
 */
export type DecisionSummaryProps = {
  conclusion: ReactNode;
  tone?: "ok" | "warn" | "block" | "neutral";
  facts?: [label: string, value: ReactNode][];
  /** 会改什么 / 影响谁 / 能否撤回 and similar one-line answers. */
  lines?: [label: string, value: ReactNode][];
  /** The first open items; `total` says how many there are in all. */
  first?: { title: string; items: string[]; total?: number };
  label?: string;
  children?: ReactNode;
};

const ring = { ok: "border-border", neutral: "border-border", warn: "border-amber-600 dark:border-amber-400", block: "border-destructive" };

export function DecisionSummary({ conclusion, tone = "neutral", facts = [], lines = [], first, label = "决策摘要", children }: DecisionSummaryProps) {
  const shown = first?.items.slice(0, 3) ?? [];
  const total = first?.total ?? first?.items.length ?? 0;
  return <section className={`min-w-0 rounded-lg border px-3.5 py-3 text-[13px] leading-relaxed [overflow-wrap:anywhere] ${ring[tone]}`} data-tone={tone} aria-label={label}>
    <p className="text-sm font-semibold">{conclusion}</p>
    {facts.length > 0 && <dl className="mt-2 grid grid-cols-[repeat(auto-fit,minmax(120px,1fr))] gap-x-4 gap-y-1.5">{facts.map(([name, value]) => <div key={name}><dt className="text-xs text-muted-foreground">{name}</dt><dd className="mt-0.5 font-semibold tabular-nums">{value}</dd></div>)}</dl>}
    {lines.length > 0 && <dl className="mt-2 grid gap-0.5">{lines.map(([name, value]) => <div key={name} className="grid grid-cols-[5.5em_minmax(0,1fr)] gap-2"><dt className="text-muted-foreground">{name}</dt><dd>{value}</dd></div>)}</dl>}
    {first && shown.length > 0 && <div className="mt-2"><h4 className="mb-0.5 text-xs font-medium text-muted-foreground">{first.title}{total > shown.length ? `（共 ${total} 项，先看这 ${shown.length} 项）` : ""}</h4><ul className="list-disc pl-[18px]">{shown.map((text, index) => <li key={index}>{text}</li>)}</ul></div>}
    {children}
  </section>;
}
