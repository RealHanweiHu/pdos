"use client";

import { useEffect, useState } from "react";
import { BarList, DotPlot, StackedBar, type DotPoint, type VizTone } from "@/components/ui/viz";
import type { CategoryParameter } from "@/lib/category-materials";
import { decimalText, isLatestDefinition, type DefinitionList, type DefinitionRevision } from "@/lib/product-view";
import c from "./material-charts.module.css";
import { PRICE_TYPE } from "@/lib/display-terms";

/**
 * Charts over the category's shared materials (竞品库 / 用户声音 / 法规认证).
 * Only recorded numbers are drawn: unknown or non-numeric observations are counted and named, never plotted as 0.
 * Units and currencies are never mixed on one axis; measured, claimed and inferred values keep distinct colours.
 */
type Item = { id?: string; kind: string; content: Record<string, unknown> };
type Series = { id: string; name: string; unit: string | null; points: DotPoint[]; skipped: number; competitors: number; legend: { label: string; tone: VizTone; mark?: "target" }[]; targetNotes?: string[] };
export type ModelTarget = { product: { id: string; name: string }; definition: DefinitionRevision | null };
type Reader = <T>(path: string) => Promise<T>;

const record = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);
const rows = (value: unknown) => Array.isArray(value) ? value.filter(record) : [];
const text = (value: unknown, fallback: string) => typeof value === "string" && value.trim() ? value.trim() : typeof value === "number" ? String(value) : fallback;
const numeric = (value: unknown) => typeof value === "number" && Number.isFinite(value) ? value : typeof value === "string" && /^[+-]?\d+(\.\d+)?$/.test(value.trim()) ? Number(value.trim()) : undefined;
const natures: Record<string, { label: string; tone: VizTone }> = { measured: { label: "实测", tone: "info" }, claimed: { label: "宣传", tone: "warning" }, inferred: { label: "推断", tone: "neutral" }, unknown: { label: "性质未知", tone: "neutral" } };
const priceTypes: Record<string, { label: string; tone: VizTone }> = { retail: { label: PRICE_TYPE.retail, tone: "primary" }, promo: { label: PRICE_TYPE.promo, tone: "warning" }, wholesale: { label: PRICE_TYPE.wholesale, tone: "info" }, target: { label: PRICE_TYPE.target, tone: "neutral" }, unknown: { label: PRICE_TYPE.unknown, tone: "neutral" } };
const competitorName = (item: Item) => text(item.content.model, text(item.content.brand, "未命名竞品"));
const legendOf = (used: Set<string>, table: Record<string, { label: string; tone: VizTone }>) => Object.entries(table).filter(([key]) => used.has(key)).map(([, entry]) => entry);

/** Competitors with at least one observation per parameter id — used by 规格字典 rows. */
export function competitorCoverage(items: Item[]) {
  const seen = new Map<string, Set<string>>();
  items.filter(item => item.kind === "competitor").forEach((item, index) => {
    for (const observation of [...rows(item.content.metrics), ...rows(item.content.features)]) {
      if (typeof observation.parameter_id !== "string") continue;
      const set = seen.get(observation.parameter_id) ?? new Set<string>();
      set.add(item.id ?? String(index)); seen.set(observation.parameter_id, set);
    }
  });
  return new Map([...seen].map(([id, set]) => [id, set.size]));
}

export function competitorSeries(items: Item[], parameters: CategoryParameter[] | null): Series[] {
  const series = new Map<string, Series & { owners: Set<string>; used: Set<string> }>();
  items.forEach((item, itemIndex) => {
    const owner = item.id ?? String(itemIndex), name = competitorName(item);
    [...rows(item.content.metrics), ...rows(item.content.features)].forEach((observation, index) => {
      if (typeof observation.parameter_id !== "string") return;
      const parameter = parameters?.find(entry => entry.parameter_id === observation.parameter_id);
      const unit = typeof observation.unit === "string" && observation.unit.trim() ? observation.unit.trim() : parameter?.unit ?? null;
      const id = `${observation.parameter_id}|${unit ?? ""}`;
      const entry = series.get(id) ?? { id, name: parameter?.name ?? "未映射参数", unit, points: [], skipped: 0, competitors: 0, legend: [], owners: new Set<string>(), used: new Set<string>() };
      const value = numeric(observation.value), lower = numeric(observation.lower), upper = numeric(observation.upper);
      if (value === undefined && lower === undefined && upper === undefined) entry.skipped++;
      else {
        const natureKey = typeof observation.nature === "string" && natures[observation.nature] ? observation.nature : "unknown", nature = natures[natureKey];
        entry.used.add(natureKey);
        const shown = value !== undefined ? String(value) : `${lower ?? "不限"}～${upper ?? "不限"}`;
        entry.points.push({ key: `${owner}:${index}`, label: name, value, lower: value === undefined ? lower : undefined, upper: value === undefined ? upper : undefined, tone: nature.tone, title: `${name} · ${shown}${unit ? ` ${unit}` : ""} · ${nature.label} · 工况：${text(observation.condition_note, "未知")}` });
        entry.owners.add(owner);
      }
      series.set(id, entry);
    });
  });
  return [...series.values()].map(({ owners, used, ...entry }) => ({ ...entry, competitors: owners.size, legend: legendOf(used, natures) })).filter(entry => entry.points.length || entry.skipped).sort((a, b) => b.competitors - a.competitors || a.name.localeCompare(b.name, "zh-CN"));
}

