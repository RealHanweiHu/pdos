# D974 实现第二轮独立复核意见（agy，按 P276 第 3 项）

- **复核范围**：工作树 `w22-p1` 当前未提交改动（只读核查，未编辑其他文件、未暂存/提交、未执行测试或接触数据库）。
- **结论（Verdict）**：**`approve with changes`**
  - 第一轮的 **5 处 `blocker` 已全部实质解决**，**5 处 `should-fix` 基本解决**，重点复核的三处敏感改动（`is_current` 与开工守卫一致性、触发器回执/确认单校验、未钉住齐套的 `semantic` 重放语义）均未引入阻塞性回归。
  - 剩余 **3 处 `should-fix`**（合同 Schema 漏重导、前端 `enumFields` 漏 `"allocation"` 导致显示英文 `unmanaged`、供方承诺分支在 PG 上零覆盖）与 **2 处 `nit`**；补齐前两项（及建议补上供方承诺用例）后即可放行提交，无需再开一轮阻塞复核。

---

## 一、第一轮问题逐项复核与三项重点检查结果

### 1. 第一轮 5 处 `blocker` 与 5 处 `should-fix` 核验

| # | 第一轮问题 | 状态 | 复核确认 |
|---|---|---|---|
| 1 | [blocker] 项目负责人被 `_build(..., write=True)` 403 挡住 | **已解决** | `kit.py:92-110` 已改用 `_build(s, ctx, product.id, payload.build_id)`（只读），由 `may_confirm` 与 `named_confirmation` INSERT 策略裁决双负责人；显式拒绝 `run_id`/`agent_run_id`；`test_kit_rules.py:51-79` 已锁断言。 |
| 2 | [blocker] `semantic(payload)` 多出空键破坏历史开工重放 | **已解决** | `start/service.py:90-92` 在 `raw.get("kit_confirmation_id", "absent") is None` 时移除两个可选键；`test_kit_rules.py:82-109` 已锁定未钉住与钉住两种摘要形态。 |
| 3 | [blocker] 漏绑 `confirmation_id` 且触发器缺 `HUMAN_RECEIPT` | **已解决** | `core/service.py:1394` 已将 `"build.kit.confirm"` 加入 `confirmation_id` 绑定集合；`s0_1030:81-91` 已补齐 `r.subject_revision=NEW.revision`、`r.xmin=pg_current_xact_id()::text::xid` 及与 `s0_1021` 逐字一致的同事务已消费 `confirmations` 核对。 |
| 4 | [blocker] 移交后应用层放行、数据库守卫 422 | **已解决** | 采用方案 A：`kit.py:60-76` 新增 `owners()` / `is_current()` 并在 `_kit`、`capabilities`、`list_execution` 三处统一使用；P283 已写明规则；`test_kit_confirmation_pg.py:256-286` 已验证 409 `KIT_CONFIRMATION_REQUIRED`。 |
| 5 | [blocker] 三处跨模块 PG 夹具/用例必挂 | **已解决** | `verification/handoff/fixtures.py:83` 已加 `ensure_kit`；`test_build_lifecycle_pg.py:52-110` 以 `admin` 写入 `plant_history` 验证 `build.end` 释放历史占用；`test_resources/test_transactions.py:129-152` 以 `admin` 写入冲突占用并推进 `occupancy_epoch`；全仓其余 `"build.start"`/`MaterialHold`/`owner_kind="build"` 引用已复查无遗漏。 |
| 6 | [should-fix] 开工/结束后禁止补确认进 `SECURITY DEFINER` 延迟触发器 | **已解决** | `s0_1030:72-76` 已在 `require_build_kit_confirmation()` 中增加 `build_starts` 与 `build_lifecycle_decisions` 检查；`pdos_next_owner` 对两张表分别具备 `owner_internal`（`s0_0720`）与 `aggregate_owner`（`s0_1012`）策略，不受调用方可见性影响。 |
| 7 | [should-fix] `<BuildKitConfirm>` 缺 `key={build.id}` | **已解决** | `web/src/features/builds/build-start.tsx:127` 已补 `key={build.id}`。 |
| 8 | [should-fix] 前端钉版本、预览失效、提示文案、字段白名单 | **基本解决** | 钉版本（`build-start-view.ts:104-108`、`build-start.tsx:123`）、`scope` 失效（`build-start.tsx:77`）、禁用提示（`build-start.tsx:123,127`）、`fields`/`states` 均已补齐；仅漏将 `"allocation"` 加入 `enumFields`（见问题 2）。 |
| 9 | [should-fix] PG 测试缺口 | **大部分解决** | `bare_work` 无库存开工（P279 第一判据）、`build.end` 拒确认、真实历史占用可读与 `pdos_next_app` 写 `owner_kind="build"` 触发 RLS 拒绝均已补齐；剩余缺口评估见下文与问题 3。 |
| 10 | [should-fix] `test_category_policy_defaults_pg.py` 断言被稀释 | **已解决** | `test_category_policy_defaults_pg.py:122-125` 已改导入 `load_ledger_bundle`。 |

