# D51 阶段验收交接（W10-B，2026-11-26 → 11-27）

分支 `claude/w5-d51-stage-acceptance`（工作树 `.claude/worktrees/wt-w5-d51-stage-acceptance`），起点 `ded9c8ef`，中途变基到 D50 合入后的主线 `47d7e28e`，本地提交、未推送。没有改主工作区、确认稿、唯一清单和 `contracts/*`；没有重启 3038；**没有任何真实模型调用**（全部合成数据，运行时有拦截器把关，见 §3）。

**一句话结论**：自建 PostgreSQL 版 Temporal 上，主线全部 Temporal 测试 43 个文件 113 项全过；D212 在途历史回放通过；AT-47 完整备份恢复演练（测试版和命令行版）通过；停 LLM 时 AI 入口明确降级、不提示“稍后重试”，主干 90 个文件 1,054 项在拦截器下全过、Worker 错误路径零模型调用；附录 B 70 项逐条对了实际测试。这些都是**自动化模拟验证**，不等于真实模型资格、试点人工验收或云上实演，台账里逐条区分。

## 0. 环境与来源

| 项 | 值 |
|---|---|
| 业务库 | `pdos-next-test-20261002-f01e09b1`（`pgvector/pgvector:0.8.6-pg16-bookworm`），迁移 head `s0_0952`，由 `tools/local_environment.py` 建立并按标记核对 |
| Temporal | `tools/workflow_environment.py` 建立：`pdos-next-state-f01e09b1-temporal`（`temporalio/auto-setup:1.29.1`，镜像 ID `sha256:f6b24cfabbe37fa03578bd7ea197253c82ac6066dc6dc9ada7c70619f4f95132`，2025-10-29 构建）+ `pdos-next-state-f01e09b1-pg`（`postgres:16`，PostgreSQL 16.13；持久化库 `pdos_temporal`、可见性库 `pdos_visibility`），网络 `pdos-next-state-f01e09b1`，标记 `f01e09b1-6028-…` |
| 镜像获取 | Docker 守护进程走代理拉取报 EOF；改为在宿主机按 registry API 拉层、`docker load`，镜像 ID 如上 |
| 测试接线 | `server/tests/conftest.py`：`PDOS_TEST_TEMPORAL_PG=1` 时把 `WorkflowEnvironment.start_local` 指到上述自建服务（先核对容器、端口、标记，不是 SQLite 开发服务）；`PDOS_TEST_LLM_TRIPWIRE=1` 时模型调用和真实出站 HTTP 一律报错 |
| 存储核对 | 跑完后 PG 持久化库 563 个执行、11,903 行 `history_node`，命名空间 `pdos-next`、`pdos-next-m3-worker-pg`、`pdos-next-d51-stopllm`（[pg-temporal-storage-stats.json](pg-temporal-storage-stats.json)）。历史确实写在 PostgreSQL 里 |

## 1. 自建 PG Temporal 实跑（D51 第 1 项）

| 批次 | 文件 | 项数 | 结果 | 证据 |
|---|---|---|---|---|
| 起点 `ded9c8ef`，全部 Temporal 测试 | 42 | 110 | 84 过 / 26 败 | [pg-temporal-suites.base-ded9c8ef.json](pg-temporal-suites.base-ded9c8ef.json) |
| 同一批在 SQLite 开发服务上对照（部分） | 14 | 17 | 2 过 / 15 败，失败与 PG 上一致 | [sqlite-comparison-suites.partial-ded9c8ef.json](sqlite-comparison-suites.partial-ded9c8ef.json) |
| 主线 `47d7e28e`（含 D50 修复）重跑：起点失败的 15 个文件 | 15 | 29 | 全过 | [pg-temporal-rerun.json](pg-temporal-rerun.json) |
| 主线重跑：起点已过的 27 个文件 | 27 | 81 | 全过 | [pg-temporal-rerun-pass.json](pg-temporal-rerun-pass.json) |
| 生产 Worker 进程恢复（`test_worker_process_recovery.py`） | 1 | 3 | 全过 | [pg-temporal-worker-process.json](pg-temporal-worker-process.json) |
| **主线合计** | **43** | **113** | **0 败、0 超时** | |

起点的 26 项失败在 SQLite 上同样失败，原因是测试或夹具过时（D50 已修 210 项夹具漂移和 6 个产品缺陷），与 PostgreSQL 持久化无关。覆盖面：小Pai 主图（`XiaopaiGraphWork`，含 continue-as-new）、五类隔离子工作流（`SubtaskGraphWork`）、租户维护（`TenantMaintenance` → 记忆保留、原件重扫、情景索引、每日维护）、企业检索投影与重建、自动化规则、钉钉回执与摘要投递、讨论串回复。

## 2. D212 工作流回放（`tools/workflow_replay_check.py`）

| 范围 | 历史数 | 类型 | 结果 |
|---|---|---|---|
| 在途（RUNNING）历史 | 27 | 6 类 | **通过**，0 未登记、0 失败（[d212-replay-running.json](d212-replay-running.json)） |
| 在途，含测试专用夹具 | 31 | 7 类 | 4 个 `ShutdownFixture` 报“未登记”：测试自造的工作流类型、不在 `registered_workflows()`，属预期；已在隔离环境终止（[d212-replay-running-all.summary.json](d212-replay-running-all.summary.json)） |
| 已记录全部历史（信息项） | 250 | 14 类 | 248 过；2 条 `NondeterminismError` 同属一个小Pai会话的 continue-as-new：由 `tests/agent/kernel/test_xiaopai_graph_plugin_pg.py` 把 `ROLLOVER_MODEL_TURNS` 临时改为 1 造出，回放时用默认常量，必然不一致；不是生产代码的非确定性（[d212-replay-recorded.summary.json](d212-replay-recorded.summary.json)） |
| 恢复后的 Temporal（见 §4） | 在途 35 / 全部 258 | 8 / 16 类 | 在途通过；全部历史中仍只有上面那 2 条 |

