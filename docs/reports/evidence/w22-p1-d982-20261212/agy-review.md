# D982 独立复核报告（agy）

- **复核对象**：工作区 `w22-p1`（分支 `w22/p1-figures`）未提交的 D982 改动（`proposal.item.patch` 整次撤回，`s0_1022`）
- **复核范围**：`server/pdos_next/domain/categories/preproject/proposal_revert.py`、`server/pdos_next/core/run_revert.py`、`server/migrations/versions/s0_1022_proposal_item_run_undo.py`、`server/tests/categories/preproject/test_proposal_item_revert_pg.py`、`server/tests/agent/kernel/test_run_revert_coverage.py`、`tasks/ai-native-integrated-todo.md`（D982），以及关联的既有守卫与领域代码
- **结论**：**block**

存在 2 项 **blocker**（数据库层可借非条目修改运行的 `ai.run.revert` 回执伪造空 `proposal_revisions` 并夹带修改立项书；同运行混合 `proposal.item.patch` + `category.knowledge.add` 预览通过后于提交阶段崩溃）和 5 项 **should-fix**（同运行先建关联再改条目被误挡、T1 人工确认候选返回 403 而非 409、DB 守卫清单与关联目标版本校验偏松、评审提交先后依赖应用墙钟易受时钟偏差影响、关键路径测试缺口），修复并补齐回归测试后再提交。

---

## 编号发现

### 1. [blocker] 混合运行 `proposal.item.patch` + `category.knowledge.add` 在 `revert-preview` 返回 200 后于数据库提交阶段崩溃

- **位置**：`server/migrations/versions/s0_1022_proposal_item_run_undo.py:161-213`（联动 `server/pdos_next/core/run_revert.py:126-146`）
- **严重度**：`blocker`
- **具体失败场景**：
  同一绑定立项书的运行（`proposal_id IS NOT NULL`、`product_id IS NULL`）合法支持同时执行 `proposal.item.patch`（`private_drafts.RULES` 规则 `_own_draft_proposal`）和 `category.knowledge.add`（规则 `_category_bound`，且 `provenance._t0` 同时放行两者）。用户对该运行发起整次撤回时：
  1. `run_revert.prepared()` 分别成功准备 `knowledge_plan` 和 `proposal_plan`，`revert_subjects_consumed()` 也识别 `category_knowledge` 与 `proposal_item` 两类目标，因此 `revert-preview` 返回 **200**；
  2. 用户确认提交时，因 `s0_1022` 将 `'proposal.item.patch'` 加入 `m3_evidence_run_revert_atom()` 的入口条件 `probe_receipt.operation IN (...)`，原本不触发该触发器的知识运行现在会进入 `m3_evidence_run_revert_atom()`；
  3. 触发器末尾 `FOR original IN SELECT receipt.* ...` 循环只处理 `work.external_wait.record`、`proposal.item.patch`、`claim`、`artifact`、`evidence_link`、`product.definition.item.patch`，遇到 `category.knowledge.add`（`subject_type='category_knowledge'`）直接落入 `ELSE RAISE EXCEPTION 'evidence run revert unsupported result'`（`23514`），导致已预览通过的合法整次撤回在提交时失败；
  4. 此外，若同一次运行对同一知识谱系连续追加多个版本（多条 `category.knowledge.add` 回执的 `subject_id` 均为同一个 `lineage_id`），`m3_evidence_run_revert_atom()` 第 218–220 行（合并后）直接 `SELECT receipt.subject_type, receipt.subject_id` 未去重，会产出重复 `id`，触发 `revert_originals_consumed` 的 `jsonb_array_length(targets) <> count(DISTINCT v->>'id')` 误判已消费。
