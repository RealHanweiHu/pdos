# D931 · PDOS 回归基线与集成复跑清单

候选为 `2a4904620a7b918cb351b6f4329a95ea61bb2e3d`。协调器于 2026-12-10 23:08 PST 要求提前收尾，当时正在执行的两个节点返回后停止了两组 pytest。服务端共收集 **14,727 项**，**12,387 项有结果，12,300 通过，32 失败（含 1 个硬超时），55 跳过，2,340 项未取得结果**。剩余项交给集成树复跑。

| 首轮口径 | 应执行 | 通过 | 失败或硬超时 | 条件跳过 | 无结果 |
| --- | ---: | ---: | ---: | ---: | ---: |
| D50，服务端及工具，排除真实模型用例 | 14,470 | 14,468 | 0 | 2 | 0 |
| D931 服务端，排除 89 个真实模型用例 | 14,638 | 12,300 | 32 | 25 | 2,281 |
| D931 工具 | 157 | 156 | 1 | 0 | 0 |
| **D931，D50 同口径** | **14,795** | **12,456** | **33** | **25** | **2,281** |

同口径分母增加 325 项。89 个付费用例中，30 项实际报告跳过，59 项尚未运行，未启用模型凭据。工具测试修订后全量重跑 **157/157**。Web 首轮为 **3,047/3,061**，修订后 MJS 和 TS/TSX 合计 **3,060/3,061**。服务端未经整套修订后重跑，各文件的修订后结果单独列示。D50 的历史统计见[上次交接](../w10-d50-full-regression-20261126/handoff.md)。

## 未覆盖范围

共 **334 个文件**仍含无结果的测试，其中 **309 个文件**没有任何本次结果，**25 个文件**只执行了一部分。按文件的完整清单列出收集数、已有结果数及剩余数。按节点的压缩清单区分集成树应补跑的 2,281 项和 59 项付费门控用例。随机 UUID 和含生成时间的 ZIP 字节参数按稳定标识归一化，复跑这类用例时按文件重新收集。已得到的 12,387 个结果与未得到的 2,340 项互不重叠，完整覆盖收集清单。[未覆盖文件](uncovered-files.tsv) · [未覆盖节点](uncovered-nodes.tsv.gz) · [已有节点结果](server-cases.tsv.gz)

| 目录 | 待补跑（非付费） | 未执行的付费用例 |
| --- | ---: | ---: |
| `server/tests/agent/` | 883 | 59 |
| `server/tests/automations/` | 35 | 0 |
| `server/tests/builds/` | 206 | 0 |
| `server/tests/categories/` | 373 | 0 |
| `server/tests/change/` | 46 | 0 |
| `server/tests/core/` | 51 | 0 |
| `server/tests/integrations/` | 99 | 0 |
| `server/tests/knowledge/` | 35 | 0 |
| `server/tests/manufacturing/` | 95 | 0 |
| `server/tests/my_work/` | 8 | 0 |
| `server/tests/ops/` | 1 | 0 |
| `server/tests/originals/` | 53 | 0 |
| `server/tests/projects/` | 191 | 0 |
| `server/tests/quality/` | 120 | 0 |
| `server/tests/verification/` | 55 | 0 |
| `server/tests/workflows/` | 30 | 0 |
| **合计** | **2,281** | **59** |

另有 25 项非付费条件跳过，可按集成环境资源核验原因后单独处理。工具及前端指定测试集均已执行。

## 环境与复跑

