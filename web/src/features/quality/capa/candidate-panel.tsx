"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowClockwise, ClipboardText, WarningCircle } from "@phosphor-icons/react";
import { Button } from "@/components/ui/button";
import { CandidateWorkflow } from "./candidate-workflow";
import { candidateErrorStatus, candidateReceipt, restoreCandidateLocal,
  type CandidateHost } from "./candidate-workflow-state";
import { candidateBusinessReview, candidatePanelScopeValid, candidateReadCancelled, candidateReadError,
  CandidatePanelScopeError, normalizeCandidatePanel, type CandidatePanelContext,
  type CandidatePanelData, type CandidateBusinessReview } from "./candidate-panel-contract";
import { record, type Read } from "./ui-contract";
import { audienceText } from "@/lib/display-terms";

export type CandidatePanelProps = {
  product: { id: string; revision: number }; principalId: string; issueId: string | null;
  api: <T>(path: string, body?: unknown) => Promise<T>;
  onSaved: () => Promise<void>;
  onPendingChange?: (locked: boolean) => void;
  onAccessRejected?: (saved: boolean, late?: boolean) => void;
  /** Parent busy/read failure gate, independent of server qualification. */
  blocked?: boolean;
};
const wrap = "min-w-0 [overflow-wrap:anywhere]";
const empty = "未知";
const roles: Record<string, string> = { quality: "品质", engineering: "工程", manufacturing: "制造" };
const risks: Record<string, string> = { low: "低", medium: "中", high: "高", critical: "关键" };
const meanings: Record<string, string> = { draft: "草稿", planned: "计划", observed: "已观察", performed: "已执行" };

/** Clear only this exact actor/product/Issue's stored candidate requests on access rejection. */
function clearScopedStorage(context: CandidatePanelContext): boolean {
  let saved = false;
  try {
    const prefix = "pdos-next:capa-candidate:";
    const matched: string[] = [];
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index);
      if (!key?.startsWith(prefix)) continue;
      try {
        const identity = key.slice(prefix.length), scope: unknown = JSON.parse(identity);
        if (!Array.isArray(scope) || scope.length !== 6 || scope[1] !== context.product.id ||
            scope[3] !== context.principalId || scope[4] !== context.issueId) continue;
        matched.push(key);
        try { const stored = restoreCandidateLocal(JSON.parse(localStorage.getItem(key) ?? "null"), identity);
          saved ||= stored?.outcome === "saved";
        } catch { /* A malformed payload is still removed after its scope matches. */ }
      } catch { /* Malformed unrelated keys do not authorize broad removal. */ }
    }
    for (const key of matched) localStorage.removeItem(key);
  } catch { /* No fallback private cache is created. */ }
  return saved;
}

export function CandidatePanel(props: CandidatePanelProps) {
  const context = { product: props.product, principalId: props.principalId, issueId: props.issueId ?? "" };
  if (!candidatePanelScopeValid(context)) return <section className="panel space-y-3" aria-label="复验材料">
    <h3 className="font-semibold">复验材料</h3><p className="text-sm">请先选择问题。</p>
  </section>;
  return <ScopedCandidatePanel key={JSON.stringify([props.product.id, props.principalId, props.issueId])}
    {...props} context={context}/>;
}

