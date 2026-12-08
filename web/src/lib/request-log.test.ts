import test from "node:test";
import assert from "node:assert/strict";
import { clearRequestLog, newRequestId, recentRequests, recordRequest, reportPath } from "./request-log";

test("请求编号是 32 位十六进制", () => {
  assert.match(newRequestId(), /^[0-9a-f]{32}$/);
});

test("记录保留路径里的编号，去掉查询里的值", () => {
  assert.equal(reportPath("v1/personal/agent-runs/abc/trace"), "v1/personal/agent-runs/abc/trace");
  assert.equal(reportPath("v1/personal/agent-conversations/unified?view=active&q=客户 张三"), "v1/personal/agent-conversations/unified?view=…&q=…");
});

test("只留最近 50 条，按时间先后", () => {
  clearRequestLog();
  for (let i = 0; i < 55; i++) recordRequest({ at: `t${i}`, method: "GET", path: `v1/x/${i}`, status: 200, ms: i, requestId: `r${i}`, serverTiming: null });
  const rows = recentRequests();
  assert.equal(rows.length, 50);
  assert.equal(rows[0].requestId, "r5");
  assert.equal(rows.at(-1)!.requestId, "r54");
});
