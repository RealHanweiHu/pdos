# D982 对 agy 第一轮复核的处理（Claude）

agy 结论：block。逐条核实后处理如下，改动仍未提交。

1. **[blocker] 条目 + 知识混合运行提交时失败**：成立，而且更深一层。知识撤回原本从不经过 `m3_evidence_run_revert_atom`；进入后，`revert_originals_consumed` 的知识分支只认“当前版本是这次运行的 AI 版本”，到提交时当前版本已是补偿版，必然判为已消费（实测报 `evidence run revert incomplete or consumed`）。修法：该分支在提交阶段也接受“当前版本由本次撤回回执写入、上一版是这次运行的未确认 AI 版本”；运行检查的循环新增 `category.knowledge.add` 分支，核对同事务补偿；普通目标改 `SELECT DISTINCT`，同谱系多条回执不再重复。新用例 `test_run_that_also_added_category_knowledge_reverts_both`，原知识撤回用例照常通过。
2. **[blocker] 可伪造空修订**：成立。`proposal_revisions` 的撤回分支现在要求 `changed_items` 是数组、本回执确有补偿版本，且该运行确有 `proposal.item.patch` 回执。
3. **[should-fix] 同一运行先关联再改同一条目被误挡**：成立。`run_revert` 对 `proposal_plan` 覆盖的条目，只要求关联指向运行前一版或本次运行写的版本。混合用例已加“再改写同一条目”这一步，5 条回执整撤通过。
4. **[should-fix] 确认过的候选报 403**：部分成立。`proposal_revert` 已按建议改为 409，但实测更早一层 `run_store.prepare_run_revert` 就会以 403 拒绝含“本人确认的候选”回执的运行（只放行 Claim、定义条目和 NPI 候选），这是改动前就有的通用行为，不在 D982 范围内，未改。用例断言整次拒绝、无任何撤回。
5. **[should-fix] 守卫偏松**：
   - 5.1 关联跨运行版本：不改。那条关联属于被撤回的运行，随运行撤回是正确结果；它指向的旧版本早已不计入来源。已补 `compensation.xmin` 同事务核对。
   - 5.2 清单不完整：改为整体等值比较（`proposal_id`、`revision`、每项 `item_id`/`version`/`restored_version`/`removed`）。
   - 5.3 原版本自校：`m3_atom_guard` 现在逐版核对 `origin='ai_draft'`、未确认、写入者与运行一致、回执由运行写入者开出。
6. **[should-fix] 依赖墙钟**：成立。Python 与数据库都改为比较版本号：`proposal_submissions.revision >= 本次运行条目回执的最小 subject_revision`。新用例覆盖退回后修改可撤回、修改后提交再退回则拒绝。
7. **[should-fix] 测试缺口**：补了 1、3、4、6 的实库用例。未补：带私有来源的来源重算单独用例、数据库层伪造负例（这些路径由守卫文本和离线核对覆盖）。
8. **[nit] 降级保护**：照 `s0_0986` 加上，已有撤回补偿记录时拒绝降级。离线核对 4 个函数升降级逐字还原。

验证：`test_proposal_item_revert_pg.py`、知识撤回与覆盖测试共 15 项通过；撤回相关 22 个文件回归与完整检查门见清单 D982。
