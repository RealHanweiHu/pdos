# D974（P279 第 1 项）方案共同决定复核意见（agy）

- **复核基线**：工作树 `w22-p1`（分支 `w22/p1-figures`，只读代码核查，未执行任何测试或数据库操作）。
- **结论（Verdict）**：**`agree with changes`（同意整体方向，须按以下 5 处必须修改项调整后再实施）**。
- **事实核对摘要**：请求文档中的代码事实基本属实，补充 3 处关键核实：
  1. 既有无台账路径使用的字面量是 `"allocation": "unmanaged"`（不是 `"not_managed"`），见 `server/pdos_next/domain/builds/start/service.py:309,926,1058`、`server/pdos_next/domain/builds/start/current.py:102`、`server/pdos_next/domain/builds/operational_facts/service.py:1203`。
  2. `operational_resource_occupancies` **仍被验证开测路径活跃写入**（`owner_kind="test_run"`），见 `server/pdos_next/domain/builds/test_resources/service.py:2122-2141`；不能对该表整表收回 `INSERT`。
  3. `builds` 表无修订命令，`Build.owner_id` 固定为创建人且不随 `project.owner.transfer` 移交（`server/pdos_next/domain/builds/service.py:260`、`server/migrations/versions/s0_1014_project_close.py:44-65`）。最新迁移头确为 `s0_1029_snapshot_run_undo_kept.py`（`s0_1030` 顺延正确），最新决策记录确为 `P282`（`docs/design/2026-10-08-pdos-next-design-confirmation.md:4385`，`P283` 顺延正确）。

---

## 一、范围是否准确：是否同时涵盖资源/设备占用？与 P277 / P279 / P272 是否有矛盾？

**结论：范围准确。`build.start` 应同时停止预占物料（`operational_material_holds`）与试制侧设备/资源（`operational_resource_occupancies` 中 `owner_kind='build'`）；但不得波及测试侧资源占用（`owner_kind='test_run'`）和历史/只读上下文表。**

1. **与 P279 一致**：
   - P279 第 1 项明确影响范围包含“试制开工、准备度、齐套与**资源占用**”（`docs/design/2026-10-08-pdos-next-design-confirmation.md:4340,4343`）；其来源 E 组方案把 `build.start` 的物料预占与资源占用作为一整块移出试点核算，仅保留样件与批次登记（`docs/reports/evidence/w22-p0-decisions-20261211/group-e-proposal.md:30-32`）。
   - 代码上 `operational_facts/service.py:1422-1562` 的 `reserve()` 在同一原子过程内同时写 `MaterialHold` 和 `ResourceOccupancy(owner_kind="build")`，且 `reservation_basis()` 以 `occupied` 非空作为证明根（`server/pdos_next/domain/builds/operational_facts/service.py:1589-1591`）。无法也没必要“只停物料、留试制资源预占”。
2. **与 P277 / P272 的关系**：
   - 与 P277 第 1 项（“试制运行事实与测试资源对小团队改为可选或由人确认”，`docs/design/2026-10-08-pdos-next-design-confirmation.md:4295`）方向一致，P279 是 12-12 用户对试制开工侧的进一步拍板。
   - P272 当时的“不改变”与判据中仍写着“原子物料/资源占用不变”与“`build.start` 不传 `event_source` 可成功开工并产生原子占用”（`docs/design/2026-10-08-pdos-next-design-confirmation.md:4221,4223`），对应 `server/tests/builds/start/test_transactions.py:1037`。**P283 应显式注明修订 P272 中关于试制开工产生原子占用的这一句判据**，避免决策链自相矛盾。
3. **必须保留不变的邻近边界**：
   - 验证开测时的测试资源占用（`ResourceOccupancy(owner_kind="test_run")`）与样件使用（`SampleRunUsage`）照旧，见 `server/pdos_next/domain/builds/test_resources/service.py:2122-2176`、`server/pdos_next/domain/verification/launch/void.py:108-115`。
   - `build_operational_facts` / `build_operational_current` / `operational_asset_sentinels` 仍被放行产线读取、试产、试模、治具验收、工序资源只读、测试资源锁集合及外部等待日历引用（`server/pdos_next/domain/manufacturing/release/material_owner.py:643-665`、`server/pdos_next/domain/manufacturing/trials/native_material_owner.py:116-118`、`server/pdos_next/domain/manufacturing/trials/native_statistics_owner.py:429-436`、`server/pdos_next/domain/manufacturing/tool_trials/service.py:64`、`server/pdos_next/domain/manufacturing/fixture_acceptance/service.py:64`、`server/pdos_next/domain/manufacturing/resources/owner.py:287`、`server/pdos_next/domain/builds/test_resources/service.py:335-365`、`server/pdos_next/domain/projects/external_wait/calendar_owner.py:213`），均不得删表或破坏只读路径。

