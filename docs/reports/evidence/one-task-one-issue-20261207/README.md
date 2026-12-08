# D857 问题合并（P258）验证证据，2026-12-07

- 隔离测试库：`.local/walkthrough-20261129`（`pdos_test`，标记 98c51f4f）。迁移 `s0_0977` 升级、降级、再升级往返通过；迁移把 28 条风险跟进记录逐条复制成关闭 / 重开事件，条数一致。
- 新增数据库用例：`server/tests/projects/cockpit_pg/test_one_issue_list_pg.py`，覆盖登记问题和风险、修改、关闭、重开、改派，立项点名的跟进人可以跟进而无关的人不行，驾驶舱、概览和“要我决定”的计数随之变化，以及绕过服务检查时数据库拒绝。结果：通过。
- 按关键词筛的回归：`d857-regression-files.txt` 列出 228 个文件，原始输出见 `d857-regression.log`。结果是 3,669 项通过、11 项失败、1 项报错。
  - 单独重跑后，有 4 项通过：`test_approved_configuration_continuation_chain`、`manufacturing_transactions/test_graph`、`test_answer_footprint_pg`、`test_export_views_pg`。它们失败是共享测试库并发造成的。
  - 剩下 8 项在干净 HEAD（`0d83efb2`）上同样失败，见 `d857-head-comparison.log`，与本次无关：
    - `test_build_execution` 3 项；
    - `test_evidence_revert_pg`（D854）；
    - `test_accounts_pg` 空闲超时；
    - `ops/test_tracing`；
    - `test_expired_recovery`；
    - `test_verification_execution`。
- 前端：全量 `.test.mjs` 共 2,136 项，失败 1 项：`run-candidates` 的 `work.task.start` 标签。它在 HEAD 上同样失败，原因是 D855 只改了服务端，前端没跟上。`tsc` 和 ESLint 均通过；`validate_contracts.py` 通过。
- 预览：先备份到 `.local/personal-preview/backups/before-s0_0977-20261207-010824.dump`，再把预览库升到 `s0_0977`。用临时 API（8911）和临时网页（3043）在合成项目“桌面空气净化器 A3（合成演练）”上做了以下操作：
  - 登记一条“风险 · 高”；
  - 关闭它，计数变为“未关闭 0 · 已关闭 2”；
  - 在“已关闭”里重新打开，计数变为“未关闭 1 · 已关闭 1”；
  - 概览的“风险与问题”列出这条风险，并显示“高 · 工程师（合成演练）”。
- 未验证：
  - 从列表进入质量问题（预览里没有质量问题数据）；
  - 共用预览 API（8901）没有重启，仍在运行 12-06 早上的代码。

# D858 第二步（2a–2e）提交前验证，2026-12-07

在“HEAD（`98d232b4`，D853 已提交）+ 只含本次改动”的导出目录上验证，不含共享工作区里其他会话的改动。

- 迁移：`s0_0979` 接在 `s0_0978` 之后；隔离测试库在 `s0_0979`，往返此前已通过。
- 后端：`tests/projects/work_pg`、`tests/projects/npi`、计划采用、门禁、预测刷新、动态、驾驶舱、我的工作、小Pai 任务上下文等共 434 项，428 项通过，6 项失败，原始输出见 `d858-step2-backend.log`。失败的都是 `test_eval_v0_history_state_pg` 的 CTX-05/06/07（模型调用次数断言），在 HEAD 上同样失败，与本次无关。
- 前端：全量 `.test.mjs` 共 2,155 项，2,154 项通过，见 `d858-step2-web-summary.log`；失败的 1 项是 `proposal-document` 规格字典用例，在 HEAD 上同样失败。`tsc` 和 ESLint 均通过，`ruff check` 通过。
- 契约：在导出目录重新导出，只有 `payloads.schema.json` 变化（多了 `schedule`）；`openapi.json` 与 HEAD 相同，`release-choices`、`price-import/inputs` 两条路由都在。`validate_contracts.py` 通过。
- 提交时补的修改：`work/forecast.py` 读工厂日历时不再吞异常（W20 D893）；计划采用弹窗的确认句去掉误带的引号；D857 用例一处超长行拆开。
- 未覆盖：逐级门禁下拒绝开工、签样节点没有端到端数据库用例；预览库还要升到 `s0_0979` 后在页面上看。

# D859（P264）验证证据，2026-12-08

- 第一部分（`6a5f08b7`）：按关键词选的 41 个文件逐个运行，见 `d859-part1-regression.log`。除 `test_standalone_import` 的 6 项外全部通过；这 6 项在干净 HEAD 上同样失败（`agent_session_bindings` 的外键找不到 `proposals` 表），与本次无关。
- 第三部分前半（预测刷新退役与迁移 `s0_0982`）：
  - **隔离库**：新建隔离库 `.local/d859-20261208`，不动多会话共用的测试库。`s0_0982` 升级、降级、再升级通过。
  - **降级恢复**：降级后两张表的定义（`pg_dump --schema-only`）、三个守卫函数，以及被改过的 `work_execution_times`、`assert_planning_withdrawal`，都与 s0_0981 时一致。唯一差别是 Postgres 重建 CHECK 约束后的写法不同，语义相同。
  - **逐文件回归**：选了 141 个文件，见 `d859-part3-regression.log`。
    - 技能包工具数的断言已随本次更新。
    - `test_command_proof`、`preparation_transactions`、`test_source_withdraw_pg` 各 1 项失败，在干净 HEAD 加同一个库上同样失败，与本次无关。
  - **导出目录**：在“HEAD + 本次改动”的导出目录上跑了撤回、动态、命令清单、自动化、范围、开模进度、生命周期目录、命令目录、任务排期等用例，其中第二部分漏改的 `test_project_scope` 相对时钟用例已改。
  - **前端**：全量 2,158 项，失败 1 项，即 `proposal-document`，在 HEAD 上同样失败。`tsc` 通过。
  - **契约**：重新导出后，`openapi.json` 只少了 `…/forecast` 一条路由，`release-choices`、`price-import/inputs` 仍在；`operations.json` 把 `work.forecast.refresh` 标为 `retired_p264`。
- 未做：看板预计完工、小Pai `work.plan.read` 改读任务日期（D881），要等 W20 的 D876–D880 提交。个人预览库仍在 `s0_0979`。
