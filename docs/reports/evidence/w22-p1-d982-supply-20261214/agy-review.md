# D982 供应承诺撤回与 D995 独立复核报告（agy）

- **复核对象**：工作区 `w22-p1`（分支 `w22/p1-figures`，`HEAD 80ae093a`）未提交改动（D982 第 2 部分 `supply.commitment.record` 整次撤回 + D995 `_demand` 修复）
- **复核方式**：只读代码与迁移 SQL 全链重构核对（未改动工作区代码、未触碰数据库）
- **结论**：**`block`**

> 总体评价：D982 的核心撤回模型（删 `supply_commitment_currents` 指针、保留 `supply_commitment_versions` 与回执历史、遵循 D935/D967 语义）及 SQL 替换锚点/降级对称性整体扎实；但新迁移 `s0_1025` 的延迟约束触发器 `require_supply_commitment_withdraw()` 存在一处可直接绕过 `retained_items` 与 `revert_originals_consumed` 的数据库守卫漏洞（阻塞项 #1，迁移冻结前必须堵上），同时 D995 的跨连接嵌套 `tenant_session(s.get_bind(), ...)` 方案存在连接池自锁与单事务契约违背风险（#2），另有 5 个派生计算虚设免资格项（#3）与若干关键测试缺口（#4）。修复 #1（强烈建议同步处理 #2 与 #4）后即可合入。

---

## 编号发现

### 1. `require_supply_commitment_withdraw()` 未绑定 `supply_commitment_changes` 清单且未排除 NPI 部分撤回，允许同事务搭车 `DELETE` 绕过保留清单与下游依赖检查

- **位置**：`server/migrations/versions/s0_1025_supply_commitment_run_undo.py:80-128`（与 `m3_evidence_run_revert_atom()` 中 `s0_0928` 的 `project_planning_withdrawals` 早返回分支交互，`server/migrations/versions/s0_0928_npi_mixed_withdrawal.py:17-34`）
- **严重度**：`blocker`
- **具体失败场景**：
  1. **NPI 混合运行搭车删除绕过**：同一 `AgentRun` 同时执行了 `work.task.create`（NPI 自动动作）与 `supply.commitment.record`（新建承诺 `C`），此后另有记录（如通知、变更请求、其他承诺或任务）引用了 `C`。发起人执行 `ai.run.revert` 时，`core/run_revert.py:111-120` 走 NPI 部分撤回路径：生成 `project_planning_withdrawals` 行，并在 `ai.run.revert` 回执 `r.result->'retained_items'` 中显式声明 `C` 被保留、且 `r.result` 不含 `supply_commitment_changes`。`m3_evidence_run_revert_atom()` 在匹配 `project_planning_withdrawals` 后直接 `RETURN NULL`（不再调用 `revert_originals_consumed`，也不检查 `supply_commitment_changes`）。此时如果存在缺陷或被劫持的 `pdos_next_app` 会话在同一事务内额外执行 `DELETE FROM supply_commitment_currents WHERE commitment_id = C`：
     - `protect_supply_commitment_current()` 放行（当前具名本人且有品类写权限）；
     - `require_supply_commitment_withdraw()` 查到本事务的 `ai.run.revert` 回执 `r`、已消费的 `confirmations`、已标记 `revert_receipt_id = r.id` 的 `ar`，且 `C` 的全部版本由 `ar` 从 revision 1 `create` 写出，**全部条件通过**；
     - 事务成功提交：`C` 的 `Current` 指针被静默删除，而审计回执 `retained_items` 却声称 `C` 已被保留，且下游引用检查 `revert_originals_consumed` 从未运行。
  2. **同事务多笔 `ai.run.revert` / `SAVEPOINT` 边界**：`s0_1025:85-86` 使用 `xmin::text::bigint=txid_current()%4294967296 ORDER BY created_at DESC LIMIT 1`。若同一事务内撤回两个运行，`LIMIT 1` 只取最新一条回执导致先撤回的承诺误判失败；此外若调用方在 `SAVEPOINT`（`session.begin_nested()`）内写入 `action_receipts`，PostgreSQL 中该行 `xmin` 为子事务 XID，而 `txid_current()` 始终返回顶层事务 XID，会触发误拒。