### 2. 三项重点专项复核结论

1. **`is_current` 规则 vs 开工守卫（`kit.py:60-76` vs `s0_1030:114-131`）**：**一致，无新回归**。
   - `builds` 已有 `upstream_audience` 限制性策略绑定 `projects`（`s0_0401`），调用方能读到 `build` 时必然能读到 `project`，因此 `owners(s, build)` 中的 `s.get(Project, build.project_id)` 与 `protect_build_start_binding()`（`SECURITY INVOKER`）中的 `JOIN projects pr` 可见性语义一致。
   - `principals` 的 RLS 为租户级可读，第三人（制造人员）开工时 `JOIN principals h` 可正常读取确认人记录；`project.status != 'active'` 已由 `professional_authority/service.py:379` 拦在开工前置，不产生应用与数据库分歧。
   - 移交后新项目负责人（或本轮负责人）可基于旧确认的 `id`/`revision` 正常追加下一版本（`s0_1030:77-80` 不要求前版 `actor_id` 相同），随后开工绑定新版通过守卫；已开工轮次后续再发生项目移交不影响历史开工事实（`start/current.py:114-127` 不重查当前负责人）。
2. **触发器中的回执与确认单校验（`s0_1030:81-91` 与 `core/service.py:1394`）**：**正确，无新回归**。
   - 同时兼容两条合法路径：① 前端单步直办（`_auto_confirm_direct_human` 同事务建单、`flush`、再消费更新，`c.xmin` 与 `r.xmin` 均为当前事务 `xid`）；② 两步预览后确认（跨事务 `UPDATE confirmations SET consumed=true` 生成新元组，`c.xmin` 同样更新为当前事务 `xid`）。
   - `action_receipts` 既有 `UNIQUE(tenant_id, confirmation_id)`（`s0_0731`）防止一单多用；`r.subject_revision=NEW.revision` 与 `s0_1021` `HUMAN_RECEIPT` 片段完全对齐；`downgrade()` 保护与函数还原对称干净。
3. **未钉住齐套的 `semantic(payload)` 语义（`start/service.py:84-93,656-665,980-989`）**：**正确，无新回归**。
   - 未传 `kit_confirmation_id` 时移除两个可选键，使 D974 前保存的托管与无台账历史开工在 `core/service.py:1161` 与 `start/service.py:659` 均精确匹配原 `intent_digest`；且新 `load_bundle`（`operational_facts/service.py:1189`）与旧无台账分支（第 1221 行）计算出的 `facts_revision` 哈希输入完全一致，历史无台账开工在 `reservation_watermarks` 中继续成立。
   - 对 D974 后以未钉住载荷走“预览→确认”的调用方，若预览后齐套确认发生换版，`preview_view`（`start/service.py:986-988`）返回的 `after.reservations.kit_confirmation` 会改变，`consume_material_confirmation`（`core/service.py:1031-1038`）的 `snapshot` 摘要比对仍会以 `409 CONFIRMATION_SCOPE_CHANGED` 拦截，不会静默绑定未看过的新版齐套确认。
   - `BuildAssessmentPayload` / `BuildAuthorizationPayload` 不含 `kit_confirmation_id` 键，`"absent"` 哨兵确保对这两类载荷零影响。

### 3. 对 Claude 所列剩余未补项的评估

- **可接受的保留/延后项**：
  - 删除 `reserve()` 与 `test_other_private_build_is_fully_counted_but_hidden_from_public_computation`：`load_ledger_bundle` 本体未变且仅服务历史存量，接受保留决定。
  - 未在 PG 补 `project.owner_id != build.owner_id` 与历史开工重放：核心逻辑已有离线单测且 SQL/哈希经静态复核无误，可接受（注：若后续要补 PG，可直接用既有 `shared_configuration` + `project.owner.transfer` 真实命令，无需改 SQL）。
  - 供应页指引语（`build-supply.tsx`）：属展示文案，留作下一步可接受。
  - 数据库错链 `previous_confirmation_id`：SQL 约束与前驱判断极简清晰，可接受延后。
- **建议本次顺手补齐的 1 项**：供方承诺（`commitments` 非空）的 PG 正反例（见问题 3）。

---

## 二、逐项问题清单

### 1. [should-fix] `contracts/payloads.schema.json` 未随 `KitShortage.material` 的 `pattern=r"\S"` 重导出