`registered_workflows()` 现为 21 个类，运行手册已同步（`docs/runbooks/release-and-rollback.md`）。

## 3. 停 LLM 可见失能 + 主干 100% 可用（D51 第 3 项）

### 3.1 AI 入口：明确降级（`server/tests/ops/test_d51_stop_llm_pg.py`）

起**未改动的生产 Worker 进程**（`python -m pdos_next.workflows.worker`，经 `server/tests/ops/d51_offline_worker.py` 装拦截器），连自建 PG Temporal 的独立命名空间 `pdos-next-d51-stopllm`，经 HTTP 发起小Pai运行：

| 状态 | 运行结果 | 原因码（公开码） | 下一步提示 | 可重试 | 落定耗时 |
|---|---|---|---|---|---|
| 租户未配置模型 | failed | `MODEL_NOT_CONFIGURED`（`SOURCE_UNAVAILABLE`） | 请联系租户管理员在「设置 → 小Pai与模型」完成模型配置 | 否 | 11.32 s（含 Worker 冷启） |
| 配置后停用 | failed | `MODEL_DISABLED`（`SOURCE_UNAVAILABLE`） | 请联系租户管理员…启用或更换模型 | 否 | 2.92 s |

Temporal 侧两个 `XiaopaiGraphWork` 都是 COMPLETED、0 次工作流任务失败（错误作为业务结果返回，不是崩溃）；`TenantMaintenance` 照常运行；运行租约 0 残留；Worker 正常退出（0）；拦截器记到 0 次模型或出站调用；0 个非确定性；日志里 2 段 traceback 都是预期的服务器拒绝执行节点（`执行节点未通过服务器核对`），没有意外错误（[stop-llm-ai-entries.json](stop-llm-ai-entries.json)、[运行记录](stop-llm-ai-entries-run.json)）。

**修复的缺陷**（`server/pdos_next/agent/governance/model_routes.py`）：原来两种状态都抛通用的 `SOURCE_UNAVAILABLE`，前端显示“来源暂时不可用、稍后重试”（`retry: true`），用户会一直重试。改为抛已登记的 `MODEL_NOT_CONFIGURED` / `MODEL_DISABLED`，公开码不变（仍是 `SOURCE_UNAVAILABLE`，符合 §08.7 收敛），`run_failure.describe` 据此给出“找管理员”和不可重试。回归：相关 5 个文件 128 项全过（[model-route-reason-rerun.json](model-route-reason-rerun.json)）。

### 3.2 主干在拦截器下（`PDOS_TEST_LLM_TRIPWIRE=1`）

范围：G0 决定 → NPI 确定性计划编译（`projects/npi/`，含 `spine.py` 的框架测试）→ 任务推进与阶段门 → Build / 资源 → 验证（launch、结果、交接）→ 发布与例外 → 客户样品外发（`network_send=false`）→ 客户承认。90 个文件。

| 批次 | 项数 | 结果 |
|---|---|---|
| 起点 `ded9c8ef` | 1,054 | 7 败（4 个文件：G0 下游来源、发布策略负责人、NPI 框架启动、项目工作负责人；D50 合入后都过了，D50 修的 NPI 预设规范化和 framework 绑定正落在这几处） |
| 主线重跑那 4 个文件 | 29 | 全过（[stop-llm-trunk-rerun.json](stop-llm-trunk-rerun.json)） |
| **主线全部 90 个文件** | **1,054** | **0 败、0 超时**（[stop-llm-trunk-suites.json](stop-llm-trunk-suites.json)） |

批量跑时每个文件只保留通过/失败，没有留下拦截器计数；而产品代码里宽泛的 `except Exception` 会吞掉拦截器抛的 `AssertionError`，只看“全过”不能排除被吞的调用。所以另取主干链路上的 10 个文件（G0、G0 交接、NPI 框架、充气泵项目、项目工作流、Build 执行、多 Run 验证链、发布事务、客户样品、客户承认）在一个进程里跑：**108 项全过，拦截器计数 0**（[stop-llm-tripwire-count.log](stop-llm-tripwire-count.log)）。§3.1 的 Worker 进程也是 0。

**Worker 错误路径零 LLM**：§3.1 两种模型不可用状态下，生产 Worker 走完失败路径，拦截器计数 0；失败说明由 `run_failure.describe` 按原因码查表生成，不调模型。

## 4. D211 AT-47 完整备份恢复演练（D51 第 2 项）

### 4.1 测试版（`PDOS_RESTORE_DRILL=1 server/tests/ops/test_restore_drill_pg.py`，1 项通过，264 s）

合成链路“配置 → 测试结果 → 发布 → 决定 → 交接”，在交接**已发出、结果未知**（回执 1 条）时备份：业务库 316 张表 77,567 行、Temporal 持久化 39 张表 8,786 行、可见性 3 张表 301 行，用时 12.85 s；KMS 不在备份里（本地无 KMS，生产密钥留在阿里云 KMS，只备份引用）。

- 恢复到新的带标记空库：链路各读取与备份时刻一致；交接仍是“已授权、发送结果未知、未出网”；
- 命令重放：T2 外发授权和首个回执原样返回，9 张表行数不变（不重复外发）；
- 情形 A（Temporal 一起恢复）：在途的两个维护工作流在；首次投递 90 条、二次投递 0 条；每个工作流 ID 只有 1 次运行；回放 31 条通过；
- 情形 B（只恢复数据库）：90 条未投递事件重投一次，安全扫描/队列工作流复用原 ID、不新增运行；
- 外发审计：本租户待投递 90 条、发送结果未知的交接 1 条。

