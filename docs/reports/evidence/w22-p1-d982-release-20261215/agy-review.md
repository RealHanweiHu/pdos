# D982 发布包撤回独立复核报告（P276 第 3 项）

- **复核对象**：工作树 `w22-p1`（分支 `w22/p1-figures`，`HEAD 6a4bf452` 之上的未提交变更）—— `release.package.assemble` 整次运行撤回（`s0_1027`、`release/revert.py`、`release/service.py`、`core/run_revert.py` 及相关测试）
- **复核结论**：**`approve with changes`**

> 总体判断：核心撤销守卫（Python 预检 + `revert_originals_consumed` + `m3_evidence_run_revert_atom` + `require_release_package_withdraw` + `protect_release_current`）、SQL 锚点与降级对称性均未发现绕过漏洞，也未发现仍把已撤回发布包当作有效数据展示的遗漏读者。但存在 1 处因 RLS 语义混同导致的合法历史版本误拒绝缺陷（should-fix）、1 处关键分支测试覆盖缺口（should-fix），以及 1 处无关改动夹带（nit），建议修正后再定稿。

---

## 编号发现

### 1. [should-fix] `_row` 与 `list_packages` 把“Current 被 RLS 隐藏”误判为“系列已随小Pai 撤回”，会误拒合法可读的历史版本

- **位置**：
  - `server/pdos_next/domain/manufacturing/release/service.py:122-128`（`_row`）
  - `server/pdos_next/domain/manufacturing/release/service.py:804-811`（`list_packages`）
  - 关联 RLS：`server/pdos_next/domain/manufacturing/release/storage_schema.py:429-437`（`release_package_currents` 的 `release_read` 策略）
- **严重度**：`should-fix`
- **具体失败场景**：
  代码注释假设“系列只有在整次撤回后才会没有 Current”，但在 `pdos_next_app` 会话下查询 `release_package_currents` 受 RLS `release_read` 过滤，而该策略检查的是**当前最新版本 `Current.version_id`** 在 `release_packages` 上的可读性（而非正在读取的历史版本 `row.id`）：
  1. **受众可见性（`visibility='audience'`）**：Alice 组包 `v1`（`visibility='audience'`）并授权 Bob 读取 `v1`（`object_audiences` 按版本 `subject_id=v1.id` 授权）。之后 Alice 对该系列续版 `v2`，尚未（或无意）将 Bob 加入 `v2` 的 `object_audiences`。此时 `release_package_currents` 指向 `v2`，Bob 仍可读 `v1`，但对 `v2` 无读权限，导致 RLS 隐藏了该系列的 `Current` 行。
  2. **续版引入受限来源（`visibility='category'` 或 `'audience'`）**：`v1` 引用全品类可见原件 `S1`；续版 `v2` 新增引用一个 `visibility='audience'` 的原件 `S2`（`material_owner.py` 仅禁止 `category` 包引用 `private` 原件，允许引用 `audience` 原件；或 `S2` 后续受众收窄导致 `direct_source_set_visible` 对 Bob 为假）。Bob 仍可读 `v1`，但无法通过 `v2` 的 `release_read` 检查，RLS 同样隐藏 `Current`。
  3. **触发后果**：
     - Bob 调用 `get_package(v1)`（`GET /release-packages/{v1}` 或 `GET /governance/review-inputs?package_id={v1}`）原本可正常读取历史版本 `v1`（`current: None`，`_pointer_value` 原先专门兼容 `None`），改动后会在 `_row` 被误拒 403，并收到与事实不符的报错：“该发布包已随小Pai 运行整次撤回，只保留历史回执。”
     - Bob 调用 `list_packages` 时，`v1` 被 `EXISTS(SELECT Current.id ...)` 静默过滤掉。
     - 若某治理阶段已绑定 `v1`，`governance/service.py:82-113`（`_effective_release_reference`）在 `current is None` 时回退到 `v1`，随后 `gate()` 调用 `release_evidence(v1)` → `get_package(v1)` → `_row(v1)` 抛出 `403 FORBIDDEN_SCOPE`，被 `gate()` 吞掉，导致 Bob 看到的该阶段发布包门禁证据退化为 `UNKNOWN`。
