"use client";

import { Fragment, useEffect, useId, useState } from "react";
import dynamic from "next/dynamic";
import { ArrowClockwise, ArrowLeft, ArrowRight, ArrowUpRight, Cube, FileArrowUp, Info, MagnifyingGlass, Sparkle, Plus } from "@phosphor-icons/react";
import { DetailSheet } from "@/components/ui/detail-sheet";
import { Person } from "@/components/ui/list-rows";
import type { VizTone } from "@/components/ui/viz";
import { Button } from "@/components/ui/button";
import { browserApi, clearBrowserReadCache } from "@/lib/browser-api";
import { CompetitorCharts, RegulationCharts, VoiceCharts, competitorCoverage } from "@/features/categories/preproject/material-charts";
import type { MarketImportMode } from "@/lib/market-import";
import { CategoryMetadataEditor, type CategoryMetadataReading } from "./category-metadata-editor";
import { XiaopaiAccessRow, type XiaopaiAccess } from "./xiaopai-access";
import { CategoryMembersRow, type CategoryMembersReading } from "./category-members";
import { ScopeNotesSection } from "@/features/scope-notes/scope-notes-section";
import type { ScopeNotesView } from "@/lib/scope-notes";
import type { MaterialContext } from "./category-material-editor";
import type { MaterialKind, CategoryParameter } from "@/lib/category-materials";
import styles from "./category-home.module.css";

// Keep heavy non-overview tabs and modals out of the default CategoryHome overview chunk.
const ProposalList = dynamic(() => import("@/features/categories/proposals/proposal-list").then(m => m.ProposalList));
const CategoryMatrix = dynamic(() => import("@/features/categories/preproject/category-matrix").then(m => m.CategoryMatrix));
const CompetitorSegments = dynamic(() => import("@/features/categories/preproject/competitor-segments").then(m => m.CompetitorSegments));
const StandardMatch = dynamic(() => import("@/features/categories/preproject/standard-match").then(m => m.StandardMatch));
const MarketImportSheet = dynamic(() => import("@/features/categories/preproject/market-import-sheet").then(m => m.MarketImportSheet));
const CategoryMaterialEditor = dynamic(() => import("./category-material-editor").then(m => m.CategoryMaterialEditor));

type Api = typeof browserApi;
type Product = { id: string; name: string; purpose: string };
type KnowledgeItem = { id?: string; lineage_id?: string; version?: number; kind: string; content: Record<string, unknown>; origin: string; status: string; regions?: string[]; source_refs?: import("@/lib/category-materials").MaterialRef[]; direct_source_refs?: import("@/lib/category-materials").MaterialRef[]; source_changes?: unknown[] };
type ParameterItem = CategoryParameter;
type Page<T> = { items: T[]; next_cursor?: string | null };
type CategoryHomeExtras = {
  metadata?: CategoryMetadataReading | null;
  members?: CategoryMembersReading | null;
  xiaopai_access?: XiaopaiAccess | null;
  scope_notes?: ScopeNotesView | null;
};
type CategoryHomeSnapshot = CategoryHomeExtras & {
  version: "category-home/v1";
  category_id: string;
  products: Product[];
  knowledge: Page<KnowledgeItem>;
  parameters: Page<ParameterItem>;
};
function isCategoryHomeSnapshot(value: unknown, categoryId: string): value is CategoryHomeSnapshot {
  if (!record(value) || value.version !== "category-home/v1" || value.category_id !== categoryId) return false;
  return Array.isArray(value.products) && record(value.knowledge) && Array.isArray(value.knowledge.items) && record(value.parameters) && Array.isArray(value.parameters.items);
}
type ReadErrors = Partial<Record<"products" | "knowledge" | "parameters", string>>;
type ScopedRead<T> = { categoryId: string; api: Api; readVersion: number; value: T };
const views = [{ id: "overview", label: "概览" }, { id: "products", label: "型号" }, { id: "competitor", label: "竞品库" }, { id: "voice", label: "用户声音" }, { id: "regulation", label: "法规认证" }, { id: "parameters", label: "规格字典" }, { id: "matrix", label: "品类矩阵" }] as const;
type View = typeof views[number]["id"];
const originLabels: Record<string, string> = { human: "人工", ai_draft: "AI 草稿", imported: "导入" };
const natureLabels: Record<string, string> = { measured: "实测", claimed: "宣传", inferred: "推断", unknown: "未知" };
const typeLabels: Record<string, string> = { number: "数值", range: "范围", text: "文本", boolean: "是 / 否", enum: "枚举" };
const stateLabels: Record<string, string> = { unknown: "未知", confirmed: "已确认", ai_draft: "AI 草稿", pending: "待确认", needs_review: "待核对", not_assessed: "未评估", active: "当前记录", withdrawn: "已撤回" };
function record(value: unknown): value is Record<string, unknown> { return typeof value === "object" && value !== null && !Array.isArray(value); }
function rows(value: unknown): Record<string, unknown>[] { return Array.isArray(value) ? value.filter(record) : []; }
function text(value: unknown, fallback = "未登记"): string { return typeof value === "string" && value.trim() ? value : typeof value === "number" ? String(value) : typeof value === "boolean" ? value ? "是" : "否" : fallback; }
function state(value: unknown) { const valueText = text(value, "未知"); return stateLabels[valueText] ?? valueText; }
function sourceLabel(item: KnowledgeItem) {
  const nested = [...rows(item.content.metrics), ...rows(item.content.features), ...rows(item.content.prices)].some(observation => record(observation.source_ref)) || rows(item.content.representative_refs).length > 0;
  return item.source_changes?.length ? "来源需重核" : item.source_refs?.length || nested ? "已登记来源" : "来源未登记";
}

