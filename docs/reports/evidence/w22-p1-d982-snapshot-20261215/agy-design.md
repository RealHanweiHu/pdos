# D982 `research.snapshot.register` 整次撤回方案设计复核（agy）

> **结论（Verdict）：有条件同意（agree with changes）**
>
> 总体判断：将 `research.snapshot.register` 按 P120 不可变公开引用在整次撤回中“明确保留、如实告知”，同时照常撤回本次运行基于它写下的论断、关联、知识与提案/定义草稿，方向成立且符合 P120 / P241 / P276 / 不可协商项 1 的边界（与 D934 旁表墓碑本质不同）。
>
> 但按当前代码核查，原方案存在 **6 项必须在实现前/实现中落实的修改**（含 `s0_1029` 漏改 `revert_originals_consumed`、漏加 `probe_receipt` 导致“快照 + 品类知识”运行绕过整个数据库原子触发器、漏加 `FOR original` 分支、私有快照在 `registered_snapshot_reads.py` 毒化后续 `research.read`、纯快照运行 0 变更返回 200、以及预览/前端展示与 T1 快照候选回执处理缺口）。

---

## 一、前提事实逐项核实

1. **免资格与缺口位置属实**：`research.snapshot.register` 登记在 `server/pdos_next/agent/domain_bindings/private_drafts.py:98`（`_category_bound`），工具档位为 `T0`（`server/pdos_next/agent/domain_bindings/tools.py:173`），也是 `server/tests/agent/kernel/test_run_revert_coverage.py:33-37` 中 `KNOWN_GAPS` 的最后一项。
2. **整次撤回当前被拒属实**：`server/pdos_next/core/run_revert.py:303-307` 的兜底 `else` 拒绝含该回执的非 NPI 运行（NPI 混合运行走 `core/run_revert.py:115-124`，已按 `s0_0928_npi_mixed_withdrawal.py:17-34` 将非 NPI 回执列入 `retained_items`）。
3. **表结构与不可撤回边界属实，但须补充 `visibility` 事实**：
   - `public_web_snapshots`（`server/pdos_next/core/agent_records.py:484-515`）无 `Current` 指针，挂有 `kernel_append_only()` 触发器（`server/migrations/schema_s0_0700.py`）和提交时溯源守卫 `kernel_snapshot_registration_guard()`（`server/migrations/schema_s0_0744.py:102-124`、`schema_s0_0745.py:9-12`）。
   - P120 第 2 项（`docs/design/2026-10-08-pdos-next-design-confirmation.md:2003,2008`）与 `server/pdos_next/originals/source_withdraw.py:7-8` 明确公开研究快照不在 `evidence.source.withdraw`（T2）范围内、不可撤回。
   - **原方案漏提的关键事实**：在私有上下文（`run.private_context=True`，如私有立项书）中登记的快照，其 `public_web_snapshots.visibility` 是 `"private"` 而非 `"category"`（`server/pdos_next/agent/subtasks/snapshot_command.py:162,406`，且被 `kernel_snapshot_guard()` 强制约束）。这会直接触发下文第二部分发现的真实残留缺陷。
4. **数据库阻断点不止 `m3_evidence_run_revert_atom` 一处**：当前 `s0_1028` 基线下，`revert_originals_consumed()` 与 `m3_evidence_run_revert_atom()` 共有 **6 处**与 `research.snapshot.register` 耦合，详见第四部分。

---

## 二、问题 1：P241 / 不可协商项 1 合规性与残留活跃效应核查

### 1. 为什么“保留并在预览/回执中如实说明”可接受（且不构成 D934 退化）
- D934（P276，`docs/design/2026-10-08-pdos-next-design-confirmation.md:4274-4287`）否决的是“写旁表墓碑却对用户宣称业务记录已撤回，而看板/提醒/数字/门禁/小Pai 仍把它当有效业务记录”的虚假撤回。
- `PublicWebSnapshot` 不是业务草稿、业务承诺或业务论断，而是对公开网页在某时刻原文的 SHA-256 封存件；P120 已在架构上确定它连具名 T2 都不可撤回。运行产生的真正业务写操作（`evidence.claim.record`、`evidence.link.create`、`category.knowledge.add`、`proposal.item.patch`、`product.definition.item.patch`）全部按原有状态机真正撤回，且受各自下游消费守卫保护。
- 因此，在满足下文 6 项修正的前提下，将 `research.snapshot.register` 划为 P120 特例（保留快照 + 撤回全部派生业务写入 + 预览与回执如实声明），符合 P241 与不可协商项 1 的本意。

