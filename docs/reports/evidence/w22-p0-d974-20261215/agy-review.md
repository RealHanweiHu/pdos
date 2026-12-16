# D974 实现独立复核意见（agy，按 P276 第 3 项）

- **复核范围**：工作树 `w22-p1`（基于 `w22/p1-figures` `5549070b` 上的未提交改动；只读代码核查，未编辑其他文件、未执行测试或接触数据库）。
- **结论（Verdict）**：**`block`**
  - 发现 **5 处 `blocker`**（项目负责人无法实际提交齐套确认、`semantic(payload)` 破坏全部历史开工重放、缺 T1 确认单回执绑定与 `s0_1021` `HUMAN_RECEIPT` 数据库核对、项目移交后应用层放行但数据库守卫 422 崩坏、3 处跨模块既有 PG 测试夹具/用例将直接失败）、**5 处 `should-fix`** 与 **4 处 `nit`**。
  - 修复上述阻塞项并补跑受影响 PG 套件后，可转复核放行。

---

## 一、核查项总览（通过与接受的偏差先列明）

1. **两项设计调整（`claude-response-1.md`）**：
   - **调整一（不建 `build_kit_current` 指针表）**：**基本可接受**。`UNIQUE(build_id, revision)` + `CHECK((revision=1 AND previous_confirmation_id IS NULL) OR (revision>1 AND previous_confirmation_id IS NOT NULL))` + 自引用外键 + `require_build_kit_confirmation()` 中的 `p.tenant_id=NEW.tenant_id AND p.build_id=NEW.build_id AND p.revision=NEW.revision-1` 构成了严密的每轮 `1 -> 2 -> 3 ...` 单链；只需把“开工后/结束后禁止补确认”同步进 `SECURITY DEFINER` 延迟触发器（见问题 6）。
   - **调整二（409 缺料清单改列固定需求行并标“未核对”）**：**可接受**。避免在错误路径解析复杂且带来源 ACL/过期边界的 `KitProjection`，`bound.demand.lines` 的字段名（`material_id`/`item_id`/`required_quantity`/`unit`）与 `DemandLine` 精确吻合，且拒绝文案已引导至供应页。
2. **`reservations` JSON 的 NULL 与畸形值处理（`s0_1030:102-115`）**：**通过**。`IS DISTINCT FROM 'unmanaged'` / `'[]'::jsonb` 与 `#>>'{kit_confirmation,id}'` 在 `reservations` 为 `NULL`、`{}`、`'null'::jsonb`、缺 `kit_confirmation` 或 `kit_confirmation` 为 `null`/非对象时均稳定拒绝。
3. **两张历史占用表权限与残留写入排查**：
   - `operational_material_holds` 收回 `pdos_next_app` 的 `INSERT`、`operational_resource_occupancies` 加 `RESTRICTIVE` 策略 `test_run_only`（`WITH CHECK (owner_kind='test_run')`）**正确**；原表已有表级 `CHECK` 将 `owner_kind='test_run'` 与 `test_run_id=owner_execution_id AND test_run_id IS NOT NULL AND build_start_id IS NULL` 绑定，策略完备，`downgrade()` 保护与还原干净。
   - 全仓生产代码 `server/pdos_next/` 排查确认：**已无任何写入 `MaterialHold` 或 `ResourceOccupancy(owner_kind='build')` 的路径**；仅 `test_resources/service.py:2122` 继续写入 `owner_kind='test_run'`。（但测试夹具还有一处直插 `owner_kind='build'` 会挂，见问题 5。）
4. **删除 `reserve()` 及其两条用例**：
   - 删除 `reserve()` 与 `test_reserve_cannot_commit_without_exact_same_uow_buildstart_owner` **可接受**（无调用方且数据库已硬禁止应用层写保留表，比原延迟外键测试更强）。
   - 删除 `test_other_private_build_is_fully_counted_but_hidden_from_public_computation` **需以存量历史夹具补位**（见问题 9）。