---

## 二、移除开工运行事实门禁的最佳改法（不破坏评估摘要、重放与水位校验）

**结论：不要无条件改写 `_load_bundle`，也不要删掉历史路径或引入 `"not_managed"` 新字面量。推荐在 `operational_facts/service.py` 拆出显式无台账模式，沿用 `"allocation": "unmanaged"`，并严格区分“新开工”与“历史已托管开工”。**

1. **为什么不能无条件改 `_load_bundle`**：
   - `recheck_reservation()` 在重放**历史带真实占用**的 `BuildStart` 时，直接调 `_load_bundle(..., excluded_owner=owner_execution_id, own_assets=own_assets)`（`server/pdos_next/domain/builds/operational_facts/service.py:1645-1666`），并强制要求 `bundle.fact_refs` 非空且与 `proof["facts_revision"]`/`proof["fact_id"]` 一致。若 `_load_bundle` 一律返回无台账 `READY`，历史托管开工的幂等重放（`server/pdos_next/domain/builds/start/service.py:312`）会直接报 `OPERATIONAL_FACTS_CHANGED`。
   - 同理，`reservation_watermarks()`（`server/pdos_next/domain/builds/start/current.py:115-175`）对历史托管开工仍要经 `reservation_basis()` 校验历史 `MaterialHold` / `ResourceOccupancy` / `BuildOperationalFact`，才能保持“历史占用仍可读”且历史已开工轮次的 `execution_projection()`（`server/pdos_next/domain/builds/start/service.py:1962-2025`）不误翻为 `stop_required=True`。
2. **为什么不需大改 `readiness_result()`，且改 `NON_WAIVABLE` 不破坏历史评估摘要**：
   - `readiness_result()` 本身不硬编码物料/资源检查，只透传 `operational["checks"]`（`server/pdos_next/domain/builds/start/rules.py:58-72`）。
   - `BuildExecutionAssessment.snapshot_sha256` 覆盖持久化行字段（`server/pdos_next/domain/builds/start/service.py:161,196-205,789`），而 `EXPLORATION_BOUNDARY` / `NON_WAIVABLE` 是读取时实时拼接的（`start/service.py:848,1118`），因此把 `start/rules.py:16` 中的 `"complete_atomic_material_and_resource_reservation"` 替换为 `"named_kit_confirmation"` **不会破坏任何历史评估摘要**。