function ScopedCandidatePanel({ api, onSaved, onPendingChange, onAccessRejected, blocked = false,
  context }: CandidatePanelProps & { context: CandidatePanelContext }) {
  const [data, setData] = useState<CandidatePanelData | null>(null);
  const [loading, setLoading] = useState(false), [readFailed, setReadFailed] = useState(true);
  const [error, setError] = useState(""), [accessRejected, setAccessRejected] = useState(false);
  const [readEpoch, setReadEpoch] = useState(0), [savedHint, setSavedHint] = useState(false);
  const alive = useRef(false), sequence = useRef(0), current = useRef(context);
  const known = useRef<CandidatePanelData | null>(null), denied = useRef(false);
  const invalidateReads = useCallback(() => { sequence.current++; }, []);
  useLayoutEffect(() => { current.current = context; known.current = data; }, [context, data]);
  const clearPrivate = useCallback((savedKnown = false) => {
    denied.current = true;
    const saved = clearScopedStorage(current.current);
    if (alive.current) { setData(null); setReadFailed(true); setAccessRejected(true); setSavedHint(old => old || saved || savedKnown); }
    onAccessRejected?.(saved || savedKnown);
  }, [onAccessRejected]);
  const read = useCallback(async () => {
    const ticket = ++sequence.current, selected = current.current;
    if (alive.current) { setLoading(true); setReadFailed(true); setError(""); }
    try {
      const value = await api<unknown>(`v1/products/${selected.product.id}/capa-candidates?issue_id=${encodeURIComponent(selected.issueId)}`);
      if (!alive.current || ticket !== sequence.current) throw Object.assign(new Error("旧读取已由当前读取接管"), { code: "READ_SUPERSEDED" });
      const parsed = normalizeCandidatePanel(value, current.current);
      denied.current = false; setAccessRejected(false); setData(parsed); setReadFailed(false); setError("");
      setReadEpoch(epoch => epoch + 1);
    } catch (failure) {
      if (alive.current && ticket === sequence.current) {
        setReadFailed(true);
        const rejected = candidateErrorStatus(failure) === 401 || candidateErrorStatus(failure) === 403 || failure instanceof CandidatePanelScopeError;
        if (rejected) {
          denied.current = true; setAccessRejected(true);
          // A mounted workflow first clears its own exact in-flight state. It
          // calls clearPrivate afterwards; otherwise clear this scope directly.
          if (!known.current) clearPrivate();
        }
        setError(rejected ? "你已无权查看这些资料。" :
          candidateReadCancelled(failure) ? "加载已取消，请重试。" : candidateReadError(failure));
      }
      throw failure;
    } finally { if (alive.current && ticket === sequence.current) setLoading(false); }
  }, [api, clearPrivate]);
  useEffect(() => {
    alive.current = true;
    void Promise.resolve().then(() => { if (alive.current) return read(); }).catch(() => { /* read presents only the current failure. */ });
    return () => { alive.current = false; invalidateReads(); };
  }, [read, context.product.revision, invalidateReads]);
  const operationApi = useCallback(async <T,>(path: string, body?: unknown): Promise<T> => {
    if (body !== undefined) {
      sequence.current++; if (alive.current) setLoading(false);
    }
    const result = await api<T>(path, body);
    // If access was revoked while the write was in flight, disclose only that
    // the original request now has a saved result. No private receipt body.
    if (denied.current && candidateReceipt(result)) {
      if (alive.current) setSavedHint(true);
      else onAccessRejected?.(true, true);
    }
    return result;
  }, [api, onAccessRejected]);
  const afterSaved = useCallback(async () => {
    if (alive.current) setSavedHint(true);
    await onSaved();
    await read();
  }, [onSaved, read]);
  const loadHistory = async () => {
    if (!data?.history_page?.next_cursor || loading) return;
    const ticket = sequence.current;
    setLoading(true); setError("");
    try {
      const value = await api<unknown>(`v1/products/${current.current.product.id}/capa-candidates?issue_id=${encodeURIComponent(current.current.issueId)}&history_cursor=${encodeURIComponent(data.history_page.next_cursor)}`);
      if (!alive.current || ticket !== sequence.current) return;
      const page = normalizeCandidatePanel(value, current.current);
      setData(old => old ? { ...old, candidates: [...old.candidates, ...page.candidates.filter(row => !old.candidates.some(saved => saved.id === row.id))], history_page: page.history_page } : old);
    } catch (failure) {
      if (!alive.current || ticket !== sequence.current) return;
      if ([401, 403].includes(candidateErrorStatus(failure) ?? 0) || failure instanceof CandidatePanelScopeError) clearPrivate();
      setError("历史加载失败，请重试。");
    } finally { if (alive.current && ticket === sequence.current) setLoading(false); }
  };
  const refresh = () => { if (!loading) void read().catch(() => { /* Current read error is already shown. */ }); };
  return <section className={`space-y-4 ${wrap}`} aria-label="复验材料" aria-busy={loading}>
    <div className="panel space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3"><h3 className="flex items-center gap-2 font-semibold"><ClipboardText/>复验材料</h3>
        <Button variant="outline" disabled={loading} aria-label="刷新复验材料" onClick={refresh}><ArrowClockwise/>刷新</Button></div>
      <p className="text-sm">把整改措施和复验结果对应起来。保存不代表措施有效，也不会关闭问题。</p>
      {loading && <p className="subtle">正在加载…</p>}
      {error && <p role="alert" className="flex items-start gap-2 text-sm"><WarningCircle className="mt-0.5 size-4 shrink-0"/>{error}</p>}
      {savedHint && (readFailed || accessRejected) && <p role="status" className="text-sm">已保存，页面还未刷新，请勿重复保存。</p>}
      {!data && !loading && !error && <p className="subtle">还未加载，请刷新。</p>}
    </div>
    {data && !accessRejected && <>
      {data.missing_pair_options && <p className="rounded-lg border p-3 text-sm">{data.missing_pair_options}</p>}
      <section className="panel space-y-3" aria-label="已保存的复验材料"><h4 className="font-medium">已保存</h4>
        {!data.candidates.length && <p className="subtle">还没有保存的复验材料。</p>}
        {data.candidates.map((candidate, index) => <article className={`space-y-2 rounded-lg border p-3 text-sm ${wrap}`} key={candidate.id}>
          <p className="font-medium">第 {index + 1} 份 · 第 {candidate.revision} 版 · 待核对</p><p>{candidate.reason}</p>
          <p>保存于 <span className="font-mono">{candidate.received_at}</span></p>
          <p>适用性、独立验证和观察完整性待核对</p>
        </article>)}
        {data.history_page?.next_cursor && <Button variant="outline" disabled={loading} onClick={() => void loadHistory()}>加载更多</Button>}
      </section>
    </>}
    {data && <CandidateWorkflow host={data.host} api={operationApi}
      inputs={command => operationApi(`v1/products/${current.current.product.id}/quality-followup/inputs`, command)}
      renderReview={(review, command) => {
        const reading = candidateBusinessReview(review, command, data.host);
        return reading ? { content: <BusinessReview reading={reading} host={data.host} reads={review.required_source_read_set}/>, complete: true } :
          { content: <p role="alert">原失败、整改记录或验证规则未能完整加载，暂不能确认。</p>, complete: false };
      }} onSaved={afterSaved} onRefresh={read} onPendingChange={onPendingChange} onAccessRejected={clearPrivate}
      hostAccessRejected={accessRejected} hostAccessEpoch={readEpoch} blocked={blocked || loading || readFailed}/>} 
  </section>;
}

