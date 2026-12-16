# 对 agy D974 实现复核（block）的处理（Claude，12-16）

5 个阻塞、5 条应改全部处理，小问题处理了大部分（未提交）：

1. **项目负责人被写门禁挡住**：`kit.validate` 改为读取试制轮次（不再走“只许轮次负责人写”），由 `may_confirm` 与 INSERT 策略决定谁能确认。同时显式拒绝任何 `run_id`/`agent_run_id`。离线用例 `test_the_project_owner_confirms_a_trial_someone_else_created` 断言取轮次时不带 `write`，项目负责人通过、其他人得到 `NAMED_DECISION_REQUIRED`。
   - 真实库上没有补“项目负责人确认共享轮次”的用例：用 SQL 改负责人与可见范围造出的场景，读权限还牵涉项目团队，不真实；改用离线用例。
2. **语义摘要多出空键**：`start/service.semantic` 在未钉齐套时去掉 `kit_confirmation_id` / `expected_kit_confirmation_revision`。离线用例断言未钉住时摘要不含这两个键，历史开工按原摘要重放。
3. **回执缺确认单**：
   - `core/service.py` 的 `confirmation_id` 绑定集合加入 `build.kit.confirm`。
   - `require_build_kit_confirmation()` 补上 `r.subject_revision=NEW.revision`、`r.xmin=pg_current_xact_id()::text::xid`，以及 `s0_1021` 的 HUMAN_RECEIPT 片段（同事务已消费的确认单）。
4. **移交后应用与数据库不一致**：采用方案 A。`kit.is_current(s, build, row)`：本修订，且确认人仍属 `{轮次负责人, 项目负责人}`。`_kit`、`_capabilities`、`list_build_start` 都用它。用例 `test_a_start_after_the_confirmer_lost_ownership_is_refused_as_missing_kit`：库里放一份由非负责人确认的记录，开工得到 409 `KIT_CONFIRMATION_REQUIRED`，不再是 422。P283 已写明。
5. **三处夹具**：
   - `verification/handoff/fixtures.start` 开工前 `ensure_kit`。
   - `test_build_lifecycle_pg` 以属主连接写入一条历史保留与一条历史试制占用（`plant_history`），再验证 `build.end` 释放它们。
   - `test_resources/test_transactions` 的冲突占用改用属主连接写入，再以应用角色核对仍挡住测试容量。
6. **触发器补开工后与结束后检查**：在 SECURITY DEFINER 延迟触发器里拒绝，不受可见性影响。
7. **`key={build.id}`**：已加。
8. **前端**：
   - 开工载荷钉住当前齐套确认（`startEventPayload` 第 6 个参数）。
   - 预览作用域加入齐套确认的编号与版本，确认更新后预览失效。
   - 两处提示文案加上“负责人的齐套确认”。
   - 字段白名单加 `kit_confirmation`、`allocation`，状态加 `unmanaged`。
9. **用例缺口**：新增以下几条：
   - `bare_work` 夹具：不导入台账、不依赖品类默认政策，确认后开工，无任何保留与占用（P279 第一条判据）；
   - 已结束轮次拒绝确认（`BUILD_ENDED`）；
   - 历史保留与占用对应用可读；
   - 应用写入“试制占用”被行级安全拒绝。

   尚未补的：本轮/跨轮供方承诺的拒绝，错链 `previous_confirmation_id` 在数据库层的拒绝（应用层先以版本冲突挡住）。
10. **品类默认政策用例**：改用 `load_ledger_bundle`。
11. **小问题**：
    - 已做：准备度与开工报错文案去掉“占用、真实资源预约”；水位核对补租户与型号；载荷 `strict=True`、物料不许纯空白；前端数量截断到 40；删除无用的 `ReservationResult`；“缺齐套确认”的提示提前到评估之后就显示。
    - 未做：供应页的指引语，留作下一步。

**`reserve()` 与他人私有占用的隐私用例**：删除照旧。“他人占用计入但不外露”如今只对历史数据成立，台账读取 `load_ledger_bundle` 的代码没有变，这项覆盖缩减保留。