- **建议修法**：
  在 `s0_1027` 中增加一个极小、只读的 `SECURITY DEFINER` 函数，例如：
  ```sql
  CREATE FUNCTION public.release_package_series_live(t uuid, c uuid, p uuid, s uuid)
  RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
  SET search_path=pg_catalog,public,pg_temp AS $$
   SELECT public.category_access(t,c,false)
    AND EXISTS(SELECT 1 FROM public.release_package_currents cur
     WHERE cur.tenant_id=t AND cur.category_id=c AND cur.product_id=p AND cur.series_id=s)
  $$;
  ```
  仅向 `pdos_next_app` 授予 `EXECUTE`（降级时同步 `DROP FUNCTION`）。
  - 在 `_row` 中（`row` 已通过 `release_packages` RLS 校验之后），改用 `release_package_series_live(ctx.tenant_id, ctx.category_id, pid, row.series_id)` 判断系列是否已被整次撤回；`_pointer(...)` 仍走 RLS，保留对不可见新版本的保密性（`current` 仍返回 `None`）。
  - 在 `list_packages` 中，将 `EXISTS(SELECT Current.id ...)` 替换为 `func.public.release_package_series_live(Package.tenant_id, Package.category_id, Package.product_id, Package.series_id)`。

---

### 2. [should-fix] 关键发布域阻断与多版本路径缺少真实 PG 测试覆盖

- **位置**：`server/tests/manufacturing/release_transactions/test_release_package_run_revert_pg.py:293-388`
- **严重度**：`should-fix`
- **具体失败场景**：
  当前 4 个 PG 用例只覆盖了“单版本撤回 / 人工续版阻断 / 仅续版他人包阻断 / 同事务夹带删他人指针”，以下专门为发布包编写的核心路径均无测试验证，一旦某处列名、过滤条件或连接出错不会暴露：
  1. **`release_dispositions`（D961c 具名撤回/退役）阻断撤回**：因 `release_dispositions` 不在 `wait_tables` 嵌套扫描中，完全依赖 `revert.py:108-117`、`s0_1027:127-130`、`s0_1027:170-171` 三处显式查询，目前零测试。
  2. **`release_decisions`（工程/制造 T2 放行决定）阻断撤回**：同样在三处显式检查，目前零测试。
  3. **下游跨表引用阻断撤回**：如 `project_governance_events` 阶段评审绑定该发布包，或 `release_exception_decisions` 登记有限例外，尚未验证 `wait_tables` + `revert_nested_uuids` 真正拦住发布包撤回。
  4. **同一 run 内连写 v1 + v2 的多版本链撤回**：`revert.py`、`revert_originals_consumed`（含 `release_packages` 的 `series_id = ANY(series_ids)` 跳过逻辑）、`m3_evidence_run_revert_atom`（`GROUP BY v.series_id` + `max(v.revision)`）与 `require_release_package_withdraw`（`own_count = v_count`）都包含专门的多版本逻辑，目前仅测了单版本。
  5. **DB 触发器深层分支验证**：第 4 个用例夹带删除他人指针时，实际命中的是 `require_release_package_withdraw()` 第 87 行的清单校验（`r.id IS NULL`），尚未测试“清单含本 run 系列但存在 `release_decisions` / `release_dispositions`，或经由 NPI 部分撤回事务夹带删除”的 DB 守卫拦截。
  6. **被取代的历史版本读取回归**：结合发现 #1，缺少“同一系列有 v1 + v2 时读取 v1（含 v2 受 RLS 不可见情形）”及“撤回后审批/生命周期处置/治理 `review-inputs` 拒绝该包”的验证。
- **建议修法**：
  在 `test_release_package_run_revert_pg.py` 中补充上述真实 PG 用例（至少覆盖：`release_dispositions` 阻断、`release_decisions` 阻断、治理绑定或例外引用阻断、同 run v1+v2 整链撤回、以及发现 #1 修复后的受限 v2 下读取 v1 回归用例）。

---

### 3. [nit] 工作区夹带了 3 个与 D982 无关文件的纯 import 排序改动

- **位置**：
  - `server/pdos_next/domain/manufacturing/release/exceptions/models.py:7-23`
  - `server/pdos_next/domain/manufacturing/release/policy_models.py:3-19`
  - `server/pdos_next/domain/manufacturing/release/rules.py:10-19`
- **严重度**：`nit`
- **具体失败场景**：
  这 3 个文件未列入 `agy-review-request.md` 变更清单，diff 仅是 `from pdos_next...` 与第三方库 import 顺序重排（推测为误跑 `ruff --fix` 扫描整个 `release/` 目录所致），会污染本次变更集与后续追溯。
