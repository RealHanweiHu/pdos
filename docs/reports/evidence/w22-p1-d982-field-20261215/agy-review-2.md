# D982 现场反馈整次撤回第二轮确认复核报告（agy）

- **复核对象**：D982 第 3 项（`field.feedback.create` 整次撤回，P276 第 3 项）第一轮复核后的处理变更，工作区 `w22-p1`（未提交改动）
- **核对文档与改动**：
  - 第一轮报告：[agy-review.md](agy-review.md)（`approve with changes`）
  - 处理说明：[claude-response-1.md](claude-response-1.md)
  - 改动文件：`server/pdos_next/agent/enterprise_search/events.py`、`server/pdos_next/domain/quality/field_feedback/revert.py`、`server/tests/agent/kernel/test_field_feedback_run_revert_pg.py`
  - 关联只读核查：`server/pdos_next/agent/enterprise_search/{indexing,business_events,business_sources,field_feedback_events,field_feedback_sources,embedding_models,embedding_workflow,presence}.py`、`server/pdos_next/core/run_revert.py`、`server/pdos_next/domain/projects/external_wait/{models,revert}.py`、`server/pdos_next/domain/quality/field_feedback/complaint.py`、`server/migrations/versions/{s0_1001,s0_1017,s0_1026}_*.py`、`server/migrations/schema_s0_{0408,0796,0799,0801,0826}.py`、`tasks/ai-native-integrated-todo.md`
- **复核方式**：纯只读核对（未改其他文件、未提交、未写任何数据库）

## 结论

**`approve`**

第一轮提出的 3 项 `should-fix` 与 1 项 `nit` 均已处理到位，未补测试项的理由经源码与迁移链核对均成立；`enterprise_search/events.py` 新增的 `_withdrawn_by_undo`（含 `field_feedback` 与顺带清理的 `external_wait`）逻辑正确、无新安全或一致性缺陷。余留 2 条低风险 `nit`，不阻塞提交，可在后续 D997 时顺手带过。

---

## 第一轮逐项核对结果

1. **原发现 #1（`ai.run_reverted` 清理派生索引）—— 已到位，无新问题**
   - `server/pdos_next/agent/enterprise_search/events.py:105-144, 212-213` 新增 `_withdrawn_by_undo(session, receipt)`，在 `event.type == "ai.run_reverted"` 时按 `receipt.result` 中的 `field_feedback_changes`（键 `"feedback_id"`）与 `external_wait_changes`（键 `"wait_id"`）查出对应对象的全部版本 `id`，追加 `("field_feedback", id)` / `("external_wait", id)` 交由 `indexing.project()` 重投影。
   - **`field_feedback` 路径核对**：源类型名、列名 `FieldFeedbackVersion.feedback_id`、键名 `"feedback_id"` 与 `field_feedback/revert.py:105`、`s0_1026:209`、`field_feedback_events.py:45`、`field_feedback_sources.py:56` 完全一致。撤回后 `FieldFeedbackCurrent` 已删，`select_sources()` 内连接返回 `None`，`indexing.project()` 扣减 `SearchCorpus`/`SearchTerm`、删除 `SearchChunk`（通过 `embedding_models.py:173` 的 `ON DELETE CASCADE` 同步清理 `enterprise_chunk_embeddings`）并将 `SearchSource.status` 置为 `"unavailable"`、`chunk_count=0`。
   - **`external_wait` 路径核对**：源类型名 `"external_wait"`、`ExternalWaitVersion.wait_id`、键名 `"wait_id"` 与 `business_events.py:86`、`business_sources.py:473-516`、`external_wait/revert.py:104`、`core/run_revert.py:491`、`s0_1017:59` 完全一致。同一运行若写入同一等待的多个版本（如 rev 1 `create` + rev 2 `details`），按 `wait_id` 查出所有版本 `ExternalWaitVersion.id` 并逐一重投影，可将全部版本的分块与统计一并清理。
   - **边界场景核对**：单条 Claim 撤回与 NPI 部分撤回（结果无 `field_feedback_changes` / `external_wait_changes` 键）时返回 `[]`，不误伤保留记录；事件乱序（`ai.run_reverted` 早于创建事件到达）或重放时 `project()` 幂等且不破坏 `SearchCorpus`/`SearchTerm`/`SearchSource` 约束（`event.subject_revision = run.cancel_epoch + 1 >= 1`）；同一运行同时撤回 `evidence.artifact.register` 时，`artifact_versions` RLS 不隐藏 `status='withdrawn'` 行，故 `field_read` 中的 `knowledge_content_sources_visible` 不会误隐藏刚撤回的反馈版本。
   - 新增用例 `test_a_product_level_run_reverts_and_leaves_the_search_index`（`test_field_feedback_run_revert_pg.py:433-467`）已实测建索引（`ready`, `chunks > 0`）→ 撤回 → 消费撤回事件（`unavailable`, `chunks == 0`）。

