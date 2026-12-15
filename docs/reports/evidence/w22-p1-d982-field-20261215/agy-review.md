# D982 现场反馈整次撤回独立复核报告（agy）

- **复核对象**：D982 第 3 项（`field.feedback.create` 整次撤回，P276 第 3 项），工作区 `w22-p1`（分支 `w22/p1-figures`，基线 `80ae093a` 未提交变更）
- **复核文件**：
  - `server/pdos_next/domain/quality/field_feedback/revert.py`
  - `server/migrations/versions/s0_1026_field_feedback_run_undo.py`
  - `server/pdos_next/core/run_revert.py`
  - `server/tests/agent/kernel/test_field_feedback_run_revert_pg.py`
  - `server/tests/agent/kernel/test_run_revert_coverage.py`
  - 关联核查：`field_feedback/{models,service,owner,views,storage,complaint,api,schemas}.py`、`agent/enterprise_search/{events,indexing,query,sources,business_sources,field_feedback_sources,field_feedback_events,field_feedback_relations,presence,action_sources,assistant_sources,embedding_sources,embedding_jobs,recovery}.py`、`domain/projects/lifecycle.py`、`domain/change/{graph_closure,execution/field_bridge}.py`、`domain/my_work/`、`domain/exports/`、以及 `s0_0753`–`s0_1025` 迁移链
- **复核方式**：纯只读静态分析与内存中 SQL 补丁链完整重建校验（未修改除本报告外的任何文件，未写入任何数据库，未提交）

## 结论

**`approve with changes`**

核心安全边界、品类级 `product_id IS NULL` 处理、防伪造/重放 `DELETE` 守卫、实时读路径过滤、SQL 锚点与升级/降级对称性均未发现 `blocker` 级缺陷；但存在 3 项值得在提交前补齐的 `should-fix`（企业搜索派生索引在 `ai.run_reverted` 时的清理缺口，以及关键测试覆盖缺口）和 1 项低风险 `nit`。

---

## 编号发现

### 1. 企业搜索投影消费 `ai.run_reverted` 时未清理已撤回的 `field_feedback` 派生分块与统计
- **位置**：`server/pdos_next/agent/enterprise_search/events.py:148-163`（关联 `indexing.py:186-237, 331-357`、`recovery.py:39-69`、`presence.py:69-74`）
- **严重度**：`should-fix`
- **具体失败场景**：
  1. 小Pai 通过 `field.feedback.create` 创建一条现场反馈，Outbox 发出 `field.feedback_created`，`enterprise_search/events.py` 调用 `indexing.project(..., "field_feedback", version_id)`，向 `enterprise_search_sources` 写入 `status='ready'`、向 `enterprise_search_chunks` 写入反馈全文分块、向 `enterprise_search_corpus`/`enterprise_search_terms` 累加词频与文档数（若启用向量索引，同时写入 `enterprise_chunk_embeddings`）。
  2. 发起人随后确认 `ai.run.revert` 撤回该次运行，数据库删除了 `field_feedback_currents` 指针，Outbox 发出 `ai.run_reverted`。
  3. `events.py:148-163` 处理 `ai.run_reverted` 时**只查询了 `KnowledgeEntry.receipt_id == receipt.id`**，不会为被撤回的 `field_feedback` 生成目标，导致 `targets = []`，`indexing.project()` 从未被调用。
  4. 虽然**实时检索不会漏出该反馈**（`field_feedback_sources.py:55-60` 通过 `business_sources.py:323-324` 对 `FieldFeedbackCurrent` 做 `INNER JOIN`，因此 `query.py` 关键词检索、`embedding_sources.py` 语义召回及 `assistant_sources.py` 引用复核都会将其排除），但派生索引层会永久残留脏状态：
     - `enterprise_search_chunks` 永久保留已撤回反馈的全文文本与词项（以及 `enterprise_chunk_embeddings` 中的向量），且即使用户执行全量重建 `recovery.py:plan_rebuild()` 也**无法清理**（`plan_rebuild` 只遍历当前存活的 `select_sources()`）；
     - `enterprise_search_corpus`（`chunk_count`、`token_count`）与 `enterprise_search_terms`（`document_count`）永久虚高，持续偏移 BM25 IDF/avgdl（即使 `enterprise_index_statistics_repair()` 重算也因孤立分块未删而无法恢复）；
     - `enterprise_search_sources` 维持 `status='ready'`，导致 `presence.py:69-74` 在品类下已无有效反馈时仍持续判定 `field_feedback` 家族存在。
