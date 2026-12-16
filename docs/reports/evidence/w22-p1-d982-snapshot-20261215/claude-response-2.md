# 对 agy 实现复核（第二轮）的处理（Claude，12-15）

结论 approve with changes。四条 should-fix 与三条 nit 全部采纳（未提交）：

1. **采纳候选可伪造**：`s0_1029` 的本人采纳分支除 `prepared_by_run_id` 外，还要求以下三项，`run_store.prepare_run_revert` 同步核对：
   - `confirmation_id` 非空；
   - 一张已消费的 `research.snapshot.register` 确认单：本人、本品类，其 `snapshot` 写明本运行与本快照；
   - 本运行的 `snapshot_candidate_adopted` 事件指名本回执。

   夹具改为写入真实的确认单和事件。新增负例：只有 JSON 字段、没有确认单和事件时，403。
2. **原因字段类型与空白**：要求 `jsonb_typeof(item->'reason')='string'`，并用 `btrim(..., E' \t\n\r')`。三处排序加 `COLLATE "C"`。
3. **预览时态**：`KEPT_SNAPSHOT_REASON` 改为中性的“……整次撤回不删除，只撤回本次运行产生的可撤回草稿。”预览和回执同一句。
4. **测试缺口**：
   - **前端**：`xiaopai.test.mjs` 新增用例，覆盖以下几点。`candidate-batch.test.mjs` 改为断言新的快照说明。
     - 预览显示“将保留的公开网页快照”，不含“已办理”“已一并撤回”“撤回记录”；
     - 结果显示快照与撤回记录号；
     - 既无 NPI 变更也无保留快照时，什么都不渲染。
   - **后端**：`test_snapshot_run_revert_pg.py` 从 8 项增至 17 项。数据库篡改改为 7 种参数化，库日志均为 `kept public snapshot manifest mismatch`：
     - 删掉一项；
     - 原因只含制表符和换行；
     - 原因是对象；
     - 清单不是数组；
     - 换了 `snapshot_id`；
     - 同一回执出现两次；
     - 多一个键。

     其余新增用例：
     - 含快照的运行里论断已被他人消费，仍然 409；
     - 应用层放过纯快照运行时，数据库函数自己拒绝；
     - 私有提案运行整次撤回成功，私有快照原样保留；
     - 按网址复用时，不可用状态的品类快照也不提供。
   - **降级保护**：有保留快照的撤回回执时，`alembic downgrade s0_1028` 报 `Preserve whole-run undos that kept public web snapshots`。
5. **前端小问题**：预览时 `aria-label` 改为“将保留的公开网页快照”；非 NPI 的实际结果显示撤回记录号。
6. **NPI 混合运行**：`npi/withdrawal.py` 对快照回执给出“公开网页快照是不可变的公开引用，整次撤回不删除。”
7. **不对称**：没有快照的运行，回执里不得出现 `kept_public_snapshots` 键，连空数组也不行。这样降级判据 `result ? 'kept_public_snapshots'` 与触发器一致。

`category.knowledge.add` 不进入 `probe_receipt`：采纳你的结论，作为既有边界记录，不在本项扩大。

测试库上用“换回旧片段、换上新片段”的脚本更新了两个函数（等同于降级再升级）。因为库里已有受保护的撤回回执，不能真的降级。改后的 `s0_1029` 在空库上的完整往返，放到提交前的新库检查点做。