- **建议修法**：
  在 `s0_1022` 对 `m3_evidence_run_revert_atom()` 的修改中：
  1. 把 `'category.knowledge.add'` 一并移出普通 `SELECT` 分支，改用 `UNION ALL SELECT DISTINCT 'category_knowledge', receipt.subject_id ... WHERE receipt.operation='category.knowledge.add'`（避免同谱系多回执重复 `target`）；
  2. 在 `FOR original` 循环增加 `ELSIF original.operation='category.knowledge.add' AND original.subject_type='category_knowledge'` 分支，核对存在 `category_knowledge_entries` 的补偿行（`lineage_id=original.subject_id AND receipt_id=r.id AND xmin=rx`）且 `category_knowledge_current.current_entry_id` 指向该补偿行，并校对 `r.result->'knowledge_changes'` 清单。

---

### 2. [blocker] `m3_atom_guard` 接受空 `changed_items` 的 `proposal_revisions`，可借非 `proposal.item.patch` 运行的 `ai.run.revert` 回执伪造立项书修订

- **位置**：`server/migrations/versions/s0_1022_proposal_item_run_undo.py:73-91`
- **严重度**：`blocker`
- **具体失败场景**：
  假设绑定立项书 `P` 的某次运行 `R1` 只产生了 `evidence.claim.record`（或 `evidence.link.create`），**没有任何 `proposal.item.patch` 回执**。在撤回 `R1` 的同一事务中（此时已持有合法的 `ai.run.revert` 确认与回执 `r`），具备 `pdos_next_app` 权限的调用方可以：
  1. 以负责人身份执行 `UPDATE proposals SET title=..., brief=..., source_refs=..., revision=revision+1 WHERE id=P.id`（`m3_proposal_guard` 放行负责人的 `revision+1` 修改）；
  2. 向 `proposal_revisions` 插入一行 `changed_items='[]'::jsonb`、`actor_id=r.actor_id`、`run_id=NULL`、`receipt_id=r.id`、`revision=p.revision`。
  提交时 `m3_atom_guard` 的 `TG_TABLE_NAME='proposal_revisions'` 分支：
  - `undo_run.proposal_id = NEW.proposal_id`、`undo_run.revert_receipt_id = r.id`、`m3_evidence_revert_confirmation` 均成立；
  - 第 77–79 行比较 `NEW.changed_items`（`'[]'::jsonb`）与 `SELECT coalesce(jsonb_agg(...), '[]'::jsonb) FROM proposal_item_versions WHERE receipt_id=r.id`（0 行，同样为 `'[]'::jsonb`），**判定相等并通过**；
  - 第 81–90 行还会以 `pdos_next_owner` 身份帮它重算 `proposal_sources`；
  - `m3_evidence_run_revert_atom()` 第 182 行因 `NOT EXISTS(... operation='proposal.item.patch')` 跳过立项书清单校验。
  最终一次未改过任何立项书条目的撤回回执，得以合法挂上一条伪造的 `proposal_revisions` 并附带篡改立项书主体字段。
- **建议修法**：
  在 `m3_atom_guard` 的 `proposal_revisions` 分支（第 73–80 行）增加强制前提：
  - `jsonb_typeof(NEW.changed_items) IS DISTINCT FROM 'array'`
  - `OR NOT EXISTS(SELECT 1 FROM proposal_item_versions v WHERE v.tenant_id=NEW.tenant_id AND v.receipt_id=r.id)`
  - `OR NOT EXISTS(SELECT 1 FROM action_receipts o WHERE o.tenant_id=NEW.tenant_id AND o.agent_run_id=undo_run.id AND o.operation='proposal.item.patch')`
  不满足即抛出 `'M3 proposal run revert revision'`。

---

### 3. [should-fix] 同一次运行先给立项书条目建 `evidence.link.create`、再修改或移除该条目时，合法撤回被 `run_revert.py` 误拒