5. **注册与隔离核对**：
   - `contracts/{auxiliary-operations.json, events.json, payloads.schema.json}`、`core/{command_handlers.py, contracts.py, error_catalog.py, service.py EVENTS}`、`agent/domain_bindings/{tools.py HUMAN_ONLY, command_usage.json, project_work_reads.py}`、`agent/skill_packages/build_execution.md`（`0.1.9-draft`）、`domain/projects/activity_catalog.py`、`originals/lifecycle/catalog.py`、`domain/builds/models.py`（经 `core/models.py:1112` 注册到 `Base.metadata`）均已登记，且 `build.kit.confirm` 未进入任何免资格或直接办理清单。
   - **唯一漏登**：`server/pdos_next/core/service.py:1391-1422` 的 `confirmation_id` 绑定集合（见问题 3）。

---

## 二、逐项问题清单

### 1. [blocker] 项目负责人无法办理 `build.kit.confirm`，在读取轮次阶段直接 403 被拒

- **位置**：`server/pdos_next/domain/builds/kit.py:74`（调用 `server/pdos_next/domain/builds/service.py:27-35`）
- **原因**：`kit.validate()` 第 74 行调用 `build = _build(s, ctx, product.id, payload.build_id, write=True)`。而 `builds/service.py:33` 在 `write=True and not daily_roles` 时硬性要求 `row.owner_id == ctx.requester_id`，否则直接抛 `403 FORBIDDEN_SCOPE`，根本执行不到 `kit.py:82` 的 `may_confirm(s, ctx, build)`。
- **故障场景**：团队成员 A 创建共享试制轮次（`build.owner_id = A`），项目负责人 B（`project.owner_id = B`）打开开工页：`list_execution`（`start/service.py:1580-1582`）按 `kits.may_confirm` 返回 `can_confirm: true`，界面显示“具名确认齐套”表单；B 提交后却被第 74 行 `_build(..., write=True)` 以 `403 FORBIDDEN_SCOPE` 拒绝，违背 P283 决定 1（允许轮次负责人或在办项目负责人确认，防止轮次创建人离职后卡死）。因离线 `test_kit_rules.py` 只单测了 `may_confirm()`，而 `test_kit_confirmation_pg.py` 未覆盖 `project.owner_id != build.owner_id`，该缺陷未在测试中暴露。
- **修复建议**：
  1. 将 `kit.py:74` 改为 `build = _build(s, ctx, product.id, payload.build_id, write=False)`（第 73 行 `_human(..., write=True)` 已校验品类写权限并持 `Product` 锁，第 82 行 `may_confirm` 紧接着执行双负责人与在办项目校验）。
  2. 在 `test_kit_confirmation_pg.py` 补真实库用例：团队成员创建共享轮次，由不同的项目负责人本人确认齐套并成功开工；同时验证同品类非负责人同事在共享轮次上被 403 拒绝（真正命中的是 `may_confirm` 与 `named_confirmation` 策略，而非私密轮次不可见）。

### 2. [blocker] `semantic(payload)` 新增两个空字段破坏所有 D974 前历史开工（托管与无台账）的语义重放与预览重放

- **位置**：`server/pdos_next/domain/builds/start/service.py:84-100`（影响 `start/service.py:315,654`、`core/service.py:1154-1204`）
- **原因**：`BuildStartPayload`（`start/schemas.py:135-136`）新增了可选字段 `kit_confirmation_id: UUID | None = None` 与 `expected_kit_confirmation_revision: Revision | None = None`。`start/service.py:85` 的 `semantic(payload)` 直接返回 `payload.model_dump(mode="json")`，未在未传齐套字段时移除这两个键，导致未传该字段的 `build.start` 载荷在语义字典中始终多出 `"kit_confirmation_id": None, "expected_kit_confirmation_revision": None`。
- **故障场景**：对任何一条 D974 之前保存的历史 `BuildStart`（无论是带 `MaterialHold`/`ResourceOccupancy` 的历史托管开工，还是历史无台账开工），以原载荷发起新 `idempotency_key` 语义重放或 `v1/commands/preview` 重放时：
  1. `core/service.py:1198-1204` 用新 `intent` 匹配 `Receipt.intent_digest` 必然落空；
  2. 进入 `_start_inputs()` 后在 `start/service.py:654` 对比 `saved.intent_digest != digest(semantic(payload))` 必然失配，直接返回 `409 BUILD_ALREADY_STARTED`，根本到不了 `start/service.py:315` 的 `recheck_reservation(...)`。
  历史托管开工重放路径因此实际上不可达。
