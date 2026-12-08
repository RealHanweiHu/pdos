"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { DefinitionSource } from "@/lib/product-view";
import { offerText, parseQuoteComparison, quoteCompareBody, quoteComparePath, type QuoteComparison } from "@/features/builds/lib/quote-compare";

type Api = <T>(path: string, body?: unknown) => Promise<T>;

/** D325: pick two or more uploaded quote tables and see them side by side, by item code. */
export function QuoteCompare({ api, productId, sources }: { api: Api; productId: string; sources: DefinitionSource[] }) {
  const [chosen, setChosen] = useState<string[]>([]), [result, setResult] = useState<QuoteComparison | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), lock = useRef(false);
  const toggle = (id: string) => { setChosen(old => old.includes(id) ? old.filter(value => value !== id) : [...old, id]); setResult(null); };
  async function run() {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    try {
      const body = quoteCompareBody(chosen.flatMap(id => sources.filter(source => source.id === id)));
      setResult(parseQuoteComparison(await api<unknown>(quoteComparePath(productId), body), body.quotes.map(quote => quote.label)));
    } catch (failure) { setError(failure instanceof Error ? failure.message : "报价暂时读不出。"); setResult(null); }
    finally { lock.current = false; setBusy(false); }
  }
  return <details className="panel">
    <summary className="cursor-pointer font-semibold">比较多份报价</summary>
    <p className="subtle mt-2">选两份以上已上传的报价表，按料号逐项对照单价、交期和缺项。只读原文，不换算币种与税，不替你选供应商。</p>
    <fieldset className="mt-3 space-y-1" disabled={busy}><legend className="sr-only">选择报价</legend>
      {sources.length ? sources.map(source => <label key={source.id} className="flex items-center gap-2"><input type="checkbox" checked={chosen.includes(source.id)} onChange={() => toggle(source.id)}/><span>{source.title}</span></label>) : <p className="subtle">还没有可读的原文。</p>}
    </fieldset>
    <Button className="mt-3" size="sm" variant="outline" disabled={busy || chosen.length < 2} onClick={() => void run()}>{busy ? "正在比较…" : `比较所选 ${chosen.length} 份`}</Button>
    {error && <p role="alert" className="mt-2 text-destructive">{error}</p>}
    {result && <div className="mt-3 space-y-2">
      <p className="subtle">{result.note}{result.missing_count ? ` 有 ${result.missing_count} 项不是每家都报了。` : ""}</p>
      {result.suppliers.some(item => item.issues.length) && <p className="subtle">{result.suppliers.filter(item => item.issues.length).map(item => `${item.label} 有 ${item.issues.length} 行读不出`).join("；")}。</p>}
      <div className="overflow-x-auto" role="region" aria-label="报价对照" tabIndex={0}><table className="w-full text-sm">
        <thead><tr><th className="text-left">料号</th><th className="text-left">名称</th>{result.labels.map(label => <th key={label} className="text-left">{label}</th>)}<th className="text-left">差异</th></tr></thead>
        <tbody>{result.items.map(item => <tr key={item.key}>
          <td>{item.key}</td><td>{item.name ?? ""}</td>
          {item.offers.map((offer, index) => <td key={result.labels[index]} title={offer?.source.quote} className={offer?.lowest ? "font-semibold" : offer ? undefined : "subtle"}>{offerText(offer)}</td>)}
          <td>{item.comparable && item.spread ? `价差 ${item.spread}${item.spread_ratio ? `（${(Number(item.spread_ratio) * 100).toFixed(1)}%）` : ""}` : item.not_comparable_reason ?? ""}{item.lead_time_spread_days ? `${item.comparable ? "；" : ""}交期差 ${item.lead_time_spread_days} 天` : ""}{item.missing.length ? `；${item.missing.join("、")} 未报` : ""}</td>
        </tr>)}</tbody>
      </table></div>
    </div>}
  </details>;
}