- **建议修法**：
  在最终整理本批变更时恢复这 3 个无关文件。

---

## 分领域逐项核查结果

1. **撤销不该成功却成功 / 伪造或重放 DELETE 绕过 `require_release_package_withdraw()`**：**未发现漏洞**。
   - `protect_release_current()` 限制 `DELETE` 仅允许激活 human 本人且有品类写权限；`release_withdraw` RLS 复制 `release_advance` 谓词且仅授权 `pdos_next_app`。
   - `require_release_package_withdraw()` 在 `DEFERRABLE INITIALLY DEFERRED` 触发器中绑定同事务 `ai.run.revert` 回执（`xmin`）、`release_package_changes` 精确条目、非 NPI 部分撤回（`NOT EXISTS project_planning_withdrawals`）、已消费确认单、以及同事务更新 `revert_receipt_id` 的 `agent_runs`；由此必然同步触发 `m3_evidence_run_revert_atom()`（且因存在 `release.package.assemble` 回执不会提前返回），后者通过 `revert_originals_consumed()`（`SECURITY DEFINER`）完成无 RLS 绕过的全表与 `wait_tables`（含 `release_exception_decisions`、`project_governance_events`、`export_audits` 等）嵌套 UUID 消费扫描。
   - `external_handoff_authorizations` 在表级约束上强制绑定双 `release_decisions`，已由 `release_decisions` 守卫覆盖；同 `series_id` 的 `Current` 无法在撤回后跨事务重建（rev 1 已占 `UNIQUE(tenant_id, id)` 且 `require_release_current` 要求同事务 `xmin`）。

2. **误拒绝与 `_row` 对合法路径的影响**：**发现 1 项问题（见发现 #1）**。
   - 当同一系列的所有版本对当前读者均可见时，被取代的历史版本（如 v1）因共享存活的 `series_id` 指针仍可正常读取；当前版本上的决定、外部移交、NPI outcomes 均正常。
   - 仅当最新版本 `v2` 对当前读者受 RLS 不可见（`audience` 未授权或新增受限来源）而历史版本 `v1` 可见时，`_row` 与 `list_packages` 会发生误拒绝/隐藏（见发现 #1）。

3. **仍把已撤回发布包当作有效数据展示的读者**：**未发现遗漏**。
   - 已核查：`release/service.py`（`list_packages`/`get_package`/`_load`）、`release/lifecycle.py`（查 `ReleasePackageCurrent`）、`release/exceptions/service.py`（走 `releases._row` + `package_pointer`）、`external_handoff/material_owner.py`（走 `releases.get_package`）、`projects/governance/{api,service,npi_outcomes}.py`（分别走 `list_packages`/`get_package`/`ReleasePackageCurrent`）、`projects/cockpit/{overview,status,portfolio}.py`（走 `governance.service.view`）、`agent/enterprise_search/`（未索引发布包）、`agent/domain_bindings/`（`project_current_context.py` 仅引用治理门禁已绑定的发布包，而绑定记录位于 `project_governance_events`，会阻断撤回）、`domain/exports/views.py`（未直接导出发布包）。
   - 备注：`domain/projects/activity_catalog.py:719-725` 展示的是不可变回执的历史活动流（与 `SupplyCommitmentVersion`、`ExternalWaitVersion` 一致），符合“保留历史回执”的设计，不构成有效态泄漏。

4. **SQL 正确性、锚点、动态策略复制与降级对称性**：**未发现缺陷**。
   - 静态模拟完整迁移链（`s0_0753`/`s0_0754`/`s0_0779` 经 `s0_0928`→`s0_1026` 至 `s0_1027`），`protect_release_current()`、`revert_originals_consumed(...)`、`revert_subjects_consumed(...)`、`m3_evidence_run_revert_atom()` 四处所有锚点均精确唯一匹配，且正向与逆向替换逐字节对称。
   - `upgrade()` 动态从 `pg_policies` 读取 `release_advance` 的 `qual` 生成 `release_withdraw` 策略；`downgrade()` 在 `ordinary_owner()` 下加 `SHARE MODE` 表锁检查无悬空已撤回系列后再按严格逆序回滚全部对象与权限。

5. **关键测试缺口**：**发现 1 项（见发现 #2）**，另有 1 项变更集卫生小问题（见发现 #3）。
