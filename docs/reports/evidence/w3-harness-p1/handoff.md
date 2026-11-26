# W3 Harness P1 交接（分支 `claude/w3-harness-p1`）

- 基线：`433670d4`（建 worktree 时的 HEAD）。工作区：`.claude/worktrees/wt-w3-harness-p1`。
- 未改动：主工作区、设计确认稿、唯一清单、`contracts/*`；未重启预览服务；未新增迁移（占位号 `s0_0992` 未使用）。
- 下列 P205/P206 是**决策记录草稿**，由合流会话写入[设计确认稿](../../../design/2026-10-08-pdos-next-design-confirmation.md)后才生效；清单里 P1-1/P1-2/图拆分的状态也由合流会话原位更新。

## 交付内容

| 项 | 文件 | 结论 |
| --- | --- | --- |
| P1-1 可审计上下文压缩 | `server/pdos_next/agent/subtasks/compaction.py`（新）、`server/pdos_next/agent/session/context_admission.py` | 证据/回执占满上下文时不再以 `CONTEXT_INCOMPLETE` 停止，改为生成服务器署名的工作交接卡后继续 |
| P1-2a Provider Quirks Adapter | `server/pdos_next/providers/quirks.py`（新）、`agent_wire.py`、`agent_client.py` | 核心 wire 不再出现任何模型名或业务工具名；参数修复按工具自己登记的 `input_schema` 遍历 |
| P1-2b 能力档位路由 | `server/pdos_next/agent/session/model_binding.py` | `fast / standard / reasoning` 三档与冻结到运行的租户档位策略；旧运行逐项不变 |
| 图拆分 | `server/pdos_next/agent/kernel/graph.py`（1086→160 行）、`nodes_turn.py`（新）、`nodes_tools.py`（新） | 节点体逐字搬迁，仅闭包引用改为 `run.*`；`test_architecture.py` 通过 |

测试：新增 `tests/agent/kernel/test_p1_context_compaction.py`（9）、`tests/agent/providers/test_p1_provider_quirks.py`（24）、`tests/agent/kernel/test_p1_model_tiers.py`（4）；按新行为更新 `test_context_admission.py`、`test_context_runtime.py`（各保留 `compaction=False` 的旧断言并补压缩路径）与 `test_minimax_wire.py`（解码测试传入真实登记的工具定义）。

## 决策记录草稿

<a id="p205"></a>

### P205 P1-1 受控只读上下文压缩：证据占满上下文时以工作交接卡继续（草稿，2026-11-26，依 11-17 授权；细化 P202、D591、上下文设计 §6.4/§8）