### 2. 逐子系统残留效应核查

| 子系统 | 核查位置 | 撤回后是否残留用户预期消失的活跃效应 |
|---|---|---|
| **企业检索索引** | `server/pdos_next/agent/enterprise_search/schemas.py:11-26`、`action_sources.py:29-46`、`knowledge_sources.py:28,73-78`、`assistant_sources.py:157-176,279-290` | **无残留。** `public_web_snapshots` 不是独立检索 `SourceType`，仅作为 `knowledge` 的依赖根参与权限/有效性复核。运行的 `category.knowledge.add` 与 `evidence.claim.record` 撤回后，快照不会出现在检索结果中。 |
| **立项书 / 根来源（`proposal_sources`）** | `server/pdos_next/domain/categories/preproject/root_sources.py:164-208`、`evidence_service.py:112-117`、`server/migrations/versions/s0_1022_proposal_item_run_undo.py:88-97`、`agent/domain_bindings/proposal_context.py:364-450` | **无残留。** `proposal_sources` 与 `private_source_count`/`effective_visibility` 在关联撤回（`m3_evidence_link_atom`）及提案条目补偿（`m3_atom_guard`）时均由 `m3_evidence_proposal_roots()` 重算；`proposal_context.admit_created()` 仅写入已被标为 `reverted_at` 的原运行 `run.versions`，不产生跨运行外溢。 |
| **品类知识来源** | `server/pdos_next/domain/categories/preproject/category_service.py:133-147`、`agent/subtasks/research_knowledge.py:134-160` | **无残留。** 两者均仅按显式 `snapshot_id` 读取；运行的 `category.knowledge.add` 经 `knowledge_revert` 撤回/恢复后，不再引用该快照。 |
| **品类研究台账引用** | `server/pdos_next/agent/domain_bindings/category_research_refs.py:97-120` | **无残留。** 仅校验某次 `category.create` 候选中显式携带的 `snapshot_read_refs`（`registered_snapshot/v1`）。 |
| **自动化触发器** | `server/pdos_next/core/service.py:143`、`domain/automations/service_runtime.py:249-268,301-302`、`domain/automations/schemas.py:114,156-162` | **无残留。** `research.snapshot.register` 发出的 `research.snapshot_registered` 被显式归为 `source_kind="external_input"`，进入 `queue_event()` 后被无条件压制为 `EXTERNAL_TRIGGER_DISABLED`，不会触发自动化运行。 |
| **⚠️ 已登记快照按 URL 复用读取（唯一真残留缺陷！）** | `server/pdos_next/agent/subtasks/registered_snapshot_reads.py:146-185` | **存在真实活跃残留，且私有快照路径是硬缺陷：** 见下方详述。 |
| **⚠️ 纯快照运行（0 项可撤回草稿）与技能撤回率** | `server/pdos_next/core/run_revert.py:183-382`、`server/migrations/schema_s0_0874.py:56-60` | **存在语义失真风险：** 见下方详述。 |

#### 必改点 A：`RegisteredSnapshotReads` 按 URL 查库会因保留的私有快照毒化后续 `research.read`
- `server/pdos_next/agent/subtasks/registered_snapshot_reads.py:146-163` 是**全库唯一按 `url`/`final_url` 而非显式 `snapshot_id` 查询 `public_web_snapshots` 的位置**：
  - 第 148–152 行只过滤了 `tenant_id`、`category_id` 与 `url`/`final_url`，**未过滤 `visibility == "category"` 与 `status.in_(["ok", "partial"])`**。
  - 在私有提案运行（`run.private_context=True`）中登记的快照 `visibility="private"`、`owner_id=requester_id`（`snapshot_command.py:162,406`），在发起人自己的 RLS（`visibility='category' OR owner_id=scope_requester()`，`schema_s0_0700.py`）下可见。
  - 当该运行整次撤回后快照被保留，同一发起人日后在该品类的任何新运行中执行 `research.read(url=...)` 时：
    1. 若该 URL 只有这一条私有快照，会命中它并在第 176 行（`row.visibility != "category"`）直接抛 `SOURCE_UNAVAILABLE（"原品类快照不可读或缺少出站上下文绑定。"）`，**永久阻断发起人重读该 URL**；
    2. 若品类下另有一条 `visibility="category"` 快照，`len(rows) == 2 != 1` 会在第 157–162 行抛 `VERSION_CONFLICT（"此网址有多个快照版本，须先明确固定来源。"）`，**永久毒化该 URL 读取**。
