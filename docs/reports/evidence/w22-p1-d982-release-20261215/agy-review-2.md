# D982 发布包撤回第二轮确认复核报告（P276 第 3 项）

- **复核对象**：工作树 `w22-p1`（`HEAD 6a4bf452` 之上的未提交变更）—— `release.package.assemble` 整次运行撤回第二轮复核
- **核对文档与改动**：
  - 第一轮报告：[agy-review.md](agy-review.md)（`approve with changes`）
  - 处理说明：[claude-response-1.md](claude-response-1.md)
  - 变更文件：`server/migrations/versions/s0_1027_release_package_run_undo.py`、`server/pdos_next/domain/manufacturing/release/service.py`、`server/pdos_next/domain/manufacturing/release/revert.py`、`server/pdos_next/core/run_revert.py`、`server/tests/manufacturing/release_transactions/test_release_package_run_revert_pg.py`、`server/tests/agent/kernel/{test_run_revert_coverage,test_universal_run_revert_pg}.py`、`tasks/ai-native-integrated-todo.md`
  - 关联只读核查：`server/pdos_next/domain/manufacturing/release/{models,schemas,storage_schema}.py`、`server/pdos_next/domain/manufacturing/release/exceptions/service.py`、`server/migrations/versions/{s0_0726_category_access_single_principal,s0_1001_external_wait_run_undo,s0_1013_dispositions}.py`、`server/pdos_next/core/request_proof.py`、`server/tests/manufacturing/release_transactions/test_transactions.py`、`server/tests/builds/professional_authority/test_current_policy.py`
- **复核方式**：纯只读核对（仅写本报告，未改其他文件、未提交、未写任何数据库）

## 结论

**`approve`**

第一轮提出的 2 项 `should-fix` 与 1 项 `nit` 中，核心功能缺陷、高风险缺口测试与变更集卫生均已处理到位：新增只读函数 `release_package_series_live` 与 `_row`/`list_packages` 改造逻辑正确、签名与升降级对称、无应用层越权；新增的“同运行 v1+v2 整链撤回”与“具名退役处置阻断”2 项真实 PG 用例均精准命中关键路径；3 个无关文件已完整还原。未补项中，`release_decisions` 理由成立；受众不可见 `v2` 下读 `v1` 的“搭建成本高”理由偏弱，但函数与读路径语义清晰、剩余风险很低，列为非阻塞 `nit`（连同 DB 层直调布尔探测边界与新函数空库升降级补跑，共 3 条 `nit`），不阻塞提交。

---

## 第一轮逐项核对结果

1. **原发现 #1（`_row` / `list_packages` 将 RLS 隐藏的 `Current` 误判为已撤回）—— 处理到位，应用层无越权或新缺陷**
   - **SQL 与权限核对（`s0_1027_release_package_run_undo.py:140-148, 293-301, 333`）**：
     - `public.release_package_series_live(t uuid, c uuid, p uuid, s uuid)` 在 `ordinary_owner()`（`pdos_next_owner`）下创建，声明为 `LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp`，纯只读 `SELECT` 无副作用、无动态 SQL、无 `search_path` 劫持风险。
     - 函数体调用 `public.category_access(t, c)`（经核对 `s0_0726:347`，第 3 参数默认 `writing boolean DEFAULT false`，校验 `pdos.tenant_id`、`pdos.category_id` 及 `scope_actor()`/`scope_requester()` 的活跃有效读授权，同时兼容本人与小Pai 运行会话），再按 `(tenant_id, category_id, product_id, series_id)` 命中 `release_package_currents` 唯一索引查询。跨租户、跨品类、无授权或过期授权均返回 `false`。
     - 权限先 `REVOKE ALL ... FROM PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch`，仅向 `pdos_next_app` 授予 `EXECUTE`；`downgrade()` 中以完全一致的签名 `DROP FUNCTION public.release_package_series_live(uuid,uuid,uuid,uuid)` 删除，无遗留依赖。
   - **服务层调用核对（`release/service.py:122-129, 146-153, 810-819, 826-868`）**：
     - `_row()` 先经 `snapshot_get(s, Package, identity, scope_id=pid)`（受 `release_packages` 的 `release_read` RLS 保护）核对版本可读性，再调用 `_series_live(s, ctx, pid, row.series_id)`；`_series_live` 直查数据库，不依赖 `RequestProof` 缓存，无事务内脏读问题。
     - `list_packages()` 将过滤条件改为 `func.release_package_series_live(Package.tenant_id, Package.category_id, Package.product_id, Package.series_id)`；因该函数非 `LEAKPROOF`，PostgreSQL 严格遵守 `release_packages` 的 RLS `security_barrier` 语义，不会泄露不可读行；随后 `pointers` 仍走 RLS 查询 `Current`，对读不到 `v2` 的读者 `pointers.get(row.series_id)` 为 `None`，`_header()` → `_pointer_value(None)` 返回 `current: None`，不泄露 `v2` 的版本号、ID 或 `epoch`。
     - 联查 `release/exceptions/service.py:123-127, 411-416` 与 `get_package`：当系列存活但 `v2` 不可见时，`_row(v1)` 放行、`_pointer` 返回 `None`，历史读取与治理回退恢复正常，而依赖“当前最新版本”的续版/放行/例外仍被 `_pointer` 正确拦住。