- 工作树为 `/Users/huhanwei/orca/workspaces/ai-native-R&D-platform/w22-regression`，分支 `RealHanweiHu/w22-regression`。Python 3.12.10、pytest 9.1.1、Ruff 0.16.10、Alembic 1.20.0、Node 25.8.1、pnpm 10.6.2、Next 16.3.3。Python 虚拟环境、Web 依赖及 Temporal 可执行文件通过符号链接借用。已核验 `pdos_next` 与 `pdos_agent_runtime` 分别从此工作树的 `server` 和 `packages/pdos-agent-runtime/src` 导入。
- 测试容器为 `pdos-next-test-20261002-f8fa25a2`，标记为 `f8fa25a2-f93b-4da1-b002-84766a45a347`，端点为 `127.0.0.1:59784/pdos_test`，PostgreSQL 16.14、pgvector 0.8.6，迁移版本为 `s0_0990`。私有状态在工作树的 `.local/w22-regression/runtime.json`，权限为 0600。使用 `create()` 创建角色和数据库，用 `read_state()` 与 `verified()` 核验容器 ID、端口、数据库名及表内标记。每次 pytest 和 alembic 都经过该入口。
- 测试期间私有 Temporal 开发服务监听 `127.0.0.1:60206`，使用内存持久化和命名空间 `pdos-next-m3-worker-d931-f8fa25a2`。测试也可通过本工作树的 `.local/tools/temporal` 启动自己的短时服务。收尾时此私有服务已停止；若在本环境复跑 Temporal 用例，需先恢复同地址和命名空间的私有服务。真实模型、生产和个人预览的环境变量未传入。
- 从工作树根执行 `.local/w22-regression/pytest.sh -q '<tests/...::test_name>'` 单跑服务端用例。对工具测试传 `../tools/tests/...`。用 `D931_DETACHED=1` 原样再跑，可在 `.local/w22-regression/clean` 的同提交独立 detached 检出复核。协调器于 21:15 将限额收紧到 2。21:16 停止原分片和复跑调度，保留已返回的逐项结果。后续入口有两把进程锁，逐项登记当前测试，600 秒时 faulthandler 输出堆栈，接近 15 分钟仍无结果时终止该测试进程组、记为 hang 并重新排队未执行项。
- 完整参数、工作目录、耗时、退出码和计数见 [commands.tsv](commands.tsv)。原始日志在工作树的 `.local/w22-regression/logs/`，私有连接串未收入报告。前端测试从 `web` 执行，`tsx` 使用本机已有的 `/Users/huhanwei/.npm/_npx/fd45a72a545557e9/node_modules/tsx/dist/loader.mjs`。
- 收尾时再次只读核验容器为 running、表内标记匹配，数据库为 `pdos_test`，Alembic 实际版本为 `s0_0990`。状态文件绝对路径为 `/Users/huhanwei/orca/workspaces/ai-native-R&D-platform/w22-regression/.local/w22-regression/runtime.json`。

## 命令、耗时及结果

共记录 **134 条**检查、分片、诊断及复跑命令。逐条记录包含启动时间、工作目录、完整参数、墙钟时间、运行器时间（有输出时）、退出码及逐节点计数。并行分片及复跑的耗时不可相加作为端到端耗时。最后两组因收尾停止，已返回的逐项结果仍保留。源记录位于工作树私有日志目录。[完整命令表](commands.tsv)

| 检查与命令 | 耗时 | 结果 |
| --- | ---: | --- |
| `server/.venv/bin/ruff check --config ruff.toml server tools --output-format concise` | 0.60 秒 | 失败，1,667 个文件共 6,017 条。server 5,990，tools 27。E501 4,272，I001 1,716，E701 16，F401 5，F841 4，E702 4。 |
| `server/.venv/bin/python tools/validate_contracts.py` | 0.09 秒 | 通过，87 个操作、105 个事件、70 个验收编号。 |
| 在临时目录复制 `contracts/` 和导出程序，运行 `server/.venv/bin/python .local/w22-regression/export/tools/export_contracts.py`，随后 `diff -qr contracts .local/w22-regression/export/contracts` | 8.188 秒 + 0.034 秒 | 导出 147 个载荷及实际 OpenAPI，目录逐文件一致。 |
| `server/.venv/bin/python .local/w22-regression/create_env.py`，并运行 `.local/w22-regression/alembic.sh current` | 307.23 秒 + 5.73 秒 | base → head → base → head 3/3 通过，之后查询返回 `s0_0990 (head)`，交接前再次只读核验用时 2.46 秒。 |
| `.local/w22-regression/pytest.sh --collect-only -q --continue-on-collection-errors tests` | 44.65 秒 | 收集 14,727 项，0 项收集错误。 |
| `.local/w22-regression/pytest.sh -q --tb=short ../tools/tests` | 首轮 13.28 秒，最终 20.30 秒 | 首轮 156 通过、1 失败；修订测试后全组 157 通过，0 跳过。 |
| `pnpm typecheck` | 102.54 秒 | 通过。变更测试后再次通过，耗时 5.71 秒。 |
| `pnpm lint` | 185.73 秒 | 通过，0 错误，1 警告。已有 `personal-preferences.test.mjs:108` 的未使用变量 `_views`。 |
| `node --test --test-reporter=tap --test-concurrency=3` 加全部 197 个 `*.test.mjs` | 117.43 秒 | 2,151 通过，0 失败、0 跳过。 |
| `node --import <tsx-loader> --test --test-reporter=tap --test-concurrency=2` 加 65 个 `*.test.ts` 及 3 个 `*.test.tsx` | 首轮 36.84 秒，复测 13.74 秒 | 含 TAP 父子项共 910 项。首轮 896 通过、14 失败，修订测试后 909 通过、1 失败，0 跳过。 |
| `pnpm build` | 112.27 秒 | 离线生产构建通过，静态生成 32/32。Next 的 `NEXT_FONT_GOOGLE_MOCKED_RESPONSES` 钩子从安装包读取实际 Geist 与 Geist Mono 拉丁字体文件。 |