- **要求**：在 `server/pdos_next/agent/subtasks/registered_snapshot_reads.py:148-152` 的查询中补齐 `PublicWebSnapshot.visibility == "category"` 与 `PublicWebSnapshot.status.in_(["ok", "partial"])`。
- **已知可接受余波（须写入 P282）**：对于 `visibility="category"` 且 `status in {"ok","partial"}` 的保留快照，后续同品类运行若再次 `research.read` 同一 URL，仍会经 `registered_snapshot_reads.py:146-166` 复用该不可变快照（而不是重新抓公网，或若该 URL 已有另一条快照则报 `VERSION_CONFLICT`）。这是 P120“公开快照不可撤回”在按 URL 缓存上的固有效果，P282 应明示，不隐藏。

#### 必改点 B：纯快照运行（没有任何可撤回业务写入）必须如实拒绝，不能“零变更返回 200”
- 若某次运行只包含 `research.snapshot.register` 回执（无任何论断、关联、知识、提案/定义修订等可撤回写入）：
  - 若允许 `ai.run.revert` 返回 200，则实际业务状态**零变化**，却把运行标成 `reverted=true`，同时 `kernel_skill_t0_facts`（`server/migrations/schema_s0_0874.py:56-60`）会把它计入技能撤回率触发质量熔断，且“本次运行据它写下的……已一并撤回”文案也与事实不符。
- **要求**：当运行的全部回执都属于 `KEPT_ON_REVERT`（即可撤回回执数为 0）时，在 `core/run_revert.py`（以及数据库守卫 `revert_originals_consumed` / `m3_evidence_run_revert_atom`）中明确拒绝，返回 `409 UNDO_BLOCKED_BY_DEPENDENCY`：`"本次运行只登记了不可撤回的公开网页快照，没有可撤回的草稿结果。"`。

---

## 三、问题 2：是否有读者把快照当作“运行论断”而非“公开引用”？

已逐一核查 `server/pdos_next/` 中全部引用 `PublicWebSnapshot` / `public_web_snapshots` 的 22 个代码文件与 SQL 函数：
- 领域读取与引用校验：`domain/categories/preproject/{evidence_service.py:112-117, root_sources.py:183-207, claim_access.py:29-38,66-78, category_service.py:133-147, service.py:166-188, baseline.py:292-316}`、`agent/domain_bindings/{m3_spec_compare.py:193-199, domain_reads.py:169-175, proposal_context.py:140-142,254,273-276}`。
- 跨运行研究读取账本与溯源：`agent/subtasks/{snapshot_read_ledger.py:107-244, snapshot_locator.py:55-88, research_knowledge.py:134-160}`、`agent/domain_bindings/category_research_refs.py:97-120`、SQL 函数 `m3_evidence_root`（`s0_0864_evidence_root_check.py:95-104`）、`m3_definition_item_sources_valid`（`schema_s0_0754.py`）、`m3_definition_source_state`（`schema_s0_0742.py`）、`kernel_snapshot_registration_proven` / `kernel_snapshot_page_proven`（`schema_s0_0744.py:11-180`）。
- 同运行绑定优化：`agent/domain_bindings/domain_adapter.py:447` 与 `proposal_context.py:431` 仅在 `snapshot.registered_by_run_id == run.id` 时用于该活跃运行自身（运行撤回后 `reverted_at` 已置位且 `cancel_epoch` 递增，不会再执行新写入）。
- 留存清理与会话 ACL：`server/migrations/versions/s0_0952_memory_retention.py:38,50`（已撤回运行本身已有 `r.revert_receipt_id IS NULL` 保护）、`agent/session/{conversation_acl.py:117,606, conversation_permissions.py:143-144}`、`originals/lifecycle/{access.py:180, catalog.py:2862}`。

**结论**：**没有任何读者把 `PublicWebSnapshot` 当作运行 `registered_by_run_id` 的业务论断**，全部读者均将其视为带 SHA-256 完整性的原始网页快照引用（`snapshot_read_ledger.py:108-112` 本就明确不依赖读取者可见原运行）。唯一需要修的读者是上文指出的 `registered_snapshot_reads.py:148-152`（缺 `visibility`/`status` 过滤，而非信任语义问题）。

