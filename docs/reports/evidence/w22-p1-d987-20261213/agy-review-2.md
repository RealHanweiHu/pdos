# D987 / P280 第二轮独立复核报告（agy）

- **复核对象**：工作区 `w22-p1`（分支 `w22/p1-figures`）未提交的 D987 / P280 修订版，对照 [claude-response-1.md](claude-response-1.md) 核查全部改动
- **结论**：**approve**

第一轮的 1 项 `blocker` 与 3 项 `should-fix` 均已实质堵住。`definition_change_controlled` 的失闭范围校验在直接调用、起草触发器与冻结发布三处调用上下文中均成立；起草触发器采用 `products FOR UPDATE` 比第一轮建议的 `FOR SHARE` 更优，彻底避免了锁升级死锁且与 `lifecycle_reference` 锁序完全一致；两处新补实库用例覆盖了核心防绕过路径与跨租户失闭；`s0_1023` 离线重建升/降级仍逐字节精确还原。无剩余 `blocker` 或 `should-fix`，可于补齐清单所记的回归与检查门后提交。

---

## 一、第一轮问题逐项验证

1. **Finding 1（`blocker`：`definition_change_controlled` 缺少调用者范围核对）— 已彻底堵住**
   - `s0_1023_pre_configuration_spec_revision.py:32-43` 已补齐失闭校验：仅当 `t IS NOT DISTINCT FROM nullif(current_setting('pdos.tenant_id',true),'')::uuid` 且目标型号在 `products` 中满足 `category_access(t, p.category_id)` 与 `source_object_audience(t, p.category_id, 'products', p.id, p.owner_id, p.visibility)` 时，才放行进入后面的 `EXISTS(engineering_configurations ...)`；否则恒返回 `true`（既不泄漏跨租户/越权型号的配置状态，也不放宽门禁）。
   - `REVOKE ALL` 已补齐 `PUBLIC, pdos_agent, pdos_next_auth, pdos_next_dispatch`。
   - **三处调用上下文专项核对**：经查 `s0_0726_category_access_single_principal.py`，`category_access` 与 `source_object_audience` 均读取会话 GUC（`pdos.tenant_id`、`pdos.category_id`、`scope_actor()`、`scope_requester()`），不依赖 `current_user`，因此在嵌套 `SECURITY DEFINER` 中语义不变：
     - **直接调用（`definition_revision.py`）**：已由 `tenant_session` 设好 GUC 且经 `require_access` 验权；外租户或无关型号返回 `true`（新用例 `test_change_control_check_fails_closed_outside_the_caller_scope` 已验证），本型号无配置返回 `false`；
     - **起草触发器（`require_definition_change_request`）**：`definition_revisions` INSERT 先过表 RLS（已校验 `category_access` 与型号可见性），GUC 完整，不会误判合法调用者；
     - **冻结发布（`publish_named_definition`）**：函数首行 `assert_definition_signoff` 已校验 `scope_actor()=scope_requester()` 与 `category_access(t, f.category_id, true)`，`definition_signoffs` RLS（`upstream_row_visible`）已校验型号受众，合法项目负责人调用必过范围校验；`t=NULL` 且未设 `pdos.tenant_id` 时 `p.tenant_id=NULL` 为假，同样失闭返回 `true`。

2. **Finding 2（`should-fix`：起草触发器并发窗口与锁序）— 已彻底堵住，且 `FOR UPDATE` 优于原建议**
   - `s0_1023_pre_configuration_spec_revision.py:52-56` 在 `NEW.change_request_id IS NULL AND base.id IS NOT NULL` 分支进入 `definition_change_controlled(...)` 前，显式执行 `PERFORM 1 FROM products WHERE tenant_id=NEW.tenant_id AND id=NEW.product_id FOR UPDATE;`。
   - **锁序与死锁专项核对**：
     - Claude 将第一轮建议的 `FOR SHARE` 改为 `FOR UPDATE` 是正确判断：若两个并发起草事务都先拿 `FOR SHARE`，随后在同一语句的 `lifecycle_reference` 中升级为 `FOR UPDATE` 会互相死锁；直接拿 `FOR UPDATE` 与后面的 `lifecycle_reference` 及 HTTP 层 `core/service.py:450` 完全同一把锁，只排队、不死锁；
     - `require_definition_change_request` 中该锁之前仅有无锁 `SELECT * INTO base ...`，`products` 仍是第一把锁；与 `engineering_configurations` 的 `BEFORE INSERT` 触发器 `lifecycle_reference`、`publish_named_definition` 中 `UPDATE definition_revisions` 触发的 `lifecycle_reference`（在 `project_product_links FOR UPDATE` 与 `change_request_currents FOR SHARE` 之前）保持完全一致的锁序：`Category`（若需要）→ `products` → 下游对象，无反向死锁路径。