首次直接调用 pnpm 的 typecheck 和 lint 均在脚本启动前因自动安装检查退出。后续命令使用 `npm_config_manage_package_manager_versions=false npm_config_verify_deps_before_run=false`，沿用已安装依赖。构建时关闭遥测，未部署。

## 产品问题与复现命令（按影响）

| 严重度 | 受影响功能 | 最小复现 |
| --- | --- | --- |
| 高，协调器报告 D943 已修复 | 整 run 撤回记录的两个范围外键缺失，候选数据库不能实施 ORM 中对应的关系约束。 | `.local/w22-regression/pytest.sh -x -q tests/core/test_trusted_source_work.py::test_migration_matches_orm_and_test_guard` |
| 中，单跑与独立检出均复现 | 已有资格的人直接保存制造准备指示书返回 422。P241 同一事务生成确认凭据后，仅将含凭据的新 payload 传给领域服务，原 command 的 payload 仍缺凭据，制造服务的完整载荷相等检查拒绝了请求。原测试期待 409 也已过时。 | `.local/w22-regression/pytest.sh -x -q tests/manufacturing/preparation_transactions/test_transactions.py::test_current_manufacturing_first_save_history_unknown_and_common_rollback` |
| 中 | 复验准备上下文给出当前模型不能调用的资料读取工具。 | `PYTHONPATH=server:packages/pdos-agent-runtime/src server/.venv/bin/python docs/reports/evidence/w22-regression-20261210/repro_verification_guidance.py` |
| 中，已知环境差异 | macOS 端经 Docker 映射端口执行注册来源搜索，独占仍超过查询 p95 的 0.300 秒门槛。 | `.local/w22-regression/pytest.sh -x -q tests/agent/enterprise_search/test_recovery_pg.py::test_registered_family_search_and_authority_batch_stay_constant_sql_and_under_one_second` |
| 低 | 项目阶段历史和运行追踪正文增加原始版本或运行编号。 | 从 `web/` 执行 `node --import /Users/huhanwei/.npm/_npx/fd45a72a545557e9/node_modules/tsx/dist/loader.mjs --test --test-name-pattern 页面正文 src/lib/display-hygiene.test.ts`。 |

### 复验准备的独立复现

中等影响。复验准备上下文要求先调用 `assistant.materials.read`。P219/D792 生效后的主图只披露 `workspace.inspect`，材料读取需选择 `assistant_materials`。按上下文原样发起调用的合成提供方拿不到候选。在独立试验检出中只修订合成提供方的材料读取调用，保留原断言，原生丢失响应恢复用例通过（127.14 秒），随后整个复验准备文件 6/6 通过（623.03 秒）。实测 6 条复验用例的同类候选列表为空；逐用例复跑见 Python 表。原提示来自 `8cc14b06`，与其不相容的工具门面在 `4b257b2a` 集成，随后在 `b42c7ca5` 完成 P195 A/B。

在仓库根运行 `PYTHONPATH=server:packages/pdos-agent-runtime/src server/.venv/bin/python docs/reports/evidence/w22-regression-20261210/repro_verification_guidance.py`。相同提交的两个检出都返回“提示包含旧名、披露不含旧名、新门面已披露”，退出 1。复现只构造合成上下文并检查注册表，不使用数据库或模型。

### 协调器已修复的问题

