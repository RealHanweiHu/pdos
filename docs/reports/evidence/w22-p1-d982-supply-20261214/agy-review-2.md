# D982 供应承诺撤回与 D995 第二轮独立复核报告（agy）

- **复核对象**：工作区 `w22-p1`（分支 `w22/p1-figures`，`HEAD 80ae093a`）第二轮未提交改动（`s0_1025`、`builds/configurations/service.py` 的 `_reader`、`supply_commitments/service.py`、`supply_commitments/revert.py`、`core/run_revert.py`、`test_supply_commitment_run_revert_pg.py`、`test_run_revert_coverage.py`、`test_universal_run_revert_pg.py`、`tasks/ai-native-integrated-todo.md`）及处理说明 [claude-response-1.md](claude-response-1.md)
- **复核方式**：只读源码、迁移 SQL 与调用链核对（未改其他文件、未提交、未写任何数据库）
- **结论**：**`approve with changes`**

> 总体评价：第一轮阻塞项（`s0_1025` 指针守卫绕过）已真正堵住；D995 改回单事务并新增 `_reader` 的修法消除了嵌套连接池互锁与跨快照问题，且全部配置写入与外部只读入口均无越权；不改/延后项（D996、D997、引用扫描性能）的理由成立且已在清单立项。余留 2 项非阻塞应修加固（`_reader` 补核对数据库 `AgentRun` 实表行、补 `_reader` 权限边界与二号 AI run 续改用例）与 1 项低优先级注释同步；处理后无需再开阻塞轮次即可合入。

---

## 逐项复核结论

### 1. 第 1 条阻断是否真正堵住：**已堵住**

- `server/migrations/versions/s0_1025_supply_commitment_run_undo.py:82-99` 已将 `require_supply_commitment_withdraw()` 对 `ai.run.revert` 回执 `r` 的查询同时绑定到：
  1. `jsonb_typeof(result->'supply_commitment_changes')='array'` 且 `result->'supply_commitment_changes' @> jsonb_build_array(jsonb_build_object('commitment_id', OLD.commitment_id::text, 'removed_revision', OLD.revision, 'status', 'withdrawn'))`；
  2. `NOT EXISTS(SELECT 1 FROM public.project_planning_withdrawals f WHERE f.tenant_id=action_receipts.tenant_id AND f.receipt_id=action_receipts.id)`。
- 对照 `s0_0928_npi_mixed_withdrawal.py:17-34`：NPI 部分撤回走 `m3_evidence_run_revert_atom()` 早返回分支的必要条件是同事务存在对应 `project_planning_withdrawals` 行。因此：
  - 存在 `project_planning_withdrawals` 行时，`require_supply_commitment_withdraw()` 无条件拒绝任何 `supply_commitment_currents` 删除（即便试图伪造 `supply_commitment_changes`）；
  - 不存在 `project_planning_withdrawals` 行时，`m3_evidence_run_revert_atom()` 必然完整执行 `revert_originals_consumed`、`supply_commitment_changes` 精确全量核对以及每条原版本指针已删检查。
- 同事务多笔 `ai.run.revert` 场景下，因按 `OLD.commitment_id::text` 与 `OLD.revision` 精确匹配回执，原 `LIMIT 1` 错配也一并消除。
- 第一轮 #5(a)（`supply_commitments/revert.py:71` 收紧为 `current.product_id != run.product_id`）已同步修正，与 SQL 侧一致。

### 2. D995 新修法（`_reader`）有无越权或遗漏：**无现有外部越权，有 1 处纵深防御遗漏**

- **无越权核对**：
  - 全部配置写入（`_checked_inputs` -> `engineering.bom.revise` / `engineering.configuration.create` / `npi.process.revise`）、`list_configurations`（`builds/configurations/service.py:805`）、`bom_import.inputs`（`builds/configurations/bom_import.py:805`）仍严格调用 `_human`。
  - 全部导入 `get_bom`/`get_engineering`/`get_process` 的其他领域写入口（`builds/service.py:138`、`builds/execution/service.py:136`、`builds/start/service.py`、`knowledge/service.py:114`、`field_feedback/storage.py:164-170`、`quality/capa/verification`、`change/execution`、`trials`、`baseline`）及导出入口（`exports/service.py:40-47`）均有各自的具名本人门禁或数据库触发器；HTTP `authenticated()`（`api.py:449`）永不设 `agent_run_id`；`project_work_reads.py:269` 以具名人类快照构造 `ctx`。
  - `supply_commitments/service.py:73-77` 已取消嵌套连接，在当前写事务内直接调用 `_bound`；行级可见性继续由 PostgreSQL RLS 按 `public.scope_requester()` 判定，`require_access` 同时校核 `actor` 与 `requester` 在目标品类的有效未过期 `Grant` 及 `require_context`。