3. **Finding 3（`should-fix`：判定点残留边界）— 已妥善处理**
   - `docs/design/2026-10-08-pdos-next-design-confirmation.md:4353` 在 P280 中补写了清晰的“残留边界”条款（含已建配置未开工窗口及不后推到试制的理由、同事私有配置草稿的不可见影响、失闭对小Pai 等无权限身份的语义）；
   - `server/pdos_next/domain/change/definition_revision.py:65` 422 提示已补充“（含尚未共享的私有配置）”。

4. **Finding 4（`should-fix`：测试缺口）— 核心项已补齐，未补三项理由基本成立**
   - 已补齐最具风险的 **4.1**（`test_configuration_after_drafting_still_requires_change`：起草后建配置 → 冻结被 422 拒且保持 `draft` → 继续无单续版被 422 拒）、**4.5**（`test_frozen_definition_changes_pg.py:83-94` 断言再次冻结后 `ProjectProductLink` 前移至 `(revised, 3)`）以及 **Finding 1** 的跨租户/越权失闭用例（`test_change_control_check_fails_closed_outside_the_caller_scope`）。
   - 对未补三项的逐项评估：
     - **4.2（无配置时主动挂 CR 仍须 ECN）**：理由**成立**。真实链路下无配置时本就无法产出合法 CR 依据，且 `d.change_request_id IS NOT NULL OR definition_change_controlled(...)` 为直观布尔或，静态核对充分，无需为合成数据单写测试；
     - **4.3（变体与主型号隔离）**：理由**可接受**。`d.variant_id IS NOT DISTINCT FROM variant` 与同文件既有 `s0_1008` 写法完全一致，语义确定；
     - **4.4（他人私有配置仍触发变更控制）**：略作澄清（见下方 nit 1）——`test_change_control_check_fails_closed_outside_the_caller_scope` 测的是“越权调用者失闭返回 true”，并非“有权限的负责人面对他人不可读私有配置时因属主身份仍返回 true”；但静态核对 `SECURITY DEFINER` + `ordinary_owner()` + `owner_internal` 策略已确认成立，不构成提交阻塞。

5. **Finding 5（`nit`：两处文案同步）— 已解决**
   - `web/src/features/categories/product/definition-draft-actions.tsx:262` 已改为 `"沿用草稿关联的变更请求（草稿没挂时就不挂）"`；
   - `server/pdos_next/domain/categories/products/definition_update.py:62` 已改为 `"规格已冻结，请先续版出新草稿再修改；已有工程配置用过时，续版须挂变更请求。"`。

6. **SQL 往返验证**
   - 对修订后的 `s0_1023_pre_configuration_spec_revision.py` 重新离线静态重建 `require_definition_change_request()` 与 `publish_named_definition(uuid, uuid)`：升、降级锚点均唯一命中且逐字节精确还原。

---

## 二、剩余编号发现（均为 `nit`，不阻塞提交）

### 1. [nit] 他人私有配置计数与变体隔离尚无专门实库用例

- **位置**：`server/tests/change/execution/test_definition_revision_order_pg.py:216-225`
- **严重度**：`nit`
- **具体失败场景**：`test_change_control_check_fails_closed_outside_the_caller_scope` 验证的是越权调用失闭，未直接验证“同事在同一共享型号下建私有 `EngineeringConfiguration` 后，负责人调用 `definition_change_controlled` 仍返回 `True`”以及“变体线与主型号线互不干扰”。静态 SQL 核对两者均正确，不阻塞提交。
- **建议修法**：后续补强变更控制回归时可顺手补 1 项双人私有配置断言即可。

### 2. [nit] `tasks/ai-native-integrated-todo.md` 中 D987 的最终回归与检查门结果待提交前补齐

- **位置**：`tasks/ai-native-integrated-todo.md:2148`
- **严重度**：`nit`
- **具体失败场景**：D987 末尾当前标注“46 个文件回归、完整检查门与 agy 第二轮待补”。
- **建议修法**：跑完 46 个文件回归与完整检查门后，把结果与本轮复核链接更新进清单再提交。
