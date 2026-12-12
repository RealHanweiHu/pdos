// W19: one 小Pai request end to end — the shape of GET …/agent-runs/{id}/trace.
// Content-free on the server: names, counts, digests and durations only.

export type TraceNode = { sequence: number; ended_at: string; graph: string | null; node: string | null; work_call_id: string | null; attempt: number | null; queued_ms: number | null; lease_ms: number | null; duration_ms: number | null; outcome: string | null; error_code: string | null };
export type TraceContext = { window: number | null; focus: number | null; estimated_input_tokens: number | null; segments: Record<string, number | null>; cache_read_tokens: number | null; cache_creation_tokens: number | null; cleanup_applied: boolean | null; cleanup_saved_tokens: number | null; history: Record<string, number | null>; work_state_items: Record<string, number | null>; prefix: { basis: string | null; first_changed: string | null; expected_reusable_tokens: number | null; stable_prefix_tokens: number | null; reason: string | null }; warnings: string[]; reductions: number };
export type TraceModelCall = { call_id: string; at: string; isolation: string | null; model_version: string | null; state: string; error_code: string | null; input_tokens: number | null; output_tokens: number | null; cache_read_tokens: number | null; cache_hit_ratio: number | null; streamed: boolean | null; headers_ms: number | null; first_output_ms: number | null; total_ms: number | null; requested_tools: string[]; failover: boolean; skills: { key: string; version: string | null }[]; context: TraceContext | null };
export type TraceTool = { call_id: string; subtask: string | null; tool: string | null; facade_kind: string | null; started_at: string | null; finished_at: string | null; duration_ms: number | null; outcome: string; code: string | null; reason_key: string | null };
export type TraceFinding = { code: string; impact_ms: number; message: string; evidence: Record<string, unknown> };
export type TraceTime = { wall_ms: number | null; waiting_input_ms: number; active_ms: number | null; model_ms: number; first_output_ms: number | null; tool_ms: number; node_ms: number | null; queue_ms: number; lease_ms: number; node_overhead_ms: number | null; overhead_by_node: Record<string, number>; subtask_ms: number; unattributed_ms: number | null; gap_ms: number | null };
export type RunTrace = {
  version: number;
  run: { run_id: string; status: string; error_code: string | null; trigger: string; started_at: string; ended_at: string | null; prompt_versions: Record<string, string | null>; reply_profile: string | null; nodes_recorded: boolean };
  summary: { model_calls: number; model_calls_failed: number; model_resends: number; model_failovers: number; tool_calls: number; tool_failures: number; node_attempts: number; input_tokens: number; output_tokens: number; cache_read_tokens: number; skills_loaded: number; context_incomplete: number };
  time: TraceTime; nodes: TraceNode[]; model_calls: TraceModelCall[]; tools: TraceTool[];
  context: { projected: { sequence: number; at: string; fields: string[]; omitted: string[]; issues: string[] }[]; skills_loaded: { key: string | null; version: string | null }[] };
  findings: TraceFinding[];
};

export const nodeLabels: Record<string, string> = {
  prepare_context: "整理上下文", model: "调用模型", route: "处理提问", tools: "执行工具",
  collect_subtasks: "收集子任务", await_resolution: "等待确认", verify: "核对结果", finalize: "收尾", settle: "子任务收尾",
};

export function seconds(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "—";
  return ms < 1000 ? `${Math.round(ms)} 毫秒` : `${(ms / 1000).toFixed(1)} 秒`;
}

export type TimeSlice = { key: string; label: string; ms: number };

// Where the active time went, as non-overlapping slices that sum to at most active_ms.
export function timeSlices(time: TraceTime): TimeSlice[] {
  const slices: TimeSlice[] = [
    { key: "model", label: "模型", ms: time.model_ms },
    { key: "tools", label: "工具", ms: time.tool_ms },
    { key: "subtasks", label: "子任务", ms: time.subtask_ms },
    { key: "overhead", label: "节点内其他处理", ms: time.node_overhead_ms ?? 0 },
    { key: "waits", label: "排队与租约", ms: time.queue_ms + time.lease_ms },
    { key: "gap", label: "节点外间隔", ms: time.gap_ms ?? (time.node_ms === null ? time.unattributed_ms ?? 0 : 0) },
  ];
  return slices.filter(slice => slice.ms > 0);
}

export function isRunTrace(value: unknown): value is RunTrace {
  if (!value || typeof value !== "object") return false;
  const v = value as Partial<RunTrace>;
  return v.version === 1 && !!v.run && typeof v.run.run_id === "string" && !!v.time && Array.isArray(v.nodes) && Array.isArray(v.model_calls) && Array.isArray(v.tools) && Array.isArray(v.findings);
}

/** Support-only technical metadata kept collapsed under “技术详情” (D849). */
export function traceTechnicalDetails(trace: RunTrace): [label: string, value: string][] {
  return [["运行编号", trace.run.run_id]];
}
