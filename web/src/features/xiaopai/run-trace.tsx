"use client";

import { useState } from "react";
import type { ReactNode } from "react";
import { isRunTrace, nodeLabels, seconds, timeSlices, traceTechnicalDetails } from "@/lib/run-trace";
import type { RunTrace } from "@/lib/run-trace";

type Api = <T>(path: string, body?: unknown) => Promise<T>;

function Pair({ label, children }: { label: string; children: ReactNode }) {
  return <div className="min-w-0"><dt className="subtle">{label}</dt><dd className="break-words tabular-nums">{children}</dd></div>;
}

const shades = ["bg-primary", "bg-primary/70", "bg-primary/45", "bg-muted-foreground/50", "bg-muted-foreground/30", "bg-muted-foreground/15"];

export function RunTraceBody({ trace }: { trace: RunTrace }) {
  const { time, summary } = trace;
  const slices = timeSlices(time);
  const total = Math.max(time.active_ms ?? 0, slices.reduce((sum, slice) => sum + slice.ms, 0), 1);
  return <div className="mt-3 space-y-4">
    <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <Pair label="活动耗时">{seconds(time.active_ms)}</Pair>
      <Pair label="等你回答">{seconds(time.waiting_input_ms)}</Pair>
      <Pair label="首个输出">{seconds(time.first_output_ms)}</Pair>
      <Pair label="模型调用">{summary.model_calls} 次{summary.model_calls_failed ? ` · 失败 ${summary.model_calls_failed}` : ""}</Pair>
      <Pair label="工具调用">{summary.tool_calls} 次{summary.tool_failures ? ` · 失败 ${summary.tool_failures}` : ""}</Pair>
      <Pair label="输入 / 输出 token">{summary.input_tokens} / {summary.output_tokens}</Pair>
      <Pair label="缓存读取">{summary.cache_read_tokens}</Pair>
      <Pair label="提示词">{Object.values(trace.run.prompt_versions).filter(Boolean).join("、") || "—"}</Pair>
    </dl>
    {slices.length > 0 && <div aria-label="活动时间构成" className="space-y-2">
      <div className="flex h-2 w-full overflow-hidden rounded-full bg-muted">{slices.map((slice, index) => <span key={slice.key} className={shades[index % shades.length]} style={{ width: `${(slice.ms / total) * 100}%` }} title={`${slice.label} ${seconds(slice.ms)}`} />)}</div>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs">{slices.map((slice, index) => <li key={slice.key} className="flex items-center gap-1.5"><i className={`inline-block size-2 rounded-full ${shades[index % shades.length]}`} aria-hidden="true" />{slice.label} {seconds(slice.ms)}</li>)}</ul>
    </div>}
    {!trace.run.nodes_recorded && <p className="subtle">这次运行早于节点记录，只能分出模型和工具时间。</p>}
    <div><p className="mb-1 font-medium">可能的原因</p>{trace.findings.length ? <ol className="space-y-1">{trace.findings.map((finding, index) => <li key={index}>{finding.message}</li>)}</ol> : <p className="subtle">没有超过阈值的耗时项。</p>}</div>
    {trace.nodes.length > 0 && <div className="overflow-x-auto"><table className="w-full text-left text-xs"><caption className="mb-2 text-left font-medium">经过的节点</caption>
      <thead><tr><th scope="col" className="py-1 pr-3">节点</th><th scope="col" className="py-1 pr-3">尝试</th><th scope="col" className="py-1 pr-3">排队</th><th scope="col" className="py-1 pr-3">租约</th><th scope="col" className="py-1 pr-3">用时</th><th scope="col" className="py-1">结果</th></tr></thead>
      <tbody>{trace.nodes.map(node => <tr key={node.sequence}><th scope="row" className="py-1 pr-3 font-normal">{node.graph === "subtask" ? "子任务 · " : ""}{nodeLabels[node.node ?? ""] ?? node.node}</th><td className="pr-3 tabular-nums">{node.attempt ?? "—"}</td><td className="pr-3 tabular-nums">{seconds(node.queued_ms)}</td><td className="pr-3 tabular-nums">{seconds(node.lease_ms)}</td><td className="pr-3 tabular-nums">{seconds(node.duration_ms)}</td><td>{node.outcome}{node.error_code ? ` · ${node.error_code}` : ""}</td></tr>)}</tbody></table></div>}
    {trace.model_calls.length > 0 && <div className="space-y-2"><p className="font-medium">模型调用</p><ol className="space-y-2">{trace.model_calls.map((call, index) => {
      const segments = Object.entries(call.context?.segments ?? {}).filter(([, value]) => value);
      return <li key={call.call_id} className="rounded-md border border-border p-2 text-xs space-y-1">
        <p className="text-sm">第 {index + 1} 次 · {call.isolation === "main" || !call.isolation ? "主对话" : call.isolation} · {call.model_version ?? "—"}{call.state !== "completed" ? ` · ${call.state}${call.error_code ? ` ${call.error_code}` : ""}` : ""}</p>
        <p className="subtle tabular-nums">首个输出 {seconds(call.first_output_ms)} · 总 {seconds(call.total_ms)} · 输入 {call.input_tokens ?? "—"} · 输出 {call.output_tokens ?? "—"} · 缓存 {call.cache_hit_ratio === null ? "—" : `${Math.round(call.cache_hit_ratio * 100)}%`}</p>
        {segments.length > 0 && <p className="subtle">上下文分段：{segments.map(([key, value]) => `${key} ${value}`).join(" · ")}</p>}
        {call.skills.length > 0 && <p className="subtle">技能：{call.skills.map(skill => `${skill.key}${skill.version ? `@${skill.version}` : ""}`).join("、")}</p>}
        {call.context?.prefix.first_changed && <p className="subtle">可复用前缀从「{call.context.prefix.first_changed}」起变化</p>}
        {call.requested_tools.length > 0 && <p className="subtle">要求调用：{call.requested_tools.join("、")}</p>}
      </li>;
    })}</ol></div>}
    {trace.tools.length > 0 && <div className="overflow-x-auto"><table className="w-full text-left text-xs"><caption className="mb-2 text-left font-medium">工具</caption>
      <thead><tr><th scope="col" className="py-1 pr-3">工具</th><th scope="col" className="py-1 pr-3">用时</th><th scope="col" className="py-1">结果</th></tr></thead>
      <tbody>{trace.tools.map(tool => <tr key={`${tool.subtask ?? ""}:${tool.call_id}`}><th scope="row" className="py-1 pr-3 font-normal break-all">{tool.subtask ? `${tool.subtask} / ` : ""}{tool.tool}{tool.facade_kind ? ` · ${tool.facade_kind}` : ""}</th><td className="pr-3 tabular-nums">{seconds(tool.duration_ms)}</td><td>{tool.outcome}{tool.code ? ` · ${tool.code}` : ""}{tool.reason_key ? ` / ${tool.reason_key}` : ""}</td></tr>)}</tbody></table></div>}
    {trace.context.projected.length > 0 && <div><p className="mb-1 font-medium">注入的上下文字段</p><p className="subtle break-words">{trace.context.projected.at(-1)!.fields.join("、") || "—"}</p>{trace.context.projected.at(-1)!.omitted.length > 0 && <p className="subtle break-words">省略：{trace.context.projected.at(-1)!.omitted.join("、")}</p>}</div>}
    <p className="subtle">只含名称、计数与耗时，不含对话内容。</p>
    <details className="text-xs text-muted-foreground"><summary className="cursor-pointer">技术详情</summary><dl className="mt-1 grid gap-1">{traceTechnicalDetails(trace).map(([label, value]) => <div key={label} className="flex gap-2"><dt>{label}</dt><dd className="break-all font-mono">{value}</dd></div>)}</dl></details>
  </div>;
}

