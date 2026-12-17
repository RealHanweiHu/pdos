# D997 外部等待指针守卫加固独立复核报告（P276 第 3 项）

- **复核对象**：工作树 `w22-p1`（分支 `w22/p1-figures`，`HEAD 6a4bf452` 之上的未提交变更）—— D997 外部等待指针删除守卫加固
  - `server/migrations/versions/s0_1028_external_wait_undo_manifest.py`（新增）
  - `server/tests/projects/npi/test_withdrawal_keeps_wait_pg.py`（新增）
  - `server/tests/agent/kernel/test_external_wait_run_revert_pg.py`（末尾新增搜索索引清理用例）
- **关联只读核查**：
  - `server/migrations/versions/{s0_1001_external_wait_run_undo,s0_1017_external_wait_undo_consistency,s0_0906_work_revision,s0_0919_npi_run_withdrawal,s0_0928_npi_mixed_withdrawal,s0_1025_supply_commitment_run_undo,s0_1026_field_feedback_run_undo,s0_1027_release_package_run_undo}.py`
  - `server/pdos_next/core/run_revert.py`、`server/pdos_next/api.py`
  - `server/pdos_next/domain/projects/external_wait/{models,revert,storage_schema}.py`
  - `server/pdos_next/domain/projects/npi/withdrawal.py`
  - `server/pdos_next/agent/enterprise_search/{events,business_events,business_sources,indexing}.py`
  - `server/tests/core/test_storage_schema_drift_pg.py`、`server/tests/projects/external_wait/test_storage.py`
- **复核方式**：纯只读核对（仅写本报告，未改其他文件、未提交、未写任何数据库、未启动服务）

## 结论

**`approve with changes`**

> 总体判断：`s0_1028` 的 SQL 替换锚点、降级对称性、清单结构匹配与触发器语义本身均正确，未发现合法撤回被误拒的路径。但存在 2 项 `should-fix` 与 1 项 `nit`：其一，`s0_1028` 修改了在线函数 `require_external_wait_withdraw()`，而 `external_wait/storage_schema.py` 中的 `WITHDRAW_ATOM` 副本仍停留在 `s0_1001` 版本且未登记于 `test_storage_schema_drift_pg.py`，会在漂移检查测试中确定性失败；其二，`test_withdrawal_keeps_wait_pg.py` 仅断言了 HTTP 422，且因未构造“NPI 部分撤回回执夹带 `external_wait_changes`”的场景，未能独立覆盖 `NOT EXISTS(... project_planning_withdrawals ...)` 分支。建议补齐这两项后再提交。

---

## 核心核查项结论

1. **SQL 替换片段与升降级对称性（通过）**
   - 经离线 AST 解析与精确串匹配核对：`s0_1028` 的 `BEFORE` 在 `s0_1001` 定义的 `public.require_external_wait_withdraw()` 中恰好出现 1 次（`s0_1002`–`s0_1027` 均未改写该函数），替换后的 `AFTER` 恰好出现 1 次；`_function()` 基于 `pg_get_functiondef` 生成 `CREATE OR REPLACE FUNCTION`，在 `ordinary_owner()` + `SET LOCAL ROLE NONE` 下保留了 `SECURITY DEFINER`、`SET search_path=pg_catalog,public,pg_temp`、属主与原有 `REVOKE ALL` 权限，`downgrade()` 可按字节还原。
   - 迁移链呈单头线性：`s0_1026 -> s0_1027 -> s0_1028`。
   - 新增 SQL 子句无 PL/pgSQL 变量遮蔽（函数局部变量仅 `r, ar, c, v_count, own_count, max_rev, latest_id`）；`public.project_planning_withdrawals` 在 `s0_0919:29` 已对 `pdos_next_owner` 授予 `owner_internal USING(true)`，`SECURITY DEFINER` 触发器可无视应用层 RLS 读取全部行；触发器为 `DEFERRABLE INITIALLY DEFERRED`，在 `finalize_receipt` 写入 `PlanningWithdrawal` 后的 `COMMIT` 时点执行，可见性成立。