- **建议修法**：
  在 `require_supply_commitment_withdraw()` 查询 `r` 时，直接把回执结果清单与非 NPI 部分撤回条件绑定进 `WHERE`（同时保留 `xmin::text::bigint=txid_current()%4294967296` 防止跨事务重放历史 `ai.run.revert` 回执）：
  ```sql
  SELECT * INTO r FROM public.action_receipts ar_r
   WHERE ar_r.tenant_id=OLD.tenant_id AND ar_r.category_id=OLD.category_id AND ar_r.product_id=OLD.product_id
    AND ar_r.operation='ai.run.revert' AND ar_r.subject_type='agent_run'
    AND ar_r.actor_id=public.scope_requester() AND ar_r.requester_id=public.scope_requester()
    AND ar_r.run_id IS NULL AND ar_r.agent_run_id IS NULL
    AND ar_r.xmin::text::bigint=txid_current()%4294967296
    AND jsonb_typeof(ar_r.result->'supply_commitment_changes')='array'
    AND ar_r.result->'supply_commitment_changes' @> jsonb_build_array(
      jsonb_build_object('commitment_id',OLD.commitment_id,'removed_revision',OLD.revision,'status','withdrawn')
    )
    AND NOT EXISTS(SELECT 1 FROM public.project_planning_withdrawals f
      WHERE f.tenant_id=OLD.tenant_id AND f.receipt_id=ar_r.id)
   ORDER BY ar_r.created_at DESC LIMIT 1;
  ```
  这样可以同时堵住 NPI 搭车删除、保证每条被删指针都精确出现在清单中（含 `removed_revision`），并消除同事务多笔撤回时的 `LIMIT 1` 错配。（注：历史迁移 `s0_1001` 的 `require_external_wait_withdraw()` 也有同类隐患，建议另建后续任务一并加固。）

---

### 2. D995 在写事务内用 `tenant_session(s.get_bind(), ..., read_snapshot=True)` 嵌套借出第二条连接，存在连接池自锁、`Connection` 绑定崩溃与单事务契约违背

- **位置**：`server/pdos_next/domain/manufacturing/supply_commitments/service.py:73-95`（以及根因位置 `server/pdos_next/domain/builds/configurations/service.py:30-36, 224, 238, 275`）
- **严重度**：`should-fix`
- **具体失败场景**：
  1. **并发连接池自锁（pool starvation deadlock）**：`validate()` 运行在外层写 `tenant_session` 中，已持有 1 条池连接及 `Product` 行锁（`core/service.py:1219`）。`_demand()` 调用 `tenant_session(s.get_bind(), ..., read_snapshot=True)` 在外层连接未归还前再从同一连接池（`pool_size=12, max_overflow=18, pool_timeout=5s`）借第 2 条连接。当并发写请求打满 30 条连接时，每条连接都在等第 2 条连接，触发全池互锁并在 5 秒后批量返回 503。
  2. **`Connection` 绑定 `Session` 直接报错**：若任何调用方或测试使用 `Session(connection)` 而非 `Session(engine)`，`s.get_bind()` 返回的是 `Connection` 而非 `Engine`，`tenant_session` 对已开启事务的连接执行 `isolation_level="REPEATABLE READ"` 与 `SET TRANSACTION READ ONLY` 会直接抛数据库/SQLAlchemy 异常。
  3. **违背 `builds/demand.py` 单事务契约**：`builds/demand.py:1, 126, 137-138` 明确要求固定需求读取参加调用者同一共同事务；独立 `REPEATABLE READ` 快照既看不到同事务未提交变更，也把 `_linked()` 写入 `request_proof(session)` 的读证明丢弃在临时只读会话里。
  4. **入口条件过宽（纵深防御）**：`service.py:76` 只要 `ctx.actor_id != ctx.requester_id` 即使 `ctx.agent_run_id is None and ctx.run_id is None` 也会切到 `requester_id` 读取。`validate()` 因前文有 `human(s, ctx)` 兜底暂不受影响，但 `_demand()` 同时被 `build_view()`（`service.py:425`）调用，后者没有 `human(s, ctx)` 门禁。