3. **推荐实现（最小改动、零分叉）**：
   - **在 `operational_facts/service.py` 显式区分模式**：给 `_load_bundle` 增加参数 `use_operational_facts: bool = False`（或单独导出 `load_unmanaged_bundle(...)`）：
     - 前段保留完整的 `_scope()` 与 `load_bound_demand()` 校验（`operational_facts/service.py:1126-1173`），确保固定双配置、数量/单位、已保存的 `BuildReadiness` 固定需求与来源读集依然受控；
     - 当 `use_operational_facts=False` 时，**跳过** `BuildOperationalCurrent`、`integrated` 与 `category_policy_fallback_allowed` / 品类默认政策检查（避免“未建品类默认政策”或“历史上导入过运行事实”的轮次仍被 `category_policy_missing` / `operational_facts_missing` / `material_shortage` 卡住），直接返回 `state="READY"`、`nature="real"`、`fact_refs=()`、`facts_revision=digest({**fingerprint, "allocation": "unmanaged"})` 及 `external_allocation_not_used` 检查（`operational_facts/service.py:1189-1207`）；
     - `recheck_reservation()`（`operational_facts/service.py:1645`）显式传 `use_operational_facts=True`，完整保留历史托管开工重放。
   - **在 `start/service.py` 彻底移除 `reserve()` 调用并沿用 `"allocation": "unmanaged"`**：
     - `_bundle()`（`start/service.py:305-321`）：当 `saved_start is None` 或 `saved_start.reservations.get("allocation") == "unmanaged"` 时走无台账模式；历史带占用开工（无该标记）继续走 `recheck_reservation()`。
     - `apply()`（`start/service.py:1015-1060`）：删除对 `reserve()` 的调用，直接落盘：
       ```python
       reservations={
           "owner_execution_id": str(identity),
           "material_holds": [],
           "resource_reservations": [],
           "facts_revision": bundle["facts_revision"],
           "allocation": "unmanaged",
           "kit_confirmation": {"id": str(kit.id), "revision": kit.revision},
           "execution_result": _resolved(assessment, engineering, manufacturing),
       }
       ```
       沿用 `"unmanaged"` 并保留 `material_holds: []` / `resource_reservations: []` / `facts_revision`，可与 `start/current.py:102-114` 既有无台账分支无缝兼容，不必维护两套字面量。
     - `preview_view()`（`start/service.py:926-940`）：同步改为预览 `"allocation": "unmanaged"`、`material_holds: []`、`resource_reservations: []`、`kit_confirmation: {"id", "revision"}`，`server_on_save` 收敛为 `["created_at"]`（去掉 `atomic_material_holds`、`atomic_resource_reservations`）。
   - **水位与历史兼容**：
     - `reservation_watermarks()`（`start/current.py:102-114`）：对 `allocation == "unmanaged"` 分支调无台账模式比对 `facts_revision` 和空列表；**仅当 `saved.reservations` 含 `kit_confirmation` 键时**核对 `build_kit_confirmations` 对应行（与 `build_kit_current`）一致——这样 D974 之前的历史无台账开工与历史托管开工的 `execution_projection()` 均不受影响。
     - **上线过渡边界**：若某未开工 Build 在 D974 前保存过旧托管模式的 `BuildExecutionAssessment`（含 `fact_refs`），上线后 `_match_bundle()`（`start/service.py:495-502`）会因 `_binding` 变化报 409 `OPERATIONAL_FACTS_CHANGED` 要求重新点一次准备度评估，属预期安全行为。

---

## 三、谁可以确认齐套？档位应为 T1 还是 T2？

### 1. 确认主体：应允许 `Build.owner_id` 或当前项目负责人 `Project.owner_id` 本人

**不同意锁死为“仅 `Build.owner_id`”**，理由来自现有代码约束：
- `Build.owner_id` 在创建轮次时固定为 `ctx.requester_id`（`server/pdos_next/domain/builds/service.py:260`），且支持具有 `daily_work.BUILD` 角色的团队成员建轮次（`builds/service.py:149,440`、`domain/projects/team/daily_work.py:13`）；
- `builds` 记录不可修改，没有转移 `Build.owner_id` 的命令，连 `project.owner.transfer` 也只更新 `projects.owner_id` 而不会改 `builds.owner_id`（`server/migrations/versions/s0_1014_project_close.py:44-65`）。
- 若只允许 `Build.owner_id` 确认齐套，只要创建轮次的工程师离职/调岗或项目负责人发生移交，该轮次就会彻底卡死、无法开工。
- **建议规则**：允许 `actor_id IN (build.owner_id, project.owner_id)` 的在职人类本人办理（仍须具备当前品类写权限且所在项目 `status='active'`；对 `visibility='private'` 的私人轮次，RLS 天然屏蔽非本人，仍只有 `Build.owner_id` 可见可办），不放开给一般 `daily_work.BUILD`/`SUPPLY` 成员。

### 2. 操作档位：同意采用 T1（一次确认）+ `HUMAN_ONLY`（AI 永不可执行）

