"use client";

import { useDeferredValue, useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { ArrowClockwise, ArrowRight, BookOpen, MagnifyingGlass } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { EmptyState, ListSkeleton } from "@/components/ui/list-states";
import { StatusChip } from "@/components/ui/list-rows";
import { clearBrowserReadCache } from "@/lib/browser-api";
import { readKnowledgeLibrary, readKnowledgeLibraryProducts, type KnowledgeLibraryApi } from "@/features/knowledge/lib/knowledge-library";
import type { KnowledgeCandidate, KnowledgeRule, KnowledgeView } from "@/lib/knowledge-experience";
import { KnowledgeCandidateReading, KnowledgeRuleReading } from "./knowledge-library";
import s from "../shell/organization.module.css";
import k from "./knowledge-index.module.css";
import { KnowledgeReviewReminders } from "./verified-answers";

// Keep heavy category management and verified-answer views out of the default 已发布 chunk.
const KnowledgeLibrary = dynamic(() => import("./knowledge-library").then(m => m.KnowledgeLibrary));
const VerifiedAnswers = dynamic(() => import("./verified-answers").then(m => m.VerifiedAnswers));

type Category = { id: string; name: string };
type Entry = { scope: Category; product: string; data: KnowledgeView } & ({ kind: "candidate"; value: KnowledgeCandidate } | { kind: "rule"; value: KnowledgeRule });
type Props = { api: KnowledgeLibraryApi; categories: Category[]; principalId: string };
const KNOWLEDGE_READ_CONCURRENCY = 4;
function createLimiter(limit: number) {
  let running = 0;
  const queue: Array<() => void> = [];
  return async function run<T>(shouldSkip: () => boolean, task: () => Promise<T>): Promise<T | null> {
    if (shouldSkip()) return null;
    while (running >= limit) {
      await new Promise<void>(resolve => { queue.push(resolve); });
      if (shouldSkip()) {
        if (running < limit) queue.shift()?.();
        return null;
      }
    }
    running += 1;
    try {
      return await task();
    } finally {
      running -= 1;
      queue.shift()?.();
    }
  };
}
export function KnowledgeIndex(props: Props) { return <Index key={`${props.principalId}:${props.categories.map(c => c.id).join(":")}`} {...props}/>; }
function Index({ api, categories, principalId }: Props) {
  const [attempt, refresh] = useState(0), [state, setState] = useState<{ api: KnowledgeLibraryApi; attempt: number; rows: Entry[]; errors: string[] } | null>(null);
  const [tab, setTab] = useState<"rules" | "answers">("rules"), [statusFilter, setStatusFilter] = useState("current"), [query, setQuery] = useState(""), [category, setCategory] = useState("");
  const [selected, select] = useState<Entry | null>(null), [manage, setManage] = useState("");
  const categoryKey = JSON.stringify(categories);
  useEffect(() => {
    let active = true;
    let unauthorized = false;
    const scopes = JSON.parse(categoryKey) as Category[];
    const limitRun = createLimiter(KNOWLEDGE_READ_CONCURRENCY);
    const buckets = scopes.map(() => ({
      dropped: false,
      categoryRows: [] as Entry[],
      productRows: [] as Entry[][],
      scopeErrors: [] as string[],
      productErrors: [] as string[][],
    }));
    const collectErrors = () => buckets.flatMap(bucket => [...bucket.scopeErrors, ...bucket.productErrors.flat()]);
    const markUnauthorized = () => {
      if (unauthorized) return;
      unauthorized = true;
      if (active) setState({ api, attempt, rows: [], errors: collectErrors() });
    };
    const buildEntries = (scope: Category, data: KnowledgeView, product: string) => ({
      entries: [
        ...data.candidates.map(value => ({ kind: "candidate" as const, value, scope, product, data })),
        ...data.rules.map(value => ({ kind: "rule" as const, value, scope, product, data })),
      ],
      warning: data.candidates.length >= 100 || data.rules.length >= 100
        ? `${scope.name}：当前接口返回最近 100 条，请进入品类进一步查阅。`
        : null,
    });
    async function readScope(scope: Category, scopeIndex: number) {
      const bucket = buckets[scopeIndex];
      const context = { categoryId: scope.id, principalId, productId: null };
      const stopped = () => !active || unauthorized;
      let scopeFailed = false;
      const skipScope = () => stopped() || scopeFailed;
      const handleScopeFailure = (failure: unknown) => {
        scopeFailed = true;
        if (!active) return;
        const status = (failure as Error & { status?: number }).status;
        if (unauthorized && status !== 401) return;
        if (!bucket.scopeErrors.includes(`${scope.name}暂不可读，请刷新或核对权限。`)) {
          bucket.scopeErrors.push(`${scope.name}暂不可读，请刷新或核对权限。`);
        }
        if (status === 401) markUnauthorized();
      };
      // Bounded concurrency (4 in-flight); each existing reader validates its category/product binding.
      // Record failure state inside limitRun before the slot is released so queued reads observe 401/403 immediately.
      const [data, products] = await Promise.all([
        limitRun(skipScope, async () => {
          try { return await readKnowledgeLibrary(api, context); }
          catch (failure) { handleScopeFailure(failure); return null; }
        }),
        limitRun(skipScope, async () => {
          try { return await readKnowledgeLibraryProducts(api, context); }
          catch (failure) { handleScopeFailure(failure); return null; }
        }),
      ]);
      if (stopped() || scopeFailed || !data || !products) return;
      const general = buildEntries(scope, data, "品类通用");
      bucket.categoryRows = general.entries;
      if (general.warning) bucket.scopeErrors.push(general.warning);
      bucket.productRows = products.map(() => []);
      bucket.productErrors = products.map(() => []);
      await Promise.all(products.map((product, productIndex) => {
        const skipProduct = () => stopped() || bucket.dropped;
        return limitRun(skipProduct, async () => {
          try {
            const details = await readKnowledgeLibrary(api, { ...context, productId: product.id });
            if (skipProduct()) return null;
            const built = buildEntries(scope, details, product.name);
            bucket.productRows[productIndex] = built.entries;
            if (built.warning) bucket.productErrors[productIndex].push(built.warning);
            return null;
          } catch (failure) {
            if (!active) return null;
            const status = (failure as Error & { status?: number }).status;
            if (unauthorized && status !== 401) return null;
            bucket.productErrors[productIndex].push(`${scope.name} · ${product.name}暂不可读，请刷新或核对权限。`);
            if (status === 401) { markUnauthorized(); return null; }
            if (status === 403 || status === 404) bucket.dropped = true;
            return null;
          }
        });
      }));
    }
    const publish = () => {
      if (!active || unauthorized) return;
      const rows = buckets.flatMap(bucket => bucket.dropped ? [] : [...bucket.categoryRows, ...bucket.productRows.flat()]);
      setState({ api, attempt, rows, errors: collectErrors() });
    };
    async function read() {
      await Promise.all(scopes.map((scope, index) => readScope(scope, index).then(() => {
        if (scopes.length > 1) publish();
      })));
      publish();
    }
    void read(); return () => { active = false; };
  }, [api, principalId, categoryKey, attempt]);
  const deferredQuery = useDeferredValue(query);
  const current = state?.api === api && state.attempt === attempt ? state : null;
  const status = (entry: Entry) => entry.kind === "candidate" ? "candidate" : ["expired", "needs_recheck"].includes(entry.value.usability.state) ? "inactive" : "published";
  const statusLabel = (entry: Entry) => entry.kind === "candidate" ? "候选" : entry.value.usability.state === "not_yet_effective" ? "尚未生效" : status(entry) === "inactive" ? (entry.value.usability.state === "expired" ? "已失效" : "需重核") : "已发布";
  const rows = current?.rows.filter(row => (!statusFilter || (statusFilter === "current" ? status(row) !== "inactive" : status(row) === statusFilter)) && (!category || row.scope.id === category) && `${row.value.title} ${row.scope.name} ${row.product}`.toLocaleLowerCase().includes(deferredQuery.trim().toLocaleLowerCase())) ?? [];
  const managing = categories.find(c => c.id === manage);
  if (managing) return <><Button variant="ghost" size="sm" onClick={() => { setManage(""); clearBrowserReadCache(); refresh(v => v + 1); }}>← 返回知识</Button><VerifiedAnswers api={api} principalId={principalId} categoryId={managing.id} categoryName={managing.name}/><KnowledgeLibrary api={api} principalId={principalId} categoryId={managing.id} categoryName={managing.name}/></>;
  return <section className={s.page} aria-label="知识">
    <header className="workspace-page-heading"><div><h1>知识</h1></div><Button size="xs" variant="ghost" aria-label="刷新知识" onClick={() => { select(null); clearBrowserReadCache(); refresh(v => v + 1); }}><ArrowClockwise/></Button></header>
    <KnowledgeReviewReminders api={api} categories={categories} onOpen={setManage}/>
    <div className="workspace-toolbar"><nav className="workspace-view-tabs" aria-label="知识分类">{([["rules","经验与规则"],["answers","核实答案"]] as const).map(([id,label]) => <button key={id} aria-pressed={tab === id} onClick={() => setTab(id)}>{label}</button>)}</nav><div className="workspace-toolbar-controls">{tab === "rules" && <select aria-label="筛选状态" value={statusFilter} onChange={e => setStatusFilter(e.target.value)}><option value="current">当前有效</option><option value="published">只看规则</option><option value="candidate">只看经验</option><option value="inactive">已失效或需重核</option><option value="">全部状态</option></select>}<select aria-label="筛选知识品类" value={category} onChange={e => setCategory(e.target.value)}><option value="">所有品类</option>{categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</select><label className="workspace-toolbar-search"><MagnifyingGlass size={14} aria-hidden="true"/><input type="search" aria-label="搜索知识" placeholder="搜索知识…" value={query} onChange={e => setQuery(e.target.value)}/></label></div></div>
    {tab === "answers" ? <>{categories.filter(scope => !category || scope.id === category).map(scope => <VerifiedAnswers key={scope.id} api={api} categoryId={scope.id} categoryName={scope.name} principalId={principalId} query={query}/>)}</> : <>{!current ? <ListSkeleton label="正在读取知识…" rows={4}/> : <>{current.errors.length > 0 && <div className={s.notice} role="status">{current.errors.join(" ")}<Button variant="ghost" size="xs" onClick={() => refresh(v => v + 1)}>重新读取</Button></div>}{rows.length > 0 && <ul className="workspace-rows" aria-label="知识列表">{rows.map(row => <li key={`${row.kind}:${row.value.id}`}><button type="button" className="workspace-row" onClick={() => select(row)}>
      <span className="workspace-row-lead"><BookOpen size={15} aria-hidden="true"/></span>
      <span className="workspace-row-main"><span className="workspace-row-title">{row.value.title}</span><span className="workspace-row-sub">{row.kind === "rule" ? `${row.value.applicability.purpose} · ${row.product}` : row.product}</span></span>
      <span className="workspace-row-meta"><span>{row.scope.name}</span><span>{row.kind === "candidate" ? `经验候选 · ${row.value.origin === "ai" ? "小Pai整理" : "人工记录"}` : "规则"} · {row.value.sources.length} 项引用</span><StatusChip tone={status(row) === "published" ? "success" : status(row) === "candidate" ? "hollow" : "warning"}>{statusLabel(row)}</StatusChip></span>
    </button></li>)}</ul>}{!rows.length && statusFilter === "current" && !query && !category ? <PublishPipeline onAnswers={() => setTab("answers")}/> : !rows.length && <EmptyState icon={query || category ? <MagnifyingGlass/> : <BookOpen/>} title={`暂无${query || category ? "匹配的" : ""}${statusFilter === "current" ? "经验或规则" : statusFilter === "published" ? "已发布规则" : statusFilter === "candidate" ? "经验候选" : statusFilter === "inactive" ? "失效或需重核的规则" : "经验与规则"}`} hint={query || category ? "换个关键词或品类再找找。" : statusFilter === "candidate" ? "小Pai整理或人工记录的经验会先作为候选出现在这里。" : statusFilter === "published" ? "经验经具名审批发布为设计规则后，会在这里按品类和适用范围列出。" : statusFilter === "inactive" ? "过期或需要重新核对的规则会集中在这里。" : "经验候选和规则会在这里按品类列出。"}/>}</>}
    </>}
    {selected && current?.rows.includes(selected) && <DetailSheet title={selected.kind === "candidate" ? "经验候选" : "规则"} onClose={() => select(null)}>
      {selected.kind === "candidate" ? <KnowledgeCandidateReading value={selected.value} projects={selected.data.projects}/> : <KnowledgeRuleReading value={selected.value} projects={selected.data.projects} configurations={selected.data.configurations}/>}
      <div className={s.peekFoot}><Button variant="outline" size="sm" onClick={() => { setManage(selected.scope.id); select(null); }}>管理该品类的经验与规则<ArrowRight/></Button></div>
    </DetailSheet>}
  </section>;
}

/** With nothing published yet, say how knowledge gets here and where to go next (2026-11-25 design). */
function PublishPipeline({ onAnswers }: { onAnswers: () => void }) {
  return <section className={k.pipeline} aria-label="经验与规则怎样来">
    <h2>还没有经验或规则</h2>
    <p>小Pai 回答问题、起草立项书时会按品类和适用范围引用这里的经验和规则，并标出出处。</p>
    <ol>
      <li><span>1</span><strong>记成经验</strong><small>质量问题关闭后，负责人一键记下，本品类成员马上能看到；也可以人工记录。记错了可以撤回。</small></li>
      <li><span>2</span><strong>具名审批</strong><small>只有要成为设计规则、影响设计规范的经验才需要，由审批人本人确认内容和适用范围。</small></li>
      <li><span>3</span><strong>设计规则</strong><small>按品类和适用范围列在这里，被引用时可以追到来源；过时后转入已失效。</small></li>
    </ol>
    <div><Button size="sm" variant="secondary" onClick={onAnswers}>查看核实答案</Button></div>
  </section>;
}