- **建议修法**：
  核对全部下游代码与 RLS 策略后可见：`builds`、`build_readiness`、`engineering_configurations`、`bom_revisions`、`bom_lines`、`parts`、`process_revisions` 的 PostgreSQL RLS 策略全部以 `public.scope_requester()` 判定可见性，`builds._build`、`builds._linked`、`definition_view`、`require_original`、`source_for` 也都不拒绝绑定运行；整条 `load_bound_demand` 链上**唯一**拒绝小Pai 的门禁是 `builds/configurations/service.py:30-36`，因为读函数 `get_bom`/`get_engineering`/`get_process` 复用了写门禁 `_human(s, ctx, product_id)`（`write=False`）。
  - **推荐修法（更优且无副作用）**：在 `builds/configurations/service.py` 中保持 `_human(..., write=True)` 仅限具名本人（全部配置写入仍 100% 具名本人），而将内部只读读取 `get_bom`/`get_engineering`/`get_process` 改为独立的只读门禁（校验 `require_access(s, ctx, product_id)`，允许具名本人 **或** 持有 `ctx.agent_run_id is not None` 且 `actor` 为启用 `agent`、`requester` 为启用 `human` 的服务器绑定运行；如需保持 `list_configurations` 仅限本人，可仅在 `list_configurations` 继续调用 `_human`）。随后 `supply_commitments/service.py:_demand()` 只需在当前写事务 `s` 内直接调用 `_rule(lambda: _bound(s, ctx, product_id, build, at))`，彻底消除嵌套连接、池自锁与跨快照窗口。
  - **备选最小修法**（若因外部约束暂不改 `configurations/service.py`）：至少将 `_demand` 分支收窄为 `ctx.agent_run_id is not None and ctx.requester_id is not None`，且使用 `bind.engine if hasattr(bind, "engine") else bind` 避免 `Connection` 崩溃，并在注释中记录嵌套连接池限制。

---

### 3. `private_drafts.RULES` 中全部 5 个 `DERIVED_COMPUTE_OPERATIONS` 均是不可执行的“虚设免资格项”（与 D995/D935 同类问题）

- **位置**：
  - `server/pdos_next/agent/domain_bindings/private_drafts.py:86-94, 113-117`
  - `server/tests/agent/kernel/test_run_revert_coverage.py:42-52`
  - 5 个领域入口均无条件调用 `supply_execution.service._human(s, ctx, product_id, write=True)`（`server/pdos_next/domain/manufacturing/supply_execution/service.py:73-79`）：
    1. `supply.kit.compute`：`supply_execution/service.py:508`
    2. `cost.estimate.compute`：`cost_execution/service.py:402`
    3. `build.readiness.compute`：`builds/start/service.py:692`
    4. `change.impact.compute`：`change/execution/service.py:490`（`68-71` 转发至 `supply_execution._human`）
    5. `test.result.compute`：`verification/results/service.py:606` -> `_base` -> `163`（`launch._human` -> `supply_execution._human`）
- **严重度**：`should-fix`
- **具体失败场景**：这 5 项均在 `private_drafts.RULES` 登记为免资格 T0，且在技能包 `build_execution.md`、`change_control.md`、`test_verification.md` 中明确指示小Pai 调用；但 `DomainCommands.context` 始终以 `actor_id = scope.writer_id`（`kind='agent'`）执行，每次调用都会在 `_human` 直接返回 403 `NAMED_DECISION_REQUIRED`（“供给来源与计算由当前具名本人办理”），与修复前的 `supply.commitment.record` create 一样属于小Pai 实际上永远调用不通的虚设免资格项。
- **建议修法**：按 D935 先例二选一（不要让不可执行项静默留在 `private_drafts.RULES` 中）：
  - 若当前阶段这 5 项仍限定具名本人办理：将其移出 `private_drafts.RULES` 并列入 `test_run_revert_coverage.py` 的 `HUMAN_ONLY_NOT_EXEMPT`（同时核对技能包文案避免引导小Pai 调用必败工具）；
  - 若希望小Pai 真正可执行确定性计算：单独开任务逐项打通 Python `_human` 门禁与对应表的数据库触发器，并补齐真实 PostgreSQL `DomainCommands.execute` 端到端测试。

---

### 4. `test_supply_commitment_run_revert_pg.py` 缺少混合运行、多承诺清单、D995 越权负例及个人关注读者覆盖