- **纵深防御遗漏**：见 **发现 #1**（`_reader` 仅查 `ctx.agent_run_id is not None`，未按库里 `AgentRun` 行校验该运行真实存在、未取消且绑定到当前 `product_id`/`writer_id`/`requester_id`）。

### 3. 补的用例是否够：**核心撤回路径充分，但缺 `_reader` 权限边界与二号 AI run 续改**

- 已补 5 组高价值覆盖（`create+revise+close`、`2 条承诺清单漏 1 条回滚并可重试`、固定需求外物料 403、非发起人预览 403、个人关注 `supply_commitment_check` 撤回前后断言），将实库用例扩至 9 项，整体质量明显提升。
- 仍缺 2 组值得补齐的回归用例：见 **发现 #2**。

### 4. `claude-response-1.md` 不改或延后的理由是否成立：**整体成立，1 处附小保留**

- **D997（`s0_1001` `require_external_wait_withdraw()` 同类加固延后）**：**成立**。属历史已提交迁移，单独开新迁移并登记 D997 ⬜（清单已记）符合变更边界。
- **D996（5 个确定性计算虚设免资格项延后）**：**成立**。属历史存量，需逐项评估移出或打通，另立 D996 ⬜ 合理。
- **引用扫描 139 表性能延后**：**成立**。与 D935/D967 既有架构一致，宜在性能专项统一治理。
- **NPI 混合运行搭车删未做端到端用例**：**基本成立，附小保留**。搭建完整 NPI 自动动作 + 承诺混合 run 成本确实高，且 `require_supply_commitment_withdraw()` 的完整 SQL（含 `project_planning_withdrawals` 列引用）已在全部撤回成功与“清单漏一条”用例中由 PostgreSQL 实际解析执行；但“清单漏一条”命中的是 `supply_commitment_changes @>` 分支而非 `NOT EXISTS(project_planning_withdrawals)` 分支，建议在执行 D997 时一并为两条指针守卫补齐直接覆盖 `project_planning_withdrawals` 分支的最小实库负例。

### 5. 有无新问题

- 核对全量 `git diff`（含 `core/run_revert.py`、`test_run_revert_coverage.py`、`test_universal_run_revert_pg.py` 及 `tasks/ai-native-integrated-todo.md`）未发现新引入的阻断缺陷或回归错误；发现 1 处与 `_reader` 相关的纵深防御遗漏（**发现 #1**）和 1 处注释表述漂移（**发现 #3**）。

---

## 编号发现

### 1. `_reader()` 信任内存字段 `ctx.agent_run_id is not None`，未按数据库 `AgentRun` 行校验运行绑定与状态

- **位置**：`server/pdos_next/domain/builds/configurations/service.py:39-63`
- **严重度**：`should-fix`
- **具体失败场景**：当前经 `DomainCommands.execute()` 调用 `supply.commitment.record` 时，`core/service.py:1257` 已先经 `command_run(s, ctx, product.id)` 锁行并校验 `AgentRun`，因此**当前没有外部可利用入口**。但 `get_bom` / `get_engineering` / `get_process` 是被 10 余个模块共享调用的独立读取函数（含 `bom_diff.get_bom_review`、`builds.service._linked` 等），并非只能从 `core/service.py:execute()` 进入。若后续任意内部服务或工具用已结束/已取消/属于其他型号或伪造的 `agent_run_id` 构造 `Context`（满足 `actor=agent`、`requester=human` 且两者同品类有 `Grant`）直接调用三者之一，`_reader()` 不会发现该运行无效或跨型号，直接放行读取。这与“按库里事实判定服务器绑定运行”（AGENTS.md 不可协商项 2）及 `_reader` 自身注释（`a server-bound 小Pai run`）存在纵深防御缺口。
- **建议修法**：在 `_reader()` 中拿到 `product = require_access(s, ctx, product_id)` 后，直接按主键读取 `AgentRun` 并核对绑定与状态（在 `DomainCommands.execute()` 路径下该行已位于同一 Session 身份映射中，**零额外 SQL 开销**）：
  ```python
  from pdos_next.core.agent_records import AgentRun

  product = require_access(s, ctx, product_id)
  actor = s.get(Principal, ctx.actor_id)
  requester = s.get(Principal, ctx.requester_id)
  run = s.get(AgentRun, ctx.agent_run_id)
  if (
      ctx.run_id is not None
      or actor is None
      or actor.kind != "agent"
      or not actor.active
      or requester is None
      or requester.kind != "human"
      or not requester.active
      or run is None
      or run.tenant_id != ctx.tenant_id
      or run.category_id != product.category_id
      or run.product_id != product_id
      or run.writer_id != ctx.actor_id
      or run.requester_id != ctx.requester_id
      or run.reverted_at is not None
      or run.cancel_epoch != ctx.cancel_epoch
      or run.state not in {"queued", "running", "waiting_input"}
  ):
      raise DomainError("NAMED_DECISION_REQUIRED", "配置草稿由当前具名本人办理。", 403)
  ```

