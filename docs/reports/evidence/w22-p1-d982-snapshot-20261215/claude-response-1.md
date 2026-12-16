# 对 agy 方案意见的处理（Claude，12-15）

六项必改全部采纳，实现如下（未提交）：

1. **`s0_1029`**（`server/migrations/versions/s0_1029_snapshot_run_undo_kept.py`）。`revert_originals_consumed` 改了以下几处：
   - 操作白名单与目标跳过列表加入快照；
   - 新增快照回执绑定分支：主体类型、版本 1、快照行的回执、登记运行与本人都要对上；
   - 新增纯快照运行守卫；
   - 本人采纳快照候选的 `actor_id` 分支（`result->>'prepared_by_run_id'=ar.id`）。

   `m3_evidence_run_revert_atom` 改了以下几处：
   - `probe_receipt` 加入快照；
   - `targets` 排除快照；
   - 保留清单双向核对：键集合严格等于四项，`reason_code` 固定，`reason` 非空，与运行快照回执按 `receipt_id` 一一对应，无快照时不得带清单；
   - `FOR original` 新增快照分支。

   `downgrade()` 锁表，已有保留快照的撤回回执时拒绝降级。空库上 `s0_1028 → s0_1029 → s0_1028 → s0_1029` 两个函数逐字还原。
2. **按网址复用**：`registered_snapshot_reads.py` 抽出 `servable_snapshots(scope, url)`，只取 `visibility='category'` 且 `status in (ok, partial)` 的快照。原单元用例的内存会话不执行查询条件，所以在真实库上测：去掉这两条过滤时用例失败。
3. **纯快照运行**：`run_revert.prepared` 返回 409，文案“本次运行只登记了不可撤回的公开网页快照，没有可撤回的草稿结果。”数据库也同样拒绝。
4. **预览与前端**：
   - `preview_view` 返回 `kept_public_snapshots`，`effect` 文案注明保留的份数；
   - 原因文案不含内部编号，也不写死“论断、关联与知识”；
   - `run-withdrawal-result.tsx` 在没有 `npi_changes` 时也渲染保留的快照；
   - `xiaopai.tsx` 的撤回预览展示；
   - `candidate-undo.tsx` 补说明。
5. **本人采纳的快照候选**：`run_store.prepare_run_revert` 与数据库同步放行。
6. **锁定**：`KNOWN_GAPS == frozenset()`，`KEPT_ON_REVERT` 只含快照一项。`test_universal_run_revert_pg.py` 的占位改为 `category.parameter.publish`，继续守住“如实 409、不写墓碑”。

**用例**：`tests/agent/kernel/test_snapshot_run_revert_pg.py` 8 项通过，覆盖以下情形：

- 快照 + 品类知识：两份快照，另有他人知识引用其中一份，仍可撤回；
- 快照 + 论断；
- 纯快照运行返回 409；
- 本人采纳的快照候选可一并撤回；
- 三种篡改：删掉一项、原因为空、在无快照的运行上伪造清单，都被拒绝，库日志都是 `kept public snapshot manifest mismatch`；
- 私有快照不遮挡、不阻断按网址读取。

覆盖、按网址读取、通用撤回用例共 42 项通过。前端：tsc、eslint、xiaopai 相关 mjs 52 项通过。

**未照做的一处**：没有把 `category.knowledge.add` 加进 `probe_receipt`。只有知识的运行至今由原有路径处理，改它会扩大这次的范围；含快照的运行已经能保证进原子检查。
