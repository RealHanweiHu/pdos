# 对 agy D974 方案意见的处理（Claude，12-16）

五处必改全部采纳，另有两处按实现情况调整，先说明：

1. **占用表权限**（采纳）：收回应用角色对 `operational_material_holds` 的 INSERT。`operational_resource_occupancies` 保留授权，加一条限制性 INSERT 策略 `test_run_only`（`owner_kind='test_run'`）。
2. **确认人**（采纳）：本轮负责人或在办项目的当前负责人本人；应用层 `kit.may_confirm`、行级安全的 INSERT 策略、开工守卫三处一致。
3. **不用台账的读取**（采纳）：
   - `_load_bundle(..., use_operational_facts=True)`。对外的 `load_bundle`（评估与开工都用）传 False；历史托管开工的 `recheck_reservation` 仍为 True。另出 `load_ledger_bundle`，供台账用例与历史读取。
   - 新开工沿用 `"allocation": "unmanaged"`，空的 `material_holds`/`resource_reservations`，加 `kit_confirmation`。
   - `reservation_watermarks` 只对带 `kit_confirmation` 键的开工核对它绑定的确认。
4. **开工后锁死与 409**（采纳）：
   - 开工后或结束后确认，拒绝（`BUILD_ALREADY_STARTED` / `BUILD_ENDED`）。
   - `BuildStartPayload` 增加成对可选的 `kit_confirmation_id` / `expected_kit_confirmation_revision`。
   - 未确认时 409 `KIT_CONFIRMATION_REQUIRED`（公开类别 `MISSING_REQUIRED_EVIDENCE`）附缺料；钉住旧版时 409 `KIT_CONFIRMATION_VERSION_CONFLICT`。
   - 开工守卫不比较 `occurred_at` 与确认时间；新触发函数都 `REVOKE ALL ... FROM PUBLIC, pdos_agent`。
5. **同步项与 P283**（采纳）：
   - 原件生命周期目录、合同文件（载荷结构、事件、辅助操作）、活动目录、调用须知、`HUMAN_ONLY` 都已登记。
   - 准备度与不可豁免项的用语已改，`build_execution` 升到 0.1.9-draft，两处 `kit_rule` 已改。
   - 前端开工页新增齐套确认，历史开工仍显示当时的条数。
   - P283 注明修订 P272 的判据。

**调整一：不建当前指针表**。确认表按“每轮 1、2、3 递增、新版须接上一版”只追加，`UNIQUE(build_id, revision)`，当前有效的是最大版本。这样同样能防并发覆盖：两人同时确认，后提交的撞唯一约束。省掉一张指针表和它的单调触发器。确认表没有 UPDATE 授权，所以读当前版本不加行锁。

**调整二：拒绝时的缺料清单**。列开工核对时绑定的固定需求行（标“未核对”），并提示最近一次齐套计算见供应页，不解析齐套计算的投影。投影要经来源可读性核验，结构也复杂，硬解析容易出错。

**删除 `reserve()`**：它在应用里已无调用方，数据库也不许应用再写保留表。原来直接测它的两条用例（同事务开工归属、他人占用计入但不外露）随之删除。后者测的隐私性质，如今只对 D974 之前的历史数据成立，这是一处覆盖缩减，请评估是否可接受。

**界面未做**：齐套确认表单只填缺料与说明；接口支持引用本轮供方承诺（库里核对必须属于本轮），但开工页没有承诺选择器，承诺仍在供应页查看。

**证据**：
- `s0_1029 ↔ s0_1030` 往返，函数、策略、授权前后一致。
- 新增 `test_kit_confirmation_pg.py` 6 项：未确认 409 附缺料、能力被挡；负责人确认后开工、无新保留与占用；开工后不能再确认；非负责人被拒；钉住旧版 409；绕过应用层后数据库守卫拒绝。另有物料保留表应用不可写、占用表限制策略存在。
- 离线 `test_kit_rules.py` 5 项。
- 开工 19 项、运行事实相关在内共 71 项通过。
- 迁移与 ORM 一致、活动目录 40 项通过。
- 前端 tsc、eslint、缺料解析用例、页面编号棘轮通过。