---

### 2. 缺少 `_reader` 权限边界（含私有配置跨用户隔离）与“二号 AI run 续改”回归用例

- **位置**：
  - `server/tests/agent/kernel/test_supply_commitment_run_revert_pg.py:306-509`
  - `server/tests/builds/test_configurations.py`（现有配置读取测试）
- **严重度**：`should-fix`
- **具体失败场景**：
  1. **D995 权限门禁回归缺口**：本次将 `builds/configurations/service.py` 三个核心只读入口从 `_human` 改为 `_reader`，但现有用例仅测了正例与“固定需求外 `material_id`”，没有直接测：
     - 带 S0 `ctx.run_id`、伪造/已取消 `agent_run_id` 的上下文调用 `get_bom`/`get_engineering`/`get_process` 仍返回 403 `NAMED_DECISION_REQUIRED`；
     - `list_configurations` 与配置写入（如 `engineering.bom.revise`）对绑定运行仍返回 403；
     - 其他用户（如 `setup.peer`）的私有 Build / 私有工程配置在当前发起人的小Pai 运行调用 `supply.commitment.record` 建档时仍返回 403 `FORBIDDEN_SCOPE`（直接证明 `_reader` + RLS 不扩大私有可见范围）。
  2. **二号 AI run 续改分支未覆盖**：`test_a_later_human_revision_blocks_undo` 测的是人工续改（`actor_id != run.writer_id`），尚未覆盖“同一发起人的第二个小Pai 运行（相同 `writer_id`/`requester_id`、不同 `receipt_id`/`agent_run_id`）续改第一个运行建的承诺”时第一个运行被 409 `UNDO_BLOCKED_BY_DEPENDENCY` 阻塞——这是 SQL 中 `NOT sv.receipt_id=ANY(own_receipts)` 与 `vr.agent_run_id=ar.id` 的精确判据分支。
- **建议修法**：
  - 在 `test_supply_commitment_run_revert_pg.py` 增补“二号 AI run 续改阻塞一号 run 撤回”用例（复用现有 `agent_run` 仅约 6 行代码），并在 `test_supply_commitment_run_revert_pg.py` 或 `test_configurations.py` 增补 `_reader` 边界负例（旧 `run_id` / 无效 `agent_run_id` / `list_configurations` 拒 AI / 跨用户私有 Build 拒建承诺）。
  - 另可在后续 D997 加固 `require_external_wait_withdraw()` 时，一并补 1 个直接覆盖 `project_planning_withdrawals` 拒绝分支的数据库守卫测试与混合运行回归。

---

### 3. 次要注释与文档表述漂移

- **位置**：
  - `server/pdos_next/domain/builds/configurations/bom_diff.py:128`
  - `server/pdos_next/domain/exports/views.py:575`
  - `server/tests/agent/kernel/test_supply_commitment_run_revert_pg.py:8-15`
- **严重度**：`nit`
- **具体失败场景**：`bom_diff.py:128`（`Both sides go through get_bom (named human and product grant)`）与 `exports/views.py:575`（`两侧 BOM 均经配置页同一读取 get_bom（含具名本人与型号授权核对）。`）仍把具名本人约束归功于 `get_bom` 本身（尽管两处真实入口分别由 HTTP `authenticated()` 与 `exports/service.py:_guard(ctx)` 保证仅限具名本人）；另 `test_supply_commitment_run_revert_pg.py:8-15` 顶部说明仅列出最初 5 组用例，未同步新增的 3 个用例。
- **建议修法**：顺手更新三处注释/说明，避免后续维护者误以为 `get_bom` 自身仍排斥绑定运行。
