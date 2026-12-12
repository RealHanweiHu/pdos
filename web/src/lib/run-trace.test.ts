import test from "node:test";
import assert from "node:assert/strict";
import { isRunTrace, seconds, timeSlices, traceTechnicalDetails } from "./run-trace";
import type { RunTrace, TraceTime } from "./run-trace";

const time: TraceTime = { wall_ms: 50_000, waiting_input_ms: 10_000, active_ms: 40_000, model_ms: 24_400, first_output_ms: 3_800, tool_ms: 7_600, node_ms: 36_000, queue_ms: 300, lease_ms: 0, node_overhead_ms: 4_000, overhead_by_node: { prepare_context: 2_000 }, subtask_ms: 0, unattributed_ms: 8_000, gap_ms: 3_700 };

test("耗时按毫秒和秒两种写法显示，缺值显示破折号", () => {
  assert.equal(seconds(null), "—");
  assert.equal(seconds(820), "820 毫秒");
  assert.equal(seconds(24_400), "24.4 秒");
});

test("活动时间拆成互不重叠的几段，零值段不显示", () => {
  const slices = timeSlices(time);
  assert.deepEqual(slices.map(s => s.key), ["model", "tools", "overhead", "waits", "gap"]);
  assert.ok(slices.reduce((sum, s) => sum + s.ms, 0) <= time.active_ms!);
});

test("没有节点记录的旧运行，把模型和工具之外的时间记作间隔", () => {
  const old = { ...time, node_ms: null, node_overhead_ms: null, gap_ms: null, queue_ms: 0 };
  assert.deepEqual(timeSlices(old).map(s => [s.key, s.ms]), [["model", 24_400], ["tools", 7_600], ["gap", 8_000]]);
});

test("只接受版本 1 的完整追踪结构", () => {
  assert.equal(isRunTrace({ version: 2 }), false);
  assert.equal(isRunTrace({ version: 1, run: { run_id: "r" }, time, nodes: [], model_calls: [], tools: [], findings: [] }), true);
});

test("D849: 运行编号放进技术详情辅助函数", () => {
  const sample = { version: 1, run: { run_id: "run-123" }, time, nodes: [], model_calls: [], tools: [], findings: [] } as unknown as RunTrace;
  assert.deepEqual(traceTechnicalDetails(sample), [["运行编号", "run-123"]]);
});
