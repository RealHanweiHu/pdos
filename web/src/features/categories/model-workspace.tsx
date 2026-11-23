"use client";

/* Operate (型号页): header, tabs, and an overview built like the project overview —
   the current definition's key specs, the version lineage and linked projects on the left,
   properties on the right. Professional areas are tabs on the same page; the controlled
   operations inside them are unchanged. */
import { useEffect, useMemo, useState } from "react";
import { ArrowLeft, ArrowRight, CaretDown, GitBranch } from "@phosphor-icons/react";
import { browserApi } from "@/lib/browser-api";
import { categoryTransport } from "@/lib/category-transport";
import { readProjectIndex } from "@/lib/portfolio-reads";
import { decimalText, isLatestDefinition, type DefinitionList, type DefinitionReadSpec, type DefinitionRevision } from "@/lib/product-view";
import { kindLabels, type Variant, type VariantList } from "./lib/variant-view";
import type { PlatformList } from "./lib/platform-view";
import { Workspace } from "../shell/workspace";
import { Button } from "@/components/ui/button";
import { StatusChip } from "@/components/ui/list-rows";
import type { PaiContext } from "../xiaopai/pai-rail";
import styles from "./model-workspace.module.css";
import professional from "../projects/project-professional.module.css";

const panels = [["definition", "产品定义"], ["variants", "平台与差异"], ["originals", "文件"], ["sources", "原文与事实"], ["activity", "活动"], ["accounting", "费用记录"], ["lifecycle", "保留与隔离"]] as const;
const primaryCount = 5;
type Panel = typeof panels[number][0];
type Tab = "overview" | Panel;
type Reading<T> = { value: T; error: "" } | { value: null; error: string };
type Overview = {
  definitions: Reading<DefinitionList>;
  variants: Reading<VariantList>;
  platforms: Reading<PlatformList>;
  projects: Reading<{ id: string; name: string; categoryId: string; status: string }[]>;
};
const settle = async <T,>(read: Promise<T>): Promise<Reading<T>> => read.then(value => ({ value, error: "" as const }), (failure: unknown) => ({ value: null, error: failure instanceof Error ? failure.message : "暂不可读" }));

function requestedPanel(): Panel | "" {
  if (typeof window === "undefined") return "";
  const params = new URLSearchParams(window.location.search), requested = params.get("task") || params.get("view");
  if (requested === "files") return "originals";
  return panels.find(([id]) => id === requested)?.[0] ?? "";
}
const visibilityName = (value: string) => value === "private" ? "仅本人" : value === "audience" ? "指定评审人" : "品类成员";