- **位置**：`server/pdos_next/core/run_revert.py:217-232`
- **严重度**：`should-fix`
- **具体失败场景**：
  同一次小Pai 运行内依次执行：
  1. 新建（或基于已有 v1）立项书条目 `A` 得到版本 `v1`；
  2. 调用 `evidence.link.create` 将某条 Claim 关联到 `(proposal_item, A, target_version=1)`；
  3. 同一运行随后再次调用 `proposal.item.patch` 修订（或移除）条目 `A` 得到 `v2`（`item.current_version = 2` 或 `item.removed = True`）。
  全过程无任何人工介入，且 `s0_1022` 修改后的 `m3_evidence_link_atom`（第 153–157 行 `compensation.version > NEW.target_version`）本已放行此类撤回；但 `run_revert.py:227-228` 仍硬性校验 `item.removed or item.current_version != subject.target_version`，导致预览与执行均误报 409 `"关联条目已有人工修改或已提交。"`，形成假阻塞。
- **建议修法**：
  在 `run_revert.py:221-232` 中，按 `proposal_plan` 查找 `subject.target_id` 对应的 `ItemUndo`：若该条目已在 `proposal_plan.items` 中（其 `[first_version, last.version]` 已确认完全属于本次运行并将被整体补偿），允许 `subject.target_version` 位于 `[undo.first_version - 1, undo.last.version]` 且不因本次运行导致的 `item.removed` 而阻断；仅对不在 `proposal_plan` 中的条目继续要求 `not item.removed and item.current_version == subject.target_version`。

---

### 4. [should-fix] 包含 T1 人工确认候选（prepared candidate）`proposal.item.patch` 的运行误返 403 `FORBIDDEN_SCOPE` 而非 409 `UNDO_BLOCKED_BY_DEPENDENCY`

- **位置**：`server/pdos_next/domain/categories/preproject/proposal_revert.py:57-66`（并使第 83 行成为死代码）
- **严重度**：`should-fix`
- **具体失败场景**：
  当某次运行的小Pai 提出 `proposal.item.patch` 候选（例如修改人工值或新增问题，走 `prepared_by_run_id` 一次确认）并经负责人确认落库后，按 `preproject/service.py:1097` 与 `core/service.py:712`，写入的 `action_receipts` 记录为 `agent_run_id = run.id`，但 **`actor_id = run.requester_id`（确认人本人）而非 `run.writer_id`（小Pai）**，`ProposalItemVersion.confirmed_by = run.requester_id`。
  用户尝试撤回该运行时，`proposal_revert.py:59` 先检查 `r.actor_id != run.writer_id`，直接抛出 **403 `FORBIDDEN_SCOPE`（`"回执不属于这次运行的立项书。"`）**，永远到不了第 83 行 `v.confirmed_by is not None` 应返回的 **409 `UNDO_BLOCKED_BY_DEPENDENCY`（`"立项书条目已由人确认，请单独修改该条目。"`）**。该回执实际属于本次运行的立项书，报 403 且提示归属不符会误导前端与用户（对照 `knowledge_revert.py:72` 与 `definition_items.py:436` 均返回 409 依赖阻断）。
- **建议修法**：
  将 `proposal_revert.py:59` 改为 `r.actor_id not in {run.writer_id, run.requester_id}`（仍拦截非本人/非运行代理的伪造回执），并在第 78–86 行校验中同时把 `v.confirmed_by is not None` 或 `any(r.actor_id != run.writer_id for r in own)` 归入 `_blocked("立项书条目已由人确认，请单独修改该条目。")`（409 `UNDO_BLOCKED_BY_DEPENDENCY`）。

---

### 5. [should-fix] `s0_1022` 三处数据库守卫校验偏松（关联目标跨运行跳跃、清单字段未完整核对、`m3_atom_guard` 未自校原版本 AI 归属）

- **位置**：
  - `server/migrations/versions/s0_1022_proposal_item_run_undo.py:153-157`（`LINK_CHANGES`）
  - `server/migrations/versions/s0_1022_proposal_item_run_undo.py:184-196`（`RUN_CHANGES`）
  - `server/migrations/versions/s0_1022_proposal_item_run_undo.py:48-60`（`ATOM_REVERT`）