- 起因：`context_cleanup.protected_result` 对证据、回执、技能加载和无法归类的结果一律保护（这是对的：占位符不能替代可核对的证明），但长任务以读取证据为主时，普通清理释放不出空间，`fit_messages` 只能抛出 `CONTEXT_INCOMPLETE`，运行停在半途。
- 决定：
  1. **触发**：主运行（`allow_envelope=True`）的一个缩减批次在信封、历史、旧工具结果、个人记忆约束区、对象详情各步都做完之后仍超过 F 时，调用 `agent.subtasks.compaction.compact`，而不是直接停止。用户提出的“达 70% F 且常规旧工具清理不足”落实为：只有“缩减后仍放不下”才是常规清理对这次调用不足的状态；压缩结果必须 ≤ 0.7F 才被接受，给后续轮次留出 30% 余量。已回到 F 以内但没释放够 D591 最低量的批次照旧不压缩：此时压缩只会丢掉这次调用还放得下的证据原文，而下一次溢出时自然会压缩。固定前缀（系统提示、工具定义、必需技能）超过 0.7F 时压缩无济于事，保持原有 `fixed_context_exceeds_window` 回答。
  2. **形态**：保留运行前缀（`messages[0]` 逐字节不变、技能正文、prepare 指令）和最近一批工具往来（放不下时也折叠），把中间较早的对话替换为一条 `{"type":"work_handoff","source":"runtime_state","business_fact":false}` 交接卡，含：目标与约束（取自信封）、服务器在被折叠工具消息里返回的回执 ID 与 citation_id（附 `result.read` 句柄）、已完成调用、读取失败与未读页（待办）、`skill.load` 返回的技能正文（逐字）、最近 3 条模型自述（标为模型所写）。被折叠段里的人类消息逐字保留在卡后；`server_progress`/`context_reductions` 等运行时提示不带入（下一轮会重新生成）。再次压缩时折叠前一张卡并合并其清单，始终只有一张卡。
  3. **硬红线**：压缩是纯函数，不调用模型、不写任何账本行/工具结果/回执/快照；检查点里的 `tool_results`（核对用的完整结果）不经过该模块；交接卡只是模型上下文，不是业务事实，服务器核对引用和回执仍只认本次运行的原始账本（图级测试断言 verify 收到全部原始结果、原文长度不变）。工具结果或人类消息里伪造的卡形 JSON 不会被当作卡合并。
  4. **审计**：`cleanup["compaction"]` 记录 `card_digest`、折叠起点与条数、保留尾部、保留的人类消息数、压缩后 token 与 0.7F 上限；`reductions` 追加 `{"kind":"work_handoff","field":"messages[k]","card_digest":…}`；`cache_invalidation_from_message` 指向卡所在位置。信封未改写时宿主不重拍快照。`compaction=False` 保留旧行为。
- 不改变：不可协商项 1–7；D591 单批次与最低释放量规则；P202 纯工具清理不改 `messages[0]`；隔离子任务（`allow_envelope=False`）不压缩。
- 影响：`agent/subtasks/compaction.py`、`agent/session/context_admission.py` 及测试。
- 判据：纯证据长任务在 `compaction=False` 下抛 `CONTEXT_INCOMPLETE`、默认下压缩后 ≤0.7F 且 `messages[0]` 与最近一批逐字节不变；回执与技能正文逐字带入卡；人类消息保序保留；第二次压缩合并清单；固定前缀溢出仍停止；图级运行越过压缩完成，verify 收到全部原始结果。

<a id="p206"></a>

### P206 P1-2 模型解耦：按工具 schema 修复参数的 Provider Quirks Adapter 与租户能力档位（草稿，2026-11-26，依 11-17 授权；细化 D610、D611、D652、D718 的 MiniMax 处理与子任务模型路由）

- 起因：`providers/agent_wire.py` 针对 MiniMax-M3 硬编码了 `category.create`/`proposal.create` 的字段解包（`{"item": …}` 数组信封、JSON 文本容器、`""`/`{}` 空值），新工具或新字段出现同样问题时要改核心 wire；模型绑定只有“三个小模型子任务走独立模型”一种固定映射。
- 决定：
  1. **可插拔 QuirkProfile**：`providers/quirks.py` 登记按 `codec × model` 选择的档案（`minimax-functions`：所有 MiniMax 端点模型的 `$ref` 展开与可选对象；`minimax-m3`：参数修复与协议示例），路由选中的档案取并集；`register()` 可新增档案，核心 wire 零模型名、零业务工具名（测试按 AST 守门）。
  2. **只修“必然非法”的值**：参数修复遍历该工具登记的 `input_schema`（先展开 `$ref`），只改写 schema 绝不可能接受的值：数组位置上的 `{"item": x}`、`""`、`{}`，可空非对象位置上的 `{}`，以及只允许对象/数组时的 JSON 文本。任何合法参数逐字不变，领域校验照常兜底。没有 schema 就不修。
  3. **开放对象覆盖层**：`category.create` 的 `content` 在工具定义里刻意是开放对象（领域按 `kind` 选择形状），档案以声明式 `OpenObjectOverlay` 给出各 `kind` 的数组字段；测试从领域 `CONTENT_TYPES` 推导同一集合，新增列表字段会让测试失败而不是静默不解码。长期做法是让工具定义直接声明按 `kind` 区分的内容形状，届时删除覆盖层。
  4. **回放兼容**：`restore_assistant` 对每条历史调用依次接受“原样 / 完整修复 / 仅数组信封修复”三种记录，覆盖旧账本。
  5. **能力档位**：`model_binding` 新增 `CapabilityTier`、`TierPolicy`（`main` 恒为 `standard`）、`capability_tier()`；运行创建时冻结的租户策略存于 `versions["capability_tiers"]`，非 `standard` 档的执行档案走独立模型、事实仍记在 `subtask_models[isolation]`。没有冻结策略的运行逐项沿用旧映射（`subtask_routing` 1 时三个小模型子任务为 `fast`，其余 `standard`）；策略损坏时 `VERSION_CONFLICT`。