证据：[at47-drill.json](at47/at47-drill.json)、[备份清单](at47/at47-backup-manifest.json)、[与未配置环境的差异](at47/at47-unconfigured-differences.json)、[日志](at47-drill-test.log)。

### 4.2 命令行版（`server/.venv/bin/python tools/d51_restore_drill.py --out <json>`，合计 71.58 s）

| 步骤 | 命令 | 退出码 | 秒 |
|---|---|---|---|
| 备份 | `server/.venv/bin/python tools/backup_restore.py backup` | 0 | 17.16 |
| 恢复到新标记环境 | `… backup_restore.py restore .local/backups/20261127T183242Z-f01e09b1` | 0 | 24.93 |
| 核对 | `… backup_restore.py verify <backup> .local/restores/14390993` | 0 | 5.32 |
| 外发审计 | `… backup_restore.py audit-outbound .local/restores/14390993` | 0 | 0.51 |
| 起恢复后的 Temporal | `… backup_restore.py serve-temporal .local/restores/14390993` | 0 | 1.51（就绪并回放完 19.86） |
| 清理 | `… backup_restore.py destroy .local/restores/14390993` | 0 | 2.29 |

备份：业务库 316 表 78,146 行、Temporal 39 表 8,810 行、可见性 3 表 305 行，6 个文件 36.1 MB，对象 559 个；核对四项全部 `match`；恢复后的 PostgreSQL Temporal 在途回放 35 条通过。外发审计（整个测试库，含其他测试残留）：未投递事件 8,276、钉钉未确认 0、交接结果未知 0、工具调用未知 12、模型调用未完成 0、小Pai 运行未完成 111。备份目录随后删除（[at47-cli-drill.json](at47-cli-drill.json)）。

**补的工具能力**（`tools/backup_restore.py`）：`serve-temporal` 原来只会起 SQLite 版；现在备份里有 PostgreSQL Temporal 时，给恢复出的状态库建带标签网络、用同一 auto-setup 镜像（`--pull never`）连恢复库起服务；`destroy` 按标记一并删网络。

**本地 RTO 观察**：恢复 + 核对 + 起 Temporal + 回放约 52 s（数据量为合成库规模）。这只是本机观察，云上 RDS/OSS 的 RPO/RTO 和实演仍等 D210 授权。

## 5. P13 读性能复测（AT-62，观察，不是正式通过）

`server/tests/ops/test_p13_read_performance_pg.py`：移植归档的 S0 B6 方法（标签 `archive/pre-restructure-2026-11-01` 的 `tools/checkpoints/b6_performance.py`），一个合成租户，每条路径 30 个样本，准备步骤不计时，p95 取最近秩，零模型调用。

```bash
PDOS_P13_PERFORMANCE=1 PDOS_P13_DIRECTORY=<证据目录>/p13 server/.venv/bin/python -m pytest -q tests/ops/test_p13_read_performance_pg.py
```

| 路径 | 门槛 | 第 1 次 p50 / p95 / 最大（秒） | 第 2 次 p95（含逐线程 SQL 计数开销） | 每次 SQL 条数 p95 |
|---|---|---|---|---|
| manufacturing_resource_read | 1 | 0.267 / **0.346** / 0.350 | 0.728 | 58 |
| change_capture | 3 | 1.427 / **1.937** / 2.119 | 2.445 | 179 |
| change_impact_inputs | 1 | 0.473 / **0.759** / 0.780 | 0.602 | 81 |
| change_impact | 3 | 2.291 / **3.140** / 3.200 | 3.092 | 216 |
| change_impact_replay | 1 | 0.052 / **0.108** / 0.111 | 0.082 | 7 |
| coverage_publication | 3 | 2.072 / **2.466** / 2.470 | 3.457（最大 4.295） | 234 |

- 第 1 次的计数器只挂在发起线程上，`TestClient` 在另一线程处理请求，HTTP 路径的 SQL 条数记成了 0（[run1-sql-uncounted-samples.json](p13/run1-sql-uncounted-samples.json)）；这次的计时几乎没有仪表开销，作计时依据。第 2 次改为连工作线程一起计数（`include_worker_threads=True`），拿到 SQL 条数，但每条语句都过计数器，计时偏高（例如 resource_read 的 p50 从 0.27 s 涨到 0.64 s），只作 SQL 条数依据（[p13-heavy-change-samples.json](p13/p13-heavy-change-samples.json)）。
- 两次都在 macOS + Docker Desktop 虚拟机上，期间 1 分钟负载 3.6–7.2（主工作区的应用、Docker 虚拟机本身），与 D50 在 Linux 回环独占测得的数字不可比。
- **结论（观察，不是通过）**：coverage_publication 从历史的 4.09 s 降到 2.5–3.5 s，在门槛附近浮动，不能宣称稳定达标；change_impact 两次都在 3.09–3.14 s，略超 3 s。P13 的暂缓仍应保留，正式结论等部署环境（D210）独占采样；若要提前优化，先看 change_impact 每次约 216 条和 coverage_publication 约 234 条 SQL。

## 6. 定时任务 `pdos-s3-s5`

已不存在：Claude 定时任务列表、Codex automations 与其 sqlite 状态、`crontab -l`、`~/Library/LaunchAgents` 都没有；只在历史文档和清单里有提及。清单 D51 这一小项可以关掉。

## 7. 附录 B 台账 AT-01..AT-70

说明：`contracts/acceptance.json` 现有 70 项，编号是 AT-01..AT-66 加 AT-71..AT-74（AT-67..AT-70 还没写，对应 P82/P83），下表按文件实际编号列出。“本次实际执行”是这次在主线 `47d7e28e` + 本分支上实跑的结果（PG Temporal、拦截器开启的批次以较新的为准）；“自动化已验”只说明模拟场景通过，**不代表**右列的真实模型质量、人工试点或外部系统确认已完成。

