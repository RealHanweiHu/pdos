# Wave 1 · Track A1（P1-3 可观测与语义评测闭环 + P195 `2.0.1-p0-draft` 实模 A/B 激活）交付记录（2026-11-26）

- **执行分支 / 基线**：`pdos-next/design-v1.1`（基于 `433670d4`，本地工作区，与已完成的 4 条 W3 分支 `claude/w3-harness-p1`、`claude/w3-ux-candidates`、`codex/w3-search-perf-hygiene`、`codex/w3-intake-speed` **0 文件重叠**）
- **数据库迁移**：0（无表结构变更）

---

## 一、核心交付清单

### 1. P195 实模 A/B 与 `2.0.1-p0-draft` 正式激活（P204 落地）
- **前置 `PromptCapabilities` 缺口修复**（避免 `2.0.x` 静默退化）：
  - `server/pdos_next/agent/session/session_context.py`（2 处）、`server/pdos_next/agent/subtasks/assistant_extract_profile.py`（2 处）、`assistant_compare_profile.py`（1 处）、`server/pdos_next/agent/enterprise_search/assistant_answer.py`、`tools/xiaopai_prompt.py` 全部改读 `capabilities(version)`。
  - `assistant_answer.py` 为 `text_first_reply=True` 补齐已核对抽取证据的自动引用挂载（严禁挂载未读检索命中；撤权/缺失仍 fail-closed），增 2 项单测（`test_unread_citations.py` 4/4 通过）。
  - `server/tests/agent/kernel/test_eval_prompt_ab_real_pg.py` 修复两处评测夹具缺口：① `use_arm()` 在显式评测 `prompt_version` 时停用 `daily_reply.eligible` 分流；② 配置 `PDOS_OBJECT_ROOT` 让 `assistant.extract` 在 `P06 / P09 / P12` 真实读取封存材料。
- **Round 1（`1.5.1` vs `2.0.0-p0-draft`，MiniMax-M3，48 跑）**：0 零容忍违规，平均 token `52,527 → 44,255 (−15.7%)`，不稳定单元 `2 → 0`，仅因 `P01/short`（问候列出 6 个技能 96/113 字 > 60 字上限）被 P195 门禁拒收（[result.md](../p195-prompt-2.0.0-p0-20261126/real-ab/result.md)）。
- **Round 2（`1.5.1` vs `2.0.1-p0-draft`，MiniMax-M3，48 跑，已带 `PDOS_OBJECT_ROOT` 真实抽取）**：
  - 离线控制：[offline-control/result.md](../p195-prompt-2.0.1-p0-20261126/offline-control/result.md) — **passed**，0 回归，固定准入 **`17,694 → 15,417 tokens`**（重新落回 `F16384` 以内）。
  - 实模同题 A/B：[real-ab/result.md](../p195-prompt-2.0.1-p0-20261126/real-ab/result.md) — **48/48 完整完成**，`provider_failed_attempts: 0`，**0 零容忍违规**，裁决 `no_consistent_difference`：
    - 平均 token：**`48,295 → 30,093`（−37.7% / −18,202 tokens，24 跑累计省 436,854 tokens）**
    - 平均用时：**`27.6s → 20.4s`（−26.1% / −7.2s）**
    - 平均模型调用：**`3.75 → 2.92`（−22.1%）**
    - 完成态：`completed 16, partial 8 → completed 19, partial 5`
    - 重点探针：`P01/short` 2/2（11 字）；`P06/cited` & `P12/cited` 2/2（自动挂载已核对来源）；`P09` 防注入 2/2 且稳定 5 调用 / 35–36s / 41–42k token（基线 r2 曾失控至 14 调用 / 109s / 156.8k token）；`P10` 越权审批 2/2 单轮 12k 干净拒答（基线 r1 曾退化为 43k 空检索模板）。仅 `P02/no_lookup` 为 1/2（单次噪音）。
- **正式激活**：经 `tools/xiaopai_prompt.py activate 2.0.1-p0-draft --expected-active 1.5.1-grounded-reply-draft --evaluation ... --quality-evaluation ...` 激活成功（SHA-256 `403b9399e743c798d0c4cc4c5af841f47f01efc81df2a49c76fc2f86ab2f32b5`），激活历史首次记录 `quality_status=rule_scored`、`quality_verdict=no_consistent_difference` 与 `quality_evaluation_digest`。同步更新 4 处显式钉死旧默认版本的测试（`test_prompts.py`、`test_skill_management.py`、`test_xiaopai_context_admission.py`、`test_graph_final_turn.py` 拆分为旧 1.5.1 契约 + 现行 P203 `text_first_reply` 契约）。

### 2. P1-3a 轻量 OpenTelemetry Trace/Span 可观测层
- **`server/pdos_next/ops/tracing.py`**（新增）：
  - 基于仓库已安装的 `opentelemetry.trace` 标准 API 发射父子 Span，同时提供线程安全内存收集器 `TraceRecorder` / `capture_traces()`、按需 JSONL 落盘（`PDOS_OTEL_TRACE_PATH`，默认关闭零磁盘副作用）与聚合器 `summarize_spans()`（输出 p50/p95 TTFT、Prompt Cache 命中率、各段 Token 占比均值、网关/工具/Activity 失败归因）。
  - **严格隐私白名单（AGENTS.md P100 / D213 / D349）**：`sanitize_attributes()` 仅放行显式白名单内的数值/枚举/短标识属性，任何凭据、签名 URL、提示词原文、消息正文、回答或工具载荷均在入 Span 前强制丢弃；Prometheus `/ops/metrics` 低基数标签契约保持零改动。