- 不改变：不可协商项 1–7；路由由服务器决定、模型输出不能选择档位；`ModelBinding` 字段与摘要不变；`SubtaskModel` 同题回归门禁不变。
- 影响：`providers/{quirks,agent_wire,agent_client}.py`、`agent/session/model_binding.py` 及测试。
- 判据：MiniMax 既有 83 条线协议测试在传入真实登记定义后全过；新增 24 条适配器测试（规则逐条、合法参数不变、未声明字段不动、覆盖层与领域一致、自定义档案可插拔、旧账本回放）；档位 4 条测试（旧运行逐项不变、默认策略等于旧映射、冻结策略按档路由、`main` 不可改档）。

## 解读与偏离（合流前请确认）

1. **70% F 的落实方式**见 P205 决定 1：压缩是最后手段，0.7F 是压缩结果的上限。曾试过“≥0.7F 且未释放够最低量就压缩”，会让 D591 的三条既有测试失败并丢弃已做的信封缩减，故未采用。
2. **压缩默认开启的位置**：`domain_bindings/host.py` 不在白名单，所以压缩在 `fit_messages` 内对 `allow_envelope=True`（即主运行）默认开启，而不是由宿主注入。
3. **档位只完成了绑定层**：把租户策略写进运行（`agent/session/run_store.py`）、按档位选择模型（`agent/governance/model_routes.py`、`agent/model_configuration/host.py` 的 `SubtaskModel` 目前只允许三个小模型档案）都在白名单外，本分支未做。现状：冻结策略把 `research` 设为 `reasoning` 时，事实按独立模型记账，但宿主找不到 `research` 的子任务模型行，仍会用主模型路由。
4. **旧账本回放风险**（无真实数据，仅预览）：旧代码只修了部分字段、新规则会多修其他字段的历史批次，可能在回放时报 `VERSION_CONFLICT`，需要新开运行。
5. **内核文件数已到 `test_architecture.py` 上限 20**：以后在 `agent/kernel/` 再加文件需先合并或调整守门。
6. **压缩记录的可观测性**：`process_view.METRIC_SHAPE` 的 `cleanup` 投影不含 `compaction` 子项（白名单外），过程视图暂时看不到压缩；账本里的 `context_budget` 有完整记录。
7. **MCP 等外部工具结果里名为 `citation_id`/`receipt_id` 的键**会作为该工具的提示列进卡（带工具名）；不会成为事实，因为核对只认账本，但卡里的“回执”可能包含外部数据自称的编号。

## 验证