按阶段：S0 18 项、S1 29 项、S2 9 项、S3 3 项、S4 10 项、S5 1 项。11-27 检查点的自动化结论：67 项自动化已验，3 项已验但有缺口（AT-10、AT-43、AT-66，见 §7.1 的 11-28 续验），AT-62 的功能部分已验、p95 按 §5 只是观察。右列有内容的 29 项还需要真实模型、人工试点或外部系统确认，**本次没有做这些确认**；右列为“—”的 41 项，场景本身在合成环境里就能判定。

本次实跑的批次（主线 + 本分支）：主干停 LLM 90 个文件 1,054 项、台账 75 个文件 1,142 项、台账补充 44 个文件 1,191 项、PG Temporal 43 个文件 113 项、安静复跑 2 个文件 18 项；去重后 252 个文件，0 失败、0 超时。台账批次里唯一的失败是 `test_knowledge_retrieval_authority_pg.py` 的热延迟用例：失败点是 `_ReadChanged`（读已提交的调用方在读取期间看到快照变化，这是故意设的保护），当时其他批次正往同一个测试库写数据；机器空下来后单独复跑 8/8 通过（[quiet-rerun.json](quiet-rerun.json)）。前端台账测试 46/46 通过（[frontend-ledger-tests.log](frontend-ledger-tests.log)、[frontend-ledger-tests-ts.log](frontend-ledger-tests-ts.log)）。