export function priceSeries(items: Item[]): Series[] {
  const series = new Map<string, Series & { owners: Set<string>; used: Set<string> }>();
  items.forEach((item, itemIndex) => {
    const owner = item.id ?? String(itemIndex), name = competitorName(item);
    rows(item.content.prices).forEach((price, index) => {
      const currency = text(price.currency, "币种未知"), id = `price|${currency}`;
      const entry = series.get(id) ?? { id, name: `价格 · ${currency}`, unit: currency, points: [], skipped: 0, competitors: 0, legend: [], owners: new Set<string>(), used: new Set<string>() };
      const typeKey = typeof price.price_type === "string" && priceTypes[price.price_type] ? price.price_type : "unknown", amount = numeric(price.amount), type = priceTypes[typeKey];
      if (amount === undefined || currency === "币种未知") entry.skipped++;
      else { entry.points.push({ key: `${owner}:p${index}`, label: name, value: amount, tone: type.tone, title: `${name} · ${amount} ${currency} · ${type.label} · 采集：${text(price.observed_on, "日期未知")}` }); entry.owners.add(owner); entry.used.add(typeKey); }
      series.set(id, entry);
    });
  });
  return [...series.values()].map(({ owners, used, ...entry }) => ({ ...entry, competitors: owners.size, legend: legendOf(used, priceTypes) }));
}

/**
 * Our 型号 targets from each model's latest base definition, placed on the matching parameter axis.
 * A target is drawn only when it is a known number in the same unit; otherwise the chart says why it is missing.
 */
export function withTargets(series: Series[], targets: ModelTarget[]): Series[] {
  return series.map(entry => {
    if (entry.id.startsWith("price|")) return entry;
    const [parameterId, unit] = entry.id.split("|"), points: DotPoint[] = [], notes: string[] = [];
    for (const { product, definition } of targets) {
      const spec = definition?.specs.find(item => item.parameter_id === parameterId);
      if (!definition || !spec) continue;
      const label = product.name, status = `v${definition.revision} ${definition.status === "published" ? "已发布" : "草稿"}`;
      if (spec.availability !== "known") { notes.push(`${product.name} 的目标${spec.availability === "conflicted" ? "来源有冲突" : spec.availability === "not_applicable" ? "不适用" : "仍未知"}`); continue; }
      if ((spec.unit?.trim() ?? "") !== unit) { notes.push(`${product.name} 的目标单位是 ${spec.unit ?? "未填写"}，与竞品不同，未画出`); continue; }
      const value = spec.value_type === "number" ? numeric(spec.value) : undefined, lower = numeric(spec.lower), upper = numeric(spec.upper);
      if (value === undefined && lower === undefined && upper === undefined) { notes.push(`${product.name} 的目标不是数值，未画出`); continue; }
      const shown = value !== undefined ? decimalText(spec.value) : `${spec.lower ? decimalText(spec.lower) : "不限"}～${spec.upper ? decimalText(spec.upper) : "不限"}`;
      points.push({ key: `target:${product.id}`, label, value, lower: value === undefined ? lower : undefined, upper: value === undefined ? upper : undefined, tone: "neutral", mark: "target", title: `我们的型号 ${label} · 目标 ${shown}${unit ? ` ${unit}` : ""} · 定义 ${status}` });
    }
    return points.length || notes.length ? { ...entry, points: [...entry.points, ...points], targetNotes: notes, legend: points.length ? [...entry.legend, { label: "我们的型号目标", tone: "neutral" as VizTone, mark: "target" as const }] : entry.legend } : entry;
  });
}

function useModelTargets(categoryId: string | undefined, products: { id: string; name: string }[] | null | undefined, api: Reader | undefined) {
  const key = products?.map(item => item.id).join(",") ?? "";
  const [state, setState] = useState<{ key: string; targets: ModelTarget[]; failed: number } | null>(null);
  useEffect(() => {
    if (!categoryId || !api || !products?.length) return;
    let live = true;
    void Promise.allSettled(products.map(product => api<DefinitionList>(`v1/categories/${categoryId}/products/${product.id}/definitions`).then(list => {
      const base = list.items.filter(item => item.variant_id === null);
      return { product, definition: base.find(item => isLatestDefinition(item, base)) ?? null };
    }))).then(results => { if (live) setState({ key, targets: results.flatMap(result => result.status === "fulfilled" ? [result.value] : []), failed: results.filter(result => result.status === "rejected").length }); });
    return () => { live = false; };
  // eslint-disable-next-line react-hooks/exhaustive-deps -- products are keyed by their ids.
  }, [categoryId, api, key]);
  return state?.key === key ? state : null;
}