// Loaded only when opened: reading the trace never starts a model call.
export function RunTraceDetails({ api, root, runId }: { api: Api; root: string; runId: string }) {
  const [trace, setTrace] = useState<RunTrace | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = async () => {
    if (busy) return;
    setBusy(true); setError("");
    try {
      const value = await api<unknown>(`${root}/${runId}/trace`);
      if (!isRunTrace(value) || value.run.run_id !== runId) throw new Error("耗时记录与当前运行不一致。");
      setTrace(value);
    } catch (failure) { setError(failure instanceof Error ? failure.message : "耗时记录暂不可读。"); }
    finally { setBusy(false); }
  };
  return <details aria-label="耗时与调用链" className="rounded-lg border border-border p-3 text-sm" onToggle={event => { if ((event.currentTarget as HTMLDetailsElement).open && !trace) void load(); }}>
    <summary className="cursor-pointer">耗时与调用链{trace ? ` · 活动 ${seconds(trace.time.active_ms)} · 模型 ${trace.summary.model_calls} 次 · 工具 ${trace.summary.tool_calls} 次` : ""}</summary>
    {busy && <p className="subtle mt-2">正在读取…</p>}
    {error && <p role="alert" className="mt-2">{error} <button type="button" className="underline" onClick={() => void load()}>重试</button></p>}
    {trace && <RunTraceBody trace={trace} />}
  </details>;
}