- **修复建议**：
  1. 在 `start/service.py:84-100` 的 `semantic(payload)` 中补充：
     ```python
     if raw.get("kit_confirmation_id") is None:
         raw.pop("kit_confirmation_id", None)
         raw.pop("expected_kit_confirmation_revision", None)
     ```
  2. 在 `test_kit_confirmation_pg.py` 补充存量历史托管开工与历史无台账开工（按 D974 前 `intent_digest`、无 `kit_confirmation` 键落库）的新 `idempotency_key` 语义重放、`preview` 重放及 `execution_projection()` 真实 PG 用例。

### 3. [blocker] `build.kit.confirm` 漏绑回执 `confirmation_id`，数据库触发器亦缺 `s0_1021` 的同事务已消费 `confirmations` 核对

- **位置**：`server/pdos_next/core/service.py:1391-1422`、`server/migrations/versions/s0_1030_build_kit_confirmation.py:74-79`
- **原因**：
  1. `core/service.py:1391-1422` 列出了将 `material_confirmation.id` 写入 `subject.confirmation_id`（进而由 `append_receipt` 写入 `action_receipts.confirmation_id`）的命令集合（包含 `build.end`、`build.deviation.accept`、`test.run.void` 等），但漏加 `"build.kit.confirm"`，导致所有齐套确认回执的 `confirmation_id` 均为 `NULL`。
  2. `s0_1030:74-79` 的 `require_build_kit_confirmation()` 仅检查 `action_receipts` 存在且 `run_id IS NULL AND agent_run_id IS NULL`，未复用 `s0_1021_scope_and_lifecycle_guards.py:45-49` 的 `HUMAN_RECEIPT` 校验（核对同事务已消费的 `confirmations` 行 `c.consumed AND c.xmin=pg_current_xact_id()::text::xid`），也未核对 `r.subject_revision=NEW.revision` 与 `r.xmin=pg_current_xact_id()::text::xid`。而 `action_receipts` 对 `pdos_next_app` 有普通 `INSERT` 权限。
- **故障场景**：① 正常办理路径下，齐套确认回执丢失 T1 确认单引用，审计链断层；② 绕过应用层以 `pdos_next_app` 直接在同一事务插入 `build_kit_confirmations` 和一条 `confirmation_id IS NULL` 的 `action_receipts` 行，可完全绕过 T1 确认单机制通过数据库触发器（与 P278 二轮复核第 3 项对 `build_lifecycle_decisions`、`test.run.void` 补齐的要求不一致）。
- **修复建议**：
  1. 在 `server/pdos_next/core/service.py:1391-1421` 的集合中加入 `"build.kit.confirm"`。
  2. 在 `s0_1030:74-79` 的 `require_build_kit_confirmation()` 中增加 `r.subject_revision=NEW.revision`、`r.xmin=pg_current_xact_id()::text::xid` 及 `s0_1021` 的 `HUMAN_RECEIPT` 片段（`EXISTS(SELECT FROM confirmations c WHERE c.tenant_id=r.tenant_id AND c.id=r.confirmation_id AND c.product_id=r.product_id AND c.category_id=r.category_id AND c.operation=r.operation AND c.actor_id=r.actor_id AND c.consumed AND c.xmin=pg_current_xact_id()::text::xid)`）。

### 4. [blocker] 项目负责人移交后，应用层放行开工、数据库开工守卫拒单（422 崩坏）

