# Wave 1 五线总集成检查点证据（2026-11-26）

- **主线分支**：`pdos-next/design-v1.1`（基于基线提交 `433670d4`，本检查点所有合流改动保留在本地工作树，**未执行 `git commit` / `git push`**）
- **Alembic 迁移链头**：单调升至 **`s0_0950`**（`server/migrations/versions/s0_0950_search_approved_reviewer.py`，由 Track X2 占位号 `s0_0991` 重排，单头校验 `['s0_0950']` 通过）
- **当前生效主提示词**：**`2.0.1-p0-draft`**（经 P195 Round 2 真实模型 A/B 门禁通过并激活，首次记入 `quality_status="rule_scored"`）
- **决策记录**：[P205–P209](../../../design/2026-10-08-pdos-next-design-confirmation.md#p205)，已同步 [设计文档索引](../../../design/README.md) 与 [唯一执行清单](../../../../tasks/ai-native-integrated-todo.md#current-queue)

## 一、五条并行轨道合流清单

| 轨道 | 来源分支 / 工作区 | 核心交付 | 交接 / 证据 |
|---|---|---|---|
| **Track C2** | `claude/w3-harness-p1` (`cec61dc3`) | [P205](../../../design/2026-10-08-pdos-next-design-confirmation.md#p205) P1-1 可审计上下文压缩（`compaction.py`，`≤0.7F`）；[P206](../../../design/2026-10-08-pdos-next-design-confirmation.md#p206) P1-2 Schema 驱动 `providers/quirks.py` + `CapabilityTier`/`TierPolicy`；拆 `graph.py` 为 `nodes_turn.py` + `nodes_tools.py`（`agent/kernel/` 保持 20 文件） | [handoff.md](../w3-harness-p1/handoff.md) |
| **Track C1** | `claude/w3-ux-candidates` (`bdef61d0`) | [P207](../../../design/2026-10-08-pdos-next-design-confirmation.md#p207) D712 前端接入 `kind="generic"` + 第二批 7 项 `inputs()`（棘轮 `52→45`）；D725② 设置页私有草稿免资格状态面板；D670 取消验收默认退回；D671 验收同步确认承诺履行；我的工作三栏首屏 | [handoff.md](../w3-ux-candidates/handoff.md) |
| **Track X2** | `codex/w3-search-perf-hygiene` (`cb5720cb`) | D385 拆源并发 MVCC 快照读 + `s0_0950` 索引（最长 SQL `329KB→42KB`、最大计划节点 `932→159`、p95 `0.680s→0.222s`、50 人矩阵 SHA-256 一致）；D719 工具账本错误码；D381 过程视图去重；D756 前端单测；D434 8 处弹窗 `m-auto`；正式前端零 `ui-lab/platform` 运行时依赖 | [handoff.md](../w3-search-perf-hygiene/handoff.md) |
| **Track X1** | `codex/w3-intake-speed` (`6344654b`) | [P208](../../../design/2026-10-08-pdos-next-design-confirmation.md#p208) D687 `extraction_ref` 服务器投影（载荷字节 −43.8%、token −46.7%）；`progress_fact/1` 子图技能段；PDF layout 提取器；洁净接入拆分后的 `nodes_tools.py` / `nodes_turn.py`（见第二节） | [handoff.md](../w3-intake-speed/handoff.md) |
| **Track A1** | 主工作树直建 | P195 Round 2 实模 A/B 通过（48/48，0 违规，均耗 `48,295→30,093 tokens (−37.7%)`、均时 `27.6s→20.4s (−26.1%)`、固定准入 `17,694→15,417`）并激活 `2.0.1-p0-draft`；[P209](../../../design/2026-10-08-pdos-next-design-confirmation.md#p209) P1-3a 轻量 OpenTelemetry 追踪层（`ops/tracing.py` + 网关/账本/Temporal 拦截器）+ P1-3b 盲评位置去偏语义评测通道（`judge_rubric.json`、`tools/xiaopai_prompt_judge.py`、`activate --semantic-evaluation`） | [Round 2](../p195-prompt-2.0.1-p0-20261126/real-ab/result.md) · [handoff.md](../w3-observability-eval/handoff.md) |

## 二、合流边界整合与回归修复

1. **Track X1 × Track C2 拆分图洁净解耦（零架构回归）**：
   - `codex/w3-intake-speed` 原 `graph.py` 直接导入 `extracted_progress_summary` 并硬编码 `"progress_intake"`，直接合入会破坏 `test_architecture.py`（内核禁止业务技能名与跨包导入）。
   - 改为在 `agent/kernel/registry.py` 增加通用 `ToolSpec.candidate_argument_keys: frozenset[str]`（在 `domain_bindings/tools.py` 为 `supply.commitment.record` / `work.external_wait.record` 声明 `frozenset({"extraction_ref"})`，由 `nodes_tools.py` 通用拦截），并在 `domain_bindings/skill_catalog.py` 增加 `SkillCatalog.deterministic_finish(...)`（由 `nodes_turn.py` 经 `getattr(run.catalog, "deterministic_finish", None)` 调用）。`test_architecture.py` 与 `test_progress_intake_speed.py` 全过。
2. **迁移号重排**：`s0_0991_search_approved_reviewer.py` 重排为 `s0_0950_search_approved_reviewer.py`（`down_revision = "s0_0949"`），单头校验与 PG16 往返全过。
3. **激活 `2.0.1-p0-draft` 后的 7 份既有测试夹具同步**：
   - `test_assistant_pg.py`（`SyntheticClient`、`VersionClient`）与 `test_injected_instructions_pg.py`（`ObedientAssistant`）：在 `output_schema.properties` 含 `rows` 时按 `typed_evidence=True` 契约返回顶层 `{"rows": [...]}`。
   - `test_wire_layout_pg.py`、`test_wire_layout.py`、`test_conversation_memory.py`、`test_p0_prompt_capabilities.py`、`test_m3_skill_contracts.py`：由历史版本常量集合切换为声明式 `capabilities(version)` / 现行活跃版本 `"2.0.1-p0-draft"`（保留所有历史版本与旧常量集合的精确等价校验）。

## 三、合流后完整验证结果

1. **契约与代码质量**：
   - `tools/validate_contracts.py`：通过（87 operations, 105 events, 70 acceptance IDs）。
   - `tools/export_contracts.py`：通过（`contracts/` 零漂移）。
   - `ruff check`（全部改动/新增 Python 文件）：**0 errors**。
2. **后端无库与契约回归**：
   - 跨五线 19 套无库 + 工具单测（含 `test_architecture.py`、`test_progress_intake_speed.py`、`test_p1_*`、`test_minimax_wire.py`、`test_generic_candidates.py`、`test_relations.py`、`test_context_correction_filters.py`、`test_tracing.py`、`tools/tests/test_xiaopai_*`）：**264/264 通过**（其中 `test_process_view.py` 的 9 项 PG 夹具已在下方 PG16 全部通过）。
   - 更新后 9 套提示词/布局/技能/记忆无库单测（含 `test_wire_layout.py`、`test_conversation_memory.py`、`test_p0_prompt_capabilities.py`、`test_m3_skill_contracts.py`、`test_work_skill_contracts.py`、`test_prompts.py`、`test_prompt_admin.py`、`test_graph_final_turn.py`、`test_native_reply_channels.py`）：**208/208 通过**。
3. **隔离 PG16 + Temporal + PDF 解析检查点**（基于隔离容器 `pdos-next-test-20261002-1483fceb` / `pdos_test`，检查点收尾后已销毁该临时容器）：
   - **Alembic 往返**：`s0_0949 → s0_0950 → s0_0949 → s0_0950` **通过**，最终 `current = s0_0950 (head)`。
   - **29 套合并 PG16 + Temporal + Parser 套件**：**211/211 功能用例全部通过**（初跑 28 套 195/201，修复 5 项 `2.0.1-p0-draft` 测试夹具后复跑 `test_context_restart_pg.py`、`test_wire_layout_pg.py`、`test_injected_instructions_pg.py`、`test_knowledge_dependencies_pg.py`、`test_assistant_pg.py` 共 **33/33 全过**）。
   - **唯一环境时延说明（非功能/回归失败）**：`test_recovery_pg.py::test_registered_family_search_and_authority_batch_stay_constant_sql_and_under_one_second` 中，常数 SQL 计数断言（`[45]` / `[39]` / `[39]` / `[49]`）与单条 SQL `< 100 KB` 断言均已通过，仅 `< 0.3s` 墙钟耗时在 Docker Desktop overlayfs 虚拟盘并发多容器下测得 `0.97s–2.20s`；Track X2 在原生 PG16 已实证 `0.176s / 0.133s / 0.119s / 0.222s`（详见 [w3-search-perf-hygiene/handoff.md](../w3-search-perf-hygiene/handoff.md)）。
4. **前端类型、Lint、单测与离线生产构建**：
   - `cd web && pnpm exec tsc --noEmit`：**0 errors**。
   - `cd web && pnpm run lint`（`eslint src`）：**0 errors**（5 条既有未改动文件 warning）。
   - `web` 全量 `.test.mjs`：**2,127 / 2,127 通过**（含独立复跑 `native-pilots.test.mjs` 11/11 通过）。
   - 离线 Next.js 生产构建（`PDOS_NEXT_DIST_DIR=.next-w1-verify`，验证后已删除构建目录并还原自动改写的 `tsconfig.json` / `next-env.d.ts`）：**通过**（`BUILD_ID=KDmvDH5DEdYITSdB0iLt_`，22/22 静态页生成成功）。

## 四、待用户明确授权的后置动作（本检查点未越界执行）

1. 本地 `git commit`（及可选 `git push`）到 `pdos-next/design-v1.1`。
2. 清理 4 条已合流工作树（`.claude/worktrees/wt-w3-*`）及对应分支，并清理其余会话遗留的临时测试容器。
3. 将本地个人预览库由 `s0_0942` 升级至 `s0_0950` 并重新构建切换 `3038` 预览服务。
4. 付费真实模型评测（`progress_intake` 0.2.0 复验、`xiaopai_prompt_judge.py run`、第二主力模型 D606 回归）。