- **位置**：`server/tests/agent/kernel/test_supply_commitment_run_revert_pg.py:298-415`
- **严重度**：`should-fix`
- **具体失败场景**：当前仅 6 个用例，对比先例 `test_external_wait_run_revert_pg.py`（10 个用例）与本次变动范围，以下高风险路径完全没有自动化回归保护：
  1. **混合运行**：未测 `supply.commitment.record` + `evidence.claim.record`（或 `work.external_wait.record`）同 run 共同撤回；未测 `supply.commitment.record` + `work.task.create`（NPI 部分撤回保留承诺、且同事务非法删承诺指针被数据库拒绝——直接覆盖 #1）。
  2. **单 run 建两条承诺 + 清单不匹配回滚**：未测同一 run 新建 2 条承诺（验证 `ORDER BY commitment_id` 多行聚合与排序加锁），也未测 `supply_commitment_changes` 漏项时 `m3_evidence_run_revert_atom` 原子回滚两条删除（对照 `test_incomplete_wait_manifest_rolls_back_both_waits_and_allows_retry`）。
  3. **多动作链与二号 AI run 续改**：未测同一 run 内 `create + revise + close` 撤回；未测“另一个 AI run（相同 `writer_id`/`requester_id`、不同 `receipt_id`）续改第一 run 建的承诺”时第一 run 被正确阻塞。
  4. **D995 权限与范围负例**：未测发起人无权访问目标 Build / EngineeringConfiguration / 私有原件时，或 `material_id` 不在本轮固定需求中时，`DomainCommands.execute` 仍严格返回 403 `FORBIDDEN_SCOPE` / `SOURCE_UNAVAILABLE`。
  5. **读者与权限完整性**：`revert.py:6` 声称全部 5 类读者（含 `personal attention`）均不再显示已撤回承诺，但用例 1 未断言 `attention_supply_commitment.queries`；同时未测同品类其他用户（非 `requester_id`）尝试 `revert-preview` 被拒绝。
- **建议修法**：在 `test_supply_commitment_run_revert_pg.py` 中补齐上述 5 组用例（尤其是 #1 的 NPI 搭车删负例、单 run 多承诺 + 清单不匹配回滚、混合 run、以及 D995 负例与 `attention_supply_commitment` 断言）。

---

### 5. 次要一致性与扩展性提示

- **位置**：
  - (a) `server/pdos_next/domain/manufacturing/supply_commitments/revert.py:71-74`
  - (b) `server/migrations/versions/s0_1025_supply_commitment_run_undo.py:170-182`
- **严重度**：`nit`
- **具体场景与建议**：
  - (a) Python `prepare()` 写的是 `run.product_id is not None and current.product_id != run.product_id`，而 SQL 侧（`s0_1025:100, 146, 154, 159, 165, 237`）均要求 `ar.product_id = sv.product_id`（即 `ar.product_id` 不可为 NULL）。虽因 `supply.commitment.record` 为产品级命令、实际运行 `run.product_id` 不会为 NULL，仍建议将 Python 条件收紧为 `current.product_id != run.product_id`，使异常路径与 SQL 保持一致（返回 403 `FORBIDDEN_SCOPE` 而非落到 SQL 409）。
  - (b) `revert_originals_consumed` 对 `commitment_ids` 复用 `wait_tables` + `revert_nested_uuids()` 全表扫描（合计 139 张表），且一次完整 `preview -> confirm` 流程会执行 3 次（`revert-preview` 1 次 + `execute` 预检 1 次 + 提交时 `m3_evidence_run_revert_atom` 1 次）。试点规模下与 D935/D967 一致可接受，但随着品类内 `action_receipts`/`audit_entries`/`notifications`/`work_task_versions` 行数增长，建议在后续性能专项中对照 v1.1 §08.11（交互命令 p95 秒级）建立索引或窄表引用登记替代全库 JSONB 扫描。

---

## 按 6 项复核维度逐项确认