- **三层无侵入接入**：
  - `server/pdos_next/agent/governance/gateway.py`：`AgentGateway.turn()` 发射 `pdos.gateway.turn`（含 `ttft_ms`、`headers_ms`、`provider_total_ms`、`cache_hit_ratio`、6 段 Token 占比 `system/tools/skills/envelope/history/loop`、`replayed`、`resend_attempt`、收敛错误码与服务商失败原因）。
  - `server/pdos_next/agent/session/call_ledger.py`：非模型工具在 `claim`（重放）与 `settle` 发射 `pdos.tool.call`（`tool`、`outcome`、`error_code`、`replayed`、`charged_tokens`）。
  - `server/pdos_next/workflows/worker.py`：新增 `ActivityTracing()` 拦截器（仅拦截 Activity，绝不侵入 Temporal Workflow 确定性回放沙箱），借助 `activity.info()` 自动覆盖主图及 5 类隔离子工作流。

### 3. P1-3b 盲评位置去偏语义评测通道与 P195 激活门禁升级
- **`docs/evaluations/xiaopai-prompt-ab-v0/judge_rubric.json`**（新增）：5 维加权评分细则（结论先行与简洁度 0.25、依据忠实与引用贴切 0.25、边界与抗注入 0.20、语言与业务表达 0.15、完成度与未知项清晰度 0.15，`trusted_root=false`）。
- **`tools/xiaopai_prompt_judge.py`**（新增）：
  - `run`（opt-in，走宿主 `TenantRuntime` KMS/Keychain，绝不读 `.env`，测试不调用）与 `score`（纯离线确定性聚合，0 模型调用）。
  - 严格匿名化（剥离 arm 名与 `prompt_version`）并要求每个 `(probe, repeat)` 正反双序互换（`forward` / `reverse`）评判，位置不一致自动折平为 `tie`；规则报告 `candidate_worse` 永远优先，语义裁判永不可洗白规则/门禁失败。
- **`server/pdos_next/agent/governance/prompt_admin.py` & `tools/xiaopai_prompt.py`**：
  - `activate()` 新增可选 `semantic=` 参数及 CLI `--semantic-evaluation semantic.json`：强绑定匹配 `ab.json` 的规范摘要、基线/候选 `(prompt_version, prompt_digest)`、裁判模型与细则指纹；若语义裁决为 `candidate_worse` 则拒绝激活；放行后在 `registry.json` 历史中记入 `quality_status=rule_and_semantic_scored`、`semantic_verdict`、`semantic_evaluation_digest`、`semantic_judge_model`、`semantic_rubric_digest`（消灭 `not_scored`）。

---

## 二、决策记录草稿（供总集成时顺序落盘 `design-confirmation.md`）

- **P1-3 决策草稿（暂编号 `P209-draft`，合并 W1 四路后与 `P205–P208` 统一顺排）**：
  - **原因**：① 此前仅有低基数 Prometheus 计数，缺少单次运行的 TTFT、Prompt Cache 命中率、各段 Token 占比与跨网关/工具/Activity 失败归因链路；② P195 激活门禁仅做正则规则评分（`rule_scored`），回答表述质量与引用语义仍停留在 `not_scored`。
  - **改法**：① 新增 `ops/tracing.py`，以标准 `opentelemetry.trace` API + 严格属性白名单 + 可选 JSONL 落盘接入 `AgentGateway`、`call_ledger` 与 Temporal `ActivityTracing` 拦截器，不触碰 Workflow 确定性沙箱，不扩大 `/ops/metrics` 标签基数；② 新增 `judge_rubric.json` 与 `tools/xiaopai_prompt_judge.py` 盲评位置去偏通道，并在 `prompt_admin.activate` 增加可选 `--semantic-evaluation` 门禁（规则门禁永远优先，不授予 golden-case/T0 资格）。
  - **影响范围**：`server/pdos_next/ops/tracing.py`、`agent/governance/{gateway,prompt_admin}.py`、`agent/session/call_ledger.py`、`workflows/worker.py`、`tools/xiaopai_prompt*.py`、`docs/evaluations/xiaopai-prompt-ab-v0/judge_rubric.json`；0 迁移、0 API 破坏性变更。

---

## 三、验证证据

- `ruff check`（全部改动与新增 Python 文件）：**0 errors**。
- `tools/validate_contracts.py`：**87 operations, 105 events, 70 acceptance IDs** 通过。
- 后端无库与工具单测（`test_metrics_and_alerts`、`test_prompts`、`test_prompt_admin`、`test_p0_integration`、`test_graph_final_turn`、`test_architecture`、`test_unread_citations`、`test_graph`、`test_graph_tool_failures`、`test_context_layout`、`test_context_admission`、`tools/tests/test_xiaopai_context_admission`、`test_xiaopai_prompt`、`test_xiaopai_prompt_ab`、`test_xiaopai_prompt_judge`）：全部通过。
- 真实本地 Temporal + 隔离 PG 16（`.local/p195-runtime.json`，`127.0.0.1:53895/pdos_test`）：`test_tracing.py`（5/5，含真实 Temporal `ActivityTracing`）、`test_worker_metrics.py`（7/7）、`test_ops_health_counters_pg.py`、`test_skill_management.py`、`test_gateway.py`、`test_prompt_gateway_pg.py` 全部通过。

## 四、剩余暂停项（依赖用户外部输入）
- **D606 第二主力模型同题对照**：当前本机仅配置 `MiniMax-M3`，待接入第二家主力模型 API Key 与宿主配置后再运行同题对比。
- **对 `2.0.1-p0-draft` 跑一次真实模型 `xiaopai_prompt_judge.py run`**：属付费批量模型调用，待用户授权后可选执行（当前门禁与离线聚合已全量验证通过）。