- **严重度**：`should-fix`
- **具体失败场景**：
  1. **`m3_evidence_link_atom` 允许跨其他运行版本撤回关联**：`LINK_CHANGES` 只校验存在 `compensation.version = item.current_version AND compensation.receipt_id = r.id AND compensation.version > NEW.target_version`。若条目 `A` 经历 `v1(运行 R0)` → `R1 对 v1 建关联 L(target_version=1)` → `v2(运行 R2 改写)` → `v3(运行 R1 改写)`，在数据库层直接撤回 `R1` 时 `compensation.version = 4 > 1` 仍为真，绕过 `R2` 的中间版本撤回了早已被替换的旧版关联 `L`（且未检查 `compensation.xmin` 与 `r.xmin` 同事务，尽管 FK 间接保证）。
  2. **`m3_evidence_run_revert_atom` 未完整核对 `r.result->'proposal_item_changes'`**：第 185–190 行仅投影对比了 `item_id`、`version`、`removed` 三个键，未核对顶层的 `proposal_id`（应等于 `NEW.proposal_id::text`）与 `revision`（应等于本事务写入的 `proposal_revisions.revision`），也未核对每个条目对象的 `restored_version` 及多余伪造键。数据库层接受如 `{"proposal_id": "<伪造ID>", "revision": 999, "items": [{"item_id": ..., "version": 2, "removed": true, "restored_version": 42, "extra": "x"}]}` 写入正式回执（对比同函数 `definition_item_changes` 与 `external_wait_changes` 均比对完整 `value`）。
  3. **`m3_atom_guard` 未自检原版本 `origin='ai_draft'` 与 `confirmed_by IS NULL`**：第 48–60 行只按 `o.agent_run_id=undo_run.id AND o.operation='proposal.item.patch'` 选定区间，完全依赖 `m3_evidence_run_revert_atom` 间接调用 `revert_originals_consumed` 拦截已确认版本，单守卫不自足。
- **建议修法**：
  1. `LINK_CHANGES` 增加条件：不存在 `proposal_item_versions v` 满足 `v.item_id=item.id AND v.version > NEW.target_version AND v.version < compensation.version` 且不属于 `NEW.run_id` 的 `proposal.item.patch` 回执；同时补 `compensation.xmin = (SELECT xmin FROM action_receipts WHERE tenant_id=NEW.tenant_id AND id=r.id)`；
  2. `RUN_CHANGES` 改为用 `r.result->'proposal_item_changes'` 与数据库事实构造的完整对象 `jsonb_build_object('proposal_id', NEW.proposal_id::text, 'revision', rev.revision, 'items', ...)`（每个元素含 `item_id`、`version`、`restored_version`、`removed`）做完整等值比对；
  3. `ATOM_REVERT` 在 `v.version BETWEEN undo_first AND undo_last` 校验中补上 `v.origin='ai_draft' AND v.confirmed_by IS NULL AND v.writer_id=undo_run.writer_id AND v.run_id=undo_run.id`。

---

### 6. [should-fix] “运行后是否提交过评审”依赖应用侧墙钟 `created_at`，跨进程时钟偏差下可能漏挡或误挡

- **位置**：
  - `server/pdos_next/domain/categories/preproject/proposal_revert.py:87-97`
  - `server/migrations/versions/s0_1022_proposal_item_run_undo.py:137-139`