---

## 四、问题 3：数据库守卫（`s0_1029`）形态与其他必须同步改动项

### 1. 迁移 `s0_1029`（`down_revision = "s0_1028"`）必须覆盖的全部 SQL 改点

原方案第 3 点只提到给 `m3_evidence_run_revert_atom` 的 `NOT IN` 加一项并验清单；对照当前 `s0_1028` 实装 SQL，实际有 **6 处必改**（否则预检、提交或“快照 + 知识”路径会直接失败或漏检）：

1. **`public.revert_originals_consumed(uuid, uuid, jsonb, uuid[])`（`s0_1027` 锚点，预检与提交共用）**：
   - **操作白名单**：在 `rr.operation NOT IN (...,'release.package.assemble')`（`s0_1027_release_package_run_undo.py:154-155`）加入 `'research.snapshot.register'`。不改这里，`revert_subjects_consumed()` 预检和 `m3_evidence_run_revert_atom()` 提交都会直接返回 `true` 挡死。
   - **目标跳过列表**：在 `rr.operation NOT IN (...,'release.package.assemble') AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(targets) ...)`（`s0_1027_release_package_run_undo.py:158-159`）加入 `'research.snapshot.register'`，因保留快照不进入 `targets`。
   - **快照回执绑定核验**：新增分支拒绝异常形状或无对应实体行的回执：
     ```sql
     OR (rr.operation='research.snapshot.register' AND (
      rr.subject_type IS DISTINCT FROM 'public_web_snapshot'
      OR rr.subject_revision IS DISTINCT FROM 1
      OR NOT EXISTS(SELECT 1 FROM public_web_snapshots s
       WHERE s.tenant_id=t AND s.category_id=c AND s.id=rr.subject_id
        AND s.receipt_id=rr.id AND s.registered_by_run_id=ar.id
        AND s.owner_id=ar.requester_id)))
     ```
   - **纯快照运行守卫**：增加 `OR NOT EXISTS(SELECT 1 FROM action_receipts r WHERE r.tenant_id=t AND r.id=ANY(own_receipts) AND r.operation<>'research.snapshot.register')`，在数据库层同样封死“只有快照、0 项可撤回写入”的空撤回。
   - **T1 人工采纳快照候选回执（见下方第 2 点）**：若放行 T1 人工采纳的 `snapshot_candidate`，须在 `rr.actor_id = ar.writer_id OR ...` 条件中同步补上对应分支。
   - 注：`revert_subjects_consumed()`（`s0_1017_external_wait_undo_consistency.py:29-38`）直接委托 `revert_originals_consumed()`，快照无 `Current` 指针，无需额外改 `revert_subjects_consumed()`。

