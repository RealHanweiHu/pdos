# D987 / P280 独立复核报告（agy）

- **复核对象**：工作区 `w22-p1`（分支 `w22/p1-figures`）未提交的 D987 / P280 改动（`s0_1023`、`definition_revision.py`、`definition-draft-actions.tsx`、P280 决策记录与测试）
- **结论**：**block**

P280 的放宽方向与主机制成立（无配置前免变更单续版，再次冻结仍走完整 D951/D952 具名专业核对与负责人 T2 冻结，且 `project_product_links` 照常前移；一旦出现配置，D957 全面接管），**但 `s0_1023` 新增的 `SECURITY DEFINER` 函数 `definition_change_controlled` 授予了 `pdos_next_app` 却未校验调用者租户与品类/型号范围，构成跨租户与越权 RLS 探测通道（blocker）**；另存在起草触发器数据库层并发锁序缺口、未开工配置死锁边界风险、以及 P280 核心防绕过路径的实库测试缺口。修复 blocker 与 should-fix 后即可放行。

---

## 编号发现

### 1. [blocker] `definition_change_controlled` 以 `SECURITY DEFINER` 授予 `pdos_next_app` 但缺少租户与权限校验，形成跨租户/越权探测通道

- **位置**：`server/migrations/versions/s0_1023_pre_configuration_spec_revision.py:26-36`
- **严重度**：`blocker`
- **具体失败场景**：
  `definition_change_controlled(t uuid, product uuid, variant uuid)` 定义为 `SECURITY DEFINER`（属主 `pdos_next_owner`，命中 `owner_internal` 策略绕过全部 RLS），并在第 35 行 `GRANT EXECUTE ... TO pdos_next_app`，但函数体内**没有任何调用者范围核对**：
  1. 租户 A 的 `pdos_next_app` 会话可直接执行 `SELECT definition_change_controlled('<租户B>', '<型号B>', NULL)`，探测任意其他租户的指定型号/变体线是否已建立工程配置（跨租户信息泄漏）；
  2. 同租户内无某品类权限或无某私有型号受众权限的用户，也可直接调用该函数探测受保护型号的工程配置存在性；
  3. 第 34 行仅 `REVOKE ALL ... FROM PUBLIC`，未按本仓库惯例显式 `FROM PUBLIC, pdos_agent, pdos_next_auth, pdos_next_dispatch`。
- **建议修法**：
  参考本仓库其他授予 `pdos_next_app` 的 `SECURITY DEFINER` 辅助函数（如 `g0_administrator_eligible`、`m3_definition_source_state`），在 `definition_change_controlled` 内强制校验当前会话租户与产品可读范围，越权时按“失闭”原则直接返回 `true`（既不泄漏真实状态，也不放宽门禁）：
  ```sql
  CREATE FUNCTION definition_change_controlled(t uuid, product uuid, variant uuid)
  RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
   SELECT NOT (
    t IS NOT DISTINCT FROM nullif(current_setting('pdos.tenant_id',true),'')::uuid
    AND EXISTS(SELECT FROM products p WHERE p.tenant_id=t AND p.id=product
     AND category_access(t,p.category_id)
     AND source_object_audience(t,p.category_id,'products',p.id,p.owner_id,p.visibility))
   ) OR EXISTS(SELECT FROM engineering_configurations e JOIN definition_revisions d
    ON d.tenant_id=e.tenant_id AND d.product_id=e.product_id AND d.id=e.definition_id
    WHERE e.tenant_id=t AND e.product_id=product AND d.variant_id IS NOT DISTINCT FROM variant)
  $$;
  REVOKE ALL ON FUNCTION definition_change_controlled(uuid,uuid,uuid)
   FROM PUBLIC, pdos_agent, pdos_next_auth, pdos_next_dispatch;
  GRANT EXECUTE ON FUNCTION definition_change_controlled(uuid,uuid,uuid) TO pdos_next_app;
  ```
  注：`draft_request`、`publication_change`、`require_definition_change_request`（过 `definition_revisions` RLS）和 `publish_named_definition`（过 `assert_definition_signoff`）调用时均已具备合法租户与产品读权限，不会误拦；唯一例外是若测试用管理员会话不设 `pdos.tenant_id` 直接插“冻结后无 CR 草稿”，此时失闭返回 `true` 亦符合预期（或在确需允许触发器内部管理员场景时再显式评估）。

