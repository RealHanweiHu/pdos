"use client";

import { formatDay } from "@/lib/format-time";
import { useEffect, useState } from "react";
import Link from "next/link";
import { StatusChip } from "@/components/ui/list-rows";
import { ArrowRight, FileText, LockSimple } from "@phosphor-icons/react";
import type { browserApi } from "@/lib/browser-api";
import styles from "./my-work.module.css";

type Proposal = { id: string; title: string; status: string; owner_id: string; visibility?: string; entry_kind?: string; updated_at?: string; categoryId: string; categoryName: string };
const entries: Record<string, string> = { new_product: "自主新品", derivative: "派生迭代", customer_request: "客户需求" };
/** Short calendar date for 更新; an older server without the field shows a dash. */
const updated = (value?: string) => value && Number.isFinite(Date.parse(value)) ? formatDay(value) : "—";
export function MyWorkContinue({ api, principalId, reload, enabled = true, categories: knownCategories }: { api: typeof browserApi; principalId: string; reload: number; enabled?: boolean; categories?: { id: string; name: string }[] }) {
  const [reading, setReading] = useState<{ api: typeof browserApi; principalId: string; reload: number; items: Proposal[]; error: string } | null>(null);
  const current = reading?.api === api && reading.principalId === principalId && reading.reload === reload ? reading : null;
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    void (async () => {
      const categories = knownCategories?.length ? knownCategories : await api<{ id: string; name: string }[]>("v1/categories");
      const outcomes = await Promise.allSettled(categories.map(async category => {
        const items: Proposal[] = [], seen = new Set<string>();
        let cursor: string | null = null;
        do {
          const page: { items: Proposal[]; next_cursor: string | null } = await api(`v1/categories/${category.id}/proposals?page_size=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
          if (!live) return [];
          items.push(...page.items.filter(item => item.owner_id === principalId && ["draft","returned"].includes(item.status)).map(item => ({ ...item, categoryId: category.id, categoryName: category.name })));
          cursor = page.next_cursor;
          if (cursor && seen.has(cursor)) throw new Error("立项书分页未推进，请刷新。");
          if (cursor) seen.add(cursor);
        } while (cursor);
        return items;
      }));
      if (live) setReading({ api, principalId, reload, items: outcomes.flatMap(result => result.status === "fulfilled" ? result.value : []), error: outcomes.some(result => result.status === "rejected") ? "部分品类立项书暂不可读，可刷新后重试。" : "" });
    })().catch(failure => { if (live) setReading({ api, principalId, reload, items: [], error: failure.message }); });
    return () => { live = false; };
  }, [api, principalId, reload, enabled, knownCategories]);
  if (!enabled) return null;
  if (current && !current.error && !current.items.length) return null;
  return <section aria-label="继续完善立项书" className={styles.continueSection}>
    <div className={styles.sectionHeading}><h2>继续立项书</h2><Link className={styles.meta} href="/?area=category&focus=proposals" onClick={event => {
      if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      window.history.pushState(null, "", "/?area=category&focus=proposals");
      window.dispatchEvent(new PopStateEvent("popstate"));
    }}>全部立项书<ArrowRight size={12}/></Link></div>
    {!current ? <p className={styles.queueNote} role="status">正在读取你的立项书…</p> : <>{current.error && <p className={styles.queueNote} role="status">{current.error}</p>}
      {current.items.length > 0 && <ul className="workspace-rows" aria-label="待继续的立项书">
        {[...current.items].sort((a, b) => (b.updated_at ?? "").localeCompare(a.updated_at ?? "")).slice(0, 6).map(item => <li key={item.id}><a className="workspace-row" href={`/categories/${item.categoryId}/proposals/${item.id}`} title={`${item.title} · ${item.categoryName}`}>
          <span className="workspace-row-lead"><FileText size={15} aria-hidden="true"/></span>
          <span className="workspace-row-main"><span className="workspace-row-title">{item.title}</span>{item.visibility === "private" && <LockSimple size={12} aria-label="私有立项书"/>}<span className="workspace-row-sub">{item.categoryName}{entries[item.entry_kind ?? ""] ? ` · ${entries[item.entry_kind ?? ""]}` : ""}</span></span>
          <span className="workspace-row-meta"><StatusChip tone={item.status === "returned" ? "warning" : "hollow"}>{item.status === "returned" ? "退回修改" : "草稿"}</StatusChip><span className="workspace-row-date">{updated(item.updated_at)}</span></span>
        </a></li>)}
      </ul>}</>}
  </section>;
}