- **建议修法**：
  在 `events.py` 的 `event.type == "ai.run_reverted"` 分支中，除现有的 `KnowledgeEntry` 逻辑外，从 `receipt.result.get("field_feedback_changes")`（或按 `receipt.subject_id` 查询被撤回运行的 `field.feedback.create` 回执对应的 `FieldFeedbackVersion.id`）追加 `("field_feedback", version_id)` 到 `targets`，交由现有 `indexing.project()` 执行一次投影；`project()` 会因 `source is None` 自动扣减 `SearchCorpus`/`SearchTerm`、删除 `SearchChunk`（级联清理 `enterprise_chunk_embeddings`）并将 `SearchSource.status` 置为 `"unavailable"`。（同类逻辑也可顺带覆盖 `external_wait_changes`。）

### 2. 测试未覆盖型号级（`product_id IS NOT NULL`）运行、`FieldResponseRecord` 阻断（含跨用户私密响应 RLS 盲区）与多读端验证
- **位置**：`server/tests/agent/kernel/test_field_feedback_run_revert_pg.py:98-113, 251-265, 283-379`
- **严重度**：`should-fix`
- **具体失败场景**：
  1. `agent_run()` 硬编码 `product_id=None`（第 109 行），全套 6 个 PG 用例只测了品类级运行，未测型号级（`product_id IS NOT NULL`）`field.feedback.create` 的整次撤回，导致 `s0_1026` 中所有 `IS NOT DISTINCT FROM` 的非 `NULL` 分支与 `revert.py:71` 的型号一致校验未经实际 PG 路径验证。
  2. `FieldResponseRecord` 显式阻断路径（`revert.py:79-89`、`s0_1026:115-117`、`s0_1026:153-154`）完全没有用例覆盖。尤其需要注意：`field_feedback/service.py:125-172` 允许同品类其他写作者（`peer`）在发起人的 `visibility="category"` 反馈上登记 `visibility="private"` 的 `field.feedback.action.record`。此时发起人在普通 RLS 下执行 `revert.py:79-89` 查不到 `peer` 的私密响应（`later is None`），整条阻断完全依赖 `SECURITY DEFINER` 的 `revert_originals_consumed()` 与 `require_field_feedback_withdraw()`。该关键安全路径目前 0 覆盖。
  3. 型号级 revision 1 反馈可在未经 `field.feedback.locate` 的情况下直接通过 `quality.issue.from_feedback`（`complaint.py:29-40`）立项为 `QualityIssueVersion`；该阻断路径（依赖 `quality_issue_versions` / `action_receipts` 扫描）未测试。
  4. `test_undo_removes_the_feedback_from_every_reader` 虽然命名覆盖“every reader”，但实际只断言了 `/field-feedback` 列表与 `owner.current()`，未验证企业搜索（`query.search` / `assistant_sources.current`）与持续工程容器视图（`projects/lifecycle`）在撤回后的排除行为，也未验证 `visibility="category"` 下同品类他人视角在撤回前后的一致性。
- **建议修法**：
  在 `test_field_feedback_run_revert_pg.py` 中补充（或参数化）：
  1. 型号级 `product_id IS NOT NULL` 的创建与整次撤回用例，并同时断言 `/field-feedback`、`owner.current()`、`projects/lifecycle` 持续工程视图及企业搜索（含 `ai.run_reverted` 投影后）均不再返回该反馈；
  2. `visibility="category"` 反馈在被另一位用户登记 `visibility="private"` 的 `field.feedback.action.record` 后，`revert-preview` 返回 409 `UNDO_BLOCKED_BY_DEPENDENCY`（验证 RLS 盲区由数据库 `SECURITY DEFINER` 守卫兜底）；
  3. 型号级 revision 1 反馈经 `quality.issue.from_feedback` 立项后阻断撤回的用例。