| 原提交上的测试 | 类别和原因 | 后续处理 |
| --- | --- | --- |
| `tests/core/test_trusted_source_work.py::test_migration_matches_orm_and_test_guard` | 产品缺陷。P271 的 `s0_0989`（`8761c432`）漏建 `fk_run_reverted_records_category` 和 `fk_run_reverted_records_category_product` 两个范围外键，真实库与 ORM 不一致。 | 协调器报告 D943 通过后续迁移 `s0_1000_run_revert_scope_fks.py` 修复。 |
| `tests/core/test_storage_schema_drift_pg.py::test_storage_schema_copies_match_the_live_functions_or_are_listed` | 过时的检查清单。`s0_0987`（`d3e0e7fa`）和 `s0_0988`（`98f835c5`）修改了 `assert_project_status_update`。 | 协调器报告 D944 已将旧副本摘要 `4c7a86edfb7eb590` 登记到 `SUPERSEDED`。 |

两项均在未执行清单中，后续修复由协调器提供。本次不将其计入本地 32 项失败或已通过数。

## 失败分类与修订后验证

Python 单跑、独立检出与分类见 [python-failures.tsv](python-failures.tsv)。前端每个失败名称对应的复跑命令见 [web-failures.tsv](web-failures.tsv)。Ruff 的逐文件诊断见 [ruff.txt.gz](ruff.txt.gz)。

| 测试 ID 或检查 | 类别 | 原因、引入提交与处理 |
| --- | --- | --- |
| `tools/tests/test_xiaopai_context_admission.py::test_production_prefix_rejects_old_profiles_and_admits_large_lower_bounds` | 陈旧断言 | P253/D853 已退役内部承诺读取（`68c98db0`），P219 的门面工具更改生产前缀（`4b257b2a`），P266 将上限调整为 9,100。原用例把旧工具数 39 等同于生产前缀。保留对底层工具的核验，增加对生产门面、工具数与准入 token 上限的断言。原提交的单跑和独立检出均失败，修后工具组全过。 |
| `test_generic_candidates.py::test_d712_candidate_delivery_ratchet_only_decreases` | 陈旧断言 | P253/D853 在 `68c98db0` 将内部承诺命令移出活动载荷，随后删除了临时的 `RETIRED` 集合。移除对失效属性的访问后，原阈值继续覆盖全部活动命令，实测 18 项、上限 19。文件复测 6/6。 |
| `test_assistant_depth_temporal_pg.py::test_public_fast_then_deep_same_session_uses_actual_claim_limits_and_idempotent_replay` | 陈旧断言 | P241 在 `72eb8698` 将快查允许的搜索从一次增至两次。原用例的第二次搜索成功，运行随之正常完成。修订用例实际发起第三次搜索，验证第一次和第二次成功、第三次受限，保留抽取来源上限、深入查和幂等断言。修改后实际 PG/Temporal 用例 1/1，pytest 用时 333.86 秒。 |
| `test_interfaces_pg.py::test_refusals_without_role_change_confirmation_or_member` | 陈旧断言 | P241（`72eb8698`）允许具名人本人单步提交 T1。首轮、单跑与同提交独立检出均返回 200，旧断言要求 409。修订后验证真实回执并用于版本守卫，保留角色、成员资格和内容校验，整文件 4/4（25.54 秒）。 |
| `definition-draft-actions.test.tsx` 的恢复、401/403、409/503、旧成功状态及存储失败用例 | 陈旧断言 | P242、D809/U6 用业务语言表述操作；`c62cad34` 将按钮文字改为“核对上次保存的结果”。更新测试选择器，保留同一请求体重放、凭据拒绝后的隐藏、回执比对及禁止自动重发断言。 |
| `project-work.test.ts` 的成果来源、G0 建任务、任务命令及计划来源 4 项 | 陈旧断言 | P245 在 `2259fc19` 明确人工任务、已提供成果和周报的来源可选。更新可空情景，继续验证显式原件版本、任务版本、G0 固定引用形状、成果读取集和计划来源的匹配。两份前端修订文件合跑 56/56。 |
| `web/src/lib/display-hygiene.test.ts::页面正文不再新增原始 JSON、编码兜底、记录版本号和编号` | 产品展示回归，低 | `d7698eb8` 新增阶段历史正文 `v{h.baseline_plan.revision}`，同文件命中 7 处、上限 6；`4a1e0a0f` 在运行追踪输出 `{trace.run.run_id}`，同文件命中 1 处、上限 0。P259 允许诊断编号，D849 的正文约束仍在生效。保留原断言及基线。复现命令为 `cd web && node --import <tsx-loader> --test --test-name-pattern '页面正文' src/lib/display-hygiene.test.ts`。 |