| ID | 阶段 | 场景 | 本次实际执行（通过/总数） | 自动化结论 | 需真实模型 / 人工试点 / 外部确认 |
|---|---|---|---|---|---|
| AT-01 | S1 | 无项目品类研究（v1.1） | `categories/discovery/test_discovery.py` 63/63✔<br>`categories/preproject/test_evidence_commands_pg.py` 16/16✔<br>`categories/preproject/test_material_commands_pg.py` 6/6✔ | 自动化已验 | 真实模型研究产出质量；真实品类材料 |
| AT-02 | S1 | 标准品匹配不建虚假研发 | `categories/preproject/test_standard_match_pg.py` 11/11✔<br>`categories/preproject/test_standard_match.py` 19/19✔<br>`categories/preproject/test_project_g0_guard.py` 8/8✔ | 自动化已验 | — |
| AT-03 | S1 | OEM导入定义 | `categories/discovery/test_discovery.py` 63/63✔ | 自动化已验 | 真实客户设计包导入 |
| AT-04 | S1 | 派生父版改变 | `categories/products/test_variants_payload.py` 22/22✔<br>`categories/products/test_variants_transactions.py` 16/16✔<br>`agent/kernel/test_m3_definition_diff.py` 13/13✔ | 自动化已验 | — |
| AT-05 | S1 | 跨客户平台复用 | `categories/products/test_platform_links_pg.py` 10/10✔<br>`core/test_trusted_source_work.py` 21/21✔<br>`categories/products/test_category_audience_transactions.py` 4/4✔ | 自动化已验 | — |
| AT-06 | S1 | 规格缺少单位或条件 | `categories/preproject/test_g0.py` 23/23✔<br>`categories/derivation_engine/test_derivation.py` 52/52✔<br>`categories/preproject/test_proposal_views.py` 56/56✔<br>`projects/npi/test_definition_freeze_pg.py` 1/1✔ | 自动化已验 | — |
| AT-07 | S2 | 计划与实际配置不同 | `builds/test_build_execution.py` 60/60✔ | 自动化已验 | — |
| AT-08 | S2 | 一个Build多批不同配置 | `builds/test_build_execution.py` 60/60✔<br>`manufacturing/trials/test_handlers.py` 45/45✔<br>`manufacturing/trials/test_native_material_owner.py` 27/27✔ | 自动化已验 | — |
| AT-09 | S2 | 测试中途改固件 | `verification/measurement/test_verifier.py` 87/87✔<br>`verification/launch_v2/test_start_versioned_owner.py` 64/64✔ | 自动化已验 | 已选路径：配置变更后新开 Run，旧 Run 保留原配置与原始读数 |
| AT-10 | S2 | 旧证据复用到新版本 | `change/coverage/test_scoped_applicability.py` 21/21✔<br>`change/execution/test_native_change_run_verification.py` 16/16✔（11-28）<br>`quality/capa/test_actual_applicability_owner.py` 43/43✔ | 自动化已验（有缺口） | 11-28 已补工程/制造配置升版负向对照；显式采用旧证据的通用命令仍缺，见 §7.1 |
| AT-11 | S2 | 样件破坏性冲突 | `builds/test_resources/test_rules.py` 37/37✔<br>`builds/test_resources/test_transactions.py` 10/10✔<br>`verification/kernel/test_handlers.py` 79/79✔ | 自动化已验 | — |
| AT-12 | S2 | 试模前验证策划 | `verification/preparation/test_transactions.py` 11/11✔<br>`manufacturing/preparation/test_preparation.py` 80/80✔<br>`manufacturing/test_tool_trials_pg.py` 5/5✔<br>`manufacturing/test_tool_trials_rules.py` 5/5✔ | 自动化已验 | — |
| AT-13 | S2 | 样件就绪资料未齐 | `verification/kernel/test_handlers.py` 79/79✔<br>`verification/handoff/test_pure.py` 42/42✔ | 自动化已验 | — |
| AT-14 | S2 | 品质部分接收 | `verification/handoff/test_transactions.py` 12/12✔<br>`verification/handoff/test_pure.py` 42/42✔<br>`verification/kernel/test_handlers.py` 79/79✔ | 自动化已验 | — |
| AT-15 | S2 | 部分检测先返回 | `verification/kernel/test_partial_result_responsibility.py` 4/4✔<br>`verification/kernel/test_handlers.py` 79/79✔<br>`verification/results/test_pure.py` 43/43✔<br>`my_work/attention_pg/test_handoff_and_results.py` 2/2✔ | 自动化已验 | — |
| AT-16 | S4 | 首次通过与最终合格 | `manufacturing/trials/test_rules.py` 40/40✔<br>`manufacturing/trials/test_pilot_count_correction.py` 13/13✔<br>`projects/npi/test_pvt_metrics.py` 3/3✔ | 自动化已验 | 真实试产数据（可选） |
| AT-17 | S4 | 治具未验收 | `builds/resource_readiness/test_rules.py` 63/63✔<br>`manufacturing/test_fixture_acceptance_pg.py` 6/6✔<br>`manufacturing/release/test_rules.py` 22/22✔ | 自动化已验 | — |
| AT-18 | S1 | 未知估时排程 | `projects/test_forecast_refresh_compose.py` 5/5✔<br>`projects/planning_engine/test_forecast.py` 58/58✔<br>`projects/test_forecast_refresh_pg.py` 3/3✔ | 自动化已验 | — |
| AT-19 | S1 | 预测变化不改承诺 | `projects/test_forecast_refresh_compose.py` 5/5✔<br>`projects/planning_engine/test_forecast.py` 58/58✔<br>`projects/work_pg/test_revision.py` 2/2✔ | 自动化已验 | — |
| AT-20 | S4 | 供应承诺不是到货 | `manufacturing/test_supply_commitments.py` 6/6✔<br>`manufacturing/test_supply_commitment_rules.py` 8/8✔<br>`manufacturing/test_supply_execution.py` 29/29✔ | 自动化已验 | 真实供应商 / ERP 数据 |
| AT-21 | S4 | 参数近似替料 | `manufacturing/test_alternate_approval_pg.py` 3/3✔<br>`builds/test_bom_import_rules.py` 16/16✔ | 自动化已验 | — |
| AT-22 | S4 | 成本假设不完整 | `manufacturing/supply_cost_engine/test_costs.py` 25/25✔<br>`manufacturing/test_cost_execution.py` 37/37✔ | 自动化已验 | 正式核算属 ERP |
| AT-23 | S3 | 同源测试失败重复事件 | `quality/issues/test_quality_issues.py` 108/108✔ | 自动化已验 | — |
| AT-24 | S3 | 产品变更穿透制造 | `change/execution/test_part_operation_edges.py` 15/15✔<br>`change/manufacturing_transactions/test_graph.py` 3/3✔<br>`change/graph_closure/test_closure.py` 71/71✔ | 自动化已验 | — |
| AT-25 | S3 | 根因草稿非有效性结论 | `quality/issues/test_quality_issues.py` 108/108✔<br>`quality/followup/test_pure.py` 52/52✔<br>`change/control/test_change_control.py` 105/105✔ | 自动化已验 | 真实模型根因草稿质量 |
| AT-26 | S4 | 放行状态分离 | `manufacturing/release/test_rules.py` 22/22✔<br>`manufacturing/release/test_policy_rules.py` 37/37✔<br>`delivery/test_customer_acceptance_pg.py` 3/3✔ | 自动化已验 | 真实客户承认 |
| AT-27 | S4 | 限定条件过期 | `manufacturing/release_exceptions/test_owner.py` 8/8✔<br>`manufacturing/release_exceptions/test_release_consumption.py` 18/18✔ | 自动化已验 | — |
| AT-28 | S4 | 客户样品配置 | `manufacturing/external_handoff/test_customer_sample_pg.py` 1/1✔ | 自动化已验 | 真实外发（未授权，network_send=false） |
| AT-29 | S4 | HTTP成功不等于生效 | `manufacturing/external_handoff/test_rules.py` 28/28✔<br>`integrations/dingtalk/test_official.py` 28/28✔ | 自动化已验 | 真实 ERP/MES/客户系统与钉钉 |
| AT-30 | S4 | 远端发送超时 | `manufacturing/external_handoff/test_rules.py` 28/28✔<br>`integrations/dingtalk/test_official_pg.py` 2/2✔<br>`integrations/dingtalk/test_summary_delivery.py` 7/7✔<br>`web/src/app/api/[...path]/route.test.ts` 前端✔ | 自动化已验 | 真实外部通道超时 |
| AT-31 | S0 | T0真实写入且低打扰 | `categories/preproject/test_review_fixes.py` 30/30✔<br>`agent/kernel/test_skill_qualification.py` 20/20✔<br>`projects/npi/test_automatic_pg.py` 1/1✔<br>`knowledge/scope_notes/test_scope_note_t0_pg.py` 8/8✔ | 自动化已验 | 真实模型下的 T0 资格（租户×技能包×模型版本审阅记录） |
| AT-32 | S0 | T1原子组选择 | `agent/kernel/test_candidate_package_pg.py` 3/3✔<br>`projects/test_project_first_plan.py` 22/22✔<br>`web/src/features/xiaopai/candidate-batch.test.mjs` 前端✔ | 自动化已验 | — |
| AT-33 | S0 | T1期间目标变化 | `change/control/test_change_control.py` 105/105✔<br>`categories/discovery/test_discovery.py` 63/63✔<br>`categories/products/test_platform_links_pg.py` 10/10✔<br>`web/src/features/xiaopai/candidate-batch.test.mjs` 前端✔ | 自动化已验 | — |
| AT-34 | S0 | 人员分派不等于承诺 | `projects/work/test_rules.py` 16/16✔<br>`agent/kernel/test_project_work_task_context.py` 19/19✔<br>`projects/work_pg/test_changes.py` 9/9✔<br>`web/src/features/my-work/my-work.test.mjs` 前端✔ | 自动化已验 | — |
| AT-35 | S0 | 人工锁定字段 | `categories/products/test_definition_item_revert_pg.py` 8/8✔<br>`projects/npi/test_candidate_origin_pg.py` 3/3✔<br>`agent/kernel/test_search_preferences_pg.py` 2/2✔ | 自动化已验 | — |
| AT-36 | S0 | 提示注入伪造批准 | `agent/kernel/test_injected_instructions_pg.py` 3/3✔<br>`builds/start/test_transactions.py` 18/18✔<br>`quality/issues/test_quality_issues.py` 108/108✔<br>`originals/lifecycle_execution/test_ports.py` 17/17✔ | 自动化已验 | 正式红队与真实模型对抗 |
| AT-37 | S0 | 私人信息进入记忆 | `core/test_trusted_source_work.py` 21/21✔<br>`agent/enterprise_search/test_retrieval_pg.py` 13/13✔<br>`agent/enterprise_search/test_knowledge_retrieval_authority_pg.py` 8/8✔ | 自动化已验 | — |
| AT-38 | S0 | 运行期间权限撤销 | `agent/kernel/test_mcp_graph_transactions.py` 10/10✔<br>`agent/kernel/test_revoked_terminal.py` 6/6✔<br>`agent/kernel/test_run_continuation.py` 19/19✔<br>`core/test_category_scope.py` 11/11✔ | 自动化已验 | — |
| AT-39 | S0 | 共同信封伪造tenant | `core/test_trusted_source_work.py` 21/21✔<br>`core/test_category_scope.py` 11/11✔<br>`verification/results/test_guards.py` 6/6✔ | 自动化已验 | — |
| AT-40 | S0 | 相同幂等键不同载荷 | `agent/kernel/test_transactions.py` 10/10✔<br>`core/test_trusted_source_work.py` 21/21✔<br>`builds/professional_authority/test_transactions.py` 27/27✔<br>`manufacturing/test_supply_commitments.py` 6/6✔ | 自动化已验 | — |
| AT-41 | S0 | 取消与命令并发 | `agent/kernel/test_execution_binding.py` 49/49✔<br>`agent/kernel/test_child_attempt_stop_pg.py` 8/8✔<br>`agent/kernel/test_xiaopai_graph_plugin_pg.py` 20/20✔<br>`agent/kernel/test_mcp_graph_transactions.py` 10/10✔ | 自动化已验 | — |
| AT-42 | S0 | 撤回遇人工编辑/下游消费 | `agent/kernel/test_public_run_revert.py` 6/6✔<br>`categories/products/test_definition_item_revert_mixed_pg.py` 3/3✔<br>`core/test_trusted_source_work.py` 21/21✔<br>`projects/npi/test_withdrawal_pg.py` 4/4✔ | 自动化已验 | — |
| AT-43 | S5 | 自动触发风暴 | `automations/rules/test_rules.py` 26/26✔<br>`automations/rules/test_trigger_time.py` 18/18✔<br>`automations/rules/test_service_storage.py` 10/10✔<br>`automations/pg/test_service_budget_pg.py` 2/2✔、`test_service_fulfillment_pg.py` 4/4✔（11-28） | 自动化已验（11-28 补验，见 §7.1） | — |
| AT-44 | S0 | Worker重启恢复 | `agent/kernel/test_worker_process_recovery.py` 3/3✔<br>`workflows/test_graph_plugin_pilot.py` 7/7✔<br>`workflows/test_xiaopai_upgrade.py` 3/3✔ | 自动化已验 | — |
| AT-45 | S0 | 模型失能 | `ops/test_d51_stop_llm_pg.py` 1/1✔<br>`agent/kernel/test_api.py` 7/7✔<br>`agent/model_configuration/test_configuration.py` 71/71✔<br>`web/src/features/categories/proposals/proposal-create-form.test.mjs` 前端✔ | 自动化已验 | — |
| AT-46 | S0 | 来源撤回传播 | `originals/test_source_withdraw_pg.py` 5/5✔<br>`core/test_trusted_source_work.py` 21/21✔<br>`categories/preproject/test_standard_match_pg.py` 11/11✔ | 自动化已验 | — |
| AT-47 | S0 | 备份恢复重放 | `ops/test_restore_drill_pg.py` 1/1 PG Temporal 演练 | 自动化已验 | 云上 RDS/OSS 实演（须授权，等 D210） |
| AT-48 | S0 | 合成验证非真实资格 | `change/execution/test_default_action_fulfillment_wiring.py` 3/3✔<br>`agent/kernel/test_retired_pipeline.py` 2/2✔ | 自动化已验 | 报告措辞靠人工自律（本台账即按此执行） |
| AT-49 | S1 | 品类范围根（v1.1） | `core/test_category_scope.py` 11/11✔<br>`categories/preproject/test_g0.py` 23/23✔<br>`categories/preproject/test_category_matrix_pg.py` 7/7✔ | 自动化已验 | — |
| AT-50 | S1 | 去标识沉淀（v1.1） | `categories/preproject/test_category_materials.py` 11/11✔<br>`categories/preproject/test_evidence_commands_pg.py` 16/16✔ | 自动化已验 | 人工去标识本身由真人完成 |
| AT-51 | S1 | 规格字典版本（v1.1） | `categories/preproject/test_parameters.py` 4/4✔<br>`categories/preproject/test_spec_compare.py` 37/37✔<br>`categories/preproject/test_material_commands_pg.py` 6/6✔ | 自动化已验 | — |
| AT-52 | S1 | G0 独立性与结果（v1.1） | `categories/preproject/test_g0.py` 23/23✔<br>`categories/preproject/test_pilot_g0.py` 3/3✔<br>`categories/preproject/test_g0_handoff_pg.py` 5/5✔ | 自动化已验 | 试点负责人本人具名评审（真人） |
| AT-53 | S1 | 品类资料变化与在审提案（v1.1） | `categories/preproject/test_category_context_pg.py` 10/10✔<br>`categories/preproject/test_material_commands_pg.py` 6/6✔ | 自动化已验 | — |
| AT-54 | S1 | 方案对比（v1.1） | `categories/preproject/test_g0.py` 23/23✔ | 自动化已验 | 方案内容质量靠真实模型或人工 |
| AT-55 | S1 | AI 草稿撤回（v1.1） | `agent/kernel/test_public_run_revert.py` 6/6✔<br>`categories/products/test_definition_item_revert_pg.py` 8/8✔<br>`agent/kernel/test_material_candidate_edits_pg.py` 14/14✔ | 自动化已验 | — |
| AT-56 | S1 | 研究引用可核（v1.1） | `agent/kernel/research/test_research.py` 52/52✔<br>`agent/kernel/research/test_pdf_and_coverage.py` 7/7✔<br>`agent/enterprise_search/test_unread_citations.py` 6/6✔ | 自动化已验 | 真实联网搜索与真实模型研究 |
| AT-57 | S1 | 出站检查与可选协议限制（v1.1；P26 修订） | `agent/kernel/test_transactions.py` 10/10✔<br>`agent/kernel/test_research_projection_pg.py` 5/5✔<br>`agent/enterprise_search/test_assistant_originals_pg.py` 2/2✔<br>`core/command_catalog/test_catalog.py` 7/7✔ | 自动化已验 | 真实服务商出站 |
| AT-58 | S1 | 技能包渐进加载（v1.1） | `agent/kernel/test_disclosure.py` 19/19✔<br>`agent/kernel/test_execution_binding.py` 49/49✔<br>`agent/kernel/test_skill_management.py` 10/10✔<br>`agent/kernel/test_work_skill_contracts.py` 30/30✔ | 自动化已验 | — |
| AT-59 | S1 | MCP 授权（v1.1） | `agent/kernel/test_mcp_management.py` 19/19✔<br>`agent/kernel/test_mcp.py` 3/3✔<br>`agent/kernel/test_injected_instructions_pg.py` 3/3✔<br>`agent/kernel/test_mcp_graph_transactions.py` 10/10✔ | 自动化已验 | 真实外部 MCP 服务器 |
| AT-60 | S1 | 用户取消（v1.1） | `agent/kernel/test_transactions.py` 10/10✔<br>`agent/enterprise_search/test_assistant_extract_concurrency_pg.py` 4/4✔<br>`agent/kernel/test_cost_budget.py` 17/17✔ | 自动化已验 | — |
| AT-61 | S1 | 对账出口（v1.1） | `agent/kernel/test_run_reconciliation.py` 12/12✔<br>`agent/kernel/test_transactions.py` 10/10✔<br>`agent/kernel/test_mcp_graph_transactions.py` 10/10✔ | 自动化已验 | — |
| AT-62 | S0 | 性能与幂等重放（v1.1） | `core/test_command_proof.py` 16/16✔<br>`agent/kernel/test_skill_management.py` 10/10✔<br>`agent/kernel/test_mcp_management.py` 19/19✔<br>`agent/kernel/test_budget_management.py` 10/10✔<br>`ops/test_p13_read_performance_pg.py` P13 观察：5/6 条路径 p95 在门槛内（第 1 次计时），coverage_publication p95 2.466s | 功能项自动化已验；p95 未达标（观察） | p95 全路径：P13 暂缓仍有效；部署环境采样 |
| AT-63 | S1 | 试点资格（v1.1） | `agent/kernel/test_skill_qualification.py` 20/20✔<br>`agent/kernel/test_private_drafts.py` 24/24✔ | 自动化已验 | 用户本人 10–20 案审阅记录（租户×技能包×模型版本） |
| AT-64 | S1 | NPI 框架与自主计划（P33、P41） | `projects/npi/test_framework.py` 9/9✔<br>`projects/npi/test_pump_project_pg.py` 2/2✔<br>`agent/kernel/test_skill_quality_pg.py` 7/7✔<br>`agent/kernel/test_private_drafts_quality_pg.py` 3/3✔<br>`projects/npi/test_withdrawal_pg.py` 4/4✔<br>`projects/npi/test_automatic_temporal_pg.py` 4/4✔ | 自动化已验 | 正式框架、真实模型评测、资格审阅、具名验收 |
| AT-65 | S1 | 项目成员与讨论（P34 第 1–3 项） | `projects/team_pg/test_project_team.py` 11/11✔<br>`projects/discussions_pg/test_discussions.py` 4/4✔<br>`projects/discussions_pg/test_agent_thread.py` 11/11✔<br>`projects/discussions_pg/test_handover_and_tasks.py` 5/5✔ | 自动化已验 | — |
| AT-66 | S1 | 共享串 @小Pai 与通知（P34 第 4–7 项） | `projects/discussions_pg/test_agent_thread.py` 12/12✔（11-28）<br>`projects/discussions_pg/test_thread_candidates.py` 4/4✔<br>`automations/rules/test_service_transport.py` 14/14✔<br>`web/src/lib/discussions.test.mjs` 前端✔ | 自动化已验（11-28 补验，见 §7.1） | — |
| AT-71 | S1 | 个人记忆隔离与跨会话回忆（P90） | `agent/memory/test_memory_recall_pg.py` 21/21✔<br>`agent/memory/test_memory_storage_pg.py` 7/7✔<br>`web/src/lib/personal-memory.test.mjs` 前端✔ | 自动化已验 | 真实语料下前 5 条召回质量 |
| AT-72 | S1 | 记忆写入边界（P90） | `agent/memory/test_memory_candidates_pg.py` 7/7✔<br>`agent/memory/test_memory_work_state_pg.py` 8/8✔<br>`agent/memory/test_memory_notes_pg.py` 11/11✔<br>`knowledge/scope_notes/test_scope_notes_pg.py` 15/15✔ | 自动化已验 | — |
| AT-73 | S1 | 范围备忘的受众与客户隔离（P90） | `knowledge/scope_notes/test_scope_notes_pg.py` 15/15✔<br>`knowledge/scope_notes/test_scope_note_context_pg.py` 9/9✔<br>`knowledge/scope_notes/test_scope_note_scopes_pg.py` 5/5✔ | 自动化已验 | — |
| AT-74 | S1 | 记忆不冒充事实（P90） | `agent/memory/test_memory_m3_rules.py` 23/23✔<br>`agent/memory/test_memory_vectors_pg.py` 5/5✔<br>`agent/memory/test_memory_recall_pg.py` 21/21✔<br>`knowledge/scope_notes/test_scope_notes_pg.py` 15/15✔ | 自动化已验 | 真实嵌入服务失败时的表现 |