- **严重度**：`should-fix`
- **具体失败场景**：
  `Row.created_at`（`core/orm_base.py:24`）取自应用进程 Python 墙钟 `clock.now()`。当小Pai 在 Temporal Worker 执行 `proposal.item.patch`、而负责人在 Web 进程提交评审（`proposal.g0.submit`）时：
  - 若 Web 进程时钟比 Worker 慢，运行**之后**提交评审形成的 `ProposalSubmission.created_at` 可能早于 `min(v.created_at)`，导致**漏挡**；尤其当该运行仅修改已有条目（`first_version > 1`，`item_id` 不在 `revert_originals_consumed` 的 `ids` 中）且评审后退回时，`frozen_document` 冻结了该运行改写的内容却仍能被整次撤回；
  - 若 Web 进程时钟比 Worker 快，退回立项书在运行**之前**的 `ProposalSubmission.created_at` 可能 `>= min(v.created_at)`，导致**误挡**退回后小Pai 新运行的合法撤回。
- **建议修法**：
  改用由 `m3_proposal_guard` 强制单调递增的立项书版本号比较：`proposal_submissions.revision >= min(r.subject_revision)`（其中 `r` 为本次运行的 `proposal.item.patch` 回执，或等价地 `proposal_revisions.revision`）。因 `proposal.g0.submit` 在冻结当前 `row.revision` 后再使 `row.revision += 1`，运行前提交并退回的 `ps.revision` 严格小于运行写入的 `r.subject_revision`，运行后的任何提交则必满足 `ps.revision >= min(r.subject_revision)`，完全不依赖墙钟。

---

### 7. [should-fix] 关键路径与边界场景存在明显测试缺口

- **位置**：`server/tests/categories/preproject/test_proposal_item_revert_pg.py:1-239`
- **严重度**：`should-fix`
- **具体失败场景**：
  当前仅 4 个测试函数（5 组用例），未覆盖若干决定正确性的路径（其中多个正是上述 Findings 1–4 未被捕获的原因）：
  1. **纯 `proposal.item.patch` 携带 `source_refs`（含私有来源）时的 `proposal_sources` 重算与 `private_source_count` / `effective_visibility` 恢复**：现有新建条目用例不带 `source_refs`，混合用例带有 `evidence_links`（会同时触发 `m3_evidence_link_atom` 重算），因此 `m3_atom_guard` 独立重算 `proposal_sources` 并通过 `m3_proposal_guard` 更新 `private_source_count`/`effective_visibility` 的路径尚未单独验证；
  2. **同一次运行多次 patch 同一条目**，以及**同一次运行先建 `evidence.link.create` 再 patch 同一条目**（触发 Finding 3）；
  3. **退回（`returned`）立项书被小Pai 修改后的合法撤回**，以及**运行后提交又退回的立项书必须被挡**；
  4. **含 T1 人工确认候选（`prepared_by_run_id`）的运行**应返回 409 `UNDO_BLOCKED_BY_DEPENDENCY`（触发 Finding 4）；
  5. **外部有效 `evidence_link` 阻断**（分别挂在 `base` 版本 `first-1` 和运行写入版本上），以及**其他当前条目引用本次新建条目阻断 vs 引用本次仅修改的已有条目不误挡**；
  6. **非负责人/非本人撤回拒绝**与**混合 `proposal.item.patch` + `category.knowledge.add`**（触发 Finding 1）；
  7. **数据库守卫对抗负例**（直接检验 `s0_1022` 拒绝伪造补偿内容、伪造空修订、篡改清单）。
- **建议修法**：
  在 `test_proposal_item_revert_pg.py` 补齐上述实库用例与数据库守卫负例。

---

### 8. [nit] `s0_1022.downgrade()` 未保护已存在立项书整次撤回补偿记录的库

- **位置**：`server/migrations/versions/s0_1022_proposal_item_run_undo.py:231-236`
- **严重度**：`nit`
- **具体失败场景**：
  离线静态重建并校验 `s0_1022` 对 4 个函数的全部字符串替换后，确认每条锚点唯一命中（`count == 1`），`downgrade()` 可将 4 个函数文本**逐字节精确还原**到 `s0_1021` 状态。但与同系列 `s0_0986_knowledge_run_undo.py:147-156` 和 `s0_1001_external_wait_run_undo.py:302-313` 相比，`s0_1022.downgrade()` 未先检查库中是否已存在 `ai.run.revert` 写入的 `proposal_item_versions`/`proposal_revisions` 记录。