2. **清单结构匹配（通过）**
   - `external_wait/revert.py:102-107` 生成 `{"wait_id": str(undo.current.wait_id), "removed_revision": undo.current.revision, "status": "withdrawn"}`；
   - `core/run_revert.py:508-511` 将非空列表写入 `action_result["external_wait_changes"]`；
   - `s0_1017:56-64` 校验 `r.result->'external_wait_changes'` 与按 `wait_id` 聚合的 `jsonb_build_object('wait_id', w.wait_id, 'removed_revision', w.last_rev, 'status', 'withdrawn')` 整数组一致；
   - `s0_1028:31-33` 校验 `jsonb_typeof(result->'external_wait_changes')='array'` 且 `@> jsonb_build_array(jsonb_build_object('wait_id', OLD.wait_id::text, 'removed_revision', OLD.revision, 'status', 'withdrawn'))`。JSONB 类型（UUID 小写连字符字符串、整数 `revision`、字符串 `'withdrawn'`）完全一致。

3. **是否存在合法撤回被误拒（未发现）**
   - 全仓检索 `ExternalWaitCurrent`：仅 `external_wait/revert.py:109`（由 `core/run_revert.py:459` 在非 NPI 路径调用）执行删除。
   - 逐一核对：单条等待（v1）、同运行多版本等待（v1+v2，`OLD.revision=2`）、同运行多条等待（数组 `@>` 逐行命中）、非 NPI 混合运行（等待+证据主张，无 `project_planning_withdrawals` 记录），均会正常放行。`ExternalWaitCurrent.product_id` 非空，现有 `product_id=OLD.product_id` 条件未改动。
   - 既有直删测试 `test_external_wait_direct_sql_delete_without_revert_receipt_is_rejected_by_db`（`test_external_wait_run_revert_pg.py:649`）断言 `"ai.run.revert" in str(exc.value)`，新报错文案仍兼容。

---

## 编号发现

### 1. [should-fix] `external_wait/storage_schema.py` 的 `WITHDRAW_ATOM` 副本与 `s0_1028` 漂移，会导致 `test_storage_schema_drift_pg.py` 确定性失败

- **位置**：
  - `server/pdos_next/domain/projects/external_wait/storage_schema.py:34-96`（`WITHDRAW_ATOM`，经第 455、466 行 `function_sql()` 导出为 `require_external_wait_withdraw`）
  - `server/tests/core/test_storage_schema_drift_pg.py:35,43,93-122`
  - `server/migrations/versions/s0_1028_external_wait_undo_manifest.py:23-38`
- **严重度**：`should-fix`
- **具体失败场景**：
  `test_storage_schema_drift_pg.py::test_storage_schema_copies_match_the_live_functions_or_are_listed` 会扫描 `server/pdos_next/**/storage_schema.py` 中所有零参函数导出的 `CREATE FUNCTION` 文本，并与迁移到 head 后的 `pg_proc.prosrc` 做规范化比对：
  - 在 `s0_1028` 之前，`external_wait/storage_schema.py` 的 `WITHDRAW_ATOM`（由 `c8fdec6c` 随 `s0_1001` 同步写入）与库内 `require_external_wait_withdraw()` 完全一致。
  - 安装 `s0_1028` 后，库内 `require_external_wait_withdraw()` 已包含 `external_wait_changes`、`project_planning_withdrawals` 及新报错文本，而 `WITHDRAW_ATOM` 仍为旧文本（规范化摘要 `202a88f7689850d4`）。
  - `test_storage_schema_drift_pg.py:43` 的 `SUPERSEDED[WAIT]` 仅列出了 `"assert_external_wait": "172f6dbf79187acb"`，未包含 `require_external_wait_withdraw`。
  - 本次证据仅跑了 24 条等待/NPI/覆盖用例，未覆盖 `test_storage_schema_drift_pg.py`；一旦在 head 库上执行该漂移测试或完整 DB 回归，会立即以 `AssertionError: A storage_schema copy differs from the live function and is not listed ... {'pdos_next.domain.projects.external_wait.storage_schema.require_external_wait_withdraw': '202a88f7689850d4'}` 失败。