function Prop({ label, link, children }: { label: string; link?: React.ReactNode; children: React.ReactNode }) {
  return <div className={styles.prop}><div className={styles.propHead}><span>{label}</span>{link}</div><div className={styles.propValue}>{children}</div></div>;
}

async function readPages<T>(api: Api, root: string, active: () => boolean, initial?: Page<T>): Promise<T[]> {
  const result: T[] = initial ? [...initial.items] : [], seen = new Set<string>();
  let cursor: string | null = initial ? initial.next_cursor ?? null : null;
  if (initial && !cursor) return result;
  if (cursor) seen.add(cursor);
  do {
    const page: Page<T> = await api(`${root}${root.includes("?") ? "&" : "?"}page_size=200${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
    if (!active()) return [];
    result.push(...page.items);
    cursor = page.next_cursor ?? null;
    if (cursor && seen.has(cursor)) throw new Error("资料分页位置未推进，请刷新重试。");
    if (cursor) seen.add(cursor);
  } while (cursor);
  return result;
}

function CompetitorSpecs({ item, parameters }: { item: KnowledgeItem; parameters: ParameterItem[] | null }) {
  const observations = [...rows(item.content.metrics), ...rows(item.content.features)];
  if (!observations.length) return <span className={styles.muted}>规格未知</span>;
  return <div className={styles.observations}>{observations.map((observation, index) => {
    const parameter = parameters?.find(candidate => candidate.parameter_id === observation.parameter_id && candidate.version === observation.parameter_version);
    const value = observation.value !== null && observation.value !== undefined ? text(observation.value, "未知") : observation.text !== null && observation.text !== undefined ? text(observation.text, "未知") : observation.lower !== null && observation.lower !== undefined || observation.upper !== null && observation.upper !== undefined ? `${text(observation.lower, "不限")} ～ ${text(observation.upper, "不限")}` : "未知";
    return <div key={index}><span>{parameter?.name ?? "未映射参数"} · v{text(observation.parameter_version, "未知")}：<b>{value}</b>{observation.unit ? ` ${text(observation.unit)}` : ""}</span><span className={styles.badge} data-nature={text(observation.nature, "unknown")}>{natureLabels[text(observation.nature)] ?? "未知"}</span><small>工况：{text(observation.condition_note, "未知")}</small></div>;
  })}</div>;
}

export function CategoryHome({ categoryId, categoryName, categoryPurpose = "", categoryOwner, api, onOpenWorkbench, onOpenPai, onPaiContext, onBack, readOnly = false, useCompositeHome = api === browserApi }: {
  onBack?: () => void;
  /** A member without product management reads the materials; every edit, import, draft and model link is hidden (P260). */
  readOnly?: boolean;
  categoryId: string; categoryName: string; categoryPurpose?: string; categoryOwner?: string | null; api: Api;
  onOpenWorkbench: (bench: "products" | "knowledge", productId?: string) => void;
  onOpenPai: (context?: MaterialContext) => void; onPaiContext?: (context: MaterialContext | undefined) => void;
  useCompositeHome?: boolean;
}) {
  const [storedProducts, setProducts] = useState<ScopedRead<Product[]> | null>(null);
  const [storedKnowledge, setKnowledge] = useState<ScopedRead<KnowledgeItem[]> | null>(null);
  const [storedParameters, setParameters] = useState<ScopedRead<ParameterItem[]> | null>(null);
  const [storedErrors, setErrors] = useState<ScopedRead<ReadErrors> | null>(null);
  const [storedHomeExtras, setHomeExtras] = useState<ScopedRead<CategoryHomeExtras | null> | null>(null);
  const [editing, setEditing] = useState<{ categoryId: string; api: Api; entryId: string } | null>(null);
  const [reload, setReload] = useState(0);
  const [inspection, setInspection] = useState<{ categoryId: string; api: Api; id: string } | null>(null);
  const [withdrawn, setWithdrawn] = useState(false);
  const [material, setMaterial] = useState<{ categoryId: string; api: Api; kind: MaterialKind; item: KnowledgeItem | ParameterItem | null } | null>(null);
  const inScope = (read: ScopedRead<unknown> | null) => read?.categoryId === categoryId && read.api === api && read.readVersion === reload;
  const products = inScope(storedProducts) ? storedProducts!.value : null, knowledge = inScope(storedKnowledge) ? storedKnowledge!.value : null, parameters = inScope(storedParameters) ? storedParameters!.value : null, errors: ReadErrors = inScope(storedErrors) ? storedErrors!.value : {};
  const homeExtrasSettled = !useCompositeHome || inScope(storedHomeExtras);
  const homeExtras = inScope(storedHomeExtras) ? storedHomeExtras!.value : null;
  const deferChildFetch = !homeExtrasSettled;
  const editedEntryId = editing?.categoryId === categoryId && editing.api === api ? editing.entryId : null;
  const [view, setView] = useState<View>("overview");
  const [query, setQuery] = useState("");
  const [finding, setFinding] = useState(false);
  const [importing, setImporting] = useState<{ categoryId: string; api: Api; mode: MarketImportMode } | null>(null);
  const [xiaopaiAccess, setXiaopaiAccess] = useState<XiaopaiAccess | null>(null);
  const [accessVersion, setAccessVersion] = useState(0);
  const [grantingPai, setGrantingPai] = useState(false);
  const [grantError, setGrantError] = useState("");
  const importOpen = importing?.categoryId === categoryId && importing.api === api ? importing.mode : null;
  const panelId = useId();
  useEffect(() => {
    const saved = (event: Event) => { if ((event as CustomEvent).detail?.categoryId === categoryId) { clearBrowserReadCache(); setReload(value => value + 1); } };
    window.addEventListener("pdos:category-material-saved", saved);
    return () => window.removeEventListener("pdos:category-material-saved", saved);
  }, [categoryId]);

  useEffect(() => {
    let active = true;
    const failures: ReadErrors = {};
    const knowledgeRoot = `v1/categories/${categoryId}/knowledge${withdrawn ? "?status=withdrawn" : ""}`;
    const parametersRoot = `v1/categories/${categoryId}/parameters`;
    void (async () => {
      // Try the single-request composite snapshot first (collapses 7 parallel GETs into 1 RTT).
      let snapshot: CategoryHomeSnapshot | null = null;
      if (useCompositeHome) {
        try {
          const raw = await api<unknown>(`v1/categories/${categoryId}/home${withdrawn ? "?status=withdrawn" : ""}`);
          if (isCategoryHomeSnapshot(raw, categoryId)) snapshot = raw;
        } catch {
          // Older servers or partial errors fall back cleanly to the individual endpoints.
        }
      }
      if (!active) return;
      if (snapshot) {
        setHomeExtras({
          categoryId, api, readVersion: reload,
          value: { metadata: snapshot.metadata ?? null, members: snapshot.members ?? null, xiaopai_access: snapshot.xiaopai_access ?? null, scope_notes: snapshot.scope_notes ?? null },
        });
        setProducts({ categoryId, api, readVersion: reload, value: snapshot.products });
        if (!snapshot.knowledge.next_cursor) {
          setKnowledge({ categoryId, api, readVersion: reload, value: snapshot.knowledge.items });
        }
        if (!snapshot.parameters.next_cursor) {
          setParameters({ categoryId, api, readVersion: reload, value: snapshot.parameters.items });
        }
        const extraPages: Promise<unknown>[] = [];
        if (snapshot.knowledge.next_cursor) {
          extraPages.push(
            readPages<KnowledgeItem>(api, knowledgeRoot, () => active, snapshot.knowledge)
              .then(value => { if (active) setKnowledge({ categoryId, api, readVersion: reload, value }); })
              .catch(failure => { failures.knowledge = (failure as Error).message; }),
          );
        }
        if (snapshot.parameters.next_cursor) {
          extraPages.push(
            readPages<ParameterItem>(api, parametersRoot, () => active, snapshot.parameters)
              .then(value => { if (active) setParameters({ categoryId, api, readVersion: reload, value }); })
              .catch(failure => { failures.parameters = (failure as Error).message; }),
          );
        }
        if (extraPages.length) await Promise.all(extraPages);
        if (active) setErrors({ categoryId, api, readVersion: reload, value: failures });
        return;
      }
      setHomeExtras({ categoryId, api, readVersion: reload, value: null });
      await Promise.all([
        api<Product[]>(`v1/categories/${categoryId}/products`).then(value => { if (active) setProducts({ categoryId, api, readVersion: reload, value }); }).catch(failure => { failures.products = (failure as Error).message; }),
        readPages<KnowledgeItem>(api, knowledgeRoot, () => active).then(value => { if (active) setKnowledge({ categoryId, api, readVersion: reload, value }); }).catch(failure => { failures.knowledge = (failure as Error).message; }),
        readPages<ParameterItem>(api, parametersRoot, () => active).then(value => { if (active) setParameters({ categoryId, api, readVersion: reload, value }); }).catch(failure => { failures.parameters = (failure as Error).message; }),
      ]);
      if (active) setErrors({ categoryId, api, readVersion: reload, value: failures });
    })();
    return () => { active = false; };
  }, [api, categoryId, reload, withdrawn, useCompositeHome]);

  function refresh() { clearBrowserReadCache(); setProducts(null); setKnowledge(null); setParameters(null); setErrors(null); setHomeExtras(null); setReload(value => value + 1); }
  const activeView = views.find(item => item.id === view)!;
  const relevant = knowledge?.filter(item => item.kind === view && JSON.stringify(item.content).toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())) ?? [];
  const boundary = knowledge?.find(item => item.kind === "boundary" && item.status === "active");
  const viewError = view === "products" ? errors.products : view === "parameters" ? errors.parameters : view === "matrix" ? "" : errors.knowledge;
  const loading = view === "products" ? products === null : view === "parameters" ? parameters === null : view === "matrix" ? false : knowledge === null;

  async function openPaiWithAccess(context: MaterialContext) {
    setGrantError("");
    if (xiaopaiAccess && !xiaopaiAccess.granted) {
      if (xiaopaiAccess.can_manage && xiaopaiAccess.xiaopai_id) {
        if (grantingPai) return;
        setGrantingPai(true);
        try {
          await api(`v1/categories/${categoryId}/members`, {
            principal_id: xiaopaiAccess.xiaopai_id,
            expected_revision: xiaopaiAccess.category_revision,
            idempotency_key: crypto.randomUUID(),
            decision: "批准",
            can_write: true,
          });
          setXiaopaiAccess(prev => prev ? { ...prev, granted: true, can_write: true, category_revision: prev.category_revision + 1 } : prev);
          setAccessVersion(value => value + 1);
        } catch (failure) {
          setGrantError(failure instanceof Error ? failure.message : "自动授权小Pai 失败，请稍后重试。");
          setGrantingPai(false);
          return;
        }
        setGrantingPai(false);
      } else {
        setGrantError("当前品类尚未授权小Pai，请联系品类负责人一键授权后再使用。");
        return;
      }
    }
    onOpenPai(context);
  }
  const materialKind: MaterialKind | null = view === "parameters" ? "parameter" : view === "competitor" || view === "voice" ? view : null;
  const openPai = () => void openPaiWithAccess(materialKind ? { kind: materialKind, title: activeView.label, request: { id: crypto.randomUUID(), prompt: `请帮我整理${categoryName}的${activeView.label}，先核对已有资料和来源，再起草可编辑的资料；不确定的信息保留待补充。` } } : { kind: "category", title: categoryName, id: categoryId, draft: { name: categoryName, purpose: categoryPurpose }, request: { id: crypto.randomUUID(), prompt: `请读取${categoryName}现有的竞品、用户声音和规格字典，帮我完善品类资料。` } });
  if (material?.categoryId === categoryId && material.api === api) return <div className={styles.page}><div className={styles.title}><p>{categoryName} / {material.kind === "parameter" ? "规格字典" : material.kind === "competitor" ? "竞品库" : "用户声音"}</p></div><CategoryMaterialEditor categoryId={categoryId} kind={material.kind} item={material.item} parameters={parameters ?? []} api={api} onClose={() => { setMaterial(null); onPaiContext?.(undefined); refresh(); }} onSaved={refresh} onOpenPai={onOpenPai} onContextChange={onPaiContext}/></div>;
  const prepareProposal = () => void openPaiWithAccess({ kind: "proposal", title: `${categoryName} · 新立项书`, draft: { category_name: categoryName, purpose: categoryPurpose, material_counts: { competitors: knowledge?.filter(item => item.kind === "competitor").length, voices: knowledge?.filter(item => item.kind === "voice").length, parameters: parameters?.length } }, request: { id: crypto.randomUUID(), prompt: "请先读取当前品类的竞品、用户声音和规格字典，结合主要场景起草一份私有立项书。缺失信息先问我，提供可编辑候选，确认后保存。" } });
  // PM4: the hand-written form sits beside the 小Pai entry; this opens the proposal page's own 新建立项书 dialog.
  const createProposal = () => {
    window.history.pushState(null, "", `?${new URLSearchParams({ area: "category", category: categoryId, focus: "proposals", create: "proposal" })}`);
    window.dispatchEvent(new PopStateEvent("popstate"));
  };
  const sourceSegments = (kind: string) => {
    const items = knowledge?.filter(item => item.kind === kind) ?? [];
    const count = (label: string) => items.filter(item => sourceLabel(item) === label).length;
    return [{ label: "已登记来源", value: count("已登记来源"), tone: "success" as VizTone }, { label: "来源需重核", value: count("来源需重核"), tone: "warning" as VizTone }, { label: "来源未登记", value: count("来源未登记"), tone: "neutral" as VizTone }];
  };
  const tiles = ([["competitor", "竞品库", "条有来源"], ["voice", "用户声音", "条有来源"], ["regulation", "法规认证", "条有来源"]] as const).map(([id, label, unit]) => {
    const segments = knowledge ? sourceSegments(id) : [], total = segments.reduce((sum, item) => sum + item.value, 0);
    return { id, label, segments, quiet: !knowledge || !!errors.knowledge, value: errors.knowledge ? "暂不可读" : knowledge ? String(total) : "…", note: errors.knowledge ? "可在对应页重新读取" : !knowledge ? "正在读取" : total ? `${segments[0].value} ${unit}${segments[1].value ? ` · ${segments[1].value} 条需重核` : ""}` : "还没有记录" } as { id: View; label: string; segments: { label: string; value: number; tone: VizTone }[]; quiet: boolean; value: string; note: string };
  });
  const coverage = competitorCoverage(knowledge ?? []);
  const withCondition = parameters?.filter(item => item.standard_condition).length ?? 0;
  tiles.splice(2, 0, { id: "parameters", label: "规格字典", quiet: !parameters || !!errors.parameters, value: errors.parameters ? "暂不可读" : parameters ? String(parameters.length) : "…", segments: parameters ? [{ label: "写明标准工况", value: withCondition, tone: "success" }, { label: "工况未登记", value: parameters.length - withCondition, tone: "neutral" }] : [], note: errors.parameters ? "可在对应页重新读取" : !parameters ? "正在读取" : parameters.length ? `${withCondition} 项写明标准工况` : "还没有参数" });
  return <div className={styles.page}>
    {onBack && <button type="button" className={styles.back} onClick={onBack}><ArrowLeft size={13} aria-hidden="true"/>全部品类</button>}
    <header className={styles.categoryHead}>
      <div className={styles.title}><div className={styles.titleLine}><h1>{categoryName}</h1>{!readOnly && <CategoryMetadataEditor key={`${categoryId}:${reload}`} categoryId={categoryId} api={api} iconOnly initialData={homeExtras?.metadata} deferFetch={deferChildFetch}/>}</div><p>{categoryPurpose || (boundary ? text(boundary.content.definition) : errors.knowledge ? "品类资料暂不可读" : knowledge === null ? "正在读取品类资料…" : "主要场景尚未填写")}</p>{readOnly && <p className={styles.quiet} role="note">你是本品类成员，可以查看这里的品类资料和型号；修改资料、起草立项书请联系品类负责人。</p>}</div>
      <div className={styles.actions}><Button variant="ghost" size="sm" onClick={() => setFinding(true)}>查看立项书</Button>{!readOnly && <><Button variant="outline" size="sm" onClick={createProposal}>手动新建立项书</Button><Button size="sm" onClick={prepareProposal} title="打开小Pai，带上本品类资料起草；发送前你可以改提示"><Sparkle aria-hidden="true"/>让小Pai 起草立项书</Button></>}</div>
    </header>
    <div className={styles.tabs} role="group" aria-label="品类资料视图">{views.map(item => <button type="button" key={item.id} aria-pressed={view === item.id} aria-controls={panelId} onClick={() => { setView(item.id); setQuery(""); }}>{item.label}</button>)}<button type="button" className={styles.refresh} onClick={refresh} aria-label="刷新品类资料" title="刷新品类资料"><ArrowClockwise size={14} aria-hidden="true"/></button></div>
    {view === "overview" ? <div className={styles.columns}>
      <div className={styles.main}>
        <section aria-label="品类资料">
          <header className={styles.blockHead}><h2>品类资料</h2>{readOnly ? <span className={styles.quiet}>只读</span> : <><button type="button" className={styles.blockLink} onClick={() => setImporting({ categoryId, api, mode: "competitor" })}><FileArrowUp size={12} aria-hidden="true"/>导入表格</button><button type="button" className={styles.blockLink} onClick={openPai}><Sparkle size={12} aria-hidden="true"/>问小Pai 完善资料</button></>}</header>
          <div className={styles.tiles}>{tiles.map(tile => <button type="button" key={tile.id} className={styles.tile} onClick={() => { setView(tile.id); setQuery(""); }}>
            <span className={styles.tileLabel}><strong>{tile.label}</strong><ArrowUpRight size={12} aria-hidden="true"/></span>
            <b className={styles.tileValue} data-quiet={tile.quiet || undefined}>{tile.value}</b>
            <span className={styles.meter} role="img" aria-label={`${tile.label}：${tile.segments.map(item => `${item.label} ${item.value}`).join("，") || "没有记录"}`}>{tile.segments.filter(item => item.value > 0).map(item => <i key={item.label} data-tone={item.tone} style={{ flexGrow: item.value }}/>)}</span>
            <small>{tile.note}</small>
          </button>)}</div>
        </section>
        <section aria-label="型号">
          <header className={styles.blockHead}><h2>型号</h2>{products && <span className={styles.count}>{products.length}</span>}{products && products.length > 5 && <button type="button" className={styles.blockLink} onClick={() => { setView("products"); setQuery(""); }}>查看全部<ArrowRight size={11} aria-hidden="true"/></button>}</header>
          {errors.products ? <p role="alert" className={styles.quiet}>型号暂不可读：{errors.products}</p> : products === null ? <p role="status" className={styles.quiet}>正在读取型号…</p> : products.length ? <ul className="workspace-rows" aria-label="型号">{products.slice(0, 5).map(item => <li key={item.id}><button type="button" className="workspace-row" disabled={readOnly} onClick={() => onOpenWorkbench("products", item.id)}>
            <span className="workspace-row-lead"><Cube size={15} aria-hidden="true"/></span>
            <span className="workspace-row-main"><span className="workspace-row-title">{item.name}</span><span className="workspace-row-sub">{item.purpose}</span></span>
            <span className="workspace-row-meta"><ArrowRight size={13} aria-hidden="true"/></span>
          </button></li>)}</ul> : <p className={styles.quiet}>还没有型号。</p>}
        </section>
        <div className={styles.overviewMemo}><ScopeNotesSection key={`${categoryId}:${reload}`} categoryId={categoryId} anchor={{ kind: "category", id: categoryId }} initialView={homeExtras?.scope_notes} deferFetch={deferChildFetch}/></div>
      </div>
      <aside className={styles.side} aria-label="品类属性">
        <Prop label="负责人">{categoryOwner ? <Person name={categoryOwner}/> : <span className={styles.muted}>待确认</span>}</Prop>
        <Prop label="成员"><CategoryMembersRow key={`members:${categoryId}:${reload}`} categoryId={categoryId} api={api} initialData={homeExtras?.members} deferFetch={deferChildFetch}/></Prop>
        {!readOnly && <Prop label="小Pai"><XiaopaiAccessRow key={`${categoryId}:${reload}:${accessVersion}`} categoryId={categoryId} api={api} onChange={setXiaopaiAccess} initialData={homeExtras?.xiaopai_access} deferFetch={deferChildFetch}/></Prop>}
        {grantError && <p role="alert" className="text-xs text-destructive">{grantError}</p>}
        <p className={styles.sideNote}>客户原件仅留在各自立项书里。</p>
      </aside>
    </div> : <>
    <div className={styles.listToolbar}><span>{viewError || loading ? activeView.label : view === "parameters" ? `${parameters?.length ?? 0} 个参数` : view === "products" ? `${products?.length ?? 0} 个型号` : `${relevant.length} 条记录`}</span>{(view === "competitor" || view === "voice") && <label className={styles.withdrawnToggle}><input type="checkbox" aria-label="显示已撤回" checked={withdrawn} onChange={event => { setWithdrawn(event.target.checked); refresh(); }}/>显示已撤回</label>}<span className={styles.toolbarSpacer}/>{!readOnly && (view === "competitor" || view === "voice") && <Button variant="outline" size="xs" onClick={() => setImporting({ categoryId, api, mode: view })}><FileArrowUp aria-hidden="true"/>导入 CSV/XLSX</Button>}{!readOnly && <Button variant="ghost" size="xs" onClick={openPai}><Sparkle/>小Pai新增</Button>}<label className={styles.search}><MagnifyingGlass size={14} aria-hidden="true"/><input type="search" aria-label={`搜索${activeView.label}`} placeholder="搜索资料" value={query} onChange={event => setQuery(event.target.value)}/></label>{materialKind && !readOnly && <Button size="xs" variant="outline" onClick={() => setMaterial({ categoryId, api, kind: materialKind, item: null })}><Plus/>新增{materialKind === "parameter" ? "参数" : materialKind === "competitor" ? "竞品" : "声音"}</Button>}</div>
    {!viewError && !loading && relevant.length > 0 && !withdrawn && (view === "competitor" ? <CompetitorCharts items={relevant} parameters={parameters} categoryId={categoryId} products={products} api={api}/> : view === "voice" ? <VoiceCharts items={relevant}/> : view === "regulation" ? <RegulationCharts items={relevant}/> : null)}
    <section className={styles.panel} id={panelId} aria-label={activeView.label}>
      <div className={styles.panelHead}><h2>{activeView.label}</h2><span>{view === "matrix" ? "只读分布" : viewError || loading ? "" : view === "products" ? `${products?.length ?? 0} 个型号` : view === "parameters" ? `${parameters?.length ?? 0} 项参数` : `${relevant.length} 条当前记录`}</span></div>
      {viewError ? <div className={styles.empty} role="alert"><p>{activeView.label}暂不可读：{viewError}</p><Button variant="outline" size="sm" onClick={refresh}>重新读取</Button></div> : loading ? <p className={styles.empty} role="status">正在读取{activeView.label}…</p> : view === "matrix" ? <CategoryMatrix key={`${categoryId}:${reload}`} categoryId={categoryId} api={api} onOpenProduct={readOnly ? undefined : id => onOpenWorkbench("products", id)}/> : view === "products" ? products?.length ? <ul className="workspace-rows" aria-label="型号列表">{products.filter(item => `${item.name} ${item.purpose}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())).map(item => <li key={item.id}><button type="button" className="workspace-row" disabled={readOnly} aria-label={readOnly ? item.name : `打开型号 ${item.name}`} onClick={() => onOpenWorkbench("products", item.id)}>
        <span className="workspace-row-lead"><Cube size={15} aria-hidden="true"/></span>
        <span className="workspace-row-main"><span className="workspace-row-title">{item.name}</span><span className="workspace-row-sub">{item.purpose}</span></span>
        <span className="workspace-row-meta"><ArrowRight size={14} aria-hidden="true"/></span>
      </button></li>)}</ul> : <p className={styles.empty}>还没有型号。</p> : view === "parameters" ? parameters?.length ? <ul className="workspace-rows" aria-label="规格参数">{parameters.filter(item => `${item.name} ${item.key}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())).map(item => <li key={`${item.parameter_id}:${item.version}`} className="workspace-row" data-static="">
        <span className="workspace-row-main"><span className="workspace-row-title" title={`版本 v${item.version}`}>{item.name}</span><span className="workspace-row-sub">{item.standard_condition ? `标准工况：${item.standard_condition}` : "标准工况未登记"}</span></span>
        <span className="workspace-row-meta">{knowledge && <span className={styles.coverage} title="有这个参数数据的竞品数">竞品 {coverage.get(item.parameter_id) ?? 0}</span>}<span className="workspace-chip">{typeLabels[item.value_type] ?? item.value_type}</span><span className={`${styles.unit} ${styles.mono}`}>{item.unit ?? "无单位"}</span>{!readOnly && <Button size="xs" variant="ghost" onClick={() => setMaterial({ categoryId, api, kind: "parameter", item })}>编辑</Button>}</span>
      </li>)}</ul> : <p className={styles.empty}>还没有规格参数，可点上方新增或让小Pai 起草。</p> : relevant.length === 0 ? <p className={styles.empty}>还没有{activeView.label}记录，可点上方新增或让小Pai 起草。</p> : view === "competitor" ? <div className={styles.scroll}><table className={`${styles.table} ${styles.competitors}`}><thead><tr><th>竞品</th><th>品牌 / 场景</th><th>数据类型</th><th>报价</th><th>来源</th><th><span className="sr-only">操作</span></th></tr></thead><tbody>{relevant.map((item, index) => {
        const id = item.id ?? String(index), opened = inspection?.categoryId === categoryId && inspection.api === api && inspection.id === id;
        const prices = rows(item.content.prices), kinds = [...new Set([...rows(item.content.metrics), ...rows(item.content.features)].map(row => natureLabels[text(row.nature)] ?? "未知"))];
        return <Fragment key={id}><tr><td><button type="button" className={styles.recordTitle} aria-expanded={opened} aria-controls={`${panelId}-${index}-details`} onClick={() => setInspection(opened ? null : { categoryId, api, id })}>{text(item.content.model, text(item.content.brand))}<ArrowUpRight size={12}/></button></td><td>{text(item.content.brand)}{item.content.scenario ? ` · ${text(item.content.scenario)}` : ""}</td><td>{kinds.join(" / ") || "未知"}</td><td className={styles.mono}>{prices.length ? `${text(prices[0].amount, "价格未知")} ${text(prices[0].currency, "币种未知")}${prices.length > 1 ? ` 等 ${prices.length} 条` : ""}` : "价格未知"}</td><td><span className={styles.sourceStatus} data-warning={Boolean(item.source_changes?.length)}>{sourceLabel(item)}</span></td><td className={styles.actionCell}>{!readOnly && <Button size="xs" variant="ghost" disabled={!item.content || !!item.source_changes?.length} onClick={() => setMaterial({ categoryId, api, kind: "competitor", item })}>{withdrawn ? "查看与恢复" : "编辑"}</Button>}</td></tr>
        <tr hidden={!opened} id={`${panelId}-${index}-details`}><td colSpan={6}><div className={styles.competitorDetail}><section><h3>报价与口径</h3>{prices.length ? prices.map((price, priceIndex) => <div className={styles.price} key={priceIndex}><span className={styles.mono}>{text(price.amount, "价格未知")} {text(price.currency, "币种未知")}</span><small>{text(price.observed_on, "采集日期未知")} · {price.price_type === "retail" ? "零售" : price.price_type === "promo" ? "促销" : "价格类型未知"}</small><small>含税：{text(price.includes_tax, "未知")} · 含运：{text(price.includes_shipping, "未知")}</small>{typeof price.channel === "string" && price.channel && <small>渠道：{text(price.channel)}</small>}</div>) : <span className={styles.muted}>价格未知</span>}</section><section><h3>规格、性质与工况</h3><CompetitorSpecs item={item} parameters={parameters}/></section><section><h3>来源与记录</h3><span>{sourceLabel(item)}</span><small>{originLabels[item.origin] ?? item.origin} · 记录 v{item.version ?? "未知"}</small>{item.id && !withdrawn && !readOnly && <Button className={styles.segmentAction} type="button" size="xs" variant="outline" onClick={() => setEditing({ categoryId, api, entryId: item.id! })}>维护细分</Button>}</section></div></td></tr></Fragment>;
      })}</tbody></table></div> : view === "voice" ? <div>{relevant.map((item, index) => <article key={item.id ?? index} className={styles.voice}><p>{text(item.content.label)}</p><div className={styles.meta}><span>{text(item.content.source_platform, "平台未登记")}</span><span>{originLabels[item.origin] ?? item.origin}</span>{typeof item.content.sample_size === "number" && <span>样本 {item.content.sample_size}</span>}<span>{sourceLabel(item)}</span>{!readOnly && <Button size="xs" variant="ghost" disabled={!item.content || !!item.source_changes?.length} onClick={() => setMaterial({ categoryId, api, kind: "voice", item })}>{withdrawn ? "查看与恢复" : "编辑"}</Button>}</div></article>)}</div> : <div className={styles.scroll}><table className={styles.table}><thead><tr><th>法规 / 认证</th><th>地区与适用范围</th><th>来源状态</th><th>适用性 / 符合性</th></tr></thead><tbody>{relevant.map((item, index) => <tr key={item.id ?? index}><td>{text(item.content.instrument)}<small>{item.content.requirement_kind === "statutory" ? "法定义务" : item.content.requirement_kind === "customer_channel" ? "客户 / 渠道要求" : item.content.requirement_kind === "voluntary_reference" ? "自愿参考" : "要求性质未知"}</small></td><td>{text(item.content.region)}<small>{text(item.content.applicability, "适用范围未知")}</small></td><td>{state(item.content.source_state)}<small>{sourceLabel(item)}</small></td><td>适用性：{state(item.content.applicability_state)}<small>符合性：{state(item.content.compliance_state)}</small></td></tr>)}</tbody></table></div>}
      {view === "competitor" && editedEntryId && <CompetitorSegments key={`${categoryId}:${editedEntryId}`} categoryId={categoryId} entryId={editedEntryId} api={api} onSaved={refresh} onClose={() => setEditing(null)}/>}
      {!readOnly && (view === "products" || view === "parameters") && <div className={styles.panelFooter}><span></span><button type="button" onClick={() => onOpenWorkbench("products")}>打开品类工作台<ArrowRight size={13} aria-hidden="true"/></button></div>}
    </section>
    </>}
    {finding && <DetailSheet title="查找品类立项书" onClose={() => setFinding(false)}><h2>{categoryName} · 立项书</h2><p>仅显示当前身份可访问的立项书。</p><ProposalList categoryId={categoryId} api={api} compact/></DetailSheet>}
    {importOpen && <MarketImportSheet key={`${categoryId}:${importOpen}`} categoryId={categoryId} categoryName={categoryName} initialMode={importOpen} parameters={parameters ?? []} api={api} onClose={() => setImporting(null)} onImported={refresh}/>}
    {view === "products" && products && !readOnly && <details className={styles.standardMatch}><summary><Info size={15} aria-hidden="true"/><span>先核对现有型号</span><span>已有规格能否满足？展开核对标准品</span></summary><StandardMatch embedded key={categoryId} categoryId={categoryId} products={products} api={api} onOpenProduct={id => onOpenWorkbench("products", id)}/></details>}
  </div>;
}