- **符合 DC-11 §7 与 P272 / P278 口径**：核心 T2 最小集限于门禁/豁免、基线/ECN 批准、CAPA 有效性结论、正式发布、外发与删除（`docs/design/2026-09-20-ai-direct-write-tier-policy.md:61-63`）；内部试制双专业授权本身也已是单步有效 T1（`SIMPLIFIED_T2_OPERATIONS`，`server/pdos_next/core/command_handlers.py:129-130`，`design-confirmation.md:4220`），`build.start`、`build.end`、`build.deviation.accept` 也均为 T1（`core/command_handlers.py:205-206,215`）。齐套确认若设为两步 T2，会出现“齐套确认比工程/制造试制授权更重”的倒挂，也违背 P279“由负责人具名确认**一次**”的决定。
- **守住 AI 零写入与具名底线**：
  - 将 `build.kit.confirm` 登记在 `T1_OPERATIONS`（`server/pdos_next/core/command_handlers.py`）并加入 `HUMAN_ONLY`（`server/pdos_next/agent/domain_bindings/tools.py:118-169`），**绝不加入** `private_drafts.RULES` 或 `INSTRUCTED_DIRECT_OPERATIONS`；
  - 领域层用 `_human(s, ctx, product.id, write=True)` 拒绝任何 `run_id`/`agent_run_id`/非人主体；
  - 参照 `build.end` / `build.deviation.accept`（`server/pdos_next/core/service.py:1390-1421`）绑定已消费的 `confirmation_id`，并在数据库约束触发器里复用 `s0_1021` 的 `HUMAN_RECEIPT` 校验（`server/migrations/versions/s0_1021_scope_and_lifecycle_guards.py:45-50`）。

### 3. `build.kit.confirm` 与 `build.start` 的交互细节（建议补齐）

1. **开工后与结束后禁止新确认**：`build.kit.confirm` 在轮次已存在 `BuildStart` 或已结束（`build.status != "planned"`）时应 409 拒绝（`BUILD_ALREADY_STARTED` / `BUILD_ENDED`），与 `build.readiness.compute`（`start/service.py:753`）和 `build.*.authorize(approve)`（`start/service.py:798`）一致。这样一旦开工，`build_kit_current` 天然锁定为开工依据版本，无需在 `build.end` 时删除指针行。
2. **CAS 乐观并发**：`BuildKitConfirmPayload` 参照 `BuildAssessmentPayload`（`start/schemas.py:48-60`），包含 `build_id`、`expected_build_revision`、`previous_confirmation_id: UUID | None = None`、`expected_previous_revision: PreviousRevision = 0`、`shortages`、`commitments`、`note`/`reason`。
3. **避免 Pydantic 422 抢占 409 `KIT_CONFIRMATION_REQUIRED`**：
   - `BuildStartPayload`（`start/schemas.py:121-134`）建议增加**成对可选**字段 `kit_confirmation_id: UUID | None = None` 与 `expected_kit_confirmation_revision: Revision | None = None`（校验要么同传要么同空）。
   - 在 `_start_inputs()` 中，先查 `build_kit_current`：若不存在（或版本不匹配当前 `build.revision`），一律返回 **409 `KIT_CONFIRMATION_REQUIRED`** 并附缺料清单；若存在且调用方传入了 `kit_confirmation_id`/`expected_kit_confirmation_revision`，校验精确匹配（否则 409 `KIT_CONFIRMATION_VERSION_CONFLICT`，防 preview 到 submit 间被新版覆盖）；若调用方未传但当前已存在，则锁定当前指针绑定。
4. **409 缺料清单的 ACL 与过期边界**：
   - 读取最新 `KitProjection`（`server/pdos_next/domain/manufacturing/supply_execution/models.py:131-155`）时，必须在调用者 RLS 下过滤 `build_revision == build.revision`，且经 `_read_evidence` 核验来源可读；若不可读或无记录，回退到 `_bundle` 已加载的 `bound.demand.lines`（来自 `server/pdos_next/domain/builds/demand.py:183-211` 的 `BuildReadiness` 固定需求），每条标明 `status: "unverified"`（“未核对”）。
   - 若最新可读 `KitProjection` 来源已过时，仍可返回其短缺行但须显式标 `stale: true`；若其计算结果无缺口，返回 `shortages: []` 并标 `source: "kit_projection"`，依然 409 拒绝（说明“仍须由负责人具名确认齐套”）。

---

## 四、数据库守卫设计（`s0_1030`）与占用表写权限

### 1. 两张历史占用表的写权限必须区别对待（关键修正）