- **位置**：`server/migrations/versions/s0_1030_build_kit_confirmation.py:105-115`、`server/pdos_next/domain/builds/start/service.py:596-615,1456-1467,1573-1583`
- **原因**：`protect_build_start_binding()`（`s0_1030:111`）在插入 `build_starts` 时检查 `AND (k.actor_id=b.owner_id OR k.actor_id=pr.owner_id)`；但应用层的 `_kit()`（`start/service.py:601`）、`_capabilities()`（`start/service.py:1460`）与 `list_execution()`（`start/service.py:1579`）只检查 `row is not None and row.build_revision == build.revision`，完全不检查 `row.actor_id` 是否仍属于当前 `{build.owner_id, project.owner_id}`。
- **故障场景**：工程师 C 建共享轮次（`b.owner_id = C`），原项目负责人 A（`pr.owner_id = A`）确认齐套（`k.actor_id = A`）；开工前项目通过 `project.owner.transfer` 移交给新负责人 B（`pr.owner_id = B`）。随后打开开工页：`kit_by_build.current_for_revision` 为 `true`，`capabilities.start` 为 `true`，`build.start` 预览返回 200；点击确认开工时，数据库触发器 `protect_build_start_binding()` 因 `A != C AND A != B` 抛 `23514`，接口直接返 `422 CONSTRAINT_VALIDATION_FAILED`，既没按 409 `KIT_CONFIRMATION_REQUIRED` 提示重新确认，也没放行。
- **修复建议**：保持应用层与数据库规则严格一致（二选一，**推荐方案 A**）：
  - **方案 A（移交后须由当前负责人重新确认）**：在 `kit.py` 提取 `is_current_for_build(s, build, row)`，统一校验 `row is not None and row.build_revision == build.revision` 且 `row.actor_id in {build.owner_id, project.owner_id}`，在 `_kit()`、`_capabilities()`、`list_execution()` 全部调用；移交后明确给出 `409 KIT_CONFIRMATION_REQUIRED` 附缺料清单，提示新负责人或轮次负责人重确认。
  - **方案 B（确认时合法即永久有效）**：若业务决定移交不作废已合法保存的确认，则删除 `protect_build_start_binding()` 第 111 行的 `(k.actor_id=b.owner_id OR k.actor_id=pr.owner_id)` 复核（写入时已由 `named_confirmation` RLS 与不可变触发器锁定）。

### 5. [blocker] 三处跨模块既有 PG 测试夹具与用例未同步，运行回归必挂

- **位置**：
  - `server/tests/verification/handoff/fixtures.py:78-116`（`start(work)`）
  - `server/tests/builds/test_build_lifecycle_pg.py:52-70`（`test_named_end_releases_material_and_resource_holds`）
  - `server/tests/builds/test_resources/test_transactions.py:122-156`（`test_global_build_occupancy_blocks_test_capacity`）
- **原因与故障场景**：
  1. `verification/handoff/fixtures.py:78-116` 直接提交 `"build.start"` 未调用 `ensure_kit(work.setup, work.build_id)`，导致依赖该夹具的验证交接、开测、结果、`builds/test_retained_execution.py`、企业搜索等大批 PG 用例在准备阶段即报 `409 KIT_CONFIRMATION_REQUIRED`；
  2. `builds/test_build_lifecycle_pg.py:55-56` 调 `started(w)` 后断言 `capacity(w, MaterialHold, "material")` 非空（第 45 行 `assert ids`），因 D974 后 `started(w)` 不再写入任何物料保留或试制占用，该用例必然断言失败；
  3. `builds/test_resources/test_transactions.py:134` 在 `tenant_session`（`pdos_next_app`）中直接 `session.add(ResourceOccupancy(..., owner_kind="build", ...))`，会被 `s0_1030` 新增的 `RESTRICTIVE` 策略 `test_run_only` 以 RLS 违例拒绝。
