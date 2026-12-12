"use client";

import { useDeferredValue, useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { ArrowClockwise, ArrowRight, BookOpen, MagnifyingGlass } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { EmptyState, ListSkeleton } from "@/components/ui/list-states";
import { StatusChip } from "@/components/ui/list-rows";
import { clearBrowserReadCache, readStaleWhileRevalidate } from "@/lib/browser-api";
import { readKnowledgeLibrary, readKnowledgeLibraryProducts, type KnowledgeLibraryApi } from "@/features/knowledge/lib/knowledge-library";
import type { KnowledgeCandidate, KnowledgeRule, KnowledgeView } from "@/lib/knowledge-experience";
import { knowledgeAnswerRoot, type VerifiedAnswer } from "@/lib/verified-knowledge";
import { formatMoment } from "@/lib/format-time";
import { KnowledgeCandidateReading, KnowledgeRuleReading } from "./knowledge-library";
import s from "../shell/organization.module.css";
import k from "./knowledge-index.module.css";
import { KnowledgeReviewReminders } from "./verified-answers";

// Keep heavy category management and verified-answer views out of the default 已发布 chunk.
const KnowledgeLibrary = dynamic(() => import("./knowledge-library").then(m => m.KnowledgeLibrary));
const VerifiedAnswers = dynamic(() => import("./verified-answers").then(m => m.VerifiedAnswers));
const KnowledgeWeekly = dynamic(() => import("./verified-answers").then(m => m.KnowledgeWeekly));

type Category = { id: string; name: string };
// P268: rules, experience and 问答 (verified answers) are one list, filtered by type and status.
type Entry = { scope: Category; product: string; data: KnowledgeView | null } & ({ kind: "candidate"; value: KnowledgeCandidate } | { kind: "rule"; value: KnowledgeRule } | { kind: "answer"; value: VerifiedAnswer });
type Kind = Entry["kind"];
const kindNames: Record<Kind, string> = { rule: "规则", candidate: "经验", answer: "问答" };
/** One status word per entry: 有效 / 尚未生效 / 草稿 count as current; 需复核 and 已失效 do not. */
function entryStatus(entry: Entry): { key: "current" | "recheck" | "expired"; label: string; tone: "success" | "hollow" | "warning" | "neutral" } {
  if (entry.kind === "candidate") return { key: "current", label: entry.value.visibility === "private" ? "仅自己可见" : "有效", tone: entry.value.visibility === "private" ? "hollow" : "success" };
  if (entry.kind === "answer") return entry.value.review.state === "needs_review" ? { key: "recheck", label: "需复核", tone: "warning" } : entry.value.review.state === "draft" ? { key: "current", label: "草稿", tone: "hollow" } : { key: "current", label: "有效", tone: "success" };
  const state = entry.value.usability.state;
  return state === "expired" ? { key: "expired", label: "已失效", tone: "neutral" } : state === "needs_recheck" ? { key: "recheck", label: "需复核", tone: "warning" } : state === "not_yet_effective" ? { key: "current", label: "尚未生效", tone: "hollow" } : { key: "current", label: "有效", tone: "success" };
}
function answersOf(raw: unknown): VerifiedAnswer[] {
  const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
  if (!record(raw) || !Array.isArray(raw.items) || !raw.items.every(item => record(item) && typeof item.id === "string" && record(item.content) && typeof item.content.title === "string" && typeof item.content.question === "string" && typeof item.content.answer === "string" && record(item.review) && ["verified", "needs_review", "draft"].includes(String(item.review.state)) && typeof item.review.review_due_at === "string" && typeof item.review.applicability_scope === "string")) throw new Error("问答尚未完整读取。");
  return raw.items as VerifiedAnswer[];
}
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
  const [kindFilter, setKindFilter] = useState<"" | Kind>(""), [statusFilter, setStatusFilter] = useState("current"), [query, setQuery] = useState(""), [category, setCategory] = useState(""), [categoryText, setCategoryText] = useState(""), [gaps, setGaps] = useState(false);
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
      staleCategoryRows: [] as Entry[],
      answerRows: [] as Entry[],
      staleAnswerRows: [] as Entry[],
      productRows: [] as Entry[][],
      staleProductRows: [] as Entry[][],
      scopeErrors: [] as string[],
      productErrors: [] as string[][],
    }));
    const clearBucketRows = (bucket: typeof buckets[number]) => {
      bucket.categoryRows = [];
      bucket.staleCategoryRows = [];
      bucket.answerRows = [];
      bucket.staleAnswerRows = [];
      bucket.productRows = [];
      bucket.staleProductRows = [];
    };
    const collectErrors = () => buckets.flatMap(bucket => [...bucket.scopeErrors, ...bucket.productErrors.flat()]);
    const collectRows = (includePending: boolean) => buckets.flatMap(bucket => {
      if (bucket.dropped) return [];
      const products: Entry[] = [];
      const count = Math.max(bucket.productRows.length, bucket.staleProductRows.length);
      for (let i = 0; i < count; i++) {
        products.push(...(bucket.productRows[i] ?? []));
        if (includePending) products.push(...(bucket.staleProductRows[i] ?? []));
      }
      return [
        ...bucket.categoryRows,
        ...(includePending ? bucket.staleCategoryRows : []),
        ...products,
        ...bucket.answerRows,
        ...(includePending ? bucket.staleAnswerRows : []),
      ];
    });
    const reconcileSelection = (nextRows: Entry[]) => {
      select(prev => {
        if (!prev) return null;
        if (nextRows.includes(prev)) return prev;
        return nextRows.find(row => row.kind === prev.kind && row.value.id === prev.value.id && row.scope.id === prev.scope.id) ?? null;
      });
    };
    const publish = (includePending: boolean) => {
      if (!active || unauthorized) return;
      const rows = collectRows(includePending);
      setState({ api, attempt, rows, errors: collectErrors() });
      reconcileSelection(rows);
    };
    const markUnauthorized = () => {
      if (unauthorized) return;
      unauthorized = true;
      for (const bucket of buckets) clearBucketRows(bucket);
      if (active) {
        setState({ api, attempt, rows: [], errors: collectErrors() });
        select(null);
      }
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
      const skipScope = () => stopped() || scopeFailed || bucket.dropped;
      const handleScopeFailure = (failure: unknown) => {
        scopeFailed = true;
        bucket.categoryRows = [];
        bucket.staleCategoryRows = [];
        bucket.productRows = [];
        bucket.staleProductRows = [];
        if (!active) return;
        const status = (failure as Error & { status?: number }).status;
        if (status === 403 || status === 404) {
          bucket.dropped = true;
          clearBucketRows(bucket);
        }
        if (unauthorized && status !== 401) return;
        if (!bucket.scopeErrors.includes(`${scope.name}暂不可读，请刷新或核对权限。`)) {
          bucket.scopeErrors.push(`${scope.name}暂不可读，请刷新或核对权限。`);
        }
        if (status === 401) {
          markUnauthorized();
          return;
        }
        publish(true);
      };
      const swr = attempt === 0;
      // Bounded concurrency (4 in-flight); each existing reader validates its category/product binding.
      // Record failure state inside limitRun before the slot is released so queued reads observe 401/403 immediately.
      const [data, products, answers] = await Promise.all([
        limitRun(skipScope, async () => {
          try {
            const fresh = await readKnowledgeLibrary(api, context, swr ? {
              onStale: staleData => {
                if (skipScope()) return;
                bucket.staleCategoryRows = buildEntries(scope, staleData, "品类通用").entries;
                publish(true);
              },
            } : undefined);
            bucket.staleCategoryRows = [];
            return fresh;
          } catch (failure) { handleScopeFailure(failure); return null; }
        }),
        limitRun(skipScope, async () => {
          try { return await readKnowledgeLibraryProducts(api, context); }
          catch (failure) { handleScopeFailure(failure); return null; }
        }),
        // P268: the category's 问答 join the same list; a failed read is said, the rest still shows.
        limitRun(skipScope, async () => {
          const answersPath = `${knowledgeAnswerRoot(scope.id)}/verified-answers`;
          try {
            const raw = swr && typeof readStaleWhileRevalidate === "function"
              ? await readStaleWhileRevalidate<unknown>(api, answersPath, (staleRaw, meta) => {
                  if (!meta.stale || skipScope()) return;
                  try {
                    bucket.staleAnswerRows = answersOf(staleRaw).map(value => ({ kind: "answer" as const, value, scope, product: "品类通用", data: null }));
                    publish(true);
                  } catch { /* Ignore malformed stale snapshot. */ }
                })
              : await api<unknown>(answersPath);
            bucket.staleAnswerRows = [];
            return answersOf(raw);
          } catch (failure) {
            bucket.staleAnswerRows = [];
            bucket.answerRows = [];
            if ((failure as Error & { status?: number }).status === 401) handleScopeFailure(failure);
            else if (active) {
              bucket.scopeErrors.push(`${scope.name}的问答暂不可读。`);
              publish(true);
            }
            return null;
          }
        }),
      ]);
      if (!stopped() && !bucket.dropped && answers) {
        bucket.answerRows = answers.map(value => ({ kind: "answer" as const, value, scope, product: "品类通用", data: null }));
      }
      if (stopped() || scopeFailed || bucket.dropped || !data || !products) return;
      const general = buildEntries(scope, data, "品类通用");
      bucket.staleCategoryRows = [];
      bucket.categoryRows = general.entries;
      if (general.warning) bucket.scopeErrors.push(general.warning);
      bucket.productRows = products.map(() => []);
      bucket.staleProductRows = products.map(() => []);
      bucket.productErrors = products.map(() => []);
      await Promise.all(products.map((product, productIndex) => {
        const skipProduct = () => stopped() || bucket.dropped;
        return limitRun(skipProduct, async () => {
          try {
            const details = await readKnowledgeLibrary(api, { ...context, productId: product.id }, swr ? {
              onStale: staleDetails => {
                if (skipProduct()) return;
                bucket.staleProductRows[productIndex] = buildEntries(scope, staleDetails, product.name).entries;
                publish(true);
              },
            } : undefined);
            bucket.staleProductRows[productIndex] = [];
            if (skipProduct()) return null;
            const built = buildEntries(scope, details, product.name);
            bucket.productRows[productIndex] = built.entries;
            if (built.warning) bucket.productErrors[productIndex].push(built.warning);
            return null;
          } catch (failure) {
            bucket.staleProductRows[productIndex] = [];
            bucket.productRows[productIndex] = [];
            if (!active) return null;
            const status = (failure as Error & { status?: number }).status;
            if (unauthorized && status !== 401) return null;
            bucket.productErrors[productIndex].push(`${scope.name} · ${product.name}暂不可读，请刷新或核对权限。`);
            if (status === 401) { markUnauthorized(); return null; }
            if (status === 403 || status === 404) {
              bucket.dropped = true;
              clearBucketRows(bucket);
            }
            publish(true);
            return null;
          }
        });
      }));
    }
    async function read() {
      await Promise.all(scopes.map((scope, index) => readScope(scope, index).then(() => {
        if (scopes.length > 1) publish(true);
      })));
      publish(false);
    }
    void read(); return () => { active = false; };
  }, [api, principalId, categoryKey, attempt]);
  const deferredQuery = useDeferredValue(query);
  const current = state?.api === api && state.attempt === attempt ? state : null;
  const rows = current?.rows.filter(row => {
    const status = entryStatus(row).key;
    const text = row.kind === "answer" ? `${row.value.content.title} ${row.value.content.question} ${row.value.review.applicability_scope}` : row.value.title;
    return (!kindFilter || row.kind === kindFilter) && (!statusFilter || status === statusFilter) && (!category || row.scope.id === category)
      && `${text} ${row.scope.name} ${row.product}`.toLocaleLowerCase().includes(deferredQuery.trim().toLocaleLowerCase());
  }) ?? [];
  const managing = categories.find(c => c.id === manage);
  const pickCategory = (text: string) => { setCategoryText(text); const found = categories.find(c => c.name === text.trim()); setCategory(found?.id ?? ""); };
  const listId = "knowledge-category-options";
  if (managing) return <><Button variant="ghost" size="sm" onClick={() => { setManage(""); clearBrowserReadCache(); refresh(v => v + 1); }}>← 返回知识</Button><VerifiedAnswers api={api} principalId={principalId} categoryId={managing.id} categoryName={managing.name}/><KnowledgeLibrary api={api} principalId={principalId} categoryId={managing.id} categoryName={managing.name}/></>;
  const empty = !kindFilter && statusFilter === "current" && !query && !category;
  const subOf = (row: Entry) => row.kind === "rule" ? `${row.value.applicability.purpose} · ${row.product}` : row.kind === "answer" ? row.value.review.applicability_scope : `${row.value.origin === "ai" ? "小Pai 整理" : "人工记录"} · ${row.product}`;
  return <section className={s.page} aria-label="知识">
    <header className="workspace-page-heading"><div><h1>知识</h1></div><div className={s.actions}><Button size="icon-xs" variant="ghost" aria-label="刷新知识" onClick={() => { select(null); clearBrowserReadCache(); refresh(v => v + 1); }}><ArrowClockwise/></Button><Button size="sm" variant="ghost" aria-pressed={gaps} onClick={() => setGaps(v => !v)}>知识缺口周报</Button></div></header>
    <KnowledgeReviewReminders api={api} categories={categories} onOpen={setManage}/>
    {gaps && <div className={k.gaps} aria-label="知识缺口周报">{categories.filter(scope => !category || scope.id === category).map(scope => <div key={scope.id}><p className={k.gapsHead}>{scope.name}</p><KnowledgeWeekly api={api} categoryId={scope.id}/></div>)}</div>}
    <div className="workspace-toolbar"><div className="workspace-toolbar-controls">
      <select aria-label="筛选类型" value={kindFilter} onChange={e => setKindFilter(e.target.value as "" | Kind)}><option value="">全部类型</option><option value="rule">规则</option><option value="candidate">经验</option><option value="answer">问答</option></select>
      <select aria-label="筛选状态" value={statusFilter} onChange={e => setStatusFilter(e.target.value)}><option value="current">当前有效</option><option value="recheck">需复核</option><option value="expired">已失效</option><option value="">全部状态</option></select>
      {categories.length > 1 && <><input className={k.categoryPick} type="search" list={listId} aria-label="筛选知识品类（可输入名字查找）" placeholder="所有品类" value={categoryText} onChange={e => pickCategory(e.target.value)}/><datalist id={listId}>{categories.map(c => <option key={c.id} value={c.name}/>)}</datalist></>}
      <label className="workspace-toolbar-search"><MagnifyingGlass size={14} aria-hidden="true"/><input type="search" aria-label="搜索知识" placeholder="搜索知识…" value={query} onChange={e => setQuery(e.target.value)}/></label>
    </div></div>
    {!current ? <ListSkeleton label="正在读取知识…" rows={4}/> : <>{current.errors.length > 0 && <div className={s.notice} role="status">{current.errors.join(" ")}<Button variant="ghost" size="xs" onClick={() => refresh(v => v + 1)}>重新读取</Button></div>}
      <div className={k.split} data-open={selected && current.rows.includes(selected) ? true : undefined}>
        <div className={k.list}>{rows.length > 0 && <ul className="workspace-rows" aria-label="知识列表">{rows.map(row => { const st = entryStatus(row); return <li key={`${row.kind}:${row.value.id}`}><button type="button" className="workspace-row" aria-pressed={selected === row} onClick={() => select(row)}>
          <span className="workspace-row-lead"><BookOpen size={15} aria-hidden="true"/></span>
          <span className="workspace-row-main"><span className="workspace-row-title">{row.kind === "answer" ? row.value.content.title : row.value.title}</span><span className="workspace-row-sub">{subOf(row)}</span></span>
          <span className="workspace-row-meta"><span className={k.kind}>{kindNames[row.kind]}</span><span>{row.scope.name}</span><StatusChip tone={st.tone}>{st.label}</StatusChip></span>
        </button></li>; })}</ul>}
        {!rows.length && (empty ? <PublishPipeline onAnswers={() => setKindFilter("answer")}/> : <EmptyState icon={query || category ? <MagnifyingGlass/> : <BookOpen/>} title={`暂无${query || category ? "匹配的" : ""}${kindFilter ? kindNames[kindFilter] : "知识"}`} hint={query || category ? "换个关键词或品类再找找。" : statusFilter === "recheck" ? "到期或依据变了的规则和问答会集中在这里。" : statusFilter === "expired" ? "过期的规则会转到这里，仍可追溯。" : "换一个类型或状态看看。"}/>)}</div>
        {selected && current.rows.includes(selected) && <aside className={k.detail} aria-label={`${kindNames[selected.kind]}详情`}>
          <div className={k.detailHead}><span className={k.kind}>{kindNames[selected.kind]}</span><span>{selected.scope.name} · {selected.product}</span><Button size="icon-xs" variant="ghost" aria-label="关闭详情" onClick={() => select(null)}>×</Button></div>
          {selected.kind === "candidate" ? <KnowledgeCandidateReading value={selected.value} projects={selected.data?.projects ?? []}/> : selected.kind === "rule" ? <KnowledgeRuleReading value={selected.value} projects={selected.data?.projects ?? []} configurations={selected.data?.configurations ?? []}/> : <AnswerReading value={selected.value}/>}
          <div className={s.peekFoot}><Button variant="outline" size="sm" onClick={() => { setManage(selected.scope.id); select(null); }}>管理该品类的知识<ArrowRight/></Button></div>
        </aside>}
      </div>
    </>}
  </section>;
}

function AnswerReading({ value }: { value: VerifiedAnswer }) {
  return <div className={k.answer}>
    <h2>{value.content.title}</h2>
    <p className={k.label}>问题</p><p>{value.content.question}</p>
    <p className={k.label}>答案</p><p>{value.content.answer}</p>
    <dl><div><dt>适用范围</dt><dd>{value.review.applicability_scope}</dd></div><div><dt>状态</dt><dd>{value.review.label}</dd></div><div><dt>下次复核</dt><dd>{formatMoment(value.review.review_due_at)}</dd></div><div><dt>依据</dt><dd>{value.basis_count} 项</dd></div></dl>
  </div>;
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
    <div><Button size="sm" variant="secondary" onClick={onAnswers}>只看问答</Button></div>
  </section>;
}
