"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { ListSkeleton } from "@/components/ui/list-states";
import { ArrowUpRight, Cube, MagnifyingGlass, Plus, Sparkle, X } from "@phosphor-icons/react";
import { Person } from "@/components/ui/list-rows";
import { ProposalList } from "@/features/categories/proposals/proposal-list";
import { ProposalCreateForm } from "@/features/categories/proposals/proposal-create-form";
import { ManualCategoryCreateForm } from "@/features/categories/create/manual-category-create-form";
import type { CreatedCategory } from "@/features/categories/create/contracts";
import styles from "./category-home.module.css";
import { CategoryHome } from "@/features/categories/category-home";
import { useCreateIntent } from "@/features/shell/use-create-intent";
import { browserApi } from "@/lib/browser-api";
import { productManagementHref } from "@/lib/global-navigation";
import type { MaterialContext } from "./category-material-editor";
import type { PaiContext } from "@/features/xiaopai/pai-rail";

// Keep the deep engineering/manufacturing workbench (~1.8 MB) out of the category list and home chunk.
const Workspace = dynamic(
  () => import("@/features/shell/workspace").then(module => module.Workspace),
  { loading: () => <ListSkeleton label="正在打开品类工作台…" heading rows={5}/> },
);
const ModelWorkspace = dynamic(
  () => import("@/features/categories/model-workspace").then(module => module.ModelWorkspace),
  { loading: () => <ListSkeleton label="正在打开型号工作区…" heading rows={5}/> },
);

type Category = { id: string; name: string; purpose: string; owner_name?: string | null; readable_product_count?: number; my_draft_count?: number };

/** 产品品类工作区：品类选择 → 品类主页 → 品类工作台（内嵌）。 */
/** 品类 and 立项书 share one sidebar entry (产品); this bar switches between them in place. */
function ProductTabs({ current, proposalCategoryId }: { current: "categories" | "proposals"; proposalCategoryId?: string }) {
  const go = (href: string) => { window.history.pushState(null, "", href); window.dispatchEvent(new PopStateEvent("popstate")); };
  return <nav className="workspace-view-tabs" aria-label="产品视图">
    <button type="button" aria-pressed={current === "categories"} onClick={() => current !== "categories" && go(productManagementHref())}>品类</button>
    {proposalCategoryId && <button type="button" aria-pressed={current === "proposals"} onClick={() => current !== "proposals" && go(productManagementHref(proposalCategoryId, "proposals"))}>立项书</button>}
  </nav>;
}

