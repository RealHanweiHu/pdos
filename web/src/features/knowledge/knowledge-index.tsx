"use client";

import { useEffect, useState } from "react";
import { ArrowClockwise, ArrowRight, BookOpen, MagnifyingGlass } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { EmptyState, ListSkeleton } from "@/components/ui/list-states";
import { StatusChip } from "@/components/ui/list-rows";
import { readKnowledgeLibrary, readKnowledgeLibraryProducts, type KnowledgeLibraryApi } from "@/features/knowledge/lib/knowledge-library";
import type { KnowledgeCandidate, KnowledgeRule, KnowledgeView } from "@/lib/knowledge-experience";
import { KnowledgeCandidateReading, KnowledgeLibrary, KnowledgeRuleReading } from "./knowledge-library";
import s from "../shell/organization.module.css";
import { VerifiedAnswers, KnowledgeReviewReminders } from "./verified-answers";

type Category = { id: string; name: string };
type Entry = { scope: Category; product: string; data: KnowledgeView } & ({ kind: "candidate"; value: KnowledgeCandidate } | { kind: "rule"; value: KnowledgeRule });
type Props = { api: KnowledgeLibraryApi; categories: Category[]; principalId: string };
export function KnowledgeIndex(props: Props) { return <Index key={`${props.principalId}:${props.categories.map(c => c.id).join(":")}`} {...props}/>; }
function Index({ api, categories, principalId }: Props) {
  const [attempt, refresh] = useState(0), [state, setState] = useState<{ api: KnowledgeLibraryApi; attempt: number; rows: Entry[]; errors: string[] } | null>(null);
  const [tab, setTab] = useState("published"), [query, setQuery] = useState(""), [category, setCategory] = useState("");
  const [selected, select] = useState<Entry | null>(null), [manage, setManage] = useState("");
  const categoryKey = JSON.stringify(categories);
  useEffect(() => {
    let active = true;
    const scopes = JSON.parse(categoryKey) as Category[];
    async function read() {
      const rows: Entry[] = [], errors: string[] = [];
      // Limit concurrency; each existing reader validates the returned category/product binding.
      for (const scope of scopes) {
        const context = { categoryId: scope.id, principalId, productId: null };
        const append = (data: KnowledgeView, product: string) => {
          rows.push(...data.candidates.map(value => ({ kind: "candidate" as const, value, scope, product, data })), ...data.rules.map(value => ({ kind: "rule" as const, value, scope, product, data })));
          if (data.candidates.length >= 100 || data.rules.length >= 100) errors.push(`${scope.name}：当前接口返回最近 100 条，请进入品类进一步查阅。`);
        };
        try {
          const [data, products] = await Promise.all([readKnowledgeLibrary(api, context), readKnowledgeLibraryProducts(api, context)]);
          if (!active) return;
          append(data, "品类通用");
          for (const product of products) {
            try { const details = await readKnowledgeLibrary(api, { ...context, productId: product.id }); if (!active) return; append(details, product.name); }
            catch (failure) { errors.push(`${scope.name} · ${product.name}暂不可读，请刷新或核对权限。`); const status = (failure as Error & { status?: number }).status; if (status === 401) { if (active) setState({ api, attempt, rows: [], errors }); return; } if (status === 403 || status === 404) { for (let i = rows.length - 1; i >= 0; i--) if (rows[i].scope.id === scope.id) rows.splice(i,1); break; } }
          }
        } catch (failure) { errors.push(`${scope.name}暂不可读，请刷新或核对权限。`); if ((failure as Error & { status?: number }).status === 401) { if (active) setState({ api, attempt, rows: [], errors }); return; } }
      }
      if (active) setState({ api, attempt, rows, errors });
    }
    void read(); return () => { active = false; };
  }, [api, principalId, categoryKey, attempt]);
  const current = state?.api === api && state.attempt === attempt ? state : null;
  const status = (entry: Entry) => entry.kind === "candidate" ? "candidate" : ["expired", "needs_recheck"].includes(entry.value.usability.state) ? "inactive" : "published";
  const statusLabel = (entry: Entry) => entry.kind === "candidate" ? "候选" : entry.value.usability.state === "not_yet_effective" ? "尚未生效" : status(entry) === "inactive" ? (entry.value.usability.state === "expired" ? "已失效" : "需重核") : "已发布";
  const rows = current?.rows.filter(row => status(row) === tab && (!category || row.scope.id === category) && `${row.value.title} ${row.scope.name} ${row.product}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())) ?? [];
  const managing = categories.find(c => c.id === manage);
  if (managing) return <><Button variant="ghost" size="sm" onClick={() => { setManage(""); refresh(v => v + 1); }}>← 返回知识</Button><VerifiedAnswers api={api} principalId={principalId} categoryId={managing.id} categoryName={managing.name}/><KnowledgeLibrary api={api} principalId={principalId} categoryId={managing.id} categoryName={managing.name}/></>;
  return <section className={s.page} aria-label="知识">
    <header className="workspace-page-heading"><div><h1>知识</h1><p>团队积累的经验、规则与适用边界。</p></div><Button size="xs" variant="ghost" aria-label="刷新知识" onClick={() => { select(null); refresh(v => v + 1); }}><ArrowClockwise/></Button></header>
    <KnowledgeReviewReminders api={api} categories={categories} onOpen={setManage}/>
    <div className="workspace-toolbar"><nav className="workspace-view-tabs" aria-label="知识状态">{[["answers","核实答案"],["published","已发布"],["candidate","候选"],["inactive","已失效"]].map(([id,label]) => <button key={id} aria-pressed={tab === id} onClick={() => setTab(id)}>{label}</button>)}</nav><div className="workspace-toolbar-controls"><select aria-label="筛选知识品类" value={category} onChange={e => setCategory(e.target.value)}><option value="">所有品类</option>{categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</select><label className="workspace-toolbar-search"><MagnifyingGlass size={14} aria-hidden="true"/><input type="search" aria-label="搜索知识" placeholder="搜索知识…" value={query} onChange={e => setQuery(e.target.value)}/></label></div></div>
    {tab === "answers" ? <>{categories.filter(scope => !category || scope.id === category).map(scope => <VerifiedAnswers key={scope.id} api={api} categoryId={scope.id} categoryName={scope.name} principalId={principalId}/>)}</> : <>{!current ? <ListSkeleton label="正在读取知识…" rows={4}/> : <>{current.errors.length > 0 && <div className={s.notice} role="status">{current.errors.join(" ")}<Button variant="ghost" size="xs" onClick={() => refresh(v => v + 1)}>重新读取</Button></div>}{rows.length > 0 && <ul className="workspace-rows" aria-label="知识列表">{rows.map(row => <li key={`${row.kind}:${row.value.id}`}><button type="button" className="workspace-row" onClick={() => select(row)}>
      <span className="workspace-row-lead"><BookOpen size={15} aria-hidden="true"/></span>
      <span className="workspace-row-main"><span className="workspace-row-title">{row.value.title}</span><span className="workspace-row-sub">{row.kind === "rule" ? `${row.value.applicability.purpose} · ${row.product}` : row.product}</span></span>
      <span className="workspace-row-meta"><span>{row.scope.name}</span><span>{row.kind === "candidate" ? row.value.origin === "ai" ? "小Pai整理" : "人工记录" : "经验转化"} · {row.value.sources.length} 项引用</span><StatusChip tone={status(row) === "published" ? "success" : status(row) === "candidate" ? "hollow" : "warning"}>{statusLabel(row)}</StatusChip></span>
    </button></li>)}</ul>}{!rows.length && <EmptyState icon={query || category ? <MagnifyingGlass/> : <BookOpen/>} title={`暂无${query || category ? "匹配的" : ""}${tab === "published" ? "已发布知识" : tab === "candidate" ? "知识候选" : "失效知识"}`} hint={query || category ? "换个关键词或品类再找找。" : tab === "candidate" ? "小Pai整理或人工记录的经验会先作为候选出现在这里。" : tab === "published" ? "候选经审阅转为规则后，会在这里按品类和适用范围列出。" : "过期或需要重新核对的知识会集中在这里。"}/>}</>}
    </>}
    {selected && current?.rows.includes(selected) && <DetailSheet title="知识详情" onClose={() => select(null)}>
      {selected.kind === "candidate" ? <KnowledgeCandidateReading value={selected.value} projects={selected.data.projects}/> : <KnowledgeRuleReading value={selected.value} projects={selected.data.projects} configurations={selected.data.configurations}/>}
      <div className={s.peekFoot}><Button variant="outline" size="sm" onClick={() => { setManage(selected.scope.id); select(null); }}>管理该品类知识<ArrowRight/></Button></div>
    </DetailSheet>}
  </section>;
}