function BusinessReview({ reading: r, host, reads }: { reading: CandidateBusinessReview; host: CandidateHost; reads: Read[] }) {
  return <div className={`space-y-4 ${wrap}`}>
    {r.synthetic && <p className="rounded-lg border border-primary p-3 text-sm">合成演练数据，不是真实生产记录。</p>}
    <section className="space-y-2"><h4 className="font-medium">范围</h4><p>{r.title}</p><p>用途：{r.purpose}</p>
      <p>原失败第 {r.origin_revision} 版 · 当前第 {r.current_revision} 版</p>
      <p>可见范围：{audienceText(r.visibility)} · 来源 {r.source_count} 份</p>
      <p>保存原因：{r.reason}</p></section>
    <section className="space-y-3"><h4 className="font-medium">原失败实测值与工况</h4>
      {r.failures.map((f, index) => <article key={f.identity} className={`space-y-2 rounded-lg border p-3 text-sm ${wrap}`}>
        <p className="font-medium">{index + 1}. {f.feature} · 结果：失败</p>
        <dl className="grid min-w-0 gap-2 sm:grid-cols-2">
          <Fact label="实测值" value={f.raw_value}/><Fact label="单位" value={f.unit}/><Fact label="工况" value={f.conditions}/>
          <Fact label="环境" value={f.environment}/><Fact label="设备" value={f.equipment_label}/><Fact label="模穴" value={f.cavity}/><Fact label="观察时间" value={f.observed_at}/>
          <Fact label="时区" value={f.observed_timezone}/><Fact label="判据下限" value={f.criterion?.lower}/><Fact label="判据上限" value={f.criterion?.upper}/>
        </dl><p>测试记录第 {f.run_revision} 版 · 样件第 {f.sample_revision} 版 · 实际配置第 {f.configuration_revision} 版</p>
        <SourceReading label="实测值来源" source={f.source} host={host}/><SourceReading label="方法来源" source={f.method} host={host}/>
        {record(f.criterion?.source) && <SourceReading label="判据来源" source={f.criterion.source} host={host}/>}
        <details className="text-xs text-muted-foreground"><summary className="cursor-pointer py-2">编号</summary><p>失败：{f.identity}</p><p>样件：{f.sample_id} · 测试项：{f.item_id}</p></details>
      </article>)}</section>
    <section className="space-y-3"><h4 className="font-medium">根因与已完成的整改</h4><p>{r.root_cause}</p><p className="subtle">根因确认于 {r.root_cause_at}</p>
      {r.actions.map((a, index) => <article key={a.id} className={`space-y-2 rounded-lg border p-3 text-sm ${wrap}`}><p className="font-medium">措施 {index + 1} · {a.kind === "corrective" ? "纠正" : "预防"}</p>
        <p>{a.text}</p><p>完成说明：{a.completed_text}</p><p>完成时间：<span className="font-mono">{a.occurred_at}</span> · 时区 {a.original_timezone}</p>
        <details className="text-xs text-muted-foreground"><summary className="cursor-pointer py-2">编号</summary><p>措施：{a.id}</p><p>执行人：{a.executor_id}</p></details></article>)}</section>
    <section className="space-y-2"><h4 className="font-medium">关联的整改</h4>{!r.links.length && <p>未关联整改，不能认定整改已完成。</p>}
      {r.links.map(link => <article key={link.ref.id} className="space-y-1 rounded-lg border p-3 text-sm"><p>{link.label || "未命名整改"} · 第 {link.ref.revision} 版</p><p>{link.detail || "无说明"}</p></article>)}</section>
    <section className="space-y-2"><h4 className="font-medium">原失败与复验对应</h4>{!r.mappings.length && <p>还没有可对应的复验测试。</p>}
      {r.mappings.map(choice => <article key={JSON.stringify([choice.mapping.failure_id, choice.mapping.run.id, choice.mapping.sample_id, choice.mapping.item_id])} className={`space-y-2 rounded-lg border p-3 text-sm ${wrap}`}>
        <p>{choice.label || "未命名复验"}</p><p>{choice.detail}</p><p>实测值：{choice.original_value ?? empty} · 工况：{choice.conditions ?? empty}</p>
        <p>时间：{choice.occurred_at ?? empty} · 时区：{choice.original_timezone ?? empty}</p>
        <p>测试第 {choice.mapping.run.revision} 版 · 样件第 {choice.mapping.sample_revision} 版 · 实际配置第 {choice.mapping.actual_configuration_revision} 版</p>
      </article>)}
      {r.output_readings.map((output, index) => <p key={index} className="text-sm">复验结果：{typeof output.title === "string" ? output.title : "未命名"} · {typeof output.meaning === "string" ? meanings[output.meaning] ?? "未知" : "未知"}</p>)}
    </section>
    <section className="space-y-2"><h4 className="font-medium">验证要求</h4><p>验证方法：{r.requirement.method}</p><p>验收要求：{r.requirement.acceptance}</p><p>要求观察至：{r.requirement.observation_until}</p>
      <p>风险 {risks[r.risk]} · {r.independent_verification ? "要求独立验证" : "未要求独立验证"}</p>
      {r.policy_valid_until && <p>规则有效至：{r.policy_valid_until}</p>}<p>可办理的专业：{r.roles.length ? r.roles.map(role => roles[role] ?? role).join("、") : "未指定"}{r.authority_valid_until ? ` · 有效至 ${r.authority_valid_until}` : ""}</p></section>
    <section className="space-y-2"><h4 className="font-medium">引用的原文</h4>{!r.sources.length && <p>没有另外引用原文。</p>}
      {r.sources.map((source, index) => <blockquote key={index} className={`space-y-2 rounded-lg border p-3 text-sm ${wrap}`}><p>{source.title || "未命名文件"} · 第 {source.reference.expected_revision} 版 · 第 {source.reference.line} 行</p><p className="whitespace-pre-wrap">{source.reference.quote}</p></blockquote>)}
      <details className="text-xs text-muted-foreground"><summary className="cursor-pointer py-2">全部来源（{reads.length} 份）</summary>
        {reads.map(ref => <p key={ref.artifact_id}>{host.materials.sources.find(source => source.reference.artifact_id === ref.artifact_id)?.title || "未命名文件"} · 第 {ref.expected_revision} 版</p>)}</details></section>
    <section className="space-y-2 rounded-lg border border-primary p-3"><h4 className="font-medium">待核对的缺项</h4>
      {r.missing.length ? <ul className="list-disc space-y-2 pl-5 text-sm">{r.missing.map((gap, index) => <li key={`${gap.code}:${index}`}>{gap.detail}</li>)}</ul> : <p>没有其他缺项；适用性、独立验证和观察完整性仍待核对。</p>}
      <p className="text-sm">保存不代表措施有效，不关闭问题，也不放行成品。</p></section>
  </div>;
}
function Fact({ label, value }: { label: string; value: unknown }) { return <div className={wrap}><dt className="text-muted-foreground">{label}</dt><dd>{typeof value === "string" || typeof value === "number" ? value : empty}</dd></div>; }
function SourceReading({ label, source, host }: { label: string; source: Record<string, unknown>; host: CandidateHost }) {
  const match = typeof source.position === "string" ? /^line:([1-9]\d*);quote_sha256:[0-9a-f]{64}$/.exec(source.position) : null;
  const choices = match && source.kind === "artifact" ? host.materials.sources.filter(choice => choice.reference.artifact_id === source.id &&
    choice.reference.expected_revision === source.revision && choice.reference.line === Number(match[1])) : [];
  return <div className="space-y-1 text-sm"><p>{label}：{source.kind === "command" ? "历史操作记录" : choices[0]?.title || "未命名文件"} · 第 {typeof source.revision === "number" ? source.revision : "未知"} 版{match ? ` · 第 ${match[1]} 行` : ""}</p>
    {choices.length === 1 && source.kind === "artifact" ? <p className={`whitespace-pre-wrap text-muted-foreground ${wrap}`}>{choices[0].reference.quote}</p> :
      <p className="subtle">原文暂时无法显示。</p>}
    <details className="text-xs text-muted-foreground"><summary className="cursor-pointer py-2">编号</summary><p className={wrap}>{typeof source.id === "string" ? source.id : "未知"}</p></details></div>;
}
