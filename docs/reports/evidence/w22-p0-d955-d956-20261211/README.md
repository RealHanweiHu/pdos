# P277 · D955、D956 质量问题归并与 CAPA 根因

验证基线为集成 W22 的 `2a490462` 加协调者工作副本，迁移从 `s0_1001` 升至 `s0_1003`。测试使用此工作树独立、带标记的 PostgreSQL `pdos_test`，通过真实命令及合成业务记录办理。设计见 [P277](../../../design/2026-10-08-pdos-next-design-confirmation.md#p277)、[生命周期调查](../w22-p0-lifecycle-20261211/README.md)和 [agy 对 D955/D956 的意见](../w22-p0-decisions-20261211/agy-review.md)。

## 行为

| 项目 | 改动 |
| --- | --- |
| D955 | 在待分诊、已分诊和措施中，品质职责人员可在问题页面填写理由，以 T1 单步保存 `quality.issue.recheck`。服务端绑定当前问题版本、失败测量、原始来源和品质策略，保存具名历史、新版本、回执、审计与 `issue.recheck_recorded`。复核后可以继续分诊和记录遏制。 |
| B-H2 | 上游真实 `test.run.review` 能推进测试版本并保留原失败测量。页面提供复核，保存后水位前移，测量标识、来源和原判定保持固定。后续 CAPA 草稿使用自己的证据快照，问题视图从最近一次具名复核读取已核对的测试版本。实际来源撤回或当前人无法读取时，复核仍受证据守卫约束。 |
| B-18 | 归并来源以 `merged` 终态保存并显示“已合并”。保留旧单号、失败和指向主问题的关联。周报从新开、关闭和未关统计中剔除归并来源单，放行残余风险候选也过滤来源单。先前归并的记录按原 `merged_into` 识别，无需改写历史。 |
| D956 | 最后一项措施完成后，品质人员仍可在 `awaiting_verification` 以 T2 具名签发首次根因。签发只增加根因和相应历史。事实原锚接受该具名版本及紧邻的同 CAPA 完成版，独立复核回读各措施实际的完成回执和实施证据。跨实施人与复核人查验测试方法时，读取实际回执并保留跨人请求绑定证明。原代码在独立复核人的此项证明上误取 `table`，导致 HTTP 500。具名复核还会把正式变更的实施材料存入复核正文；服务端逐项核验其中引用的来源，并将它们纳入本次保存的来源集合。有效性决定和页面候选从具名复核的已存储正文读取结论（原先在外层文档取值，始终得到空值）。有效性决定继续校验根因、独立性、观察截止时间和具名复核。证据还须绑定本轮实际签发的根因，因此下一轮即使沿用 CAPA 编号，也不能沿用上一轮的观察或具名结论。 |

`quality.issue.recheck` 已登记为人工 T1 并导出载荷、OpenAPI 和命令使用说明。是否允许小Pai准备复核由产品另行决定，本批登记在 `HUMAN_ONLY`。原有 CAPA 根因、具名复核和有效性决定使用 T2，数据库未新增业务表写授权。

## PostgreSQL 回归证据

| 路径 | 原版 | 修复版 |
| --- | --- | --- |
| `tests/quality/execution/test_transactions.py::test_merge_then_recheck_restores_triage_and_containment` | 归并后主问题没有任何可办动作，缺少复核能力。 | 人工一次保存复核，经分诊进入遏制。来源为已合并，周报新开一个问题、关闭零个，未关集合和放行候选均只保留主问题。 |
| `tests/quality/followup_transactions/test_capa_fact_flow.py::test_actual_candidate_rule_and_observation_keep_complete_sources_current_and_receipt` | 全部措施完成后首次判定根因返回 HTTP 409 / `VALIDATION_FAILED`，原因 `INVALID_STATE`。 | 待验证状态签发根因成功，基于该版登记候选、发布规则并保存实际观察，具备相应来源、回执和当前指针。 |

上述两个旧版测试共 2 项失败，用时 119.85 秒。独立人复核至关闭的完整用例为 `tests/change/execution/test_partial_observation_review_chain.py::test_late_root_then_applicable_review_and_independent_close`，包含同一 ECN 经工程、制造分别批准的两项实际实施、另一位执行人的复测、完整观察窗、具名复核和有效性决定。

一次完整关闭运行中，实际复核人首轮材料与公共来源守卫通过；在第二轮材料核验期间，一次措施履行读取 971.8 秒无输出，按协调者指令记为环境挂起。系统电源日志显示主机于 08:00:32 因电量 1% 进入休眠，812 秒后接入电源唤醒。接电后的独立重跑通过，pytest 记录 1 passed（4777.97 秒）。

真实 PostgreSQL 联查当前指针、固定问题版本和具名事实，得到以下顺序。问题 v5 的两项措施全部完成，根因为空。v6 由品质人员签发根因，逐项保留 v5 的 CAPA 内容；观察 v1 与独立复核 v1 均锚定 v6，具名结论为 `applicable`。根因、观察、复核、最终处理按存储时间依次发生。公开 T2 有效性决定产生问题 v7，实际状态为 `closed`，有效性为 `effective`。另用实际办理人范围回读，同一份观察和具名复核都能用于其签署根因，更换根因后二者均返回 `FORBIDDEN_SCOPE`。

另有 `tests/quality/execution/test_transactions.py::test_fixed_failure_replay_across_title_key_and_later_event_keeps_one_created_receipt` 覆盖真实测试复审和原失败身份去重。

## 迁移与合同

`s0_1003_quality_recheck_late_root.py` 扩展质量问题版本的操作和状态约束。它更新 `assert_quality_change_receipt`、`require_quality_change_atom`、`require_quality_followup_atom` 和 `assert_capa_fact_origin`，分别约束回执事件、归并来源及复核记录、首次根因的合法前态、验证事实的固定原锚。实际执行升级、降级、再升级。四个函数的 `pg_get_functiondef` 在降级后与升级前逐字节相同，两处 CHECK 恢复旧值域，再升级后的 head 为 `s0_1003`。含新操作或新终态的数据不满足旧版 CHECK，带数据回退需先安排相容方案；迁移不会删除业务历史。

合同导出 148 项已实现命令载荷。目录校验覆盖 87 个规范操作、105 个事件和 70 个验收项。

在共享 Docker VM 上，完整正向具名复核的一次服务端材料读取耗时约 390 秒。先前定位缺失来源时，单次准备请求的慢查询日志记录了 41,052 次数据库查询。该数值来自单条合成功能用例，交互延迟仍需单独优化。

## 其他检查

- 核心 ORM / 迁移保护、真实 PG 存储函数漂移、分层导入、命令用法、制造准备单步保存和 CAPA 观察一起运行，13 项通过（223.95 秒）。制造事务同时检查历史读取与公共写入失败时回滚。
- 质量问题事务 11 项、CAPA 后续事务 18 项、CAPA 候选与事实事务 2 项、CAPA 有效性事务 3 项全部通过。
- 原内核测试改为断言在待验证状态只能首次签发根因，并保留已完成的措施。现有确认到期测试只推进实际确认期限比较所用的时间，使 24 小时确认期限和单独的 1 小时人员授权可以分别检验。两个测试文件共 53 项通过。
- 关键词文件内的单客户端页面延迟检查连续读取 12 次，p95 为 1.537 秒（阈值 1 秒），每次 31 条 SQL。切换队列时，旧调度器在中断后意外重启，与新 pytest 短暂并行，已终止多余进程。此结果不用于判定单进程性能。
- Web 的命令转发、质量问题操作、整改后续表单共 102 项通过；Web TypeScript 类型检查通过。
- 在 `server/` 对本批 37 个变更的 Python 文件执行 Ruff，全部通过。

## 关键词回归与交接

按改动的命令、函数、数据库函数、错误码及其直接消费者查找，实际收集 79 个文件中的 1,510 项后端测试。以测试项去重并计入单独完成的真实关闭用例，**1,504 项通过、1 项失败、2 项跳过、3 项环境挂起**。通过项包括周报未关及变化数、放行残余项、历史别名、实质确认、权限、回滚和小Pai候选边界。上文另列的核心检查及事务套件与关键词集合有交集。

- 失败项是上文的 `test_actual_page_warm_latency_and_sql_count`。该检查的 12 次顺序读取均正常返回，失败断言为 p95 ≤ 1 秒。
- `test_eval_v0_contracts_pg.py` 的两个参数化用例在测试代码中锁定 `53502/pdos_test`。本工作树使用自己的带标记隔离库，pytest 按原有守卫跳过。
- 三个既有集成用例在输出栈信息后又超过 15 分钟无输出，按指令停止并继续后续文件。分别为 `test_completed_approved_actions_create_new_actual_build_samples_request_and_run`、`test_current_default_owner_reads_completed_approved_formal_actions` 和 `test_partial_actual_observation_keeps_independent_named_review_unknown`。这三项留待稳定环境复核。D956 的完整正向关闭用例在此前环境挂起后已单独重跑通过，最终只计入通过项。

集成时请将 `s0_1003` 接入最终迁移顺序。小Pai能否准备复核仍是独立产品决定。