export function CategoryArea({ area, categories, readableCategories = categories, categoryId, principalId, projectId, onSelectCategory, onStartCategoryGuide, onCategoryCreated, onPaiContext, onOpenPai }: {
  area: "category" | "knowledge";
  categories: Category[];
  /** Every category this person can read. 产品 lists them all; the ones they do not manage open read-only (U17, P260). */
  readableCategories?: Category[];
  categoryId: string;
  principalId: string;
  projectId: string;
  onSelectCategory: (id: string) => void;
  onStartCategoryGuide: () => void;
  onCategoryCreated?: (category: CreatedCategory) => void;
  onPaiContext: (context: PaiContext | null) => void;
  onOpenPai: (options: { context?: PaiContext }) => void;
}) {
  const updateMaterialContext = useCallback((material: MaterialContext | undefined) => onPaiContext({ categoryId, productId: "", sources: [], material }), [categoryId, onPaiContext]);
  function askAboutMaterial(material?: MaterialContext) {
    onOpenPai({ context: { categoryId, productId: "", sources: [], material } });
  }
  const router = useRouter();
  const categoryDialog = useRef<HTMLDialogElement>(null);
  const categoryTrigger = useRef<HTMLButtonElement>(null);
  const [categoryDialogKey, setCategoryDialogKey] = useState(0);
  const proposalDialog = useRef<HTMLDialogElement>(null);
  const proposalTrigger = useRef<HTMLButtonElement>(null);
  const [query, setQuery] = useState("");
  const bench = typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("bench") ?? "" : "";
  const proposals = typeof window !== "undefined" && new URLSearchParams(window.location.search).get("focus") === "proposals";
  const category = categories.find(item => item.id === categoryId);
  const readOnlyCategory = !category ? readableCategories.find(item => item.id === categoryId) : undefined;
  const openCreateCategory = useCallback(() => {
    setCategoryDialogKey(value => value + 1);
    if (!categoryDialog.current?.open) categoryDialog.current?.showModal();
  }, []);
  useCreateIntent("category", categoryId ? "pending" : "ready", openCreateCategory);
  useCreateIntent("proposal", !bench && proposals ? category ? "ready" : "unavailable" : "pending", () => { if (!proposalDialog.current?.open) proposalDialog.current?.showModal(); });

  useEffect(() => {
    if (area !== "knowledge" || !categoryId || bench === "knowledge") return;
    const params = new URLSearchParams(window.location.search);
    params.set("bench", "knowledge"); params.set("view", "sources");
    window.history.replaceState(null, "", `?${params.toString()}`);
  }, [area, categoryId, bench]);

  function openWorkbench(bench: "products" | "knowledge", productId?: string) {
    const params = new URLSearchParams(window.location.search);
    params.set("bench", bench);
    params.delete("view"); params.delete("task");
    if (productId) params.set("product", productId);
    window.history.pushState(null, "", `?${params.toString()}`);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }

  if (!categoryId) {
    const viewOnly = readableCategories.filter(item => !categories.some(managed => managed.id === item.id));
    const matches = (item: Category) => `${item.name} ${item.purpose}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());
    const visible = [...categories, ...(area === "category" ? viewOnly : [])].filter(matches);
    const managed = new Set(categories.map(item => item.id));
    return <>
      <div className="workspace-page-heading"><div><h1>产品</h1></div><Button ref={categoryTrigger} size="sm" variant="outline" onClick={openCreateCategory}><Plus aria-hidden="true"/>创建品类</Button></div>
      <ProductTabs current="categories" proposalCategoryId={categories[0]?.id}/>
      <div className={styles.listToolbar}><span>{visible.length} 个品类</span><label className={styles.search}><MagnifyingGlass size={14} aria-hidden="true"/><input type="search" aria-label="搜索品类" placeholder="搜索品类" value={query} onChange={event => setQuery(event.target.value)}/></label></div>
      <ul className={styles.cards} aria-label="品类列表">{visible.map(item => <li key={item.id}><button type="button" className={styles.card} onClick={() => onSelectCategory(item.id)}>
        <span className={styles.cardIcon} aria-hidden="true"><Cube size={16}/></span>
        <strong>{item.name}</strong>
        <span className={styles.cardPurpose}>{item.purpose || "未填写主要场景"}</span>
        <span className={styles.cardFoot}>{!managed.has(item.id) && <span className="workspace-chip" title="你是本品类成员，没有产品管理权限">只读</span>}<span>{item.readable_product_count ?? "—"} 个型号</span>{!!item.my_draft_count && <span>我的草稿 {item.my_draft_count}</span>}<Person name={item.owner_name}/></span>
      </button></li>)}</ul>
      {visible.length === 0 && <p className={styles.empty}>{query ? "没有匹配的品类" : "这里列出你能管理或查看的品类，目前还没有。点击「创建品类」可以自己填写新建，也可以让小Pai 帮你建一个；要管理已有品类，请品类负责人为你开通产品管理权限。"}</p>}
      <dialog ref={categoryDialog} className="m-auto max-h-[85vh] w-[min(640px,calc(100vw-32px))] overflow-y-auto" aria-label="创建品类" onClose={() => categoryTrigger.current?.focus()}>
        <div className={styles.dialogHeading}>
          <h2>创建品类</h2>
          <Button size="icon" variant="ghost" aria-label="关闭创建品类" onClick={() => categoryDialog.current?.close()}><X/></Button>
        </div>
        <button type="button" className={`${styles.paiCreate} mb-4`} onClick={() => { categoryDialog.current?.close(); onStartCategoryGuide(); }}>
          <Sparkle size={16}/>与小Pai 一起创建品类<ArrowUpRight size={14}/>
        </button>
        <ManualCategoryCreateForm
          key={`${principalId}:${categoryDialogKey}`}
          api={browserApi}
          onCreated={created => {
            categoryDialog.current?.close();
            onCategoryCreated?.(created);
            onSelectCategory(created.id);
          }}
          onCancel={() => categoryDialog.current?.close()}
        />
      </dialog>
    </>;
  }

  if (!bench && proposals && category) return <section aria-label="立项书"><div className="workspace-page-heading"><div><h1>产品</h1></div><Button ref={proposalTrigger} size="sm" variant="outline" onClick={() => proposalDialog.current?.showModal()}><Plus/>新建立项书</Button></div><ProductTabs current="proposals" proposalCategoryId={categoryId}/><ProposalList key={categoryId} categories={categories} categoryId={categoryId} api={browserApi}/><dialog ref={proposalDialog} className="m-auto max-h-[85vh] w-[min(640px,calc(100vw-32px))] overflow-y-auto" aria-label="新建立项书" onClose={() => proposalTrigger.current?.focus()}><div className={styles.dialogHeading}><h2>新建立项书</h2><Button size="icon" variant="ghost" aria-label="关闭新建立项书" onClick={() => proposalDialog.current?.close()}><X/></Button></div><button type="button" className={`${styles.paiCreate} mb-4`} onClick={() => { proposalDialog.current?.close(); askAboutMaterial({ kind: "proposal", title: `${category.name} · 新立项书`, draft: { category_name: category.name, purpose: category.purpose }, request: { id: crypto.randomUUID(), prompt: "请根据当前品类的竞品、用户声音和规格字典，起草一份私有立项书。先读取可用资料并列出待补充问题，提供可编辑候选，确认后保存。" } }); }}><Sparkle size={16}/>与小Pai一起起草<ArrowUpRight size={14}/></button><ProposalCreateForm key={`${principalId}:${categoryId}`} categoryId={categoryId} principalId={principalId} api={browserApi} onCreated={id => { proposalDialog.current?.close(); router.push(`/categories/${categoryId}/proposals/${id}`); }}/></dialog></section>;

  if (!bench && area === "category" && readOnlyCategory) return <CategoryHome key={categoryId} readOnly categoryId={categoryId} categoryName={readOnlyCategory.name} categoryPurpose={readOnlyCategory.purpose ?? ""} categoryOwner={readOnlyCategory.owner_name} api={browserApi} onBack={() => onSelectCategory("")} onOpenWorkbench={openWorkbench} onPaiContext={updateMaterialContext} onOpenPai={askAboutMaterial} />;

  if (!bench && area === "category") {
    return <>
      {categories.length > 0 && !category && <div className="panel mb-4"><p>此品类当前不可见。请返回选择其他品类。</p><Button className="mt-3" variant="outline" onClick={() => onSelectCategory("")}>返回品类列表</Button></div>}
      <CategoryHome key={categoryId} categoryId={categoryId} categoryName={category?.name ?? "已选品类"} categoryPurpose={category?.purpose ?? ""} categoryOwner={category?.owner_name} api={browserApi} onBack={() => onSelectCategory("")} onOpenWorkbench={openWorkbench} onPaiContext={updateMaterialContext} onOpenPai={askAboutMaterial} />
    </>;
  }

  const modelId = typeof window === "undefined" ? "" : new URLSearchParams(window.location.search).get("product") ?? "";
  if (bench === "products" && modelId) return <ModelWorkspace key={`${categoryId}:${modelId}`} categoryId={categoryId} categoryName={category?.name} productId={modelId} onBack={() => onSelectCategory(categoryId)} onPaiContext={onPaiContext}/>;

  return <Workspace key={categoryId} categoryId={categoryId} projectId={projectId} onPaiContext={onPaiContext} />;
}
