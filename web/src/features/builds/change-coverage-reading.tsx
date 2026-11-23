"use client";

import { GitBranch, WarningCircle } from "@phosphor-icons/react";
import { readChangeCoverage, type CoverageReadingInput } from "./lib/change-coverage-reading";

export function ChangeCoverageReading(props: CoverageReadingInput) {
  const reading = readChangeCoverage(props), snapshot = reading.snapshot;
  const count = (value: number | null) => value === null ? "待核对" : String(value);
  return <section aria-label="影响范围覆盖" className="min-w-0 space-y-3 rounded-lg border border-border p-4">
    <header>
      <h3 className="flex items-center gap-2 text-sm font-medium"><GitBranch aria-hidden className="shrink-0" />影响范围覆盖</h3>
      <p className="mt-1 break-words text-sm opacity-70">{count(reading.nodeCount)} 个对象 · {count(reading.edgeCount)} 条依赖 · {snapshot.current && !snapshot.expired ? "当前" : "历史或需重新确认"}{snapshot.synthetic ? " · 演练数据" : ""}</p>
    </header>
    {reading.needsReview && <div role="status" className="rounded-lg border border-amber-600/40 p-3 text-sm text-amber-800 dark:text-amber-300"><p className="flex items-center gap-2 font-medium"><WarningCircle aria-hidden className="shrink-0" />待核对</p><ul className="mt-1 list-inside list-disc space-y-1">{reading.issues.map(issue => <li key={issue}>{issue}</li>)}</ul></div>}
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">各影响范围的覆盖情况和未知数量</caption>
        <thead className="border-b border-border text-xs opacity-70"><tr><th scope="col" className="py-2 pr-3 font-medium">影响范围</th><th scope="col" className="px-2 py-2 font-medium">已列明</th><th scope="col" className="px-2 py-2 font-medium">有据不适用</th><th scope="col" className="px-2 py-2 font-medium">未知</th><th scope="col" className="px-2 py-2 font-medium">待核对</th><th scope="col" className="py-2 pl-2 font-medium">影响缺项</th></tr></thead>
        <tbody>{reading.facets.map(facet => <tr key={facet.facet} className="border-b border-border last:border-0"><th scope="row" className="py-2 pr-3 font-normal">{facet.label}</th><td className="px-2 py-2 tabular-nums">{count(facet.listed)}</td><td className="px-2 py-2 tabular-nums">{count(facet.notApplicable)}</td><td className="px-2 py-2 tabular-nums">{count(facet.unknown)}</td><td className="px-2 py-2 tabular-nums">{count(facet.needsReview)}</td><td className="py-2 pl-2 tabular-nums">{facet.impactUnknown === null ? "未核对" : facet.impactUnknown}</td></tr>)}</tbody>
      </table>
    </div>
    {reading.applicability.length > 0 && <details><summary className="cursor-pointer text-sm">适用依据（{reading.applicability.length}）</summary><ul className="mt-2 space-y-3 text-sm">{reading.applicability.map((value, index) => <li key={index} className="break-words"><p>{value.objectLabel} → {value.targets.join(" / ")} · {value.status === "not_applicable" ? "有据不适用" : value.status === "applicable" ? "适用" : "未知"}</p><p>{value.reason}</p><p className="mt-1 break-all text-xs opacity-70">依据：{value.source}</p></li>)}</ul></details>}
    {reading.impact.status === "not_assessed" ? <p className="text-sm opacity-70">未知 · 尚未做影响分析。</p> : reading.impact.status === "needs_review" ? <p className="text-sm opacity-70">未知 · 影响分析待确认。</p> : reading.impact.unknowns.length ? <details><summary className="cursor-pointer text-sm">未知影响（{reading.impact.unknowns.length}）</summary><ul className="mt-2 space-y-2 text-sm">{reading.impact.unknowns.map((unknown, index) => <li key={index} className="break-words"><span className="font-medium">{unknown.label}</span>{unknown.objectLabel ? ` · ${unknown.objectLabel}` : " · 整体"}：{unknown.reason}</li>)}</ul></details> : <p className="text-sm opacity-70">影响分析未发现缺项。</p>}
    <details><summary className="cursor-pointer text-xs opacity-70">版本与有效期</summary><dl className="mt-2 space-y-2 text-xs"><div><dt className="opacity-70">版本</dt><dd className="break-all font-mono">{snapshot.id ?? "待核对"} · v{snapshot.revision ?? "待核对"}</dd></div><div><dt className="opacity-70">生成时间</dt><dd className="break-words">{snapshot.capturedAt ?? "待核对"}</dd></div><div><dt className="opacity-70">有效至</dt><dd className="break-words">{snapshot.expiresAt ?? "待核对"}{snapshot.expired ? " · 已过期" : ""}</dd></div><div><dt className="opacity-70">校验值</dt><dd className="break-all font-mono">{snapshot.hash ?? "未提供"}</dd></div></dl></details>
  </section>;
}