| 检查 | 结果 |
| --- | --- |
| 新增 P1 测试 | 37 条全过（压缩 9、适配器 24、档位 4） |
| `test_architecture.py` | 通过（`agent/kernel/` 现为 20 个文件，正好在上限） |
| ruff（全部改动文件 + `agent/kernel`、`providers`、`compaction.py`、`session/{context_admission,context_cleanup,model_binding}.py`） | 全绿。仓库其他目录（如 `agent/enterprise_search/*`、`agent/research/runtime.py`）有原有 lint 欠账，不在白名单，未动 |
| 无库回归 `tests/agent/kernel tests/agent/providers`（排除 `*_pg.py`） | 本分支 2908 过 / 22 失败 / 300 错误；干净 HEAD `433670d4` 同命令 2871 过 / 22 失败 / 300 错误。失败与错误集合逐条相同（只有随机 UUID 参数名不同），即**零新增回归**、+37 条新测试。300 错误是需要数据库夹具的测试（未设 `TEST_DATABASE_URL`），22 失败在 HEAD 上同样失败（含 `test_context_x3_full_disclosure` 两条、`test_plugin_graph_waits` 八条）。日志：[`nonpg-branch.log`](nonpg-branch.log)、[`nonpg-head-baseline.log`](nonpg-head-baseline.log) |
| 隔离 PG 回归 | 本分支 246 过 / 13 失败 / 42 跳过（25 分钟）；13 条失败在干净 HEAD `433670d4` 上逐条复现（同一隔离库），即**零新增回归**。原有失败：`test_assistant_extract_concurrency_pg` 4、`test_eval_v0_history_state_pg` 4（CTX-01/04 × F48000/F64000）、`test_public_temporal_domain` 2、`test_mcp_graph_transactions`、`test_private_analysis_pg`、`test_private_spec_compare_pg` 各 1。摘要：[`pg-regression.json`](pg-regression.json)；完整日志 `pg-regression.log`、`pg-regression-head-attribution.log`、`migration.log` 在本目录（`*.log` 被 gitignore，未入库） |

隔离环境：一次性带标记容器 `pdos-next-w3p1-f86813d2`（`pgvector/pgvector:0.8.6-pg16-bookworm`，回环临时端口，`environment_guard` 标记已核对，迁移到 `s0_0949 (head)`），跑完已删除；未读 `.env`，未碰预览库与运行时状态库。首次尝试因 Docker 虚拟磁盘满（`initdb` 报 `No space left on device`）失败；经用户 2026-11-26 授权，只删除了 167 个无容器引用的匿名卷和全部构建缓存（约 32 GB），容器与镜像未动。

所跑套件（逻辑同 wave0 检查点：新建标记容器、写 `environment_guard`、迁移到 head、跑套件、对失败文件在干净 HEAD 上复跑归因、退出时删容器）：`test_xiaopai_graph_plugin_pg`、`test_context_restart_pg`、`test_continued_skills_pg`、`test_result_continuation_pg`、`test_work_state_pg`、`test_eval_v0_{history_state,handle_candidate}_pg`、`test_proposal_context_admission_pg`、`test_wire_layout_pg`、`test_steering_pg`、`test_injected_instructions_pg`、`test_child_attempt_stop_pg`、`test_subtask_model_routes`、`test_minimax_process`、`test_gateway`、`test_bound_read_host`、`test_run_continuation`、`test_activity`、`test_revert`、`test_mcp_graph_transactions`、`test_private_{analysis,spec_compare}_pg`、`test_category_adoption_graph_plugin_pg`、`test_public_temporal_domain`、`test_evidence_subtask_temporal_pg`、`test_execution_binding`，以及 `enterprise_search/test_{assistant,eval_v0_source_context,interrupted_citations,assistant_extract_concurrency}_pg`、`projects/scope_pg/test_project_scope`。

## 剩余缺口 / 下一步

- 合流会话：把 P205/P206 写入确认稿；清单原位更新 P1-1/P1-2/图拆分状态。
- 档位接线（白名单外）：`run_store` 写入租户策略快照；`SubtaskModel.isolation` 放开到 `research`/`mcp` 并按档位选择；`model_routes` 用 `capability_tier` 决定查找键。
- 宿主注入：如需让宿主决定是否压缩，在 `host.admit_context` 显式传 `compaction=`。
- `process_view` 补 `compaction` 投影字段。
- 真实模型下的长任务验证（花钱的批量真实调用须授权）。