**逐项 Python 分类。** 首轮 32 个服务端失败和 1 个工具失败均在下表。15 项取得单独复跑结果，14 项取得同提交独立检出的复跑结果。18 项在停止时仍缺单独复跑。标为 suspected 或 unresolved 的项目保留为集成复核项，尚未证实产品或环境根因。[逐项原因、证据与处理](python-failures.tsv)

| 测试 ID（服务端工作目录或相对工具路径） | 分类 | 单跑 / 独立检出 | 相关提交 |
| --- | --- | --- | --- |
| `../tools/tests/test_xiaopai_context_admission.py::test_production_prefix_rejects_old_profiles_and_admits_large_lower_bounds` | stale test | 失败 / 失败 | 68c98db0 / 4b257b2a |
| `tests/agent/enterprise_search/test_action_footprint_temporal_pg.py::test_child_new_private_context_cannot_become_a_shared_candidate_through_special_guard` | stale scripted read; verification guidance affected | 失败 / 失败 | 4b257b2a / b42c7ca5 (P219/D792) |
| `tests/agent/enterprise_search/test_action_footprint_temporal_pg.py::test_private_native_target_preserves_explicit_citations_without_binding_uncited_context` | stale scripted read; verification guidance affected | 失败 / 失败 | 4b257b2a / b42c7ca5 (P219/D792) |
| `tests/agent/enterprise_search/test_assistant_depth_temporal_pg.py::test_public_fast_then_deep_same_session_uses_actual_claim_limits_and_idempotent_replay` | stale test | 失败 / 失败 | 72eb8698 |
| `tests/agent/enterprise_search/test_knowledge_dependencies_pg.py::test_artifact_dependency_update_keeps_answer_but_never_extracts_a_new_body` | environment/flake | 通过 / 无需复跑 | 未定位 |
| `tests/agent/enterprise_search/test_knowledge_retrieval_authority_pg.py::test_knowledge_dependency_sql_count_is_batched_and_warm_latency_under_one_second` | environment/flake | 失败 / 失败 | 未定位 |
| `tests/agent/enterprise_search/test_recovery_pg.py::test_registered_family_search_and_authority_batch_stay_constant_sql_and_under_one_second` | hang in overload; reproducible macOS latency failure | 失败 / 夹具失败 | 未定位 |
| `tests/agent/enterprise_search/test_relations_temporal_pg.py::test_registered_relationship_reaches_fixed_source_and_continues_without_new_search` | environment/flake suspected; unresolved | 失败 / 失败 | 未定位 |
| `tests/agent/enterprise_search/test_scope_business_pg.py::test_actual_other_project_issue_uses_its_own_source_and_current_object_scope` | environment/flake suspected; unresolved | 未执行 / 未执行 | 未定位 |
| `tests/agent/enterprise_search/test_verification_action_temporal_pg.py::test_actual_authority_changes_block_native_adoption_at_each_boundary[aux_permission-after_preparation]` | product bug in verification guidance; stale scripted read | 失败 / 失败 | 8cc14b06 (guidance), 4b257b2a / b42c7ca5 (facade) |
| `tests/agent/enterprise_search/test_verification_action_temporal_pg.py::test_actual_authority_changes_block_native_adoption_at_each_boundary[aux_permission-after_preview]` | product bug in verification guidance; stale scripted read | 未执行 / 未执行 | 8cc14b06 (guidance), 4b257b2a / b42c7ca5 (facade) |
| `tests/agent/enterprise_search/test_verification_action_temporal_pg.py::test_actual_authority_changes_block_native_adoption_at_each_boundary[aux_permission-before_preview]` | product bug in verification guidance; stale scripted read | 失败 / 失败 | 8cc14b06 (guidance), 4b257b2a / b42c7ca5 (facade) |
| `tests/agent/enterprise_search/test_verification_action_temporal_pg.py::test_actual_authority_changes_block_native_adoption_at_each_boundary[execution_version-after_preview]` | product bug in verification guidance; stale scripted read | 未执行 / 未执行 | 8cc14b06 (guidance), 4b257b2a / b42c7ca5 (facade) |
| `tests/agent/enterprise_search/test_verification_action_temporal_pg.py::test_actual_verification_chain_recovers_lost_responses_without_second_model` | product bug in verification guidance; stale scripted read | 失败 / 失败 | 8cc14b06 (guidance), 4b257b2a / b42c7ca5 (facade) |
| `tests/agent/enterprise_search/test_verification_action_temporal_pg.py::test_missing_count_interrupts_real_graph_and_only_explicit_answer_becomes_three` | product bug in verification guidance; stale scripted read | 失败 / 失败 | 8cc14b06 (guidance), 4b257b2a / b42c7ca5 (facade) |
| `tests/agent/enterprise_search/test_work_followup_temporal_pg.py::test_explicit_child_read_of_new_private_b_cannot_enter_a_shared_task_candidate[setup0]` | stale scripted read | 未执行 / 未执行 | 4b257b2a / b42c7ca5 |
| `tests/agent/enterprise_search/test_work_followup_temporal_pg.py::test_native_original_withdrawal_blocks_the_already_prepared_human_create[setup0]` | stale scripted read | 未执行 / 未执行 | 4b257b2a / b42c7ca5 |
| `tests/agent/enterprise_search/test_work_followup_temporal_pg.py::test_task_follows_real_answer_clarification_native_create_assign_and_fresh_work_state[setup0]` | stale scripted read | 未执行 / 未执行 | 4b257b2a / b42c7ca5 |
| `tests/agent/kernel/test_answer_outbox_pg.py::test_committed_answers_survive_process_exit_and_api_signal_failure` | environment/flake suspected; unresolved | 未执行 / 未执行 | 未定位 |
| `tests/agent/kernel/test_conversation_acl_pg.py::test_actual_private_cross_category_read_uses_owner_and_one_batch_then_revoke[native-history-boundaries]` | environment/flake suspected; unresolved | 未执行 / 未执行 | 未定位 |
| `tests/agent/kernel/test_eval_v0_history_state_pg.py::test_eval_v0_history_state_native_controls[CTX-05-F48000]` | stale fixture suspected; no confirming rerun | 未执行 / 未执行 | 95ba3ec4 (fixture generic wrapping); 4b257b2a (P219 facade) |
| `tests/agent/kernel/test_eval_v0_history_state_pg.py::test_eval_v0_history_state_native_controls[CTX-05-F64000]` | stale fixture suspected; no confirming rerun | 未执行 / 未执行 | 95ba3ec4 (fixture generic wrapping); 4b257b2a (P219 facade) |
| `tests/agent/kernel/test_eval_v0_history_state_pg.py::test_eval_v0_history_state_native_controls[CTX-06-F48000]` | stale fixture suspected; no confirming rerun | 未执行 / 未执行 | 95ba3ec4 (fixture generic wrapping); 4b257b2a (P219 facade) |
| `tests/agent/kernel/test_eval_v0_history_state_pg.py::test_eval_v0_history_state_native_controls[CTX-06-F64000]` | stale fixture suspected; no confirming rerun | 未执行 / 未执行 | 95ba3ec4 (fixture generic wrapping); 4b257b2a (P219 facade) |
| `tests/agent/kernel/test_eval_v0_history_state_pg.py::test_eval_v0_history_state_native_controls[CTX-07-F48000]` | stale fixture suspected; no confirming rerun | 未执行 / 未执行 | 95ba3ec4 (fixture generic wrapping); 4b257b2a (P219 facade) |
| `tests/agent/kernel/test_eval_v0_history_state_pg.py::test_eval_v0_history_state_native_controls[CTX-07-F64000]` | stale fixture suspected; no confirming rerun | 未执行 / 未执行 | 95ba3ec4 (fixture generic wrapping); 4b257b2a (P219 facade) |
| `tests/agent/kernel/test_evidence_subtask_temporal_pg.py::test_evidence_extract_settles_once_from_the_childs_verified_original` | unresolved between stale fixture and product bug | 未执行 / 未执行 | 未定位 |
| `tests/agent/kernel/test_extracted_claim_pg.py::test_a_row_reference_that_names_no_verified_row_is_refused[reference0-VALIDATION_FAILED-extraction_row_missing]` | fixture or environment failure suspected; unresolved | 未执行 / 未执行 | 未定位 |
| `tests/agent/kernel/test_generic_candidates.py::test_d712_candidate_delivery_ratchet_only_decreases` | stale test | 失败 / 失败 | 68c98db0 |
| `tests/change/execution/test_completed_formal_fulfillment_chain.py::test_current_default_owner_reads_completed_approved_formal_actions[launch_work0]` | hang | 未执行 / 未执行 | 未定位 |
| `tests/engineering/test_interfaces_pg.py::test_refusals_without_role_change_confirmation_or_member` | stale test | 失败 / 失败 | 72eb8698 |
| `tests/integrations/dingtalk/test_channel_temporal_pg.py::test_same_xiaopai_native_run_private_answer_group_share_and_lost_receipt` | stale call-count expectation suspected; unresolved | 未执行 / 未执行 | 未定位 |
| `tests/manufacturing/preparation_transactions/test_transactions.py::test_current_manufacturing_first_save_history_unknown_and_common_rollback` | product bug in direct human submission; original 409 expectation also stale | 失败 / 失败 | 72eb8698 (P241 auto-confirm) |