### 3. 数据库守卫缺少“借道合法 `ai.run.revert` / NPI 部分撤回顺带删指针”的对抗用例
- **位置**：`server/tests/agent/kernel/test_field_feedback_run_revert_pg.py:405-427`（对应守卫 `server/migrations/versions/s0_1026_field_feedback_run_undo.py:68-119`）
- **严重度**：`should-fix`
- **具体失败场景**：
  现有第 6 个用例仅测试了无 `ai.run.revert` 回执时的直接 `DELETE`。而本轮新增/加固的核心防线——包括 `require_field_feedback_withdraw()` 第 77-81 行的“清单精确点名 + 拒绝挂靠 `project_planning_withdrawals`（NPI 部分撤回）”和第 103-111 行的“禁止在 A 运行的撤回事务中顺带删除人工创建或 B 运行创建的反馈指针”——在 PG 集成测试中均未直接触发断言。若未来有人误改 `require_field_feedback_withdraw()` 条件（例如漏掉 `project_planning_withdrawals` 或 `vr.agent_run_id=ar.id`），现有测试不会捕获回归。
- **建议修法**：
  新增 1–2 个轻量 PG 对抗用例：
  1. 在一次合法 `ai.run.revert` 事务中尝试顺带 `DELETE` 另一条人工创建的 `field_feedback_currents` 指针，断言提交被 `field_current_withdraw_atom` 拒绝且原指针保留；
  2. 若已有混合 NPI 运行辅助函数，验证 NPI 部分撤回（含 `project_planning_withdrawals`）保留同运行创建的 `field_feedback` 指针，且事务内强删该指针被数据库触发器拒绝。

### 4. `revert.py` 初次查询 `FieldFeedbackVersion` 时显式补上 `category_id` 过滤
- **位置**：`server/pdos_next/domain/quality/field_feedback/revert.py:45-52`
- **严重度**：`nit`
- **具体失败场景**：
  `select(FieldFeedbackVersion).where(FieldFeedbackVersion.tenant_id == ctx.tenant_id, FieldFeedbackVersion.receipt_id.in_(ids))` 未显式带上 `FieldFeedbackVersion.category_id == ctx.category_id`。虽然后续第 62 行查 `FieldFeedbackCurrent` 绑定了 `ctx.category_id`、第 70 行校验了 `current.category_id != run.category_id`、且 RLS 也会限制范围，不会导致越权，但显式过滤可与 `FieldFeedbackCurrent` 保持口径一致并更好利用 `ix_field_feedback_versions_category_id` 索引。
- **建议修法**：
  在第 48 行后补充 `FieldFeedbackVersion.category_id == ctx.category_id,`。

---

## 各检查领域无问题的明确说明

1. **安全绕过、伪造/重放 `DELETE` 与品类级 `NULL` 处理（请求项 1）**：**未发现漏洞**。
   - `protect_field_current()`（`s0_1026:47-50`）仅放行在职人类发起人且具品类写权限的 `DELETE`。
   - `require_field_feedback_withdraw()`（`s0_1026:56-123`）在 `DEFERRABLE INITIALLY DEFERRED` 触发器中严格绑定：指针已消失（防同事务删后重插）、同事务 `ai.run.revert` 回执（`xmin::text::bigint=txid_current()%4294967296`）、`field_feedback_changes` 显式列出该 `(feedback_id, revision, 'withdrawn')`、排除 `project_planning_withdrawals`（NPI 部分撤回不可删指针）、已消费的 `ai.run.revert` 确认记录、已标记撤回且范围一致的 `agent_runs`、版本 1 由 `ar.writer_id`/`ar.requester_id` 经 `field.feedback.create` 写入且 `vr.agent_run_id=ar.id`、无 `revision > 1`、无 `field_response_records`。
   - 配合 `kernel_revert_guard()`（禁止插入带 `revert_receipt_id` 的 `agent_runs` 或二次修改）及 `m3_evidence_run_revert_atom()`（`probe_receipt` 已纳入 `'field.feedback.create'`，校验确认消费 `xmin`、`revert_originals_consumed()` 全表引用扫描、`field_feedback_changes` 精确清单一致、以及每条原回执对应指针均已删除），未找到任何伪造、重放或绕过路径。
   - 所有新增 SQL 与 Python 片段对 `product_id` 均使用了 `IS NOT DISTINCT FROM` / `IS DISTINCT FROM`（Python `!=`），品类级 `NULL` 与型号级非 `NULL` 比较均无三值逻辑陷阱。