- **修复建议**：
  1. 在 `verification/handoff/fixtures.py:78` 调用 `ensure_kit(work.setup, work.build_id)`。
  2. 将 `test_build_lifecycle_pg.py:53` 与 `test_resources/test_transactions.py:134` 改为用 `admin` 会话写入模拟 D974 前存量的历史 `MaterialHold` / `ResourceOccupancy(owner_kind="build")`，再以 `pdos_next_app` 验证 `build.end` 释放历史占用以及历史试制占用仍阻断测试资源容量（并补测无占用的新开工 `build.end` 正常完成）。

---

### 6. [should-fix] “开工后/结束后禁止补确认”仅放在 INVOKER INSERT RLS，未进 `SECURITY DEFINER` 延迟触发器

- **位置**：`server/migrations/versions/s0_1030_build_kit_confirmation.py:62-64,66-88`
- **原因**：`NOT EXISTS(SELECT FROM build_starts ...)` 与 `NOT EXISTS(SELECT FROM build_lifecycle_decisions ...)` 只写在 `named_confirmation` INSERT 策略（以 `pdos_next_app` INVOKER 身份受 RLS 过滤执行），而 `require_build_kit_confirmation()`（`SECURITY DEFINER`、`DEFERRABLE INITIALLY DEFERRED`）里未做这两项检查。
- **故障场景**：
  1. 在 `visibility='audience'` 的轮次上，若由非轮次负责人的制造人员开工（`build_starts.owner_id` 为开工者），且 `build_starts` 未为轮次负责人复制 `object_audiences`，则 INVOKER RLS 下 `SELECT FROM build_starts` 对轮次负责人不可见，`NOT EXISTS` 误判为真，开工后仍可往数据库插入新确认；
  2. 取消 `build_kit_current` 指针表后，若两条绕过应用层 `Product` 锁的并发事务在 `READ COMMITTED` 下分别插入 `build_kit_confirmations`（rev 2）与 `build_starts`（绑 rev 1），双方均可在各自快照中通过检查并提交，破坏“开工绑定最大版本且开工后不再新增确认”的不变式。
- **修复建议**：在 `require_build_kit_confirmation()` 中增加对 `build_starts` 与 `build_lifecycle_decisions`（`actual_configuration_id IS NULL`）的 `EXISTS` 拒绝判断（由于触发器为 `SECURITY DEFINER` 且 `DEFERRABLE INITIALLY DEFERRED`，不受可见性过滤影响，且在提交前统一复核）。

### 7. [should-fix] 前端 `<BuildKitConfirm>` 缺 `key={build.id}`，切换轮次时表单草稿与提示串轮

- **位置**：`web/src/features/builds/build-start.tsx:127`、`web/src/features/builds/build-kit.tsx:37-41`
- **原因**：`build-start.tsx:127` 渲染 `{build && <BuildKitConfirm api={api} product={product} build={build} kit={data.kit_by_build[build.id]} .../>}` 未传 `key={build.id}`，而 `BuildKitConfirm` 内部状态 `shortages`、`note`、`message` 不会在 `build.id` 变更时重置。
- **故障场景**：用户在轮次 A 填写了缺料清单与说明（或提交后留有“齐套确认已保存。”/报错提示），切换到轮次 B 后，轮次 A 的缺料内容和提示直接带入轮次 B，极易误提交把轮次 A 的缺料记到轮次 B。
- **修复建议**：改为 `<BuildKitConfirm key={build.id} .../>`。

### 8. [should-fix] 前端开工流未钉住齐套确认版本、未随齐套变更失效预览、禁用提示漏提齐套且详情折叠区隐藏齐套字段