| 表 | 是否收回 `INSERT` | 原因与精确做法 |
|---|---|---|
| `operational_material_holds` | **可以收回**（`REVOKE INSERT ... FROM pdos_next_app` 并删除 `category_insert` 策略） | 全库仅 `operational_facts/service.py:1469`（被 `build.start` 调用）写入；`trusted_import` 不写此表（`operational_facts/service.py:420-535`），`builds/lifecycle.py:96` 只读此表。保留 `SELECT` 与 `category_read` 策略（`s0_0402_atomic_occupancy.py:27-45`），历史数据照常可读。 |
| `operational_resource_occupancies` | **绝不能收回整表 `INSERT`！改为收紧 `category_insert` 策略** | `server/pdos_next/domain/builds/test_resources/service.py:2122-2141` 仍以 `pdos_next_app` 写入 `owner_kind='test_run'` 行！应保留 `GRANT SELECT, INSERT`，把 `s0_0402_atomic_occupancy.py:16-26` 的 `category_insert` 策略收紧为额外要求 **`owner_kind='test_run' AND build_start_id IS NULL AND test_run_id IS NOT NULL`**。这样 DB 层硬禁止一切试制侧 `owner_kind='build'` 写入，同时不破坏测试资源预约与历史占用读取。 |
| `operational_asset_sentinels` | **不收回** | `builds/lifecycle.py:106`、`test_resources/service.py:2142`、`verification/launch/void.py:113-117` 均需更新 `occupancy_epoch`。 |

> 测试提示：验证“历史占用仍可读”的 PG 测试，应使用 owner/admin 角色或模拟迁移前存量方式写入历史 `operational_material_holds` / `operational_resource_occupancies(owner_kind='build')` 夹具，再用 `pdos_next_app` 验证只读可查且写入被拒。

### 2. `build_kit_confirmations` / `build_kit_current` 与 `protect_build_start_binding()` 守卫形状

1. **新表与触发器（`s0_1030`，`down_revision = "s0_1029"`）**：
   - `build_kit_confirmations`：不可变版本表（`BEFORE UPDATE OR DELETE` 挂 `protect_next_snapshot()`），含 `tenant_id`, `category_id`, `product_id`, `project_id`, `build_id`, `build_revision`, `revision`, `previous_confirmation_id`, `previous_revision`, `confirmed_by`, `visibility`, `shortages`（JSONB 数组）, `commitments`（JSONB 数组）, `kit_projection_id`（可空）, `note`, `snapshot_sha256`, `created_at`；复合外键指向 `builds(tenant_id, product_id, project_id, id)`、`products(tenant_id, category_id, id)`、`principals(tenant_id, id)`；启用 `ENABLE` + `FORCE ROW LEVEL SECURITY`，`REVOKE ALL ... FROM PUBLIC, pdos_agent`。
   - `build_kit_current`：每 `(tenant_id, product_id, build_id)` 唯一，复合外键指向 `build_kit_confirmations(tenant_id, product_id, project_id, build_id, build_revision, id, revision)`，挂指针单调递增触发器（禁删、禁回退版本）。
   - `INSERT` RLS 策略（`build_kit_confirmations`）：校验 `category_access(tenant_id, category_id, true)`、`confirmed_by = scope_actor() = scope_requester()`、`principals.active AND principals.kind='human'`、关联 `builds` 与 `projects` 存在且 `b.revision = build_revision`、`b.visibility = visibility`、`pr.status = 'active'`、`(b.owner_id = confirmed_by OR pr.owner_id = confirmed_by)`、且无 `build_lifecycle_decisions` 结束行、无 `build_starts` 行。
   - 延迟约束触发器（`AFTER INSERT ... DEFERRABLE INITIALLY DEFERRED`）：按 `s0_1012:51-63` 与 `s0_1021:45-50` 校验同事务人类回执（`operation='build.kit.confirm'`、`run_id IS NULL`、`agent_run_id IS NULL`）+ 同事务已消费 `confirmations` 行 + `build_kit_current` 已指向本行 + `commitments` 引用的 `supply_commitment_versions` 确属本 `(tenant_id, product_id, build_id)`。
   - **所有新建触发函数必须执行 `REVOKE ALL ON FUNCTION ... FROM PUBLIC, pdos_agent`**（P278 第 5 项，`design-confirmation.md:4316`）。