- **建议修法**：
  - **推荐**：同步更新 `server/pdos_next/domain/projects/external_wait/storage_schema.py:48-57` 的 `WITHDRAW_ATOM`，使其与 `s0_1028` 一致（延续 `c8fdec6c` 保持 `WITHDRAW_ATOM` 零漂移的做法），然后补跑 `server/tests/projects/external_wait/test_storage.py` 与 `server/tests/core/test_storage_schema_drift_pg.py`。
  - （备选：若刻意将 `storage_schema.py` 冻结为历史副本，则在 `server/tests/core/test_storage_schema_drift_pg.py:43` 的 `SUPERSEDED[WAIT]` 中登记 `"require_external_wait_withdraw": "202a88f7689850d4"` 并注明 `s0_1028`。）
  - *顺带提醒（超出 D997 范围）*：跑 `test_storage_schema_drift_pg.py` 时，建议一并确认 `s0_1025`（`protect_supply_commitment_current`）与 `s0_1027`（`protect_release_current`）在对应 `storage_schema.py` 中是否也已引入同类漂移。

---

### 2. [should-fix] `test_withdrawal_keeps_wait_pg.py` 仅断言 422 状态码，且未独立覆盖 `NOT EXISTS(project_planning_withdrawals)` 排除分支

- **位置**：`server/tests/projects/npi/test_withdrawal_keeps_wait_pg.py:92-106`
- **严重度**：`should-fix`
- **具体失败场景**：
  1. **422 原因未锁定**：第 103 行仅断言 `assert failed.status_code == 422, failed.text`，未像 `test_external_wait_run_revert_pg.py:810` 那样断言 `failed.json()["detail"]["reason"] == "CONSTRAINT_VALIDATION_FAILED"`，也没有在自动化断言中核对 DB 报错原文（`api.py:411-430` 会将所有 `23514` 吞并为通用文案，目前对新报错文本的确认仅依赖人工查看 DB 日志）。虽然第 108 行同载荷重试返回 200 排除了“请求格式本身非法”的可能，但若被补丁路径触发了其他 `23514` 约束（如 `BEFORE DELETE` 守卫或计划撤回自身触发器），该用例仍会以 422 误通过。
  2. **`project_planning_withdrawals` 排除条件实际未被测试**：`s0_1028` 新增了两条独立约束：
     - (A) `result->'external_wait_changes'` 为数组且包含该指针；
     - (B) `AND NOT EXISTS(SELECT 1 FROM public.project_planning_withdrawals f WHERE f.tenant_id=action_receipts.tenant_id AND f.receipt_id=action_receipts.id)`。
     经核对 `s0_0919:55`（`assert_planning_withdrawal`）与 `s0_0928:19-32`（`m3_evidence_run_revert_atom` 的 NPI 早退分支），两者仅校验 `npi_changes`、`retained_items`、`receipt_ids`，**并未禁止** NPI 回执的 `result` 夹带额外的 `external_wait_changes` 键。因此条件 (B) 并非冗余，而是阻止“NPI 部分撤回顺手写入 `external_wait_changes` 并删掉外部等待指针”的唯一防线。但当前 `stray()` 未在回执中写入 `external_wait_changes`，仅靠条件 (A) 就已触发 422——即使把条件 (B) 删掉或写错，本测试依然全绿。