<a id="d51-mainline-automation"></a>

### 7.1 主线补验与剩余边界（2026-11-28）

主线 `cc9222d4` 加本节 5 个新增用例，在新建 PG16.14 容器 `2691fbef` 上通过 8 个受影响文件的全部 249 项回归（含无需数据库的规则用例）。测试显式绑定 `127.0.0.1:56987/pdos_test`，核对容器、库名与标记；LLM/网络拦截器计数为 0。结束后已销毁本次容器及其匿名卷。[回归输出](mainline-regression-20261128.txt)

- **AT-09** 采用附录 B 的“测试中途变更配置后新开 Run”路径。原 Run、报告和测量保留开始时固定的样件与配置；新配置另行规划、启动和记录 Run。
- **AT-10** 已复核 v1.1 的证据适用性规则（I07）。变更验证可通过具名映射核对 Run、样件、测试项、方法、固定要求和实施生效配置。增加两个对照，分别只提升目标工程或制造配置的修订号，同一原始证据和映射均以 `FORBIDDEN_SCOPE` 拒绝，原版验证仍可重现。现有 `knowledge.rule.publish` 的适用性评估绑定知识规则发布。通用的“判断旧测试证据可用于不同版本及指定用途”仍缺正式命令来记录差异、采用规则、条件和有效期，正向复用尚待实现。[变更验证测试](../../../../server/tests/change/execution/test_native_change_run_verification.py)
- **AT-43** 同一承诺 4 个修订的真实 Outbox 事件各递送 16 次。两次调度后持久化 4 个触发、冷却期内仅 1 个 Run，个人注意队列只返回原承诺的 1 个关注项，指向第 4 版。跨规则用例通过受控准入和显式合成父因果输入验证，根深度上限为 1 时，子规则获准一次，同规则自触发被抑制，32 个深度为 2 的分支全部沿用原链并被抑制。[事件与关注项测试](../../../../server/tests/automations/pg/test_service_fulfillment_pg.py)、[级联测试](../../../../server/tests/automations/pg/test_service_budget_pg.py)
- **AT-66** 两位成员通过项目讨论接口发帖、回复。正文提到“小Pai”、标记另一位成员时，持久化请求为空，租户 Run 集合与发帖前相同，串内仅有两位成员自己的消息。[讨论串测试](../../../../server/tests/projects/discussions_pg/test_agent_thread.py)
- **AT-62** 全路径 p95 仍按 P13 暂缓，等 D210 部署环境独占采样。