---

### 2. [should-fix] 数据库层并发：`frozen_definition_draft` 早于 `lifecycle_reference` 触发，直接 SQL 并发建配置与插草稿时存在漏判窗口

- **位置**：`server/migrations/versions/s0_1023_pre_configuration_spec_revision.py:38-45`
- **严重度**：`should-fix`
- **具体失败场景**：
  - **HTTP 层已串行**：`core/service.py:447-452` 对所有型号级写命令（`engineering.configuration.create`、`product.definition.draft`、`product.definition.publish`）均先执行 `SELECT ... FROM products WHERE id=:id FOR UPDATE`，因此通过公共命令入口并发时完全串行，不会漏判。
  - **冻结发布 DB 层亦已串行**：`publish_named_definition` 先执行 `UPDATE definition_revisions SET status='published'...`，其 `BEFORE UPDATE` 触发器 `lifecycle_reference` 会执行 `PERFORM 1 FROM products WHERE id=p AND tenant_id=t FOR UPDATE`；`INSERT INTO engineering_configurations` 同样在 `BEFORE INSERT` 的 `lifecycle_reference` 拿同一把 `products FOR UPDATE` 锁。在 PostgreSQL 默认 `READ COMMITTED` 下，后拿到锁的一方在 `definition_change_controlled` 语句快照中必然看到前一方已提交的配置行，**因此并发冻结不会漏判**。
  - **但起草触发器在 DB 层存在竞态**：`definition_revisions` 上的 `BEFORE INSERT` 触发器按字母序依次执行 `a_definition_publication` → **`frozen_definition_draft`（`require_definition_change_request`）** → **`lifecycle_reference`**。若并发事务 T1 已 `INSERT INTO engineering_configurations`（持 `products FOR UPDATE` 未提交），事务 T2 直接 `INSERT INTO definition_revisions(..., change_request_id=NULL)`：`frozen_definition_draft` 会在 `lifecycle_reference` 等待锁之前先执行 `definition_change_controlled` 读到 `false` 并放行，随后在 `lifecycle_reference` 等到 T1 提交后继续完成插入，导致配置落库之后仍落下一条无 CR 草稿（虽该草稿在冻结阶段仍会被 `publish_named_definition` 拦截、无法绕过 D957 冻结，但破坏了数据库起草守卫的独立自足性）。
- **建议修法**：
  在 `require_definition_change_request()` 中调用 `definition_change_controlled(...)` 之前先对产品行加锁：`PERFORM 1 FROM products WHERE tenant_id=NEW.tenant_id AND id=NEW.product_id FOR SHARE;`（与 `lifecycle_reference` 的 `FOR UPDATE` 互斥，且加锁顺序仍是 `products` 在前，无死锁风险）。

---

### 3. [should-fix] 判定点 `engineering_configurations` 的残留边界风险：已建配置未开工窗口仍死锁，且同事私有配置草稿会不可见地锁死共享型号线