2. **原发现 #2（真实 PG 测试覆盖缺口）—— 已补 2 项到位；未补项理由 1 条成立、1 条偏弱但不阻塞**
   - **已补项核对（`test_release_package_run_revert_pg.py:394-450`）**：
     - `test_one_run_that_assembled_two_versions_reverts_whole`：同一 `agent_run` 内连续组装 `v1`、`v2` 后整次撤回，断言 `removed_revision == 2`、指针清空、两版本均移出列表。实际穿透了 `revert.py` 多版本校验、`revert_originals_consumed` 对 `release_packages` 同系列自引用的跳过分支（`series_id = ANY(series_ids)`）、`m3_evidence_run_revert_atom` 按 `series_id` 聚合 `max(revision)` 及 `require_release_package_withdraw` 的 `own_count = v_count = 2` 分支。
     - `test_a_named_retire_disposition_blocks_undo`：走真实 `release.lifecycle.record`（`retire`）写 `release_dispositions`，再验证撤回预检返回 `409 UNDO_BLOCKED_BY_DEPENDENCY` 且指针保留，补上了不在 `wait_tables` 中的最高风险显式守卫。
   - **未补 `release_decisions` 阻断用例——理由成立**：
     - 经核对 `test_transactions.py:1`，`native_case` 确实刻意未发布放行政策，不能直接产生真实 `release_decisions`。
     - 经核对 `s0_1001_external_wait_run_undo.py:170`，`'release_decisions'` 确已在通用扫描表 `wait_tables` 中；同时静态核对 `revert.py:99-107`、`s0_1027:126-128`、`s0_1027:180-181` 三处显式查询的表名、列名（`release_decisions.package_id`、`release_packages.id/product_id/series_id`）与 `release/models.py:156-160` 完全一致。
   - **未补“受众不可见 `v2` 下读 `v1`”用例——理由偏弱（见下方发现 #2）**：
     - 搭建成本并不高（`native_case` 已有 `peer` 与 `admin`），但因 `release_package_series_live` 的正反分支均已被 PG 实测覆盖且 4 行 SQL 语义透明，未构成阻塞缺陷。

3. **原发现 #3（3 个无关文件 import 排序改动）—— 已完全还原**
   - `git status -s` 确认 `release/exceptions/models.py`、`release/policy_models.py`、`release/rules.py` 已从变更集清除，当前工作区仅含 D982 相关改动与任务清单更新。

---

## 编号发现（仅非阻塞 `nit`）