前端失败表逐项列出 14 个 TAP 项（含父子项），其中 13 项归于陈旧测试、1 项为可复现的展示问题。[前端逐项分类](web-failures.tsv)

## 共享主机负载与超时

19:25 观测到负载约 168，19:39 约 67。协调器在 21:15 测得 10 核主机负载 160、共享 Docker VM CPU 240%，并观察到 8 个与 pytest 有关的进程。21:21 的一分钟负载为 35。其后仍有波动，22:11 为 18、22:30 为 47、22:35 为 70；此时都已实施两个 pytest 进程的限额。22:40 再次过载，一分钟负载从 179.93 到 184.47；本工作树两个 pytest 进程在采样时分别占主机 CPU 1.0% 和 0.8%，该数值不包括 Docker VM 内的数据库执行。原 PID 55626 是多用例批次，已记录 53 个节点结果；其中注册族检索测试本身运行 1,061.17 秒才返回，超过单用例 15 分钟阈值，p95 为 7.008 秒，阈值为 0.300 秒。表内单列这一 hang。该时段的性能断言保留原值，归因参考单独复跑的结果。原单跑报告 532.37 秒，外层墙钟为 3,718.29 秒，失败于评审者资格前置。原独立检出报告 20.51 秒，外层墙钟为 2,515.58 秒，失败于试制开工时间守卫。这两次没有重现相同的耗时断言。D50 的同一 macOS 路径在独占时已有 0.416 / 0.287 / 0.314 / 0.472 秒 p95；当时 Linux 回环路径四项达标，见 [D50 记录](../w10-d50-full-regression-20261126/handoff.md)。