- **位置**：`docs/design/2026-10-08-pdos-next-design-confirmation.md:4346-4356`（P280）、`server/migrations/versions/s0_1023_pre_configuration_spec_revision.py:27-33`
- **严重度**：`should-fix`
- **具体失败场景**（回应复核请求第 1、5 项）：
  1. **未漏算下游消费**：核查全部领域模型确认，试制（`builds`）、工艺（`process_revisions`）、实作配置（`actual_configurations`）、原生试产（`native_pilot_runs`）、制造基线发布（`manufacturing_baseline_publications`）、发布包（`release_packages`）、验证准备与执行（`verification_*`）、质量问题/CAPA/已定位现场反馈均须经 `engineering_configurations` 间接消费定义；唯一直接引用冻结定义的 G1 计划基线、条件成果豁免、衍生立项书与变体派生中，前两者随 `project_product_links` 前移重算或自动失效，后两者钉在不可变旧定义版本上不受破坏。因此 `engineering_configurations` 是**数据一致性上保守且没有漏算下游**的判定点。
  2. **但存在两类现实阻塞需在 P280 与交互中明确应对**：
     - **建配置后、试制开工前仍无变更依据**：`quality.issue.create` 依赖试制测试失败记录或已定位现场反馈，现场反馈定位依赖已开工的实作配置。因此一旦团队在 EVT 准备阶段建了第一份 `EngineeringConfiguration`（尚未开工试制、无任何质量问题），`definition_change_controlled` 立即变 `true`，此时若发现要改规格，仍建不出任何变更请求，问题 C 在该窗口重现；
     - **私有配置草稿的“不可见锁死”**：`builds/configurations/service.py:384` 允许任意有品类写权限的成员基于共享定义创建 `visibility='private'` 的私有工程配置草稿。`definition_change_controlled` 以属主身份计入私有配置在安全上是正确的（避免静默绕过），但后果是同事随手建一份未共享的私有配置草稿即可永久锁死整条共享型号线，项目负责人查看配置页显示 0 条配置，却收到 422 `"这条定义已被工程配置用过..."`，无法判断被谁锁住也无法建 CR 解锁。
- **建议修法**：
  - 在 P280 决策记录中明确写清该残留边界（为什么不退到 `builds`：退到 `builds` 会让既有工程配置/工艺与前移后的项目定义脱节；若后续高频遇到“已建配置未开工改规格”，正确出路仍是补设计变更请求依据而非继续后推无单窗口）；
  - 在 422 错误提示（`definition_revision.py:65`）补充一句说明“（含尚未共享的私有配置）”以避免负责人看到空配置列表时无所适从。

---

### 4. [should-fix] P280 关键防绕过与隔离边界缺少实库回归测试

- **位置**：
  - `server/tests/projects/npi/test_frozen_definition_changes_pg.py:50-82`
  - `server/tests/change/execution/test_definition_revision_order_pg.py:155-162`
- **严重度**：`should-fix`
- **具体失败场景**：
  当前仅覆盖“无配置续版并再次冻结”和“已有配置时 `inherit` 报 422/403”两处，以下 P280 明确声明的核心不变量尚无实库测试：
  1. **起草后、冻结前出现工程配置**：无配置时起草出无 CR 草稿 `v3`，随后对 `v2` 建 `EngineeringConfiguration`，再尝试冻结 `v3` 必须返回 422（且经 `publish_named_definition` 拒绝），并验证后续从 `v3` 挂 CR 续版 `v4` 不死锁；
  2. **无配置时主动挂了合法 CR 的草稿**：冻结时仍必须具备覆盖该冻结基线的已批准变更单，不能因无配置而跳过 D957；
  3. **变体与主型号的隔离边界**：主型号已有配置时，无配置的变体线仍可免单续版；反之变体线已有配置时，主型号线不受影响（验证 `d.variant_id IS NOT DISTINCT FROM variant`）；
  4. **不可见私有配置仍触发变更控制**：另一成员建私有 `EngineeringConfiguration` 后，负责人无单续版与冻结均被 422 拦住；
  5. **再次冻结后 D952 项目关联前移**：`test_frozen_definition_changes_pg.py:82` 冻结 `revised`（v3）后未断言 `ProjectProductLink.definition_id == revised` 且 `definition_revision == 3`（以及门禁/计划读取新版）。
- **建议修法**：
  在 `test_frozen_definition_changes_pg.py` 与 `test_definition_revision_order_pg.py` 补齐上述 5 项实库用例，并补 1 项跨租户/越权调用 `definition_change_controlled` 失闭验证（对应 Finding 1）。

---

### 5. [nit] 续版草稿态与 `product.definition.update` 的两处文案略滞后于 P280

- **位置**：
  - `web/src/features/categories/product/definition-draft-actions.tsx:261-267`
  - `server/pdos_next/domain/categories/products/definition_update.py:61-62`