### 1. [nit] `release_package_series_live` 在 `pdos_next_app` 直接 SQL 边界存在同品类私有/受众系列的 1-bit 存活探测面
- **位置**：`server/migrations/versions/s0_1027_release_package_run_undo.py:140-148`
- **严重度**：`nit`
- **具体失败场景**：
  在应用层 HTTP/服务路径（`_row` 与 `list_packages`）中，调用方必须先通过 `release_packages` 的 `release_read` RLS 才能触发 `_series_live`，因此**API 层无法触发越权或探测**。但若某段代码或持有同品类读权限的 `pdos_next_app` 会话绕过 `release_packages` RLS 直接执行 `SELECT public.release_package_series_live(t, c, p, s)`，并已知或猜中同品类下他人的 `private` / 未授权 `audience` 发布包（或受限产品/项目下发布包）的随机 UUID `(p, s)`，函数仅校验 `public.category_access(t, c)` 而不校验调用者对系列 `s` 任意版本的可见性，会返回 `true`/`false` 暴露该系列是否存在存活指针（1 bit 信息，不返回任何行内容）。该写法与第一轮复核建议一致，且严于库内已有部分仅校验 `tenant_id` 的只读辅助函数（如 `s0_0987`），当前不阻塞提交。
- **建议修法**：
  如后续希望在纯 SQL 层也彻底消除该 1-bit 探测面，可在 `release_package_series_live` 中补充检查当前调用者至少对 `release_packages` 中该系列的某个版本满足可见条件（`visibility='category' OR owner_id=public.scope_requester() OR EXISTS(object_audiences ...)` 及对应产品/项目可见性），或保留现状并确保仅在已通过 `release_packages` RLS 的查询路径中调用。

### 2. [nit] 未补“不可见 `v2` 下读 `v1`”的真实 PG 回归用例，“夹具搭建成本高”的理由不够成立
- **位置**：`server/tests/manufacturing/release_transactions/test_release_package_run_revert_pg.py:394-450`
- **严重度**：`nit`
- **具体失败场景**：
  `claude-response-1.md` 第 2 项以“造受众授权夹具成本高”为由未补该回归用例，但 `native_case` 已内置同品类第二用户 `work.setup.peer`、`work.setup.tokens[work.setup.peer]` 与 `work.setup.admin`，且 `release.package.assemble` 已原生支持 `visibility="audience"`（`release/schemas.py:120`）；照 `test_current_policy.py:75-86` 插入 1 行 `ObjectAudience(object_type="release_packages", subject_id=v1, ...)` 并以 `visibility="audience"` 续版 `v2`（不授权给 `peer`）只需约 15 行代码。缺少该用例时，若未来有人在 `_row`/`list_packages` 误改回按 RLS 查 `Current`，现有 6 项用例不会抓到该回归。
- **建议修法**：
  后续整理 D982 / D997 测试时，在 `test_release_package_run_revert_pg.py` 顺手补 1 条用例：组 `visibility="audience"` 的 `v1` 并给 `setup.peer` 写 `ObjectAudience`，再续 `v2` 不给 `peer`，断言 `peer` 调用 `GET /release-packages/{v1}` 返回 200 且 `current is None`、`GET /release-packages` 列表仍包含 `v1` 且不含 `v2`。

### 3. [nit] 加入 `release_package_series_live` 后尚未在空库上重跑一次 `s0_1026 ↔ s0_1027` 完整升降级往返
- **位置**：`server/migrations/versions/s0_1027_release_package_run_undo.py:293-301, 333`
- **严重度**：`nit`
- **具体失败场景**：
  如 `claude-response-1.md` 第 1 项如实说明，因当前测试库已有已撤回发布包触发 `downgrade()` 保护，新函数是通过单独执行同段 SQL 装入测试库的，尚未经由 Alembic 实际跑完新版 `s0_1027` 的 `upgrade()` → `downgrade()` → `upgrade()` 往返。经静态逐字核对，建函数、`REVOKE`/`GRANT`、降级 `DROP FUNCTION` 的签名均为 `(uuid,uuid,uuid,uuid)` 且语法与执行顺序无误，风险极低；但仍建议在下一个干净测试库检查点补一次正式往返。
- **建议修法**：
  在合并或下一波空库迁移检查点执行一次 `alembic upgrade s0_1027` → `alembic downgrade s0_1026` → `alembic upgrade s0_1027`，确认含 `release_package_series_live` 的最终迁移文件往返通过。