export function ModelWorkspace({ categoryId, categoryName, productId, onBack, onPaiContext }: { categoryId: string; categoryName?: string; productId: string; onBack: () => void; onPaiContext: (context: PaiContext | null) => void }) {
  const [tab, setTab] = useState<Tab>(() => requestedPanel() || "overview");
  const [visited, setVisited] = useState(tab !== "overview");
  if (tab !== "overview" && !visited) setVisited(true);
  const [attempt, setAttempt] = useState(0);
  const [reading, setReading] = useState<{ product: { id: string; name: string; purpose: string } | null; error: string } | null>(null);
  const [overview, setOverview] = useState<Overview | null>(null);
  const api = useMemo(() => categoryTransport(categoryId, browserApi), [categoryId]);
  useEffect(() => {
    let active = true;
    browserApi<{ product: { id: string; name: string; purpose: string } }>(`v1/categories/${categoryId}/products/${productId}/workspace`).then(value => {
      if (value.product.id !== productId) throw new Error("型号范围无法核对，请重新读取。");
      if (active) setReading({ product: value.product, error: "" });
    }).catch(error => { if (active) setReading({ product: null, error: error.message }); });
    // Each fact reads on its own; one unreadable part never shows as empty.
    void Promise.all([
      settle(api<DefinitionList>(`v1/products/${productId}/definitions`)),
      settle(api<VariantList>(`v1/products/${productId}/variants`)),
      settle(api<PlatformList>(`v1/products/${productId}/platform-links?page_size=200`)),
      settle(readProjectIndex(browserApi).then(portfolio => {
        if (portfolio.readErrors.length) throw new Error(portfolio.readErrors[0].message);
        return portfolio.projects.filter(entry => entry.product.id === productId).map(entry => ({ id: entry.project.id, name: entry.project.name, categoryId: entry.category.id, status: entry.project.status }));
      })),
    ]).then(([definitions, variants, platforms, projects]) => { if (active) setOverview({ definitions, variants, platforms, projects }); });
    return () => { active = false; };
  }, [api, categoryId, productId, attempt]);
  useEffect(() => {
    const read = () => setTab(requestedPanel() || "overview");
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, []);
  function choose(next: Tab) {
    setTab(next);
    const params = new URLSearchParams(window.location.search);
    if (next === "overview") params.delete("view"); else params.set("view", next);
    params.delete("task");
    window.history.replaceState(null, "", `?${params}`);
  }
  const definitions = overview?.definitions.value?.items.filter(item => item.variant_id === null) ?? [];
  const latest = definitions.find(item => isLatestDefinition(item, definitions));
  const published = definitions.filter(item => item.status === "published").sort((a, b) => b.revision - a.revision)[0];
  const linked = overview?.platforms.value?.items.filter(platform => platform.links.some(link => link.attached && link.variant_id === null)) ?? [];
  const variants = overview?.variants.value?.items ?? [];
  const name = reading?.product?.name ?? "型号";
  const more = panels.slice(primaryCount);
  const moreActive = more.some(([id]) => id === tab);

  return <section className={styles.page} aria-label="型号">
    <button type="button" className={styles.back} onClick={onBack}><ArrowLeft size={13} aria-hidden="true"/>{categoryName || "返回品类"}</button>
    <header className={styles.head}>
      <div className={styles.title}><h1>{reading?.product?.name ?? "型号"}</h1>{reading?.product && <p>{reading.product.purpose || "用途尚未填写"}</p>}</div>
      <Button size="sm" variant="outline" onClick={() => choose("variants")}><GitBranch aria-hidden="true"/>准备派生</Button>
    </header>
    {reading?.error ? <div role="alert" className={styles.note}><p>{reading.error}</p><Button variant="outline" size="sm" onClick={() => setAttempt(value => value + 1)}>重新读取型号</Button></div> : !reading ? <p role="status" className={styles.note}>正在读取型号…</p> : <>
      <div className={styles.tabBar}>
        <div className={styles.tabs} role="tablist" aria-label="型号视图">
          {([["overview", "概览"], ...panels.slice(0, primaryCount)] as [Tab, string][]).map(([id, label]) => <button type="button" role="tab" key={id} aria-selected={tab === id} onClick={() => choose(id)}>{label}</button>)}
        </div>
        <details className={styles.more} onKeyDown={event => { if (event.key === "Escape") { event.currentTarget.open = false; event.currentTarget.querySelector("summary")?.focus(); } }} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false; }}>
          <summary aria-label="更多型号视图" data-active={moreActive}>{moreActive ? panels.find(([id]) => id === tab)?.[1] : "更多"}<CaretDown size={12} aria-hidden="true"/></summary>
          <div>{more.map(([id, label]) => <button type="button" key={id} aria-current={tab === id ? "page" : undefined} onClick={event => { choose(id); event.currentTarget.closest("details")?.removeAttribute("open"); }}>{label}</button>)}</div>
        </details>
      </div>

      {tab === "overview" && <div className={styles.columns}>
        <div className={styles.main}>
          <section className={styles.block} aria-label="当前定义">
            <header className={styles.blockHead}><h2>当前定义</h2>{latest && <span className={styles.count}>v{latest.revision} · {latest.specs.length} 项规格</span>}<button type="button" className={styles.blockLink} onClick={() => choose("definition")}>打开产品定义<ArrowRight size={11} aria-hidden="true"/></button></header>
            {!overview ? <p role="status" className={styles.quiet}>正在读取定义…</p>
              : overview.definitions.error ? <p role="alert" className={styles.quiet}>定义暂不可读：{overview.definitions.error}</p>
              : !latest ? <p className={styles.quiet}>还没有定义版本。在「产品定义」里核对原文后保存首版草稿。</p>
              : latest.specs.length ? <ul className={styles.specs} aria-label="关键规格">{latest.specs.slice(0, 8).map(spec => <li key={spec.key}><span>{spec.parameter}</span><b>{specValue(spec)}</b></li>)}</ul>
              : <p className={styles.quiet}>v{latest.revision} 还没有规格项。</p>}
            {latest && latest.specs.length > 8 && <button type="button" className={styles.blockLink} onClick={() => choose("definition")}>还有 {latest.specs.length - 8} 项规格<ArrowRight size={11} aria-hidden="true"/></button>}
          </section>

          <section className={styles.block} aria-label="版本与派生">
            <header className={styles.blockHead}><h2>版本与派生</h2>{overview && !overview.definitions.error && !overview.variants.error && <span className={styles.count}>{definitions.length + variants.length}</span>}</header>
            {!overview ? <p role="status" className={styles.quiet}>正在读取版本…</p> : <>
              {(overview.definitions.error || overview.variants.error) && <div role="alert" className={styles.note}><p>{overview.definitions.error || overview.variants.error}，以下只显示读到的部分。</p><Button size="sm" variant="outline" onClick={() => setAttempt(value => value + 1)}>重新读取</Button></div>}
              {definitions.length + variants.length > 0 ? <ol className={styles.lineage} aria-label="版本与派生">
                {[...definitions].sort((a, b) => b.revision - a.revision).map(item => <li key={item.id}>
                  <i aria-hidden="true" data-state={item.status}/>
                  <button type="button" onClick={() => choose("definition")}><strong>{item.title} · v{item.revision}</strong><small>{item.parent_definition_id ? `续自 v${definitions.find(parent => parent.id === item.parent_definition_id)?.revision ?? "前一版"} · ${definitionDifference(item)}` : `首版 · ${item.specs.length} 项规格`} · {visibilityName(item.visibility)}</small></button>
                  <span className={styles.chips}>{item === latest && <StatusChip tone="primary">当前</StatusChip>}<StatusChip tone={item.status === "published" ? "success" : "neutral"}>{item.status === "published" ? "已发布" : "草稿"}</StatusChip></span>
                </li>)}
                {variants.map(variant => <li key={variant.id} data-branch="">
                  <i aria-hidden="true" data-state="variant"/>
                  <button type="button" onClick={() => choose("variants")}><strong>{variant.name}</strong><small>{kindLabels[variant.kind]} · 基于 {variantSource(variant, definitions)} · {variantDifference(variant)}</small></button>
                  <span className={styles.chips}><StatusChip tone="neutral">草稿 v{latestRevision(variant)?.revision ?? 1}</StatusChip></span>
                </li>)}
              </ol> : !overview.definitions.error && !overview.variants.error && <p className={styles.quiet}>还没有版本或派生。</p>}
            </>}
          </section>

          <section className={styles.block} aria-label="项目">
            <header className={styles.blockHead}><h2>项目</h2>{overview?.projects.value && <span className={styles.count}>{overview.projects.value.length}</span>}</header>
            {!overview ? <p role="status" className={styles.quiet}>正在读取项目…</p>
              : overview.projects.error ? <p role="alert" className={styles.quiet}>项目暂不可读：{overview.projects.error}</p>
              : overview.projects.value!.length ? <ul className="workspace-rows" aria-label="型号的项目">{overview.projects.value!.map(project => <li key={project.id}><a className="workspace-row" href={`/?${new URLSearchParams({ area: "cockpit", category: project.categoryId, product: productId, project: project.id })}`}>
                <span className="workspace-row-main"><span className="workspace-row-title">{project.name}</span></span>
                <span className="workspace-row-meta"><ArrowRight size={13} aria-hidden="true"/></span>
              </a></li>)}</ul>
              : <p className={styles.quiet}>还没有项目使用这个型号。</p>}
          </section>
        </div>

        <aside className={styles.side} aria-label="型号属性">
          <Prop label="定义">{fact(overview, overview?.definitions, () => latest ? <>
            <span className={styles.strong}>v{latest.revision} {latest.status === "published" ? "已发布" : "草稿"}</span>
            <span className={styles.muted}>{published && published !== latest ? `已发布 v${published.revision}` : !published ? "还没有发布版本" : "是最新的已发布版本"}</span>
            {(overview!.definitions.value!.unavailable_count ?? 0) > 0 && <span className={styles.warn}>另有 {overview!.definitions.value!.unavailable_count} 个版本的原文需要重新核对</span>}
          </> : <span className={styles.muted}>还没有定义</span>)}</Prop>
          <Prop label="可见范围">{latest ? visibilityName(latest.visibility) : <span className={styles.muted}>—</span>}</Prop>
          <Prop label="平台" link={<button type="button" className={styles.propLink} onClick={() => choose("variants")}>管理<ArrowRight size={11} aria-hidden="true"/></button>}>{fact(overview, overview?.platforms, () => linked.length ? <span className={styles.tags}>{linked.map(platform => <span key={platform.id} className="workspace-chip" title={platform.code}>{platform.name}</span>)}</span> : <span className={styles.muted}>还没有关联平台</span>)}</Prop>
          <Prop label="派生">{fact(overview, overview?.variants, () => variants.length ? `${variants.length} 个` : <span className={styles.muted}>没有派生</span>)}</Prop>
        </aside>
      </div>}

      {visited && <div className={`${professional.body} ${styles.panel}`} hidden={tab === "overview"} role="tabpanel" aria-label={`${name} · ${panels.find(([id]) => id === tab)?.[1] ?? ""}`}>
        <Workspace categoryId={categoryId} fixedProductId={productId} embeddedPanel={tab === "overview" ? "" : tab} onPaiContext={onPaiContext} onSaved={() => setAttempt(value => value + 1)}/>
      </div>}
    </>}
  </section>;
}

