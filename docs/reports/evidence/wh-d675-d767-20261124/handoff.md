# W-H 交付说明：D767 原件生命周期覆盖修复、D675 `my_work.read` 工具与 D35 `<3s` 冲刺（2026-11-24）

- **工作树与分支**：`.claude/worktrees/wt-w2-d675-d767`（`agy/w2-d675-d767`，基于 `agy/w2-polish-contracts` `62fc17ac`）
- **冲突边界**：零触碰主工作区（避开在途 D757 与前端 UI 会话改动）、零触碰 `web/`、零触碰 `tasks/ai-native-integrated-todo.md` 与 `docs/design/2026-10-08-pdos-next-design-confirmation.md`、零新增 Alembic 迁移（schema 仍为 `s0_0949`）；在 `command_usage.json` 仅新增按字母序排列的独立键 `"my_work.read"`。

---

## 一、D767（P1）：修复 `test_original_lifecycle_integration.py` 全部 21 处 `reference_count=None` 失败

### 根因
`server/pdos_next/originals/lifecycle/access.py` 中的 `schema_covered(s)` 查询 `pg_class` 时包含 `relkind IN ('r','p','v','m','f')`，并在遇到任何未入目录的对象/列时 fail-closed 返回 `False`（导致 `reference_count` 降级为 `None`、生命周期删除/归档守卫拒绝放行）。在 `s0_0949` 上存在 3 处未入目录的合法 schema 变更：
1. `s0_0941_inbox_reminders.py` 新增只读 `security_invoker=true` 视图 `personal_inbox_reminders`（不在 ORM `Base.metadata.tables` 中）。
2. `s0_0948_answer_outbox.py`（W-B）新增表 `agent_answer_outbox`。
3. `s0_0948_answer_outbox.py`（W-B）为 `agent_run_inputs` 新增列 `waiting_turn_id`。

同时，三项既有契约单测要求 `set(COVERED_COLUMNS) == set(models.Base.metadata.tables)`，因此视图不能直接混入 `COVERED_COLUMNS`。

### 改动
- `server/pdos_next/originals/lifecycle/catalog.py`：
  - `COVERED_COLUMNS["agent_run_inputs"]` 补充 `"waiting_turn_id"`。
  - `COVERED_COLUMNS` 补充 `"agent_answer_outbox": ("input_id", "tenant_id", "next_attempt_at")`，保持与 `Base.metadata.tables` 精确 1:1 对齐。
  - 新增独立常量 `COVERED_VIEWS`，登记只读视图 `"personal_inbox_reminders"` 的全部 15 列。
- `server/pdos_next/originals/lifecycle/access.py`：
  - `NON_CONSUMING` 补充 `"agent_answer_outbox"`。
  - `schema_covered(s)` 改为同时读取 `c.relname, a.attname, c.relkind`：仅 `relkind == 'v'` 对照 `COVERED_VIEWS` 校验，其余 `relkind IN ('r','p','m','f')` 严格对照 `COVERED_COLUMNS` 校验；未审阅视图、视图新增列以及物化视图（`'m'`）一律 fail-closed。
- `server/tests/categories/preproject/test_m3_lifecycle_catalog.py` 与 `server/tests/originals/test_original_lifecycle_integration.py`：
  - 更新目录测试桩为 `(table, col, relkind)`，补充未登记视图、视图多列、物化视图 `'m'` 的负向单测及真实 PostgreSQL DDL 回滚集成用例（`unknown_view`、`unknown_matview`）。

### 验证
- 隔离 Docker PostgreSQL（`127.0.0.1:56030/pdos_test`，`s0_0949`）：
  - `tests/originals/test_original_lifecycle_integration.py`（29/29）+ `tests/categories/preproject/test_m3_lifecycle_catalog.py::test_pg_actual_coverage_fails_closed_on_missing_or_extra_table`（1/1）+ `tests/originals/test_lifecycle_guard_repair_pg.py`（2/2）= **32/32 通过**。
- 非 DB 目录与注册表单测（`test_m3_lifecycle_catalog.py -k "not pg and not setup"`、`test_combined_registries.py`）：全部通过。

---

## 二、D675：小Pai 个人跨项目待办/承诺/关注只读工具 `my_work.read`

