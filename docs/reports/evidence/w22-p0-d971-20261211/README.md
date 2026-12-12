# D971 项目动态补全

P277、P278 新增的 20 项项目操作现在进入项目动态。目录使用业务记录、同一操作的回执和原始 Outbox 事件共同确定一条动态。列表、标题和办理人均受当前读者权限约束。[P277](../../../design/2026-10-08-pdos-next-design-confirmation.md#p277) · [P278](../../../design/2026-10-08-pdos-next-design-confirmation.md#p278)

## 业务记录与读者

| 项目动态中的操作 | 读取依据 |
| --- | --- |
| 撤回变更请求，变更单作废、退回重评、重新送审、缩小生效范围，重新发起变更验证 | 变更请求固定版本、该版本的标题和来源 |
| 移交项目负责人、关闭项目、开启售后持续工程 | 可读项目本身和各次命令回执的签署版本。项目版本前移后保留早先的移交。售后项目独立显示自己的开启记录 |
| 改派整改措施负责人、按无需措施关闭问题、重新核对质量问题 | 质量问题固定版本、该版本的标题和来源 |
| 撤回或退役发布记录 | 具名处置记录及其固定回执，摘要显示实际处置 |
| 为阶段成果指定证据、处理遗留条件、会签阶段风险 | 阶段治理事件和该次评审的阶段名称或条件名称，关闭与豁免分别显示 |
| 结束试制、接受实际配置偏差 | 试制执行决定和可读试制轮次名称，完成与取消分别显示 |
| 作废测试 | 测试运行固定版本 |
| 登记市场证书 | 证书固定版本的市场、认证方案、证书号和报告引用 |

三项品类治理操作 `professional.grant.record`、`professional.grant.revoke`、`category.policy_defaults.update` 没有项目主体，保留在项目目录之外。

D963 的代批涉及立项、计划基线和阶段决定。后两项原先也缺动态，现已补入。列表用回执上的操作人显示实际签署者，从相同业务记录的代办字段读取被代办人，与当前页的人名一起查询。任务代验收也使用同一规则。发布处置与证书动态可进入「评审与交付」。

## 改前与改后

- 在协调树 W22 集成基线（`2a490462` 加补丁，唯一迁移头 `s0_1020`）上先运行实际命令，再经 HTTP 读取项目动态。变更场景导入已有的历史卡点样本，六次处置和它们的回执由正常命令生成。三项测试均在“动态缺少已成功命令的回执”处失败，可复现全部六种变更操作、结束试制、登记证书、移交与关闭项目。改前日志在工作树 `.local/w22-d971/before.log`。
- 三个 D963 用例在改前也均失败。计划基线和阶段决定没有动态，立项动态只有“批准立项”，未显示被代办人。改前日志在 `.local/w22-d971/before-deputy.log`。
- 项目活动 PostgreSQL 用例核对原始回执、Outbox 事件、项目范围、版本与办理人。其余操作复用各领域实际命令场景，调用同一项目动态 HTTP 断言。私有变更、试制、证书和质量问题用同项目的其他读者验证隐藏；共享场景验证无权限账号收到 403。风险会签覆盖多项合签的一张回执。
- 另两个私有场景也通过了真实 HTTP 检查。项目原评审人能进入项目，却读不到私有的移交回执。共享项目中的私有制造准备基线撤回后，有权读者看到「撤回了制造准备基线」，其他项目成员看不到这条动态。
- 本次仅变更读取与展示，沿用现有命令载荷、授权和写入路径。专用 PostgreSQL 的 `head → base → head` 全部通过，最终唯一迁移头为 `s0_1020`。往返记录在 `.local/w22-d971/pdos-next-bootstrap-57775af0/migration-roundtrip.log`。

[项目动态回归](../../../../server/tests/projects/activity_pg/test_activity.py)与[代批场景](../../../../server/tests/projects/test_daily_roles_pg.py)的改前、改后对照如下。

| 实际命令用例 | 集成基线 | D971 |
| --- | --- | --- |
| `test_p0_change_recovery_keeps_each_private_receipt_in_its_project` | 六种变更操作的回执全部缺失 | 六种回执各匹配一条原始事件，同项目的其他读者看不到这些私有变更 |
| `test_p0_build_end_and_certificate_keep_private_subjects_hidden` | `build.end` 与 `certificate.record` 均缺失 | 两条动态分别取到试制名称和证书标识，同项目的其他读者看不到记录 |
| `test_p0_project_handover_survives_close_and_sustaining_has_its_own_history` | 没有关闭与先前的移交 | 同一项目保留两次实际操作，售后项目显示自己的开启事件 |
| `test_administrator_decides_stage_on_behalf`、`test_administrator_approves_plan_baseline_on_behalf` | 两种代签均没有动态 | 名字分别对应真实签署人和项目负责人 |
| `test_administrator_approves_g0_for_named_reviewer` | 立项动态有操作人但缺原评审人 | 代批摘要带原评审人的姓名 |

## 验证记录

- 服务端两轮回归合计覆盖 73 个文件，按 pytest 用例去重后为 762 项通过、2 项准备数据出错。第一轮 519 项通过、2 项出错。细化发布处置文案后，第二轮复测活动目录、项目动态和制造发布处置，另补跑代批相关关键词文件，279 项通过、相同 2 项出错。[测试输出摘录](verification.txt)
- 活动页面、DTO 与链接、BFF 和工作区预取的 5 个前端测试文件合计 55 项通过。Next.js 生成路由类型后，`tsc --noEmit --incremental false` 通过。两个变更的前端文件均通过 ESLint。
- 仅使用本工作树的隔离 `pdos_test`。真实库的 ORM/迁移一致性、测试库标记、存储函数漂移和两项分层导入检查均通过。
- 从 `server/` 对本次变更的 Python 文件运行 Ruff，通过。`tools/validate_contracts.py` 通过，设计覆盖统计为 87 个操作、116 个事件和 70 个验收标识。

## 剩余问题

制造发布事务的两个用例 `test_fixed_package_revision_recovery_unknown_decision_and_rollback`、`test_blocked_stage_needs_per_item_named_acceptance` 均未执行到测试主体。共享夹具 `native_case` 用 `build.create(type="pilot")` 准备试运行，现有规则返回 HTTP 409 和 `PILOT_BASELINE_REQUIRED`。在独立还原的 W22 集成基线（未应用 D971）上单独运行这两个用例，得到了相同的错误与堆栈。后续需更新共享夹具的试运行建档方式，再验证这两个发布事务场景。[夹具调用](../../../../server/tests/manufacturing/native_pilot_transactions/fixtures.py) · [基线复核输出](verification.txt)