2. **扩展 `protect_build_start_binding()`（基于 `s0_0413_business_validity_and_capacity.py:14`）**：
   - 该触发器为 `BEFORE INSERT ON build_starts`，天然只拦截新开工，不影响历史 `build_starts` 行。
   - 新增检查条件：
     - 本轮未结束：`NOT EXISTS (SELECT 1 FROM build_lifecycle_decisions d WHERE d.build_id=NEW.build_id AND d.actual_configuration_id IS NULL)`；
     - 存在当前齐套确认：`build_kit_current kc JOIN build_kit_confirmations k` 满足同 `(tenant_id, category_id, product_id, project_id, build_id)`、`k.build_revision = NEW.build_revision`、`kc.confirmation_id = k.id`、`kc.confirmation_revision = k.revision`，且 `k.confirmed_by` 为人类（`principals.kind='human'`）且等于 `builds.owner_id` 或 `projects.owner_id`；
     - `NEW.reservations` 精确声明无预占并绑定该当前确认：`NEW.reservations->>'allocation' = 'unmanaged'`、`NEW.reservations->'material_holds' = '[]'::jsonb`、`NEW.reservations->'resource_reservations' = '[]'::jsonb`、`NEW.reservations#>>'{kit_confirmation,id}' = k.id::text`、`NEW.reservations#>>'{kit_confirmation,revision}' = k.revision::text`。
   - **不要加 `NEW.occurred_at >= k.created_at`**：允许实际开工发生后稍晚补录并完成齐套确认，避免真实场景误伤（双专业批准时间约束保持 `s0_0413` 原状即可）。
   - **`downgrade()` 保护**：按 `s0_1012:193-201` 惯例，若库中已存在 `build_kit_confirmations` 或含 `kit_confirmation` 的 `build_starts` 则拒绝降级；否则逐字恢复 `s0_0413` 的 `protect_build_start_binding()`、`s0_0402` 的两条 `category_insert` 策略与 `GRANT INSERT ON operational_material_holds TO pdos_next_app`。
3. **新表必登静态目录（漏登会触发 CI/原件生命周期全拒）**：
   - `server/pdos_next/originals/lifecycle/catalog.py`（参照 `5843` 行 `build_lifecycle_decisions`）：`COVERED_COLUMNS` 登记 `build_kit_confirmations` 与 `build_kit_current` 全部列；
   - `server/pdos_next/core/models.py`：导入新 ORM 模型；
   - `contracts/operations.json`、`contracts/events.json`、`contracts/payloads.schema.json`：登记 `build.kit.confirm` 与 `build.kit_confirmed`。

---

## 五、其余必须同步调整的模块与逐项核实结果