### 设计与实现
- 新增 `server/pdos_next/agent/domain_bindings/personal_work_reads.py`（`PersonalWorkReadInput`、`PersonalWorkReads`、`PROJECTION = "personal-work-read/v1"`）：
  - 支持 7 个单队列（`tasks`、`receive`、`verify`、`commitments`、`received`、`decide`、`external`）及 `all` 总览模式；支持可选 `category_id` / `project_id` 缩窄范围（严禁放大超出当前 run scope）；单队列支持 `cursor` + `page_size` 分页，防伪造/跨队列游标。
  - **强身份与权限绑定**：所有查询均在 `run_store` 可重复读 RLS 快照中强制绑定服务端持久化人类 `run.requester_id`（schema 拒绝模型传入 `person_id` / `owner_id` / `tenant_id` / `actor_id`），要求 `scope.isolation == "main"` 且 `"internal"` 在 `run.data_categories` 中，执行前后双重 `store.authority` 与 `check_run_binding` 核验。
  - **隐私保护**：当 `not run.private_context` 时，同时过滤私有项目/产品/任务与私有提案（`Proposal.effective_visibility == "category"`），只返回布尔标记 `private_items_excluded`，不泄漏任何私有标题或数量。
  - **可重放与陈旧检测**：`restore()` 忽略 `as_of` 时间推进，但业务内容有任何变化即抛出 `SOURCE_STALE`。
- `server/pdos_next/agent/domain_bindings/tools.py`、`native_registration.py`、`command_usage.json`：
  - 将 `my_work.read` 注册为只读可并发工具（`tier: READ`、`taint: trusted`、`isolations: {"main"}`、`scope_requires: ()`、`allowed_scope_echo_fields: {"category_id", "project_id"}`、`allow_null_scope_echo: True`），个人/品类/项目主对话均可见，5 类隔离子任务隐藏。
- 测试：`server/tests/agent/kernel/test_personal_work_reads.py`（新增）、`server/tests/agent/kernel/test_personal_work_reads_pg.py`（新增）、`server/tests/agent/kernel/test_tool_scope_disclosure.py`（更新）。

### 验证
- 核内/契约/工具公开单测（`test_personal_work_reads`、`test_tool_scope_disclosure`、`test_command_usage`、`test_disclosure`、`test_tool_parameter_definitions`、`test_m3_skill_contracts`）：**105/105 通过**（ruff 后复跑精简组 **93/93 通过**）。
- 隔离 Docker PostgreSQL 集成测试（`test_personal_work_reads_pg.py`）：**2/2 通过**（覆盖跨项目任务/接收/验收/承诺/收件/决策、同租户他人隔离、分页与伪造游标拒绝、`restore()` 陈旧检测、私有提案 `effective_visibility` 分享前后与 `private_work` 私有项目过滤/放行、品类绑定 run 越界拒绝）。

---

## 三、D35 `<3s` 冲刺：17 项全分派计划物化压至 `1.735s–1.926s`

### 瓶颈消除（保留全部锁、RLS、幂等、审计、延迟约束与回滚守卫）
针对 W-A 交接指出的核心 SQL 冗余（`definition_revisions` 183 次、`request_keys` 142 次、`action_receipts` 106 次、`categories` 90 次、`projects` 73 次、`products` 63 次及 `audit_entries`/`outbox_events`/`work_task_*` 122 次），在以下模块实施受 epoch 守卫的批内复用：
- `server/pdos_next/core/request_proof.py`：新增 `scope_objects`、`source_epoch`、`business_epoch`、`project_epoch`，仅在对应真实写操作/flush/rollback 时推进（纯 `confirmations` 写入不污染 `business_epoch`）。
- `server/pdos_next/core/service.py`：
  - `require_access` / `command_scope` 在已持共享锁且目标表未改动时复用 `proof.scope_objects` 中的 `Category` / `Product`。
  - `execute()` 在锁已预先持有时省去重复的锁后 `RequestKey` / `Receipt` 二次探测。
  - `remember_key()` 改为 `INSERT ... ON CONFLICT DO NOTHING RETURNING id`（首次写入单条 SQL，冲突时回查）。
  - 在激活批上下文中消费批量预检的 `absent_request_keys`，跳过全新未提交计划/任务 UUID 的冗余 `Receipt` 意图扫描（以 `seen_intents` 防批内重复），并对批内已证实非候选命令跳过 `intake_candidates.check_command`。
- `server/pdos_next/domain/projects/service.py` & `npi/execution.py`：
  - `activate(..., new_plan=True)`（`unlock_stage_tasks` 保持 `new_plan=False`）；批上下文缓存 `project`（受 `project_epoch` 守卫）、`plan`、`proposal`、`plan_tasks`、`created_tasks`、`followed_by_actor`、`seen_intents`、`fact_atom_verified`（仅在 `SET CONSTRAINTS work_fact_atom IMMEDIATE` 成功后置位）；单条批量 SQL 预检子命令 `RequestKey` 与 `AgentEvent` 候选集。