- **位置**：`web/src/features/builds/build-start.tsx:39,53,77,123,127`、`web/src/features/builds/lib/build-start-view.ts:67,104-108`
- **原因**：
  1. `StartPayload` 与 `startEventPayload()` 未传 `kit_confirmation_id` / `expected_kit_confirmation_revision`；
  2. `build-start.tsx:77` 的 `scope` 未包含当前 `kit?.id` / `kit?.revision`，刷新后若齐套确认已更新，已打开的开工预览弹窗不会失效；
  3. `build-start.tsx:123,127` 的错误与禁用提示仍只写“暂不能开工：需要准备评估、工程和制造两份批准，以及操作权限。”，未提及“负责人具名确认齐套”；
  4. `build-start.tsx:39,53` 的 `fields` 白名单不含 `kit_confirmation` 与 `allocation`，导致预览弹窗“将保存的完整内容”和开工记录“固定批准与实际占用”里的 `<Detail>` 会静默过滤掉这两个字段。
- **故障场景**：评估、工程/制造批准与权限全部具备、仅差齐套确认时，开工按钮被禁用但提示仍误导用户去查评估/批准/权限；打开开工预览详情也看不到绑定的齐套确认版本。
- **修复建议**：
  1. `StartPayload` / `startEventPayload()` 可选传入当前 `kit_confirmation_id` 与 `expected_kit_confirmation_revision`；
  2. `scope` 数组加入 `[data.kit_by_build[local.selectedBuildId]?.current?.id, data.kit_by_build[local.selectedBuildId]?.current?.revision]`；
  3. 更新第 123、127 行提示文案，明确列出“负责人具名确认齐套”；
  4. `fields` 补 `kit_confirmation: "绑定的齐套确认"`、`allocation: "库存与设备预占方式"`，`states` 补 `unmanaged: "试点不预占"`。

### 9. [should-fix] PG 测试缺口较多（含 P279 核心判据“无库存记录开工”与历史占用可读/不泄密未实测）

- **位置**：`server/tests/builds/start/test_kit_confirmation_pg.py:67-203`、`server/tests/builds/operational_facts/test_transactions.py`
- **原因**：当前 6 条 PG 用例全部基于 `ready_work`（其内部夹具已调用 `imported(operational_work)` 导入了合成台账，且轮次为私有、轮次负责人=项目负责人），存在以下明显覆盖空白：
  1. `test_material_holds_are_read_only_history_and_occupancies_only_for_test_runs`（第 175–203 行）只对**空表**做了 `SELECT ... LIMIT 1`，既没真正验证存量历史 `MaterialHold`/`ResourceOccupancy(owner_kind='build')` 在 `pdos_next_app` 下可读，也没真实尝试插入 `owner_kind='build'` 触发 `test_run_only` 拒绝（只查了 `pg_policies` 字符串），也没验证 `owner_kind='test_run'` 仍可写入；
  2. 没有测试**完全无库存/运行事实记录且无品类默认政策**的轮次直接确认齐套并开工（P279 判据第一条）；
  3. 没有测试**历史托管开工与历史无台账开工**的 `execution_projection()` / 重放，以及删除 `test_other_private_build_is_fully_counted_but_hidden_from_public_computation` 后 `load_ledger_bundle()` 对他人私有历史占用的计数不泄密边界；
  4. 没有测试**项目负责人 ≠ 轮次负责人**（漏掉问题 1）、**共享轮次上非负责人被 `may_confirm` 拒绝**、**项目移交后开工/重确认**（漏掉问题 4）；
  5. 没有测试**已结束轮次（`build.end`）拒绝 `build.kit.confirm`**、**引用本轮/跨轮供方承诺**（应用层 403 与数据库 `23514`）以及**错链 `previous_confirmation_id` 被数据库 `23514` 拒绝**。
- **故障场景**：上述任一回归（包括本次已命中的 4 个阻塞项）都不会被现有测试捕获。
- **修复建议**：在 `test_kit_confirmation_pg.py` 按上述 5 类补齐真实 PG 用例；历史占用与历史托管开工通过 `admin` 会话造存量夹具后切回 `pdos_next_app` 核验读取、重放与跨轮隐私边界。

### 10. [should-fix] `test_category_policy_defaults_pg.py` 中的无台账断言被静默稀释