1. **应拒反放行 / 伪造或重放 `DELETE`**：
   - 正常业务路径下：已有历史承诺（仅 revise/close/reopen）、后续人工版本、跨 run 修改、以及 `tables` + `wait_tables` 中任意列或嵌套 JSONB UUID 引用（含变更请求/图捕获/通知/任务/外部等待/其他承诺等）均能可靠拦截；删除后无法通过重插 `revision=1` 复活（受 `UNIQUE(tenant_id, product_id, commitment_id, revision)` 与 `require_supply_commitment_current()` 的 `vx IS DISTINCT FROM cx` 双重阻断）。
   - **发现 1 处阻塞级数据库守卫漏洞**：见 **发现 #1**（NPI 部分撤回事务中搭车 `DELETE` 可通过 `require_supply_commitment_withdraw()`）。
2. **合法撤回误拒**：
   - 核对过 `create + revise + close` 同 run、同 run 建多条承诺、同 run 混合 `evidence.artifact.register` + `supply.commitment.record`（承诺引用同 run 新登记原件）、混合 `claim` / `external_wait` / `category_knowledge` 均不会误拒；全库检查 `supply.commitment_recorded` 与 `notifications.emit` 确认不存在为承诺回执自动发通知的隐式副作用，**本维度未发现误拒缺陷**。
   - 顺带核对 `activity_catalog.py:434` 读取 `SupplyCommitmentVersion`，与 `ExternalWaitVersion` 一致属于项目历史活动流而非当前状态视图，符合预期。
3. **SQL 正确性与降级对称性**：
   - 已在内存中按 `s0_0753`/`s0_0754` -> `s0_0928` -> `s0_0986` -> `s0_1001` -> `s0_1017` -> `s0_1022` -> `s0_1025` 全链模拟全部字符串替换并反向回滚：`PROTECT_CHANGES`、`ORIGINALS_CHANGES`、`PREFLIGHT_CHANGES`、`ATOM_CHANGES` 全部锚点计数均为 1，括号配平，升级/降级完全字节对称，Alembic 仅单一 head `s0_1025`（`down_revision = s0_1024`）。
   - `NULL` 处理：`wait_ids`/`commitment_ids` 初始化为空数组，无 NULL 传播；`ar.product_id IS NULL` 在 SQL 各分支均 fail-closed；延迟约束触发器（`supply_commitment_current_withdraw_atom` 与 `m3_evidence_run_revert_atom`）均为只读校验，相对顺序无关；`downgrade()` 先 `LOCK TABLE ... IN SHARE MODE` 再检查是否存在无 `Current` 的孤儿版本，安全拒绝破坏已撤回历史。
   - 扫描成本与 `xmin`/`txid_current()` 注意事项见 **发现 #1** 与 **发现 #5(b)**。
4. **D995 安全性、一致性、更优替代方案与同类虚设项**：
   - **是否扩大读写权限**：未扩大。`reader` 以发起人自身身份在 `READ ONLY REPEATABLE READ` 快照下读取需求，受发起人自身 RLS/原件权限约束，且 `validate()` 仅提取 `material_id` 集合校验承诺物料合法性；写入仍走 AI 运行 T0 路径并受 `require_supply_commitment()` 数据库触发器强制绑定 `agent_run_id`、`time_basis='source_claim'` 与原文行引用。
   - **一致性与工程问题 / 更优方案**：存在嵌套池连接自锁、`Connection` 绑定崩溃与违背单事务契约问题，**改为放开 `builds/configurations/service.py` 内部只读门禁给绑定运行（保持写门禁 100% 具名本人）明显更优**，详见 **发现 #2**。
   - **同类虚设免资格项**：全部 5 个 `DERIVED_COMPUTE_OPERATIONS` 均卡在 `supply_execution._human`，详见 **发现 #3**。
5. **与 AGENTS.md 不可协商项 1、DC-11 / P165 / P241 及 D935/D967 先例的一致性**：
   - `supply.commitment.record` 本就是 P241 批准的可撤回 T0 项，DB 触发器早已具备 AI 写入分支；补齐 D982 真实对象态撤回并移出 `KNOWN_GAPS`（保持 `UNIVERSAL_REVERT_OPERATIONS` 为空）完全符合不可协商项 1 与 P276/D934/D935/D967；AI 仍无任何 T2 权限、无配置写入权限。
   - 唯一不一致之处是 `private_drafts.RULES` 仍残留 5 个实际不可执行的 `DERIVED_COMPUTE_OPERATIONS`（见 **发现 #3**）。
6. **测试缺口**：
   - 详见 **发现 #4**。