- **严重度**：`nit`
- **具体失败场景**：
  1. 当用户已在冻结后、无配置时续版出草稿 `v3`（`status === "draft"`、`afterFreeze === true`、未挂 CR）并准备再次续版时，`definition-draft-actions.tsx:262` 下拉空选项仍写 `"沿用草稿关联的变更请求"`（而该草稿并无变更请求），且第 266 行说明仅在 `status === "published"` 时展示。
  2. `definition_update.py:62` 在直接修改冻结定义头部时仍提示 `"规格已冻结，冻结后的修改须走变更单。"`，在无配置前略与 P280 口径不符（实际可通过先续版出草稿再改头部绕开）。
- **建议修法**：
  调整草稿态空选项文案为 `"不挂或沿用草稿关联的变更请求"`，在 `props.afterFreeze` 时保留简要提示；可选同步 `definition_update.py:62` 提示语。

---

## 按 5 项复核要点的逐项核对小结

1. **能否借放宽绕过 D957**：
   - **已核对无绕过**：
     - 起草后、冻结前出现配置：`publication_change` 与 `publish_named_definition` 均实时重查 `definition_change_controlled`，且即使确认令牌在配置出现前预览生成（快照不含 `change_control`），执行与 DB 层均会拒绝；
     - 主动挂了 `change_request_id` 的草稿：`draft_request` 与 `publish_named_definition` 均强制走完整 D957 校验，且后续经 API 续版会自动继承父草稿的 `change_request_id`；
     - 变体与主型号边界：`d.variant_id IS NOT DISTINCT FROM variant` 正确隔离主型号（`NULL`）与各变体线；变体或衍生立项书引用旧冻结版本时旧版本保持不可变；
     - 下游消费覆盖：试制、BOM 绑定、工艺、测试/验证、制造基线、发布包、质量问题/CAPA/现场反馈均经由 `engineering_configurations`，无漏算；
     - 私有配置计入：`SECURITY DEFINER` 确能计入调用者不可读的私有配置。
   - **发现问题**：**Finding 1（blocker）**（`SECURITY DEFINER` 缺少调用者租户与范围检查）、**Finding 4（should-fix）**（上述防绕过场景缺实库测试）。
2. **并发（配置创建与冻结发布同时发生）**：
   - HTTP 层（`core/service.py:447`）与冻结发布 DB 层（`publish_named_definition` 经 `UPDATE definition_revisions` 触发 `lifecycle_reference` 持 `products FOR UPDATE`）均与 `engineering_configurations` 的 `lifecycle_reference` 严格串行，冻结不会漏判；
   - **发现问题**：**Finding 2（should-fix）**（`require_definition_change_request` 触发器字母序早于 `lifecycle_reference`，DB 层直接并发起草存在漏判窗口）。
3. **与 D951/D952、D958、门禁与计划的兼容性**：
   - **未发现冲突**：再次冻结仍完整执行 D951 专业核对、`assert_definition_signoff`、`m3_published_baseline_valid` 与 D952 `project_product_links` 原子前移；门禁与计划读取 `link.definition_id` 自动指向最新已发布版；条件成果豁免按 `definition_basis` 绑定，规格变化后旧豁免自动失效；已有配置受 D958 钉住且触发 D957 接管。
4. **SQL 正确性与降级逐字还原**：
   - 离线完整重建 `s0_1022` 下的 `require_definition_change_request()` 与 `publish_named_definition(uuid, uuid)` 并校验 `s0_1023` 升级与降级：全部替换锚点唯一命中（`count == 1`），`downgrade()` 逐字节精确还原且无 NULL 逻辑错误。
   - **发现问题**：**Finding 1（blocker）**、**Finding 2（should-fix）**。
5. **决策本身与判定点评估**：
   - 见 **Finding 3（should-fix）**：以 `engineering_configurations` 作为切分点在当前数据模型下保守且一致，但须正视“已建配置未开工仍无 CR 依据”与“私有配置草稿不可见锁死”两类残留边界。