- **位置**：`server/tests/categories/preproject/test_category_policy_defaults_pg.py:121,153`
- **原因**：该测试用 `load_bundle(session, setup.ctx, pid, bid, scope, at).state == "READY"` 验证 `category_policy_defaults` 对无台账试制生效；D974 后 `load_bundle` 无条件跳过品类默认政策检查一律返回 `READY`，使第 153 行不再真正覆盖 `category_policy_defaults`。
- **故障场景**：后续若破坏 `policy_defaults.for_project(..., "build")`，该回归测试仍会通过。
- **修复建议**：该处改导入 `load_ledger_bundle`（与 `tests/builds/operational_facts/test_transactions.py` 一致）。

---

### 11. [nit] 若干残留旧文案与非人报错文案未同步

- **位置**：`web/src/features/builds/build-supply.tsx:144,153`、`server/pdos_next/domain/builds/readiness.py:277`、`server/pdos_next/domain/builds/start/service.py:503,656`、`server/pdos_next/domain/builds/kit.py:73`
- **说明**：
  - `build-supply.tsx:144,153` 尚未补充指引语告知用户试点不在供应页等库存台账、请到开工页由负责人具名确认齐套；
  - `readiness.py:277` 仍写“及真实资源预约”；`start/service.py:503,656` 报错仍含“占用”字样；
  - `kit.py:73` 复用 `supply_execution._human`，触发拒绝时报错文案是“供给来源与计算由当前具名本人办理。”，且 `_human` 未显式判 `ctx.agent_run_id is not None`（虽有 `HUMAN_ONLY` 与数据库触发器兜底）。
- **修复建议**：一并更新为 P279/P283 口径；`kit.py` 可显式检查 `ctx.agent_run_id` 并返回贴合齐套确认的 403 文案。

### 12. [nit] 缺料解析与 Payload 轻度输入边界细节

- **位置**：`web/src/lib/build-kit-view.ts:11`、`server/pdos_next/domain/builds/schemas.py:326,334,341`
- **说明**：`parseShortages` 对 `material`（200）与 `unit`（40）做了长度截断，但漏了对 `quantity` 截断（后端 `KitShortage.quantity` 限制 `max_length=40`）；后端 `KitShortage.material` 未排除纯空白字符串；`expected_build_revision` 与 `KitCommitmentRef.revision` 未像 `expected_previous_revision` 那样加 `strict=True`。
- **修复建议**：`parseShortages` 给 `quantity` 补 `.slice(0, 40)`；schema 顺手收紧空白与 `strict=True`。

### 13. [nit] `reservation_watermarks` 查齐套行建议补租户与型号核对

- **位置**：`server/pdos_next/domain/builds/start/current.py:119-125`
- **说明**：此处用 `s.get(BuildKitConfirmation, UUID(bound["id"]))` 后只核对了 `kit.build_id == build.id`，未像同文件第 141–145 行对 `BuildOperationalFact` 那样用 `snapshot_get(..., scope_id=product_id)` 并核对 `kit.tenant_id == ctx.tenant_id and kit.product_id == product_id`。
- **修复建议**：改用 `snapshot_get` 并补 `tenant_id` / `product_id` 断言。

### 14. [nit] 死类型 `ReservationResult` 与未确认齐套 `blockers` 展示时机

- **位置**：`server/pdos_next/domain/builds/operational_facts/schemas.py:234`、`server/pdos_next/domain/builds/start/service.py:1456-1467`
- **说明**：删除 `reserve()` 后 `ReservationResult` 已无调用方；另外 `start/service.py:1456-1467` 仅在双专业批准与开工制造资质均满足后才往 `capabilities.blockers` 追加 `KIT_CONFIRMATION_REQUIRED`，未获双批准前右侧“缺口与限制”面板不会提前提示缺少齐套确认（虽然左侧齐套确认卡片已有提示）。
- **修复建议**：确认无外部测试依赖后移除 `ReservationResult`；可选将未确认齐套的 blocker 提前到评估之后独立呈现。
