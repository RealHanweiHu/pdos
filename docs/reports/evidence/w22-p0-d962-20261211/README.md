# D962 项目移交、关闭与型号持续工程

对应 [P277 第 6 项](../../../design/2026-10-08-pdos-next-design-confirmation.md#p277)、[P0-B-19 / B-20](../w22-p0-lifecycle-20261211/README.md) 与 [P0-A-06](../w22-p0-product-map-20261211/README.md)。本次处理其中的项目关闭和试制状态 CHECK。试制结束的业务命令由 D961b 交付。合成数据经本机独立 PostgreSQL 的正式 HTTP 命令执行。

## 业务路径

- 项目团队页通过 `project.owner.transfer` 具名移交。现负责人核对接手人和理由，签核后同一事务保存回执、版本和双方通知。私有项目沿用现有团队加入和上游资料分享流程，把团队受众绑定到新负责人。原成员仍能查阅项目。具名接手人可读取私有移交回执，其他同项目成员的回执读权限保持原范围。
- 最终评审逐项列出任务、问题与风险、质量问题、CAPA、ECN 和外部等待。`project.close` 重新读取版本与完整清单。数据库还核对当前实际在途对象。每项可转持续工程、有理由地取消，或交给有品类写权限的具名跟进人。正式关闭生成回执和一个 `project.closed` 事件，停止项目自动化调度与逾期升级。
- `project.sustaining.open` 建立的持续工程容器沿用原生 `projects` 外键，按型号唯一，无需 G0。原有工作保留项目、原件、版本和专业签核历史，按结项回执决定后续可否办理。型号售后页按当前状态汇集现场反馈、质量问题、CAPA、ECN 和移交工作。
- 已登记在该型号的现场投诉可由具备品质职责和资格的人员通过 `quality.issue.from_feedback` 直接建立原生质量问题，保留反馈固定版本与原文。后续能走质量分诊、CAPA 和工程变更。正式设计规则可挂型号并对实际配置做适用性核对。派生立项和计划可取用在当前受众内仍有效的共享型号经验。
- 关闭后的经验与已关问题的处置结果在评审页作为可选草稿提出。办理人选用后经已有 `knowledge.candidate.create` 保存为本品类的私有候选，来源绑定关闭回执及原文。公开提炼、专业资格和正式发布继续经过原有流程。

## 真实 PostgreSQL 证据

修改前使用整合基线 `s0_1010` 和本工作树自己的标记库。第一组 5 个失败覆盖缺少持续工程、移交、关闭以及知识版本和指针的项目非空约束。第二组 2 个失败覆盖正式型号规则和现场投诉转问题。补查私有移交时另有 4 个实库用例失败。私有项目的所有者更新被行级安全策略拒绝，品类项目虽能更新，原团队受众仍绑在旧负责人名下，亦缺少可在数据库核对的具名移交入口。

在同一标记库分别取出两个版本的原生 PostgreSQL 约束并直接求值，基线拒绝现场反馈质量操作与无项目型号设计规则，升级后二者均通过。用例见[移交和状态约束](../../../../server/tests/projects/test_lifecycle_d962_pg.py)、[关闭与具名处置](../../../../server/tests/projects/test_close_work_d962_pg.py)和[型号售后与规则](../../../../server/tests/projects/test_sustaining_quality_d962_pg.py)。

| 场景 | 真实验证内容 | 代表用例 |
| --- | --- | --- |
| 无 G0 售后及负责人移交 | 型号独立建立容器，检查实际所有者、双方通知与旧任务接手后的原生分派 | `test_named_project_owner_transfer` |
| 收尾与知识候选 | 漏项拒绝，三类处置具名留痕，取消事项不能继续办理，等待办结后从售后清单消失，草稿经品类知识命令保存 | `test_close_wait_task_all_dispositions_and_knowledge_flow` |
| 自动化 | 已启用项目周报的规则与授权显示暂停，下一次调度停止且运行数为零，重复关闭命令只产生一个事件 | `test_closed_project_cadence_stops_before_admission` |
| 质量与工程变更 | 从已定位反馈建立问题，以固定反馈为来源，失败测试列表为空。分诊后建立原生 CAPA 与工程变更 | `test_located_complaint_in_sustaining_without_test_run` |
| 私有交接 | 原团队受众随交接保留，团队外新接手人通过现有成员流程加入。接手人能查阅私有回执，非具名团队成员查不到，未签核的直接交接整笔回滚 | `test_named_project_owner_transfer`、`test_unsigned_transfer_rolls_back_team_and_owner` |
| 型号设计规则 | 正式发布允许空项目，同时保留实际专业职责、配置版本与资格证明 | `test_model_rule_publishes_without_project` |

## 迁移往返

`s0_1014` 的前置版本为 `s0_1010`。在新的已标记空测试库先记录原函数定义，执行升级、降级、再升级。对 13 个被修改的既有函数逐一比较 `md5(pg_get_functiondef(oid))`。降级完全还原旧定义，第二次升级重现第一次升级的定义。另验 `transfer_project_team_owner(uuid,uuid,integer,uuid)` 在旧版和降级后均不存在，在重新升级后存在。这个往返在写入新业务状态之前执行。旧模式不接受已结项目或无项目的正式规则。该具名回执只读策略也随降级撤销。

<details><summary>函数定义校验值</summary>

| PostgreSQL 函数 | 升级前与降级后 | 两次升级后 |
| --- | --- | --- |
| `assert_field_feedback(uuid,uuid)` | `2371fcbd17ae86a2329ac74e548cdf92` | `4b8030934bb2e5788001b27cb55169d7` |
| `assert_field_response(uuid,uuid)` | `ad410e79572cef6836f275a8225f056d` | `e3a4870434de5309e3a216ac37f40651` |
| `assert_knowledge_professional(uuid,uuid)` | `f983483a32610b9e28d3d2526910e15c` | `519f8767c49afbad02e8aad48e6c6170` |
| `assert_knowledge_rule(uuid,uuid)` | `9ac01834aa009d56f90973dc9c4154e2` | `5c72948c15a8c25d3126d63f6c34e58c` |
| `assert_quality_change_receipt(uuid,uuid,uuid,integer,text,text,uuid,text)` | `72fe8d43638af8ebd9c356b94839aa6f` | `88be1b9a80e2019d64f5844ffd519be1` |
| `assert_work_management_write(uuid,uuid,text)` | `751deca09e7ab02d3a027f61cb91acdc` | `3afdd895a62bccf77a4e36711a0fe422` |
| `assert_work_task(uuid,uuid)` | `0d057ade4c1f17c7e7b1e4dc62197237` | `2421ad9c9c0600a21a7e7fb33479c396` |
| `automation_service_start(uuid)` | `72d99d2af2d2c9db26721bcf884be7ac` | `1ed17b5eba45e94eda630c4ea0c111e1` |
| `m3_project_g0_insert_guard()` | `44254ab9f8819edd31a3acdef1909207` | `31ac0a95a79befd2030ebfe679f8bfa4` |
| `notification_emit(uuid,uuid,text,text,boolean,uuid,text,uuid,uuid,jsonb,integer)` | `223a13bff7d46961fecdd2790ea780ae` | `67ee5fae066302c4747328492185e44a` |
| `project_status_cadence(uuid,uuid)` | `40fc5c92c2508bf08aeeab38687a4e1e` | `c85558c4a58a891bb941510ff4c75955` |
| `require_quality_change_atom()` | `5d15b46fe3e53a1bcab1a3694a735019` | `48bee2cf92d98f8346f98a3b44c6700e` |
| `work_receipt_project_visible(uuid,uuid,uuid,text,uuid,integer,uuid,uuid)` | `d61f40ea342b14fbb0f6625e668b0f6e` | `ed3bf8590ff559eba3822f64dc108808` |

</details>

## 查询与界面验证

- 同一条 PostgreSQL 检查表达式对实际目录中的 CHECK 做了前后验证。基线的 Project 只接受 `active`，Build 只接受 `planned`。迁移后的 Project 接受 `active, closed`，Build 接受 `planned, started, completed, cancelled`。两者都拒绝未登记的状态。
- 最终迁移上的 18 个 D962 PostgreSQL 专用用例全部通过。覆盖全部六类在途对象、真实接手人和通知、普通项目移交和续办、漏项及无理由取消拒绝、允许无说明的移交、去重回执、调度停用、无 G0 / 无配置 / 无失败测试的售后调查、现场反馈关联原生 CAPA、品类草稿和 NPI 计划实际读取正式型号规则。
- 对“具名跟进无需附加理由”及“无配置的型号可调查退货”两项，还保留了同一 HTTP 测试对前一轮真实数据库守卫的 2 个失败，最终迁移后两项均通过。
- 私有项目受众补测前已集中运行 160 项，全部通过。其中包括当时的 15 个专用用例、迁移与 ORM 一致性、存储函数漂移、2 个层间依赖检查、命令分级、知识约束和质量 / 变更材料复核。最后在宿主磁盘承载的全新标记库上，对全部 18 个专用用例及上述 4 个公共检查一起复跑，22 个全部通过（186.53 秒）。该组合包含纯领域回归，专用数据库用例全部使用真实 PostgreSQL。所有 pytest 运行均设置 `-o faulthandler_timeout=600`。
- 按命令名、数据库守卫、知识与质量来源、工作分派和自动化调用点检索相邻用例。52 个文件合计 923 个用例，分批按 pytest 用例名去重后 922 个通过。覆盖开放项目的团队、派工、G0 受众、NPI、质量事务与撤权、ECN 准备和试制。最后一组 27 项在 493.66 秒内全部通过，其中包括原生 ECN 准备链。
- 唯一未验证项是既有的 `test_native_field_to_named_approvals_actual_outputs_and_new_run`。按单进程运行，600 秒时记录调用栈，15 分钟仍无业务进展，按调度规则记作环境挂起。D962 自己的无项目和已关闭项目投诉转质量问题、CAPA 与 ECN 两条实库用例均通过。
- 前端的 7 个相邻测试文件共 84 通过（组件与路由 47、知识命令 20、现场反馈命令 17）。TypeScript、受影响文件的 ESLint 和服务端 Ruff 均通过。契约已重新导出，共 157 个已实现载荷。设计覆盖校验通过 87 个标准操作、113 个事件和 70 个验收场景。
- 在最终迁移上核对项目、团队、受众、回执、任务、等待、质量、变更、反馈及知识等 16 张相关表的实际角色权限，`pdos_agent` 对 INSERT、UPDATE、DELETE 的直接授权均为零。

最终独立库由本工作树的环境工具建立，类型为 PostgreSQL 16，数据库名为 `pdos_test`。Docker 虚拟机磁盘在一轮初始化期间报空间不足，最终的 PGDATA 改挂工作树本地磁盘。每次连接前仍校验容器标记、数据库标记和回环地址。

集成时将本分支的前置版本从 `s0_1010` 重链到 C 组的实际前一版本，并核对 `builds_check1`、`ck_confirmations_decision_deadline`。若前序分组扩展了试制状态或 T2 命令，此处的升级及降级枚举须沿用整合后的前序定义。