- **建议修法**：
  1. 在第 103 行补充 `assert failed.json()["detail"]["reason"] == "CONSTRAINT_VALIDATION_FAILED"`（或额外用一次会话内直调 `execute()` + `pytest.raises(IntegrityError)` 断言 `"receipt that lists it" in str(exc.value)`，将“命中新守卫而非其他 23514”固化进测试）。
  2. 在 `test_withdrawal_keeps_wait_pg.py` 中增加一条补丁子场景（或参数化）：在 NPI 部分撤回执行时，同时删掉 `ExternalWaitCurrent` **并**向 `run_revert.apply` 返回的 `action_result` 注入匹配的 `"external_wait_changes": [{"wait_id": str(wait_id), "removed_revision": 1, "status": "withdrawn"}]`，验证即便清单字段匹配，`NOT EXISTS(project_planning_withdrawals)` 仍会拒绝提交（422 `CONSTRAINT_VALIDATION_FAILED`）并保留指针与未撤回运行状态。

---

### 3. [nit] 搜索索引清理用例未在撤回前校验 v1 已入库，且撤回后放宽接受 `status is None`

- **位置**：`server/tests/agent/kernel/test_external_wait_run_revert_pg.py:856-866`
- **严重度**：`nit`
- **具体失败场景**：
  核对 `business_sources.py:473-517` 可知，`external_wait` 投影按 `wait_id` 关联 `ExternalWaitCurrent`（`p.version_id == m.id` 仅决定 `is_current` 标记），因此撤回前对 `versions[0]`（v1）与 `versions[1]`（v2）调用 `process_event` 后，两个版本都应是 `status == "ready"` 且 `chunks > 0`；撤回后经 `ai.run_reverted` 重投影，两个版本都应转为 `status == "unavailable"` 且 `chunks == 0`（`indexing.py:353`）。
  但第 858 行只检查了 `indexed(versions[-1])`（仅 v2），未检查 `versions[0]`；第 866 行又允许 `status in {None, "unavailable"}`。如果将来某次改动导致非最新版本（v1）从一开始就没有被索引（返回 `(None, 0)`），该用例不会报警，从而失去验证“`_withdrawn_by_undo` 真正清理了历史版本 v1 索引”的意义。
- **建议修法**：
  - 将第 858 行收紧为逐版本断言：`for version_id in versions: assert indexed(version_id)[0] == "ready" and indexed(version_id)[1] > 0, version_id`；
  - 将第 866 行收紧为 `assert chunks == 0 and status == "unavailable", (version_id, status, chunks)`。

---

## 关于范围外问题：field-feedback / supply-commitment / release-package 是否还需各补一条 NPI 负向用例？

**判断：不需要再为这 3 个域各复制一条镜像的 NPI 部分撤回负向 PG 用例。**

理由如下：
1. **守卫 SQL 完全同构**：经逐行核对 `s0_1025:91-95`、`s0_1026:77-81`、`s0_1027:83-87` 与 `s0_1028:31-35`，四者均采用完全一致的 `jsonb_typeof(result->'...')='array'` + `@> jsonb_build_array(jsonb_build_object(...))` + `NOT EXISTS(SELECT 1 FROM public.project_planning_withdrawals f WHERE f.tenant_id=action_receipts.tenant_id AND f.receipt_id=action_receipts.id)` 模板。
2. **职责已分层覆盖**：三个域各自已有不完整清单 / 夹带删除的真实 PG 负向用例；再配上 `test_withdrawal_keeps_wait_pg.py`（在按发现 #2 补齐 `project_planning_withdrawals` 独立分支覆盖后），即可端到端验证 NPI 部分撤回的早退路径与 `project_planning_withdrawals` 排斥机制。按仓库执行节奏，无需为同构 SQL 模板再叠 3 套高准备成本的镜像 PG 测试。
3. **唯一域间差异已核对安全**：`field_feedback` 支持品类级记录（`product_id IS NULL`），`s0_1026:70` 使用了 `product_id IS NOT DISTINCT FROM OLD.product_id`，而 NPI 部分撤回必属具体项目/产品（`run.product_id IS NOT NULL`），品类级反馈原本就不可能借由产品级 NPI 撤回回执通过外层匹配。