2. **误拒（False refusals）（请求项 2）**：**未发现问题**。
   - 单次运行创建多条现场反馈时，`revert.py` 按 `str(feedback_id)` 稳定排序加锁与输出，`m3_evidence_run_revert_atom()` 按 `feedback_id::text` 排序比对，二者完全一致；
   - `revert_originals_consumed()` 对本运行自身的 `action_receipts`、`audit_entries`、`outbox_events`、`request_keys` 与 `field_feedback_versions` 均在预检（`ar.revert_receipt_id IS NULL`）和提交（`ar.revert_receipt_id = r.id`）两阶段正确跳过；
   - 混合运行（如与 `evidence.artifact.register`、`category.knowledge.add`、`supply.commitment.record` 同运行）在 `run_revert.py`、`revert_originals_consumed()` 与 `m3_evidence_run_revert_atom()` 中执行顺序与跳过规则自洽（如 `run_revert.py:461` 先删 `FieldFeedbackCurrent` 再于第 468 行撤回同运行注册的 `Artifact`）。

3. **绕过 `Current` 的实时读路径（请求项 3）**：**未发现活态泄漏**（仅存在发现 #1 所述的派生搜索索引滞留清理问题）。
   - 已核对全部读取入口：`field_feedback/views.py`、`field_feedback/owner.py`、`field_feedback/complaint.py`、`domain/projects/lifecycle.py`、`domain/change/execution/{field_bridge,graph}.py`、`domain/change/coverage/owner.py`、`agent/enterprise_search/{field_feedback_sources,business_sources,query,embedding_sources,embedding_jobs,assistant_sources,action_sources,field_feedback_relations,relations,presence}.py`、`domain/exports/`、`domain/my_work/`（`daily_summary.py` 仅展示运行记录并显式带 `reverted` 标记）及小Pai `field_feedback` 技能包工具集。所有实时业务/搜索/助手读取均经 `FieldFeedbackCurrent` 过滤，撤回后不会作为有效记录出现。

4. **SQL 正确性、动态策略复制与降级对称性（请求项 4）**：**未发现问题**。
   - 已在内存中按真实迁移链（`s0_0753`/`s0_0754` -> `s0_0928` -> `s0_0986` -> `s0_1001` -> `s0_1017` -> `s0_1022` -> `s0_1025` -> `s0_1026`）完整重建四个被修改函数，确认 `PROTECT_CHANGES`、`ORIGINALS_CHANGES`、`PREFLIGHT_CHANGES`、`ATOM_CHANGES` 每条锚点在升级与降级时均精确匹配 1 次，且往返结果逐字节一致。
   - `upgrade()` 从 `pg_policies` 复制 `field_advance` 的 `qual` 并通过 `conn.exec_driver_sql(..., execution_options={"no_parameters": True})` 安装 `field_withdraw`，避免 `::` 被误解析为绑定参数，缺失策略时 fail-closed；`downgrade()` 先以 `SHARE MODE` 锁表校验是否存在已被撤回的反馈（存在则拒绝降级），随后按严格逆序还原所有函数、触发器、策略与权限。