export function CompetitorCharts({ items, parameters, categoryId, products, api }: { items: Item[]; parameters: CategoryParameter[] | null; categoryId?: string; products?: { id: string; name: string }[] | null; api?: Reader }) {
  const ours = useModelTargets(categoryId, products, api);
  const options = [...withTargets(competitorSeries(items, parameters), ours?.targets ?? []), ...priceSeries(items)];
  const [chosen, setChosen] = useState("");
  const selected = options.find(option => option.id === chosen) ?? options.find(option => option.points.length) ?? options[0];
  if (!options.length) return <section className={c.root} aria-label="参数分布"><header className={c.head}><h3>参数分布</h3></header><p className={c.note}>竞品还没有登记规格或价格，暂时画不出分布。</p></section>;
  return <section className={c.root} aria-label="参数分布">
    <header className={c.head}><h3>参数分布</h3><span>每行一款竞品，按数值排序；悬停看工况和来源性质</span></header>
    <div className={c.picker} role="group" aria-label="选择参数">{options.map(option => <button type="button" key={option.id} aria-pressed={option.id === selected?.id} onClick={() => setChosen(option.id)} title={`${option.competitors} 款竞品有可画数值`}>{option.name}{option.unit && !option.id.startsWith("price|") ? <span className={c.unit}>{option.unit}</span> : null}<small>{option.competitors}</small></button>)}</div>
    {selected && <>
      {selected.points.length ? <DotPlot points={selected.points} unit={selected.unit} label={`${selected.name}分布`}/> : <p className={c.note}>这个参数的竞品数据都不是数值或仍未知，暂不画图。</p>}
      <p className={c.legend}>{selected.legend.map(entry => <span key={entry.label}><i data-tone={entry.tone} data-mark={entry.mark} aria-hidden="true"/>{entry.label}</span>)}{selected.skipped > 0 && <span className={c.skipped}>另有 {selected.skipped} 条未知或非数值，未画出</span>}</p>
      {(!!selected.targetNotes?.length || !!ours?.failed) && <p className={c.targetNote}>{[...(selected.targetNotes ?? []), ...(ours?.failed ? [`${ours.failed} 个型号的定义暂时读不到，目标未画出`] : [])].join("；")}。</p>}
    </>}
  </section>;
}

export function VoiceCharts({ items }: { items: Item[] }) {
  const platforms = new Map<string, number>();
  let samples = 0, withoutSample = 0;
  for (const item of items) {
    const platform = text(item.content.source_platform, "平台未登记");
    platforms.set(platform, (platforms.get(platform) ?? 0) + 1);
    if (typeof item.content.sample_size === "number") samples += item.content.sample_size; else withoutSample++;
  }
  return <section className={c.root} aria-label="用户声音分布">
    <div className={c.split}>
      <div><header className={c.head}><h3>来源平台</h3></header><BarList label="来源平台" items={[...platforms].sort((a, b) => b[1] - a[1]).map(([label, value]) => ({ key: label, label, value, tone: label === "平台未登记" ? "neutral" : "primary" }))}/></div>
      <div className={c.figure}><span>样本合计</span><b>{samples ? samples.toLocaleString("zh-CN") : "—"}</b><small>{withoutSample ? `${withoutSample} 条未登记样本量，未计入` : `共 ${items.length} 条声音`}</small></div>
    </div>
  </section>;
}

const stateNames: Record<string, string> = { unknown: "未知", confirmed: "已确认", ai_draft: "AI 草稿", pending: "待确认", needs_review: "待核对", not_assessed: "未评估" };
const stateTones: Record<string, VizTone> = { confirmed: "success", pending: "warning", needs_review: "warning", ai_draft: "primary", not_assessed: "neutral", unknown: "neutral" };
export function RegulationCharts({ items }: { items: Item[] }) {
  const count = (key: string) => { const map = new Map<string, number>(); for (const item of items) { const value = text(item.content[key], "unknown"); map.set(value, (map.get(value) ?? 0) + 1); } return map; };
  const segments = (key: string) => [...count(key)].map(([state, value]) => ({ key: state, label: stateNames[state] ?? state, value, tone: stateTones[state] ?? "neutral" }));
  const regions = new Map<string, number>();
  for (const item of items) { const region = text(item.content.region, "地区未登记"); regions.set(region, (regions.get(region) ?? 0) + 1); }
  return <section className={c.root} aria-label="法规认证分布">
    <div className={c.split}>
      <div><header className={c.head}><h3>地区</h3></header><BarList label="地区" items={[...regions].sort((a, b) => b[1] - a[1]).map(([label, value]) => ({ key: label, label, value, tone: label === "地区未登记" ? "neutral" : "primary" }))}/></div>
      <div className={c.stacks}>
        <div><header className={c.head}><h3>适用性</h3></header><StackedBar label="适用性" segments={segments("applicability_state")}/></div>
        <div><header className={c.head}><h3>符合性</h3></header><StackedBar label="符合性" segments={segments("compliance_state")}/></div>
      </div>
    </div>
  </section>;
}
