"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowClockwise } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import type { Build } from "@/lib/build-preparation-view";
import { resourceInspectBody, resourceOperations, resourceReading, type ResourceInspectBody, type ResourceReading } from "@/features/builds/lib/build-resource-reading";
import { safeStartError, type BuildStartApi, type ScopeDraft } from "@/features/builds/lib/build-start-view";
import { originalLocation } from "@/lib/original-location";
import type { DefinitionReference, DefinitionSource } from "@/lib/product-view";
import { utcText, type ProjectApi } from "@/lib/project-plan-view";
import { FixtureAcceptance } from "@/features/d47/fixture-acceptance";

type Props = { productId: string; productRevision?: number; build: Build; scope: ScopeDraft; sources: DefinitionSource[]; api: BuildStartApi };
const kinds = { equipment: "设备", fixture: "夹具", person: "人员", line: "产线", tooling: "工装" };
function Originals({ refs, sources }: { refs: DefinitionReference[]; sources: DefinitionSource[] }) {
  return refs.map((ref, index) => {
    const source = sources.find(row => row.id === ref.artifact_id);
    return <blockquote key={index} className="border-l-2 border-primary pl-3 text-sm [overflow-wrap:anywhere]"><p className="font-medium">{source?.title ?? "资料（名称未知）"} · v{ref.expected_revision} · 第{ref.line}行{originalLocation(source, ref.line) && ` · ${originalLocation(source, ref.line)}`}</p><p className="mt-1 whitespace-pre-wrap">{ref.quote}</p></blockquote>;
  });
}

export function BuildResourceReading({ productId, productRevision, build, scope, sources, api }: Props) {
  const [operation, setOperation] = useState(""), [reading, setReading] = useState<ResourceReading | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const alive = useRef(true), locked = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  async function read() {
    if (locked.current) return;
    let body: ResourceInspectBody;
    try { body = resourceInspectBody(build, scope, operation); }
    catch (failure) { setReading(null); setError(failure instanceof Error ? failure.message : "请检查用途、工序和时间窗口。"); return; }
    locked.current = true; setBusy(true); setReading(null); setError("");
    try {
      const result = await api<unknown>(`v1/products/${productId}/builds/${build.id}/resources/inspect`, body);
      if (alive.current) setReading(resourceReading(result, productId, build, body));
    } catch (failure) { if (alive.current) setError(safeStartError(failure, true).message); }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  }
  return <section className="min-w-0 space-y-4 rounded-lg border border-border p-3 sm:p-4" aria-label="工序资源">
    <div><h3 className="font-semibold">工序资源</h3></div>
    <label>工序<select value={operation} disabled={busy} onChange={event => { setOperation(event.target.value); setReading(null); setError(""); }}><option value="">选择工序</option>{resourceOperations(build).map(row => <option key={row.key} value={row.key}>{row.name}</option>)}</select></label>
    <Button variant="outline" disabled={busy || !operation} onClick={() => void read()}><ArrowClockwise/>{busy ? "正在读取…" : "读取资源"}</Button>
    {error && <p role="alert" className="text-sm text-destructive [overflow-wrap:anywhere]">{error}</p>}
    {reading && <div className="min-w-0 space-y-4" role="status">
      <p className="text-sm">{reading.state === "known" ? `资源关系 ${reading.relations.length} 条` : reading.state === "historical" ? "历史资源声明，需重新确认" : "没有资源声明"} · 有效至 {reading.valid_until ? utcText(reading.valid_until) : "未知"}</p>
      {reading.nature === "synthetic" && <p className="rounded-lg border border-primary p-3 text-sm">演练数据，不代表真实资源。</p>}
      {reading.resources.map(row => <article key={row.resource.id} className="min-w-0 space-y-3 border-t border-border pt-3">
        <h4 className="font-medium [overflow-wrap:anywhere]">{kinds[row.resource.kind]} · {row.resource.id} · v{row.resource.revision}</h4>
        {row.resource.kind === "fixture" && productRevision !== undefined && operation && <FixtureAcceptance api={api as ProjectApi} product={{ id: productId, revision: productRevision }} build={{ id: build.id, project_id: build.project_id }} resource={{ id: row.resource.id, revision: row.resource.revision }} purpose={scope.purpose} operationId={operation}/>}
        {reading.relations.filter(relation => relation.resource.id === row.resource.id).map((relation, index) => <div key={index} className="space-y-3"><p className="text-sm">使用量：{relation.units}</p><Originals refs={relation.relation_originals} sources={sources}/><details><summary className="cursor-pointer text-sm">来源位置</summary><p className="mt-2 text-sm [overflow-wrap:anywhere]">记录 v{relation.relation_source.revision}<br/>{relation.relation_source.position}</p></details></div>)}
        <details><summary className="cursor-pointer text-sm">资源依据</summary><div className="mt-3 space-y-3"><Originals refs={row.originals} sources={sources}/></div></details>
      </article>)}
      <details><summary className="cursor-pointer text-sm">全部来源 · {reading.required_source_read_set.length} 份</summary><ul className="mt-3 space-y-2 text-sm">{reading.required_source_read_set.map(ref => <li key={ref.artifact_id} className="[overflow-wrap:anywhere]">{sources.find(source => source.id === ref.artifact_id)?.title ?? ref.artifact_id} · v{ref.expected_revision}</li>)}</ul></details>
    </div>}
  </section>;
}