- **位置**：`contracts/payloads.schema.json:7489-7494`（对比 `server/pdos_next/domain/builds/schemas.py:48`）
- **原因**：第二轮在 `schemas.py:48` 为 `KitShortage.material` 新增了 `pattern=r"\S"` 以拒绝纯空白物料名，但未重新运行 `tools/export_contracts.py` 更新 `contracts/payloads.schema.json`，导致合同 JSON Schema 中 `build.kit.confirm` 的 `KitShortage.material` 缺少 `"pattern": "\\S"`。
- **故障场景**：任何依据 `contracts/payloads.schema.json` 做契约漂移校验或前端/客户端校验的工具与服务端真实校验规则不一致（纯空白字符串在契约中合法、在服务端报 422）。
- **修复建议**：重新运行 `tools/export_contracts.py`（或在 `contracts/payloads.schema.json:7490` 补上 `"pattern": "\\S"`）使合同与 Pydantic 模型严格一致。

### 2. [should-fix] 前端 `<Detail>` 的 `enumFields` 漏加 `"allocation"`，预览与详情折叠区仍展示英文 `"unmanaged"`

- **位置**：`web/src/features/builds/build-start.tsx:41,46`（对比第 22、39 行）
- **原因**：第 22 行 `states` 已添加 `unmanaged: "试点不预占库存与设备"`，第 39 行 `fields` 已添加 `allocation: "库存与设备预占方式"`，但第 46 行 `<Detail>` 仅在 `enumFields.has(field)` 为真时才用 `states[value]` 翻译字符串；第 41 行 `enumFields` 未包含 `"allocation"`。
- **故障场景**：用户展开开工预览弹窗的“将保存的完整内容”或已开工记录的“固定批准与实际占用”时，“库存与设备预占方式”一行直接显示英文代码 `unmanaged`，而非中文文案“试点不预占库存与设备”。
- **修复建议**：在 `web/src/features/builds/build-start.tsx:41` 的 `enumFields` 集合中加入 `"allocation"`。

### 3. [should-fix] `build_kit_confirmations.commitments` 非空分支在 PG 上零执行覆盖

- **位置**：`server/migrations/versions/s0_1030_build_kit_confirmation.py:93-98`、`server/pdos_next/domain/builds/kit.py:116-127`、`server/tests/builds/start/test_kit_confirmation_pg.py`
- **原因**：目前所有 PG 用例传入的 `commitments` 均为空数组 `[]`，导致 `kit.py:116-127` 的 `SupplyCommitmentVersion` 查询循环以及 `s0_1030:93-98` 的 `jsonb_array_elements(NEW.commitments)` 触发器检查在真实 PostgreSQL 上从未执行过（包括 `pdos_next_owner` 在 `SECURITY DEFINER` 触发器内读 `supply_commitment_versions` 的实际运行路径）。
- **故障场景**：该触发器或应用校验若存在运行时类型/权限/查询缺陷，不会在当前任何测试中暴露。
- **修复建议**：在 `test_kit_confirmation_pg.py` 补 1 条轻量 PG 用例：登记一条本轮供方承诺后带入 `commitments` 确认成功；传入未知/跨轮承诺时应用层返回 `403 FORBIDDEN_SCOPE`（可选再测直接绕过应用层写入时被触发器 `23514` 拒绝）。

---

### 4. [nit] 项目移交导致齐套确认失效时，前端提示文案仍误称为“旧版试制计划”

- **位置**：`web/src/features/builds/build-kit.tsx:27`
- **原因**：当 `kit.current_for_revision` 为 `false` 时，第 27 行一律显示 `"已有的齐套确认属于旧版试制计划，须重新确认"`；但按 P283 新规则，项目负责人移交后即便 `value.build_revision === build.revision`，`current_for_revision` 也会变为 `false`。
- **故障场景**：项目移交后新负责人打开开工页，看到“属于旧版试制计划”会误以为试制计划被改版。
- **修复建议**：在 `Current` 组件里传入 `buildRevision`（或泛化文案），当 `value.build_revision !== buildRevision` 时提示“属于旧版试制计划”，否则提示“原确认人已不再是本轮或项目负责人，须重新确认”。

### 5. [nit] 若干细微收尾与后续备查项

- **位置**：
  - `server/pdos_next/domain/builds/start/current.py:119`：已补 `tenant_id` 与 `product_id` 断言，仍用 `s.get` 而非同文件第 143 行的 `snapshot_get(..., scope_id=product_id)`（不影响正确性与隔离，仅风格统一）。
  - `server/pdos_next/domain/builds/start/service.py:1589-1591`：`can_confirm` 未检查调用方当前是否拥有品类写权限（只读成员若仍是负责人，界面会显示表单、提交时由后端 `_human(..., write=True)` 403 拒单）。
  - `server/migrations/versions/s0_1025_supply_commitment_run_undo.py` / `s0_1001_external_wait_run_undo.py`：未来前端/API 开始实际在 `build_kit_confirmations.commitments` 中引用小Pai 登记的供方承诺时，建议将 `build_kit_confirmations` 纳入 `ai.run.revert` 的下游消费表扫描（`wait_tables`），避免已被人工齐套确认引用的供方承诺被整次撤回移出当前表。