2. **原发现 #2（型号级、跨用户私密响应 RLS 盲区、立问题、多读端测试缺口）—— 已补项到位，未补理由成立**
   - **已补项核对**：
     - `test_a_product_level_run_reverts_and_leaves_the_search_index`（`test_field_feedback_run_revert_pg.py:433-467`）验证了 `product_id = setup.product`（非 `NULL`）的完整创建、检索投影、整次撤回与索引清理。
     - `test_a_peers_private_action_blocks_undo_though_the_requester_cannot_see_it`（`test_field_feedback_run_revert_pg.py:470-513`）构造了 `visibility="category"` 反馈被 `setup.peer` 登记 `visibility="private"` 的 `field.feedback.action.record`。经核对 `schema_s0_0801.py:3034-3036` 的 `field_read` 策略，发起人 `setup.human` 确实在普通 RLS 下读不到同事的私密响应，`revert.py:80-89` 查得 `None`，整条 409 `UNDO_BLOCKED_BY_DEPENDENCY` 阻断确由 `SECURITY DEFINER` 守卫 `revert_originals_consumed()` 兜底完成。
   - **未补项理由核对**：
     - `quality.issue.from_feedback` 未单建夹具：**理由成立**。核对确认 `quality_issue_versions` 与 `action_receipts` 均已在 `revert_originals_consumed()` 的 `tables` 扫描清单中（`schema_s0_0408.py:3`），`complaint.py:124-129, 169-173` 将 `feedback_id`/`version_id` 持久化在 `issue_snapshot`、`input_snapshot` 及回执 `result` 中，`s0_1026:161-163` 已将 `feedback_ids` 加入主循环的 `public.revert_nested_uuids(payload) && ids` 条件（与 `wait_tables` 循环的 `s0_1026:165-167` 对称，后者已由 `notifications` 用例实测）。
     - 检索/引用复核各读端未逐接口断言：**理由成立**。所有检索与助手读路径共用 `field_feedback_sources.py:55-60` / `business_sources.py:323-324` 对 `FieldFeedbackCurrent` 的同一内连接，且本轮已验证 `SearchSource` 转 `unavailable` 且分块清零。

3. **原发现 #3（数据库守卫对抗用例）—— 已补项到位，NPI 延后至 D997 理由成立**
   - `test_an_undo_cannot_take_a_persons_feedback_along`（`test_field_feedback_run_revert_pg.py:516-550`）在合法 `ai.run.revert` 事务内通过 monkeypatch `revert.apply` 尝试顺带删除本人人工创建的反馈指针，断言返回 422、人工指针保留、运行未标记撤回，直接验证了 `field_current_withdraw_atom` 的清单与运行归属校验。
   - NPI 部分撤回（`project_planning_withdrawals`）分支延后至 D997：**理由成立**。已核对 `tasks/ai-native-integrated-todo.md:2151` 确已将 NPI 部分撤回负例记入 `D997 ⬜`，且 `s0_1026:80-81` 已实现该排他条件（建议 D997 补负例时一并覆盖 `field_feedback_currents`）。

4. **原发现 #4（`revert.py` 补 `category_id` 过滤）—— 已到位**
   - `server/pdos_next/domain/quality/field_feedback/revert.py:47-51` 已补充 `FieldFeedbackVersion.category_id == ctx.category_id`。

5. **回归失败项核对**：`test_recovery_pg` 耗时断言失败在 `tasks/ai-native-integrated-todo.md` 已有多次独立复现记录（高负载/容器 overlayfs 下墙钟超 1s），与本次改动无关。

---

## 编号发现（仅非阻塞 `nit`）

### 1. `_withdrawn_by_undo` 查版本时可显式补 `category_id` 过滤并用 `row.get(key)`
- **位置**：`server/pdos_next/agent/enterprise_search/events.py:134-142`
- **严重度**：`nit`
- **具体失败场景**：
  1. 第 139-141 行 `select(model.id).where(model.tenant_id == receipt.tenant_id, column.in_(identities))` 未显式带上 `model.category_id == receipt.category_id`。因 `feedback_id`/`wait_id` 均为版本 1 主键 UUID 不会跨品类碰撞且会话 RLS 生效，不会产生越权或误清理；但缺少 `category_id` 条件与 `field_feedback_events.py:41`、`business_events.py:93` 口径略不一致，且不利于利用品类前置索引。
  2. 第 134 行 `[UUID(row[key]) for row in changes or () if isinstance(row, dict)]` 直接下标取 `row[key]`；虽然真实已提交的 `ai.run.revert` 回执已由数据库触发器 `m3_evidence_run_revert_atom` 严格约束 JSON 键结构不会缺失，但若未来扩展 `*_changes` 记录结构或遇到历史/手工合成回执缺少该键时会抛出 `KeyError`。
- **建议修法**：
  顺手在后续改动（如 D997）中将第 134 行改为 `[UUID(row[key]) for row in changes or () if isinstance(row, dict) and row.get(key)]`，并在第 140 行补充 `model.category_id == receipt.category_id`。

### 2. `_withdrawn_by_undo` 顺带覆盖的 `external_wait_changes` 分支目前无直接 PG 测试
- **位置**：`server/pdos_next/agent/enterprise_search/events.py:126-132`（对应测试文件 `server/tests/agent/kernel/test_external_wait_run_revert_pg.py`）
- **严重度**：`nit`
- **具体失败场景**：
  本次测试仅覆盖了 `field_feedback_changes` 分支，未在 `test_external_wait_run_revert_pg.py` 中对“外部等待建索引 → `ai.run.revert` → `process_event(ai.run_reverted)` → 来源转 `unavailable` 且分块清零（含同运行多版本）”做端到端断言。静态逐字段核对目前无误，但若后续修改 `external_wait_changes` 键名或投影类型名，无法由现有测试即时捕获。
- **建议修法**：
  在执行 D997 加固外部等待守卫时，顺手在 `test_external_wait_run_revert_pg.py` 补 1 条验证 `ai.run_reverted` 清理外部等待派生索引的断言，并将 `field_feedback_currents` 与 `external_wait_currents` 一并纳入 NPI 部分撤回负例。