2. **`public.m3_evidence_run_revert_atom()`（`s0_1027` 锚点）**：
   - **入口 `probe_receipt` 白名单（⚠️ 关键漏改）**：在 `probe_receipt.operation IN (...,'release.package.assemble')`（`s0_1027_release_package_run_undo.py:218-219`）加入 `'research.snapshot.register'`。
     - **原因**：`category.knowledge.add` 目前不在 `probe_receipt` 里！最典型的公网研究流程是“注册快照 `research.snapshot.register` + 沉淀品类知识 `category.knowledge.add`”（不含 `claims` 也不含 `evidence_links`）。如果不把 `'research.snapshot.register'` 加进 `probe_receipt`，这类运行撤回时会在 `m3_evidence_run_revert_atom()` 开头直接 `RETURN NULL`，**整段 `kept_public_snapshots` 清单校验、`receipt_ids` 校验与 `revert_originals_consumed` 全部被跳过**！（顺带也可考虑将 `'category.knowledge.add'` 一并补入 `probe_receipt`，但其本身并非本次强依赖。）
   - **`targets` 排除列表**：在 `receipt.operation NOT IN (...,'release.package.assemble')`（`s0_1027_release_package_run_undo.py:222-223`）加入 `'research.snapshot.register'`，且**不加** `UNION ALL`，从而把保留快照排除在下游消费扫描 `ids` 之外（他人引用该快照不阻断本次运行撤回；他人引用本次运行派生出的 claim/link/knowledge 仍被各自的 `targets` 阻断）。
   - **双向 `kept_public_snapshots` 清单校验（不硬编码中文文案）**：
     - 建议清单元素结构为：`{"receipt_id": "<uuid>", "snapshot_id": "<uuid>", "reason_code": "immutable_public_snapshot", "reason": "<非空中文说明>"}`（比原提案多 `receipt_id` 与机读 `reason_code`，避免把中文文案焊死在 SQL 触发器里导致以后调措辞还要发迁移）。
     - 当运行存在 `research.snapshot.register` 回执时，校验：`jsonb_typeof(r.result->'kept_public_snapshots') = 'array'`；每项键集合严格等于 `ARRAY['receipt_id','snapshot_id','reason_code','reason']`、`reason_code = 'immutable_public_snapshot'`、`length(btrim(coalesce(item->>'reason',''))) > 0`；且按 `(receipt_id, snapshot_id)` 排序聚合后与运行全部 `research.snapshot.register` 回执严格一一对应（无漏项、无重复、无伪造）。
     - 当运行**不存在** `research.snapshot.register` 回执时，校验 `NOT (r.result ? 'kept_public_snapshots') OR r.result->'kept_public_snapshots' = '[]'::jsonb`，防止无快照运行伪造保留清单。
   - **`FOR original` 循环分支（⚠️ 关键漏改）**：在 `s0_1027_release_package_run_undo.py:250-260` 锚点前加入：
     ```sql
     ELSIF original.operation='research.snapshot.register' AND original.subject_type='public_web_snapshot' THEN
      IF NOT EXISTS(SELECT 1 FROM public_web_snapshots s
       WHERE s.tenant_id=NEW.tenant_id AND s.category_id=NEW.category_id
        AND s.id=original.subject_id AND s.receipt_id=original.id
        AND s.registered_by_run_id=NEW.id AND original.subject_revision=1)
       OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(r.result->'kept_public_snapshots') item
        WHERE item->>'receipt_id'=original.id::text
         AND item->>'snapshot_id'=original.subject_id::text) THEN
       RAISE EXCEPTION 'kept public snapshot record or manifest missing' USING ERRCODE='23514';
      END IF;
     ```
     不加此分支，所有含快照回执的运行都会落入 `ELSE RAISE EXCEPTION 'evidence run revert unsupported result'`。
   - **`downgrade()` 保护与逐字节往返**：参照 `s0_0928` / `s0_1022` / `s0_1025`–`s0_1027`，`downgrade()` 先 `LOCK TABLE public.action_receipts IN SHARE MODE`，若库内已存在 `operation='ai.run.revert' AND result ? 'kept_public_snapshots'` 的历史回执则拒绝降级；空库上反向替换恢复两个函数逐字节一致。

### 2. T1 人工采纳的 `snapshot_candidate` 回执耦合点（必须明确处理）
- 当技能因质量暂停或未获 T0 资格退回 T1 时，用户确认快照候选会走 `server/pdos_next/agent/subtasks/snapshot_command.py:418-420`（设置 `row.prepared_by_run_id = proof.run.id`、`action_result["prepared_by_run_id"]`），并由 `server/pdos_next/core/service.py:712` 将 `Receipt.agent_run_id` 设为该 `run.id`、而 `Receipt.actor_id` 为 `run.requester_id`（人工本人，而非 `run.writer_id`）。
- 当前 `server/pdos_next/agent/session/run_store.py:332-348` 与 `revert_originals_consumed` 的 `rr.actor_id` 校验只放行 `evidence.claim.record` / `product.definition.item.patch`（以及 NPI 候选）的人工采纳回执，**会以 403 `FORBIDDEN_SCOPE` 拒掉含人工采纳快照回执的整次运行撤回**。
- **建议**：在 `run_store.py:341-347` 和 `revert_originals_consumed` 同步放行“同一运行准备、由本人采纳的 `research.snapshot.register` 回执”（校验 `result->>'prepared_by_run_id' == run.id` 且绑定 `public_web_snapshots`），同样记入 `kept_public_snapshots`，避免技能降回 T1 时连同运行其他 T0 草稿一起无法整次撤回。