| 模块 | 是否需改 | 文件与行号 | 具体改动 / 核实说明 |
|---|---|---|---|
| **准备度与开工文案 / 规则** | **必改** | `server/pdos_next/domain/builds/readiness.py:265-278`、`domain/builds/start/service.py:63,500,617,928-940`、`domain/builds/start/rules.py:16,244`、`domain/builds/operational_facts/service.py:1194` | `readiness.py` 的 `supply_coverage`/`resources` 提示改为试点不核算库存与跨轮占用、开工前由负责人具名确认齐套；`start/service.py:63` 的 `EFFECTS["build.start"]` 去掉“占用完整物料与资源”（并按 P272 去掉必附事件来源的表述）；`preview_view` 去掉 `atomic_on_save` 与 `atomic_*` 预占项；`rules.py:16` 替换 `complete_atomic_material_and_resource_reservation`、`244` 去掉“与原子占用”。 |
| **前端试制开工与供应页** | **必改** | `web/src/features/builds/build-start.tsx:21,38,54,122,126`、`web/src/features/builds/lib/build-start-view.ts:8-11,53-79,118`、`web/src/features/builds/build-supply.tsx:144,153` | `SavedReservations`（`build-start.tsx:54`）仅在历史记录有非空 `material_holds`/`resource_reservations` 时显示旧文案，新开工显示“不预占库存与设备资源 · 已绑齐套确认 vN”；开工页增加齐套确认表单（预填最新齐套投影缺料或 `BuildReadiness` 未核对需求 + 当前开放供方承诺列表）和当前确认卡；`build-supply.tsx` 增加指引语，告知用户试点开工到开工页做具名齐套确认而非等库存台账。`build-resource-reading.tsx` 只读历史工序资源与治具验收，保留即可。 |
| **小Pai 技能包、评测细则与读取规则** | **必改** | `server/pdos_next/agent/skill_packages/build_execution.md:49,71,76,101-102,113,126,139-148`、`agent/skill_packages/evaluation-rubric.md:127-131`、`agent/domain_bindings/command_usage.json:243`（及新增 `build.kit.confirm`）、`agent/domain_bindings/project_work_reads.py:378`、`domain/projects/activity_catalog.py` | `build_execution.md` 升版至 `0.1.9-draft`：`build.start` 前置补充“负责人已具名确认齐套（页面办理，小Pai 不代办）”；厘清“供方承诺不等于已到货”与“试点不算库存、开工由负责人附缺料与承诺具名确认齐套”的关系；`project_work_reads.py:378` 的 `kit_rule` 去掉“齐套只按供给快照的库存行计算”的绝对表述；`activity_catalog.py` 登记 `build.kit.confirm` 活动文案。 |
| **`my_work` 关注项** | **无需新增** | `server/pdos_next/domain/my_work/attention_supply_commitment.py:39` | 全目录检索确认 `my_work/` 无读取库存占用或 `build_starts` 的队列；`attention_supply_commitment.py:39` 仅说明逾期供方承诺不计入库存与齐套，语义仍正确。待确认齐套由开工页 `capabilities.blockers` 展示即可，与评估/双专业批准一致，不在 D974 扩看板队列。 |
| **`figures.py` 注册表与 `build.read`** | **无需改数字** | `server/pdos_next/domain/figures.py:291,371-395`、`domain/builds/figures.py:9-23`、`agent/domain_bindings/project_object_reads.py:363-371` | `build.*` 数字仅统计批次、样件、测试运行与覆盖、试产良率，与库存/占用无关。可选在 `build.read` 附带布尔状态 `kit_confirmed`（不含新计数口径，不触碰 `figures.py`）。 |
| **驾驶舱 `cockpit`** | **无需改** | `server/pdos_next/domain/projects/cockpit/portfolio.py:169-196`、`web/src/features/projects/project-manager-cockpit.tsx:133,225` | 经核实 `cockpit` 中的 `resource_conflicts` 读取的是 `category_role_capacity`（未来四周人力岗位超载/多项目冲突），与 `operational_resource_occupancies` 无关，无需改动。 |

---

## 六、进入实施前的修改清单（对应 `agree with changes`）

1. **占用表权限修正**：仅对 `operational_material_holds` 收回 `INSERT`；`operational_resource_occupancies` 保持 `INSERT` 授权但把 `category_insert` RLS 收紧为 `owner_kind='test_run'`，保护 `test_resources/service.py:2122`。
2. **确认主体放宽至双负责人**：允许 `Build.owner_id` 或当前在办项目的 `Project.owner_id` 本人办理（应用层 + 数据库 RLS 与触发器一致）。
3. **无台账路径与字面量收敛**：拆出 `_load_bundle(..., use_operational_facts=False)`（`recheck_reservation` 保留 `True`），沿用 `"allocation": "unmanaged"` + 空 `material_holds`/`resource_reservations` + `kit_confirmation`，`_saved_capabilities` 仅对含 `kit_confirmation` 的新开工核对齐套确认。
4. **开工后锁死确认 & 409/422 边界**：已开工/已结束轮次拒绝 `build.kit.confirm`；`BuildStartPayload` 的 `kit_confirmation_id`/`expected_kit_confirmation_revision` 成对可选，未确认时稳定返回 409 `KIT_CONFIRMATION_REQUIRED` + RLS 安全的缺料清单；`protect_build_start_binding()` 不强制 `occurred_at >= k.created_at`，且所有新触发函数 `REVOKE ALL ... FROM PUBLIC, pdos_agent`。
5. **补齐同步项与 P283 记录**：登记 `originals/lifecycle/catalog.py` 新表白名单、同步上述文案/技能包/前端/契约文件，并在 P283 中注明修订 P272 中关于试制开工产生原子占用的判据。
