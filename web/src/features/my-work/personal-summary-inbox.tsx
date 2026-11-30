"use client";

import { formatMoment } from "@/lib/format-time";
import { useEffect, useRef, useState } from "react";
import { ArrowClockwise } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import type { WorkspaceApi } from "@/lib/automation-rules";
import { visibleInbox, type InboxState } from "@/features/my-work/lib/inbox";
import { parseSummaryFeed, type SummaryFeedItem } from "@/lib/personal-summary";
import { SummaryRunReader } from "../xiaopai/personal-summary-result";

type Props = { api: WorkspaceApi; principalId: string; states?: InboxState[]; query?: string; filter?: "all" | "unread" | "archived" | "followed"; disabled?: boolean; onChange?: (id: string, token: string, action: "read" | "archive") => void };
export function PersonalSummaryInbox(props: Props) {
  const [binding, setBinding] = useState({ api: props.api, revision: 0 });
  if (binding.api !== props.api) { setBinding({ api: props.api, revision: binding.revision + 1 }); return null; }
  return <ScopedSummaryInbox key={`${props.principalId}:${binding.revision}`} {...props}/>;
}
function ScopedSummaryInbox({ api, principalId, states = [], query = "", filter = "all", disabled = false, onChange }: Props) {
  const [items, setItems] = useState<SummaryFeedItem[]>([]), [cursor, setCursor] = useState<string | null>(null), [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false), [loaded, setLoaded] = useState(false), [error, setError] = useState("");
  const epoch = useRef(0), live = useRef(true), seen = useRef(new Set<string>());
  async function read(after: string | null = null) { if (busy) return; const stamp = ++epoch.current; setBusy(true); setError(""); if (!after) { setSelected(""); setItems([]); seen.current.clear(); } try { const value = parseSummaryFeed(await api<unknown>(`v1/personal/inbox/summaries?page_size=25${after ? `&cursor=${encodeURIComponent(after)}` : ""}`), principalId); if (!live.current || stamp !== epoch.current) return; if (value.next_cursor && (value.next_cursor === after || seen.current.has(value.next_cursor))) throw new Error("摘要列表位置未推进，请刷新。"); if (value.next_cursor) seen.current.add(value.next_cursor); setItems(previous => after ? [...new Map([...previous, ...value.items].map(i => [i.run_id, i])).values()] : value.items); setCursor(value.next_cursor); setLoaded(true); } catch (e) { if (live.current && stamp === epoch.current) { setSelected(""); if ([401, 403].includes(Number((e as { status?: number })?.status))) { setItems([]); setCursor(null); } setError(e instanceof Error ? e.message : "摘要列表读取失败。"); } } finally { if (live.current && stamp === epoch.current) setBusy(false); } }
  useEffect(() => { live.current = true; void Promise.resolve().then(() => { if (live.current) void read(); }); return () => { live.current = false; ++epoch.current; }; }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const state = (id: string) => states.find(s => s.kind === "run" && s.target_id === id);
  const rows = items.filter(i => `${i.title} ${i.category_name}`.toLocaleLowerCase().includes(query.toLocaleLowerCase()) && visibleInbox(state(i.run_id), i.reading_token, filter));
  const chosen = rows.find(i => i.run_id === selected);
  return <section className="min-w-0 space-y-3" aria-label="本人摘要收件列表"><header className="flex flex-wrap items-center justify-between gap-2"><p className="text-xs text-muted-foreground">按你启用的定时规则生成。打开正文时会重新核对你能否读取来源。</p><Button size="xs" variant="ghost" disabled={busy} onClick={() => void read()}><ArrowClockwise aria-hidden="true"/>刷新摘要</Button></header>{error && <p role="alert" className="break-words text-sm text-destructive">{error}</p>}
    {rows.length > 0 && <ul className="divide-y divide-[var(--border-soft)] overflow-hidden rounded-lg border border-border bg-[var(--surface)]">{rows.map(row => { const unread = state(row.run_id)?.read_through !== row.reading_token, current = selected === row.run_id; return <li key={row.run_id} className={`group flex items-center gap-1 pr-2 transition-colors hover:bg-[var(--surface-2)] ${current ? "bg-[var(--muted)]" : ""}`}><button type="button" className="flex min-h-[52px] min-w-0 flex-1 items-center gap-3 px-3 py-2 text-left focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[var(--ring)]" aria-pressed={current} onClick={() => setSelected(current ? "" : row.run_id)}><span aria-hidden="true" className={`size-1.5 shrink-0 rounded-full ${unread ? "bg-primary" : "bg-transparent"}`}/><span className="min-w-0 flex-1"><span className="flex items-baseline gap-3"><strong className={`min-w-0 flex-1 truncate text-[13px] ${unread ? "font-semibold" : "font-normal"}`}>{row.title}{unread && <span className="sr-only">（未读）</span>}</strong><time className="shrink-0 text-[11.5px] tabular-nums text-muted-foreground" dateTime={row.as_of}>{formatMoment(row.as_of)}</time></span><span className="mt-0.5 block truncate text-xs text-muted-foreground">{row.category_name} · {row.status === "partial" ? "部分摘要已生成" : "摘要已生成"}</span></span></button>{onChange && <Button type="button" size="xs" variant="ghost" className="opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100" disabled={disabled} onClick={() => onChange(row.run_id, row.reading_token, "archive")}>{state(row.run_id)?.archived ? "移回收件箱" : "归档"}</Button>}</li>; })}</ul>}
    {!rows.length && <p className="rounded-lg border border-border bg-[var(--surface)] px-4 py-10 text-center text-[13px] text-muted-foreground">{busy ? "正在读取摘要…" : loaded ? (query || filter !== "all" ? "当前筛选下没有摘要。" : "还没有生成过摘要。") : "摘要列表暂未读取。"}</p>}{cursor && <Button size="sm" variant="ghost" disabled={busy} onClick={() => void read(cursor)}>读取后续摘要</Button>}
    {chosen && <div className="rounded-lg border border-border bg-[var(--surface)] p-4 sm:p-5"><SummaryRunReader key={`${principalId}:${chosen.run_id}`} api={api} principalId={principalId} categoryId={chosen.category_id} runId={chosen.run_id} onRead={() => { if (onChange && state(chosen.run_id)?.read_through !== chosen.reading_token) onChange(chosen.run_id, chosen.reading_token, "read"); }}/></div>}
  </section>;
}
