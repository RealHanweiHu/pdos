# D968 · 变更单自批与已签决定的处置

依据 [P278 第 3、4、8 项](../../../design/2026-10-08-pdos-next-design-confirmation.md#p278) 与 [D953、D961a 交叉复核](../w22-p0-decisions-20261211/agy-crossreview.md)。基线是 `2a490462` 加协调树的 W22 集成快照，唯一 Alembic head 从 `s0_1014` 升至 `s0_1018`。

## 业务行为

- 提出人自批时，应用与数据库延迟约束共用同一判定。项目当前负责人和未离职成员都进入候选。服务器在项目行共享锁及候选人的专业授权锁内，按活动人员、有效品类写权、项目、专业、操作、用途和生效期，将当前职责与同专业资格配对。数据库从该变更单的固定计划记录读取用途，自批理由与每单一次的限制继续生效。[迁移](../../../../server/migrations/versions/s0_1018_change_signed_decisions.py) · [申请时的检查](../../../../server/pdos_next/domain/change/order_service.py)
- 本单一有实施记录就不能作废。按本单正式发布规格后，作废、退回重评、缩小范围均被拒绝，即使尚未登记实施。判定使用 D957 的不可变发布签核，绑定租户、型号、项目、请求和当前变更单。Python 预览与提交、数据库延迟约束都使用同一个状态转换函数。[处置入口](../../../../server/pdos_next/domain/change/lifecycle.py)
- 作废和缩小范围须由有权读取该单的项目负责人或本单已签批人核对理由、范围并具名签字。两项都使用核心 T2、独立 `approval_token` 及 T2 确认期限规则。小 Pai 技能和候选工具已移除这两项。未签批的提出人不能仅凭提出人身份办理。退回重评保留 T1，任一专业已批准后会提示另行作废重提。撤回请求、重发验证、到期重审维持 T1。[操作合同](../../../../contracts/auxiliary-operations.json) · [具名核对界面](../../../../web/src/features/builds/build-change-disposition.tsx)

## 改前与改后

独立的、带标记的 PostgreSQL `pdos_test` 使用同一套 HTTP 入口、应用角色与数据库函数。集成基线的 9 项回归断言均按预期失败。升级后，三个专项文件共 24 项全部通过，含下列同组断言。

| 缺陷场景 | 基线行为 | 升级后的结果 |
| --- | --- | --- |
| 项目负责人有对应职责和资格，没有成员行 | 应用仍返回可自批的专业 | 应用拒绝自批 |
| 已有另一名合格负责人，提交自批记录 | 实际延迟触发器放行 | 延迟触发器拒绝，SQLSTATE 为 23514 |
| 已登记实施，尚无生效回执 | 作废预览返回 200 | 返回 409 与 `IMPLEMENTATION_RECORDED` |
| 已有一个专业签批 | 退回重评预览返回 200 | 返回 409 与 `APPROVAL_ALREADY_RECORDED` |
| 本单已有正式规格发布签核 | 状态转换仍准许作废 | SQL 与 HTTP 均拒绝三项处置，返回 `DEFINITION_ALREADY_PUBLISHED`，其他变更单可正常办理 |
| 作废与缩小范围，两项分别验证 | 预览只给 T1 确认，未签批的提出人也可预览 | 无具名凭据不能提交，未签批的提出人返回 403。项目负责人和已签批人可通过两步提交，重复提交命中原回执 |

[资格与成员](../../../../server/tests/change/execution/test_self_approval_authority_pg.py) · [数据库原子约束](../../../../server/tests/change/execution/test_self_approval_guard_pg.py) · [处置、回执及版本回滚](../../../../server/tests/change/execution/test_lifecycle_recovery_pg.py)。专项用例导入合成历史单据，针对延迟约束的用例在连接临时表上调用数据库实际安装的触发函数。

## 迁移与权限验证

对实际安装定义的完整文本计算 SHA-256，比较 `s0_1014 → s0_1018 → s0_1014 → s0_1018`。降级与初始基线逐字一致，再升级与首次升级逐字一致。

| 数据库对象 | 基线及降级 SHA-256 前 16 位 | 两次升级 SHA-256 前 16 位 |
| --- | --- | --- |
| `require_change_order_atom()` | `f341f1a05840bf7f` | `4d6b4592eea60e10` |
| `change_lifecycle_transition(...)` | `37c5ff9e0c6feee3` | `c111490c55b813b3` |
| `require_change_lifecycle()` | `31aeee8f95588cf7` | `489f5432146a18dc` |
| `ck_confirmations_decision_deadline` | `247ae5ab79f23888` | `41cea8a29325d0e9` |

两个专业范围视图保留调用者 RLS。升级对 `pdos_next_app` 增加视图 SELECT，降级恢复两项原 ACL。实库逐项检查确认 `pdos_agent` 对涉及的 9 张表／视图均无 INSERT、UPDATE、DELETE、TRUNCATE 权限，也不能执行新增判定函数。另扫描 public 全部普通表、分区表与视图，具有上述任一写权限的对象数为 0。

## 验证范围

前端变更单组件测试 8 项通过，覆盖两项 T2 操作的预览、等待签名和原命令提交，并保留 T1 请求丢失回执后的同键重试。TypeScript、变更文件 ESLint、Ruff、导出和合同校验均通过。合同校验覆盖 87 个操作、113 种事件、70 个验收场景。[界面测试](../../../../web/src/features/builds/build-change-orders.test.mjs)

D957 全链从登记 CR、起草修订、工程及制造两次具名签批走到正式冻结。新断言在发布回执落库后、实施登记前经过实际 HTTP 预览三种处置，全部被拒。随后以同一已发布修订登记实施并重放成功。[真实发布链用例](../../../../server/tests/change/execution/test_definition_revision_order_pg.py)

关键词回归和指定检查共覆盖 36 个测试文件、557 个独立用例，按每个用例的最终结果计，555 项通过，2 项与集成基线相同。迁移与 ORM 校验、存储 SQL 漂移、分层导入均通过。首轮广域测试在 CPython 3.12 取消超时堆栈转储时卡住。重新运行 533 项时，用本地线程计时器保留每项 600 秒的全线程堆栈转储，全程只有一个 pytest 进程。该轮 529 项通过、4 项失败。修正两个仍按旧操作清单断言的测试后，3 个专项文件与角色清单的 28 项、指令直办策略的 7 项全部通过。[逐文件计数及迁移指纹](verification.txt)

另外两项用集成快照的原始 Python 代码重新执行，断言及差异完全相同。活动目录缺少 `quality.issue.from_feedback` 的显示名称。候选交付覆盖率检查有 26 个未覆盖的 T0/T1 操作，上限为 19。这两项留给协调者纳入集成回归。

集成时协调者需按最终迁移顺序重接 `down_revision`。本迁移从已安装的期限约束读取操作清单，保留相邻 P278 迁移加入的操作。本工作树的 `HUMAN_ONLY` 数量从 40 变为 42，合并其他角色边界调整后应按最终清单核对对应断言。
