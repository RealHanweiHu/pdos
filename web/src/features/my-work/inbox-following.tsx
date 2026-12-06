"use client";
import { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Eye, MagnifyingGlass, Star } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { EmptyState, ListSkeleton } from "@/components/ui/list-states";
import { relativeTime } from "@/lib/notifications";
import { readPortfolio, type PortfolioApi, type PortfolioProject } from "@/lib/portfolio-reads";
import type { InboxState } from "@/features/my-work/lib/inbox";
import s from "../shell/organization.module.css";
import inbox from "./inbox.module.css";

type Props = { api: PortfolioApi; states: InboxState[]; query: string; disabled: boolean; onChange: (id: string, token: string, action: "read" | "archive" | "follow") => void; onOpenProject?: (categoryId: string, id: string) => void };
export function InboxFollowing({ api, states, query, disabled, onChange, onOpenProject }: Props) {
  const [data, setData] = useState<{ api: PortfolioApi; items: PortfolioProject[]; error: string } | null>(null), [manage, setManage] = useState(false), [selected, select] = useState("");
  const attempt = useRef(0);
  useEffect(() => { const seq = ++attempt.current; let active = true; void readPortfolio(api).then(value => { if (active && seq === attempt.current) setData({ api, items: value.projects, error: value.readErrors.map(e => e.message).join(" ") }); }).catch(e => { if (active) setData({ api, items: [], error: e.message }); }); return () => { active = false; }; }, [api, states]);
  const current = data?.api === api ? data : null;
  const stateFor = (id: string) => states.find(row => row.kind === "project" && row.target_id === id);
  const matches = (p: PortfolioProject) => `${p.project.name} ${p.project.latest_status_update?.fact_summary ?? ""}`.toLocaleLowerCase().includes(query.toLocaleLowerCase());
  const rows = current?.items.filter(p => stateFor(p.project.id)?.followed && p.project.latest_status_update && matches(p)).sort((a,b) => b.project.latest_status_update!.created_at.localeCompare(a.project.latest_status_update!.created_at)) ?? [];
  const chosen = rows.find(p => p.project.id === selected);
  const now = new Date();
  return <>
    <div className={s.actions}><Button size="xs" variant="ghost" aria-expanded={manage} onClick={() => setManage(!manage)}><Star/>管理关注项目</Button><span className={s.muted}>所关注项目的最新项目周报</span></div>
    {current?.error && <p role="alert" className={s.notice}>{current.error}</p>}
    {manage && <div className={s.pickerList}>{current?.items.filter(matches).map(p => <label key={p.project.id}><input type="checkbox" disabled={disabled} checked={!!stateFor(p.project.id)?.followed} onChange={() => onChange(p.project.id,p.project.latest_status_update?.id ?? "none","follow")}/>{p.project.name}<small>{p.category.name}</small></label>)}{!current?.items.length && <p className={s.notice}>暂无可关注的项目。</p>}</div>}
    {!current ? <ListSkeleton label="正在读取项目动态…" rows={3}/> : <div className={inbox.split} data-selected={!!chosen}>
      <div className={inbox.conversations}>
        {rows.length > 0 ? <ul className={inbox.list} aria-label="项目动态">{rows.map(p => { const update = p.project.latest_status_update!, unread = stateFor(p.project.id)?.read_through !== update.id; return <li key={p.project.id} className={inbox.item} data-selected={selected === p.project.id} data-unread={unread}>
          <button className={inbox.row} aria-current={selected === p.project.id || undefined} onClick={() => { select(p.project.id); if (unread) onChange(p.project.id,update.id,"read"); }}>
            <span className={inbox.dot} aria-hidden="true"/>
            <span className={inbox.itemIcon} aria-hidden="true">{(update.actor.name ?? "成员").slice(0,1)}</span>
            <span className={inbox.rowBody}>
              <span className={inbox.rowTop}><span className={inbox.title}>{p.project.name}</span><time className={inbox.when} dateTime={update.created_at}>{relativeTime(update.created_at, now)}</time></span>
              <span className={inbox.rowSub}><span>{update.fact_summary}</span><span className={inbox.project}>{update.actor.name ?? "成员"}</span></span>
            </span>
          </button>
        </li>; })}</ul>
          : query ? <EmptyState icon={<MagnifyingGlass/>} title="没有匹配的项目动态" hint="换个关键词再看看。"/>
          : <EmptyState icon={<Eye/>} title="关注的项目还没有新进展" hint="在“管理关注项目”里选几个项目，它们发布项目周报时会出现在这里。"/>}
      </div>
      <section className={inbox.detail} aria-label="项目动态">{chosen ? <>
        <header className={inbox.detailHead}>
          <div className={inbox.detailBar}>
            <Button className={inbox.back} size="icon-xs" variant="ghost" aria-label="返回关注动态" onClick={() => select("")}><ArrowLeft/></Button>
            <p className={inbox.detailMeta}><span className={inbox.sourceTag}><Eye/>项目周报</span><time dateTime={chosen.project.latest_status_update!.created_at}>{relativeTime(chosen.project.latest_status_update!.created_at, now)}</time></p>
            <div className={inbox.detailActions}><Button size="sm" onClick={() => onOpenProject?.(chosen.category.id,chosen.project.id)}>打开项目<ArrowRight/></Button></div>
          </div>
          <h2>{chosen.project.name}</h2>
          <p className={inbox.detailSub}>{chosen.project.latest_status_update!.actor.name ?? "成员"} 发布</p>
        </header>
        <div className={inbox.notificationBody}><p className={inbox.prose}>{chosen.project.latest_status_update!.fact_summary}</p><h3>下一步</h3><p className={inbox.prose}>{chosen.project.latest_status_update!.next_steps}</p></div>
      </> : <div className={inbox.detailEmpty}><Eye size={22}/><p>选择一条项目动态</p></div>}</section>
    </div>}
  </>;
}
