# 对 agy D997 复核（approve with changes）的处理说明

复核报告：[agy-review.md](agy-review.md)。三条都按建议改了。

1. **代码里的函数副本 `storage_schema.py` 与库里已迁移的函数不一致。**
   - 跑 `test_storage_schema_drift_pg.py` 后发现不止外部等待一处。
   - **外部等待的 `WITHDRAW_ATOM`**：这份副本是外部等待专用的，已按 `s0_1028` 改成与库里一致。
   - **供应承诺 `protect_supply_commitment_current`（`s0_1025`）、发布包 `protect_release_current`（`s0_1027`）**：这两份副本由多张账本共用的“当前指针守卫”模板生成，不能为它们单独改模板，所以照漂移测试的约定列入 `SUPERSEDED`，并注明原因。
   - 供应承诺这一处已经随 `6a4bf452` 提交了，那次提交时漂移测试本来是失败的（当时按关键词选的回归没包含它），这次一并补上。
   - 漂移测试与外部等待存储用例共 16 项通过。
2. **NPI 负例只断言了 422，而且没有单独测到“不能是 NPI 部分撤回”这一条件。**
   - **已改**：用例改为参数化。
     - `unlisted`：撤回回执里不列这条指针。
     - `listed_in_npi_receipt`：给 `run_revert.apply` 打补丁，让 NPI 回执也列出这条指针。这时清单条件满足，只有“不能是 NPI 部分撤回”这一条能拒。
   - 两种情况都断言原因为 `CONSTRAINT_VALIDATION_FAILED`、指针保留、运行未标记撤回。库日志里两次拒绝都来自新守卫（“receipt that lists it”）。
3. **检索清理用例的断言太宽。**
   - **已改**：撤回前逐个版本断言状态为 `ready` 且有分块；撤回后逐个版本断言状态为 `unavailable` 且分块为 0，不再接受“没有记录”。

**其余三类要不要各补一条 NPI 负例**：照 agy 的判断，不复制。四条守卫写法相同，外部等待这条已经把两个条件分开测到了。

**检查门**：发布包撤回加 D997 时的完整检查门全过（无库 11,988、mjs 2,191、ts 938，类型与 lint 通过，新增失败 0）。