本次专用单跑第 600 秒输出堆栈，正在 `seed_project_population` 创建合成项目，通过 psycopg 等待事务提交；尚未开始计时查询。当时本隔离库有 1 个活动事务，采样未发现阻塞它的会话。单跑在硬时限前返回，调用耗时 732.75 秒，命令用时 800.66 秒，最终 p95 为 0.496 秒，仍高于 0.300 秒。按中等影响记录本机稳定复现的性能缺口；当前提交没有 Linux 同机对照。紧接着独占复跑知识依赖 SQL/延迟用例，调用 8.46 秒、整条命令 17.76 秒，通过，确认前批次并发写入影响了读快照。21:23 单次采样中，PostgreSQL 与主机时钟仅差约 0.3 毫秒。

22:21，正式变更履行链 `tests/change/execution/test_completed_formal_fulfillment_chain.py::test_current_default_owner_reads_completed_approved_formal_actions[launch_work0]` 连续 895.97 秒未返回。600 秒堆栈只留下 SQLAlchemy 类型处理帧，具体阻塞原因未定位，集成树仍需单跑。看门狗终止该进程组，保留已得结果，其余 9 个未执行节点曾重新排队，收尾时仍没有结果。

## 未提交的测试修改

- `server/tests/agent/kernel/test_generic_candidates.py`
- `server/tests/agent/enterprise_search/test_assistant_depth_temporal_pg.py`
- `server/tests/agent/enterprise_search/verification_action_harness.py`
- `server/tests/engineering/test_interfaces_pg.py`
- `tools/tests/test_xiaopai_context_admission.py`
- `web/src/features/categories/product/definition-draft-actions.test.tsx`
- `web/src/lib/project-work.test.ts`

七个文件均为测试或测试夹具。复验准备夹具的修改与通过 6/6 的试验检出逐字节一致。历史状态搜索参数的试验修订没有运行，未纳入此清单或主工作树。产品实现与迁移保持候选提交版本。工作树的 `web/node_modules` 为本次借用依赖的链接。
