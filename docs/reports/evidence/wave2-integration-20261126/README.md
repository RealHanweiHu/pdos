# Wave 2 两线总集成检查点证据（2026-11-26）

- **主线分支**：`pdos-next/design-v1.1`（基于 Track U1 / W11 本地提交 `87f05016`，Wave 2 总集成改动保留在本地工作树，**未执行 `git commit` / `git push`**）
- **Alembic 迁移链头**：单调升至 **`s0_0952`**（`s0_0950 → s0_0951_customer_samples.py → s0_0952_memory_retention.py`，由占位号 `s0_0992` / `s0_0993` 重排，单头校验 `['s0_0952']` 通过）
- **决策记录**：[P211–P214](../../../design/2026-10-08-pdos-next-design-confirmation.md#p211)，已同步 [设计文档索引](../../../design/README.md) 与 [唯一执行清单](../../../../tasks/ai-native-integrated-todo.md#current-queue)

## 一、两线合流与前置基线

| 阶段 / 轨道 | 来源提交 | 核心交付 | 交接 / 证据 |
|---|---|---|---|
| **前置基线（Track U1 / W11）** | `87f05016`（已本地提交） | [P210](../../../design/2026-10-08-pdos-next-design-confirmation.md#p210) D210 轻云单机 Compose/Nginx/Dockerfiles + D62 Tavily/Firecrawl→SearXNG 回退 + D64 钉钉 `OfficialAdapter` 宿主接线 + D606 第二主力模型 `gpt-6-sol` 同题回归（48/48）与 `assistant_answer.py` 修复 + `2.0.1-p0-draft` 跨模型语义盲评 + `2.0.2-p0-draft` 草稿 | [D606 报告](../d606-second-model-gpt6sol-20261126/result.md) · [盲评](../p195-prompt-2.0.1-p0-20261126/real-ab/semantic/semantic.md) |
| **Track C3**（Claude） | `claude/w4-collab-recovery` (`cb7cce81`) | [P211](../../../design/2026-10-08-pdos-next-design-confirmation.md#p211) D394 讨论串内按读者权限确认卡（P64）+ D395 任务委托冻结 `WorkRequest` + D401 余项驾驶舱/概览 `agent_exceptions` + D392 钉钉群全量受众核对与离线私聊摄取映射；[P212](../../../design/2026-10-08-pdos-next-design-confirmation.md#p212) D241 供应与试制异常恢复菜单与 `build_execution 0.1.6-draft`（0 迁移） | [handoff.md](../w4-collab-recovery/handoff.md) |
| **Track X3**（Codex） | `codex/w4-sample-privacy-sandbox` (`ffaf4313`) | [P213](../../../design/2026-10-08-pdos-next-design-confirmation.md#p213) D318 客户样品外发 `customer.sample.send`（补齐 87/87 主操作，`s0_0951`）+ D520/D551/D582 会话正文清除、旧向量 30 天回收与纠正分流卡清理（`s0_0952` + 每日维护）；[P214](../../../design/2026-10-08-pdos-next-design-confirmation.md#p214) P1-4 断网只读 Python 分析沙箱（`containers/analysis-sandbox`、`analysis.bom.compare` / `analysis.readings.stats`）+ Temporal `workflow.patched("xiaopai-graph-protocol-v2")` 无停机演进 | [handoff.md](../w4-sample-privacy-sandbox/handoff.md) |

## 二、集成衔接处理与修复

1. **三线唯一重叠文件正交合并**：`server/pdos_next/workflows/worker.py` 经三方合并零冲突同时保留主线 `configure_dingtalk_host` / `close_dingtalk_runtime` 与 X3 `GRAPHS_BY_PROTOCOL` 校验及 `RetentionActivity(dispatch_engine).purge`。
2. **迁移单调重排**：`s0_0992_customer_samples.py` → `s0_0951_customer_samples.py`、`s0_0993_memory_retention.py` → `s0_0952_memory_retention.py`（同步更新降级守卫提示）。
3. **补齐 P1-4 分析沙箱工具的历史 ACL 闭环（集成发现并修复）**：将 `analysis.bom.compare` 与 `analysis.readings.stats` 纳入 `server/pdos_next/agent/session/conversation_acl.py` 的 `EVIDENCE` 分类，并在 `collect_call()` 中逐条记录返回 `sources` 的 `artifact_id`、`revision` 与 `content_hash = sha256`，新增 `test_analysis_sandbox_reads_retain_artifact_revision_and_hash_dependencies` 单测验证撤权/改版自动连带重核；同步将零技能完整披露工具面计数由 `37` 更新为 **`39`**（两项均属 `CATEGORY_BOUND_READS`，无品类个人聊不披露，固定准入仍低于 `F16384`）。
4. **全仓契约重导**：运行 `tools/export_contracts.py` 更新 `contracts/openapi.json`（+389 行，纳入 D394/D395 新接口与客户样品分页参数）、`contracts/payloads.schema.json`（+438 行，已实现载荷由 151 升至 **152** 项）与 `contracts/operations.json`（`customer.sample.send` 实现状态同步）。

## 三、合并后完整验证结果

1. **契约与静态检查**：
   - `tools/validate_contracts.py`：通过（87 operations, 105 events, 70 acceptance IDs）。
   - 单头校验：`ALEMBIC_HEADS == ['s0_0952']`。
   - `ruff check`（全部改动/新增 `server/` 与 `containers/analysis-sandbox/` Python 文件）：**0 errors**。
2. **后端无库与契约回归**：
   - 跨轨 18 套无库与契约测试（含 `test_architecture`、`test_p0_tool_surface_and_cache`、`test_p0_prompt_capabilities`、`test_conversation_acl`、`test_field_feedback_source_contract`、`test_role_native_source_contract`、`test_m3_skill_contracts`、`test_work_skill_contracts`、`test_generic_candidates`、`test_context_x3_capacity`、`test_unread_citations`、`test_supply_recovery_options`、`test_audience_and_intake`、`test_host_wiring`、`test_research_providers`、`test_maintenance` 及 3 套 `tools/tests/`）：**283/283 全部通过**（初跑 278/282，修复 ACL 闭环与工具面计数后 4 套 100/100 通过）。
3. **隔离 PG16 + 迁移往返 + Temporal 回放 + 真实 Docker 分析沙箱检查点**（独立临时容器 `pdos_test` / marker `dcb3dbdd-0ad1-4046-95ce-8a1e7e676005`，收尾后已销毁）：
   - **Alembic 全链与增量往返**：`base ↔ s0_0952` 与 `s0_0950 → s0_0951 → s0_0952 → s0_0950 → s0_0952` **全部通过**，最终 `current = s0_0952 (head)`。
   - **19 套合并 PG16 / Temporal / Docker 沙箱套件**：**96/96 全部通过（0 failed, 0 skipped）**，覆盖 D394 串内确认卡、D395 任务委托、D401 驾驶舱/概览例外、D712 通用候选、D318 客户样品授权与手工回执对账、D520/D551/D582 隐私清理与删除守卫、真实本机隔离沙箱镜像 `sha256:c1fb2645…`、Temporal `b3aac07b` 录制历史回放与等待中 Worker 替换、OTel 追踪与上下文/布局/钉钉/公开研究回归。
4. **前端类型、Lint、单测与离线生产构建**：
   - `cd web && pnpm exec tsc --noEmit`：**0 errors**。
   - `cd web && pnpm run lint`（`eslint src`）：**0 errors**（5 条既有未改动文件 warning）。
   - BFF 路由测试 `route.test.ts`：**92/92 通过**。
   - 全量 `.test.mjs`：**2,133 / 2,133 通过**（0 failed, 0 skipped）。
   - 离线 Next.js 生产构建（`PDOS_NEXT_DIST_DIR=.next-w2-verify`，验证后已删除构建目录并还原自动改写的 `tsconfig.json` / `next-env.d.ts`）：**通过**（`BUILD_ID=YEFgFGM6gSlJ44zXN8tSC`，22/22 静态页）。

## 四、待用户明确授权的后置动作（本检查点未越界执行）

1. 将 Wave 2 总集成改动本地 `git commit` 到 `pdos-next/design-v1.1`（以及是否需要 `git push`）。
2. 清理已合流的 2 条 Wave 2 工作树（`.claude/worktrees/wt-w4-collab-recovery`、`wt-w4-sample-privacy-sandbox`）、对应分支及两轨残留的临时测试容器（`492f9acd`、`94d35078` 等）。
3. 备份并升级本地个人预览库（`s0_0950 → s0_0952`）及离线重建切换 `http://127.0.0.1:3038` 预览服务。
4. 进入 **Wave 3（W10 全仓验收检查点 D50/D51/D43 与 W11 试点上线准备）**。
