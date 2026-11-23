"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { X } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import type { browserApi } from "@/lib/browser-api";
import styles from "./my-work.module.css";

export type RecentAccessItem = {
  category_id: string; category_name: string; granted_by: string | null; granted_at: string; can_write: boolean; product_manager: boolean;
};

const dismissedKey = "pdos.recent-access.dismissed";
function dismissed(): string[] { try { return JSON.parse(localStorage.getItem(dismissedKey) ?? "[]"); } catch { return []; } }

/** One line about what this person can now do there, from the grant itself. */
export function accessText(item: RecentAccessItem) {
  const who = item.granted_by ?? "品类负责人";
  const when = new Date(item.granted_at).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
  const can = item.product_manager
    ? "可以进入品类页、发起立项提案，也能担任他人提案的 G0 评审人"
    : item.can_write
      ? "可以在本品类的项目里新建和办理任务、上传资料"
      : "可以查看本品类的项目、任务和资料并发表评论";
  return `${who} 在 ${when} 把你加入了品类「${item.category_name}」：${can}。加入项目团队后，项目会出现在“项目”里。`;
}

/**
 * D667: a category grant has no project to hang an inbox notification on, so the
 * person who was added reads it here for two weeks, until they dismiss it.
 */
export function RecentAccess({ api }: { api: typeof browserApi }) {
  const [items, setItems] = useState<RecentAccessItem[]>([]);
  const [hidden, setHidden] = useState<string[]>([]);
  useEffect(() => {
    let live = true;
    api<{ items: RecentAccessItem[] }>("v1/personal/recent-access")
      .then(value => { if (live) { setHidden(dismissed()); setItems(value.items); } })
      .catch(() => { if (live) setItems([]); });
    return () => { live = false; };
  }, [api]);
  const shown = items.filter(item => !hidden.includes(`${item.category_id}:${item.granted_at}`));
  if (!shown.length) return null;
  return <section className={styles.recentAccess} aria-label="新的访问权限">
    {shown.map(item => {
      const key = `${item.category_id}:${item.granted_at}`;
      return <p key={key}>
        <span>{accessText(item)}</span>
        {item.product_manager && <Link href={`/?area=category&category=${item.category_id}`}>打开品类</Link>}
        <Button size="icon-xs" variant="ghost" aria-label="不再显示这条" title="不再显示" onClick={() => { const next = [...hidden, key]; setHidden(next); try { localStorage.setItem(dismissedKey, JSON.stringify(next)); } catch { /* per-viewer convenience only */ } }}><X aria-hidden="true"/></Button>
      </p>;
    })}
  </section>;
}