- **建议修法**：
  在 `downgrade()` 开头加共享锁并检查 `EXISTS (SELECT 1 FROM proposal_item_versions v JOIN action_receipts r ON r.tenant_id=v.tenant_id AND r.id=v.receipt_id WHERE r.operation='ai.run.revert')`，存在时抛出保护性异常；无补偿历史的库仍可正常往返降级。

---

## 按 5 项复核要点的逐项核对小结

1. **应拒而未拒 / 伪造与重放**：
   - 发现 **Finding 2（blocker）**、**Finding 5（should-fix）**、**Finding 6（should-fix）**。
   - **已核对无问题**：`m3_evidence_revert_confirmation` 严格绑定同事务 `rx = cx = txid_current()%4294967296`、本人人类身份与完整回执快照；`m3_atom_guard` 对补偿版本逐字核对 `kind`/`content`/`source_refs`/`removed` 与 `undo_base`/`undo_latest`；`proposal_item_versions` 与 `proposal_revisions` 保持只追加不删除；`m3_evidence_run_revert_atom` 逐条核对原回执存在同事务补偿版（`compensation.xmin = rx`）；外部修改、新建条目被别处引用、运行后提交（无时钟偏差时）均能阻止部分撤回。
2. **合法撤回误拒（false blocks）**：
   - 发现 **Finding 1（blocker）**、**Finding 3（should-fix）**、**Finding 4（should-fix）**、**Finding 6（should-fix）**。
   - **已核对无问题**：同一次运行多次 `proposal.item.patch` 同一条目（无交错关联时）可正确回退到 `first - 1`；修改运行前已有条目时（`first_version > 1`）不把 `item_id` 放入消费扫描 `ids`，不会因别处引用该已有条目而误挡；立项书处于 `returned` 状态且上次提交早于本次运行时（无时钟偏差时）允许撤回。
3. **SQL 正确性、触发器顺序与降级还原**：
   - 离线重建 `s0_1021` 全部 4 个函数并执行 `s0_1022` 升/降级字符串替换：4 个函数锚点均唯一命中，降级逐字节精确还原；`revert_originals_consumed` 对 `ar.revert_receipt_id` 为 `NULL` 的三值逻辑通过 `coalesce(..., false)` 处理正确；`m3_atom_guard` 在 `proposal_revisions` 分支内以 `SECURITY DEFINER` 重算 `proposal_sources` 后只更新 `private_source_count` 与 `effective_visibility`（未改 `context_hint`，因 `proposal_revert.apply` 已在 `revision += 1` 时置 `context_hint = True`），可正确走过 `m3_proposal_guard` 的 `NEW.revision = OLD.revision` 分支；与 `m3_evidence_link_atom` 的延迟触发器重算均读取事务最终表状态，顺序无关且幂等；`m3_evidence_share_atom` 与 `m3_proposal_baseline_guard` 不冲突。
   - 发现 **Finding 1**、**Finding 2**、**Finding 5**、**Finding 6**、**Finding 8**。
4. **与 AGENTS.md 不可协商项 1（DC-11 / P165 / P241）的一致性**：
   - **未发现政策原则冲突**：`proposal.item.patch` 属于 P165/P241 免资格可撤回 T0 封闭清单，补齐真撤回后从 `KNOWN_GAPS` 移除（剩余 5 项）符合要求；整次撤回严格由具名本人 T1 确认，AI 永不取得 T2 权限；原始版本、修订与回执只追加不覆盖，补偿版本署名确认撤回的人（`origin='human'`），后续 AI 无法未经确认覆盖人工值。唯一行为偏差为 Finding 4（T1 人工确认候选被 403 而非 409 挡住）。
5. **测试缺口**：
   - 见 **Finding 7（should-fix）**。