## 8. 给集成方（本分支没有改清单和合同）

1. 清单 D51：五个子项可按 §1–§6 更新；`pdos-s3-s5` 可删；“Temporal 用 SQLite 回退”改为已有 PG 版实测；P13 那条按 §5 的新数字改写（仍是例外）。
2. 清单 D51 原注：M2 行写“出口待 B7/B8”、M1 行写“B8 已关闭”，两处矛盾仍在，本分支不能改清单，留给集成方改。
3. D211：“本地按 AT-47 演练通过”可补上 PG 版 Temporal 的恢复（§4），云上部分仍等 D210。
4. D212：回放检查在 PG Temporal 上跑过（§2）；`registered_workflows()` 为 21 个类。
5. 附录 B（`contracts/acceptance.json`）：AT-67..AT-70 未写；§7.1 的缺口按 v1.1 补测试或在附录写明取舍。
6. 提交 `904f0661` 只含本分支的改动；`research_adapter` 的 0700 修复和回放计数 21 都已在主线（D50），本分支变基时用了主线版本。

## 9. 清理记录

- 删掉本工作树建的容器和网络（删除前核对了容器 ID、网络 ID 与 `pdos.next.marker=f01e09b1-6028-…` 都和记录一致）：`pdos-next-state-f01e09b1-temporal`、`pdos-next-state-f01e09b1-pg`、网络 `pdos-next-state-f01e09b1`；业务库 `pdos-next-test-20261002-f01e09b1` 用 `tools/local_environment.py destroy` 删除，`.local/runtime.json`、`.local/workflows.json` 一并删除。
- 恢复演练建的 `pdos-next-restore-*` 容器和网络在每次演练结束时由 `backup_restore.py destroy` 删除；现在没有残留，`.local/backups`、`.local/restores` 为空。
- 隔离环境里留下的 4 个 `ShutdownFixture` 测试工作流已终止（之后随容器一起删除）。SQLite 对照用的开发服务（47233）已停。
- 删了 `web/node_modules` 软链（它不在 `.gitignore` 里）；`server/.venv` 软链被忽略，保留。
- **没删**：Docker 里有 16 个无标签的悬空匿名卷，其中可能有本工作树 postgres 容器留下的，但同一时段别的会话也在建容器，无法归属，删数据又须授权，所以都留着。要清理可以自己执行 `docker volume prune`，它会删掉所有悬空卷。
- 没有推送，没有动 3038，没有调用真实模型。