function Prop({ label, link, children }: { label: string; link?: React.ReactNode; children: React.ReactNode }) {
  return <div className={styles.prop}><div className={styles.propHead}><span>{label}</span>{link}</div><div className={styles.propValue}>{children}</div></div>;
}
function fact<T>(overview: Overview | null, value: Reading<T> | undefined, render: (value: T) => React.ReactNode) {
  return !overview ? <span className={styles.muted}>正在读取…</span> : value?.error ? <span className={styles.muted}>暂不可读</span> : render(value!.value as T);
}
function specValue(spec: DefinitionReadSpec) {
  if (spec.availability === "unknown") return "未知";
  if (spec.availability === "not_applicable") return "不适用";
  if (spec.availability === "conflicted") return "来源有冲突";
  const unit = spec.unit ? ` ${spec.unit}` : "";
  if (spec.value_type === "range") return `${spec.lower ? decimalText(spec.lower) : "不限"} ～ ${spec.upper ? decimalText(spec.upper) : "不限"}${unit}`;
  if (spec.value_type === "number") return `${decimalText(spec.value)}${unit}`;
  return spec.text ?? spec.value ?? "未知";
}
function definitionDifference(item: DefinitionRevision) {
  return item.differences.length ? `${item.differences.length} 处变化` : "与前一版相同";
}
function variantSource(variant: Variant, definitions: DefinitionRevision[]) {
  const latest = latestRevision(variant);
  if (!latest) return "父版待核对";
  return `${definitions.find(item => item.id === latest.parent_definition_id)?.title ?? "父版定义"} v${latest.parent_revision}`;
}
function variantDifference(variant: Variant) {
  const latest = latestRevision(variant);
  if (!latest) return "改动未记录";
  const fields = Object.keys(latest.overrides).filter(key => key !== "specs").length, specs = latest.overrides.specs?.length ?? 0;
  return fields + specs ? `改写${[fields && ` ${fields} 项定义`, specs && ` ${specs} 项规格`].filter(Boolean).join("、")}` : "沿用父版";
}
function latestRevision(variant: Variant) {
  return variant.revisions.reduce<Variant["revisions"][number] | undefined>((best, revision) => !best || revision.revision > best.revision ? revision : best, undefined);
}