- `server/pdos_next/domain/projects/work/{plan_sources,owner,service,notify}.py`：
  - `plan_sources.py` 复用批内 `plan_tasks`/`plan`/`proposal`，并按 `(pid, proof.source_epoch, digest(basis["sources"]))` 缓存 `sources_current()` 校验。
  - `owner.py` 受 `project_epoch` 守卫复用已锁 `project`，并在 `SET CONSTRAINTS work_fact_atom IMMEDIATE` 后一次性移交 `created_tasks`（保留 `body_sha256` 摘要与 `TaskSnapshot.model_validate` 校验）。
  - `service.py` 将 `confirmation_token` 移出 `_validation_fingerprint`，使同一事务内 `preview_command → execute` 在 `business_epoch` 未变时复用 `Validated`（命中缓存时仍强制复验 `_assignment_member` 实时 `expires_at > now()` 过期守卫）。
  - `notify.py` 在 `CREATE` 复用已锁 `project.owner_id`、跳过无意义的本人通知，并跳过新任务 `proposed → assigned` 阶段多余的二次 `discussion_follow_set`、必空 `emit_followers`、无操作 `handover.settle` 与活跃项目负责人无操作 `open_handover_lane`。

### 实测数据（同口径公开 HTTP 17 项全分派回归 `test_fully_assigned_plan_rolls_back_and_retries_with_one_group_per_item`）

| 指标 / 环境 | W-A 前基线 | W-A 交付基线 | W-H 交付结果 | 变化 |
| --- | ---: | ---: | ---: | --- |
| 本机原生 PostgreSQL 16.14（无 SQL 观察器） | 7.223 s | 3.165 s – 3.316 s | **1.773 s / 1.926 s / 1.735 s**（min **1.735 s**，median **1.773 s**，max **1.926 s**） | 相对 W-A **−44%**，相对原基线 **−75.5%**，稳定 **< 2.0 s**（目标 `< 3.0 s`） |
| 隔离 Docker PostgreSQL 16（单次计时） | — | 7.943 s | **4.923 s**（3 用例连跑 5.821 s） | **−38.0%** |
| 计时段总 SQL 条数 | 1,354 | 1,302（本分支同口径实测） | **441** | **−861 条（−66.1%）** |

原生 PostgreSQL 16.14 三轮独立运行使用隔离临时目录与 `pdos_test`（`s0_0949`），包含失败回滚验证与 36 组回执核对，结束后已干净停止实例。

### 完整影响面验证
- `tests/projects/npi/test_activation_read_cost_pg.py`：**3/3 通过**。
- 隔离 Docker PostgreSQL 受影响回归集（`test_command_proof.py`、`test_project_first_plan.py`、`test_workflow.py`、`test_handover_and_tasks.py`、`test_candidate_origin_pg.py`、`test_original_rescan_pg.py`、`test_source_withdraw_pg.py`、`test_personal_work_reads_pg.py`）：**66/66 通过**（0 失败）。
- `ruff check`（全部 19 个新增/改动 Python 文件）：**0 errors**。
- `tools/validate_contracts.py`：**通过**（87 operations, 105 events, 70 acceptance IDs）。
- `git diff --check`：**clean**。

---

## 四、集成时待同步至唯一清单的摘要

> 注：本分支按零冲突边界不直接修改 `tasks/ai-native-integrated-todo.md`；合入 `pdos-next/design-v1.1` 时按以下结论原位更新即可：

1. **D767**：已闭环关闭。`COVERED_VIEWS` 收编只读视图 `personal_inbox_reminders`、`COVERED_COLUMNS`/`NON_CONSUMING` 收编 `s0_0948` 的 `agent_answer_outbox` 与 `agent_run_inputs.waiting_turn_id`，保持物化视图/未知视图/新增列 fail-closed；`test_original_lifecycle_integration.py` 等 32/32 通过。
2. **D675**：已闭环关闭。小Pai 新增个人跨项目待办/承诺/关注只读工具 `my_work.read`（7 队列 + `all`、严格绑定服务端 `requester_id`、强制过滤私有项目与未共享私有提案、`restore()` 陈旧守卫），单测 105/105、隔离 PG 2/2 通过。
3. **D35**：已达标（`< 3.0 s`）。17 项全分派计划物化总 SQL 从 1,302 条压至 441 条（−66.1%），本机原生 PostgreSQL 16.14 三轮独立计时 `1.735 s – 1.926 s`（中位数 `1.773 s`），36 组回执、回滚重试及 66 项受影响 PG 回归全绿。