### 3. 应用层与前端必须同步改动的点
1. **`server/pdos_next/core/run_revert.py`**：
   - 新增 `KEPT_ON_REVERT = {"research.snapshot.register": "public_web_snapshot"}` 与 `RevertPlan.kept_snapshots`（`core/run_revert.py:76-91`）。
   - `prepared()`（`core/run_revert.py:183-312`）核验每个 `research.snapshot.register` 回执及其 `PublicWebSnapshot` 行（同租户/品类/运行/回执/负责人、`subject_revision == 1`），放入 `kept_snapshots` 而不加入 `subjects` 和 `targets`；若全部回执均在 `kept_snapshots` 中（无任何可撤回项），抛 409 `UNDO_BLOCKED_BY_DEPENDENCY`。
   - **`preview_view()`（`core/run_revert.py:394-414`，原提案遗漏）**：必须在确认前就返回 `kept_public_snapshots` 并更新 `effect` 文案，让用户在点“确认本次撤回”之前看到快照将保留，而不是确认后才在回执里看到。
   - **文案收敛**：用户可见 `reason` 去掉内部决策号 `（P120）`（遵循 P242 去内部编号），且不写死“论断、关联与知识”（该运行可能撤回的是提案条目或定义条目），建议改为：`"公开网页快照是不可变的公开引用，整次撤回不删除；本次运行产生的可撤回业务草稿已一并撤回。"`。
2. **前端 UI（原提案提到“UI/小Pai text says so”，实际当前组件会静默不渲染）**：
   - `web/src/features/xiaopai/run-withdrawal-result.tsx:8` 当前写死 `if (!value?.npi_changes) return null;`，所有非 NPI 整次撤回结果都不会显示！须扩展 `WithdrawalResult` 类型支持 `kept_public_snapshots`，即使无 `npi_changes` 也渲染保留的公开快照条数与原因。
   - `web/src/features/xiaopai/xiaopai.tsx:147,490,496`：预览区（第 496 行）同步展示 `revert.review.kept_public_snapshots`；结果区（第 490 行）通过更新后的 `RunWithdrawalResult` 展示。
   - `web/src/features/xiaopai/candidate-undo.tsx:23-29`：`notes` 补充 `"research.snapshot.register": "公开网页快照是不可变的公开引用，登记后不能撤回。"`。
3. **防回归覆盖锁与必测 PG 场景**：
   - `server/tests/agent/kernel/test_run_revert_coverage.py`：将 `KEPT_ON_REVERT` 并入 `COVERED`、`KNOWN_GAPS` 清空，并新增两条硬锁测试：`assert KNOWN_GAPS == frozenset()` **以及** `assert KEPT_ON_REVERT == {"research.snapshot.register": "public_web_snapshot"}`（防止 `KEPT_ON_REVERT` 日后演变成第二个 D934 逃生口）。
   - `server/tests/agent/kernel/test_universal_run_revert_pg.py:65-70`：将原占位用例 `("research.snapshot.register", "public_web_snapshot")` 替换为真正不支持整次撤回的操作，继续守住 409 不写墓碑不变量。
   - 新增 PG 集成用例至少覆盖：(1) 快照 + Claim/Link 混合运行整次撤回（含下游引用该快照不阻断、下游引用该 Claim 仍 409 阻断）；(2) **快照 + `category.knowledge.add`（无 Claim/Link）** 混合运行整次撤回，验证 `probe_receipt` 触发 `m3_evidence_run_revert_atom`；(3) 篡改/漏项/无快照伪造 `kept_public_snapshots` 均被数据库触发器 `23514` 拦截；(4) 纯快照运行 409 拒绝；(5) 私有提案运行撤回后保留私有快照，后续同品类 `research.read(url)` 不再报错；(6) T1 人工采纳快照候选 + T0 草稿混合运行撤回；(7) `s0_1029` 升级/降级/再升级逐字节往返与历史保护拒绝降级。

---

## 五、结论

- **Verdict**：**有条件同意（agree with changes）**
- 按上述 **6 项必改**（① `s0_1029` 补全 `revert_originals_consumed` + `probe_receipt` + `FOR original` + 结构化非硬编码中文清单 + `downgrade` 保护；② 修 `registered_snapshot_reads.py:148-152` 过滤 `visibility="category"` 与 `status`；③ 纯快照运行 409 如实拒绝；④ 补 `preview_view` 与 `RunWithdrawalResult` / `xiaopai.tsx` / `candidate-undo.tsx` 展示并去 `（P120）` 内部号；⑤ 处理或明确 T1 人工采纳 `snapshot_candidate` 回执；⑥ 用例同时锁死 `KNOWN_GAPS == frozenset()` 与 `KEPT_ON_REVERT` 单项封闭）落地并补记 P282 后，即可实现并提交复核。
