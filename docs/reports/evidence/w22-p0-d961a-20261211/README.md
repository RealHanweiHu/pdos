# D961a · 变更撤回、作废与重新办理

[P277 第 6 项](../../../design/2026-10-08-pdos-next-design-confirmation.md#p277) 承接 [P0-B-13](../w22-p0-lifecycle-20261211/README.md#p0-b-13--major--confirmed--ecn-没有撤回作废复核失败影响未知过期生效范围缩小都会永久卡住)。基线为 2a490462 上叠加 W22 集成快照，Alembic head 为 `s0_1010`。本次迁移为 `s0_1011`。

| 既有情形 | 具名操作 | 新版结果 |
| --- | --- | --- |
| 草稿或分析中的请求 | `change.request.withdraw` | 进入终态 `withdrawn` |
| 尚无生效记录的变更单，包括已过期单 | `change.order.void` | 进入终态 `voided` |
| 已提交的影响评估仍有未知项 | `change.order.reassess` | 回到原请求的草稿，允许重新采集和计算影响 |
| 最近一次独立复核失败 | `change.verification.retry` | 回到可提交新复核的 `verifying`。关闭仍需独立具名的通过结论 |
| 部分对象已生效，剩余批次报废 | `change.order.rescope` | 从签过字的计划中单列移除哪些未采用对象，按保留范围计算生效及验证 |
| 计划、专业批准或原政策到期 | `change.order.renew` | 在同一请求上重新评估、准备新单并重新取得专业批准。历次生效记录由历史版本保留，后续撤回/作废仍受约束 |

页面可由有写权限、可见原资料的请求提出人或项目负责人填写理由并保存。小 Pai 只能预填 T1 确认卡。服务端锁定当前版本并绑定确认，数据库在事务提交前核对具名主体、理由、版本、状态差异、回执和事件。缩小范围保留原签字计划、实施与生效事实，禁止移除已登记的对象以及清空整个计划。

## PostgreSQL 证据

故障前后首次对照使用本工作目录创建的 `127.0.0.1:61653/pdos_test`，标记 `94ce030a-b843-4324-9fc4-dc159f53e627`。最终数据库守卫在另一空白隔离库 `127.0.0.1:63527/pdos_test` 上重建，标记 `7a2736c3-5ecd-49c2-aa95-79819f977d8f`。七项回归通过 HTTP 命令执行，在同一库核对当前指针、上一版快照、具名确认、回执、审计、outbox 和幂等重试。人员、材料和业务事实为合成测试数据。历史故障快照由 fixture 载入，命令使用正常应用角色。另有从原始 CAPA、政策、专业职责与适用性判断一路建立真实变更单的用例。

- 故障基线使用集成源码及 `s0_1010`。七个场景均因相应命令未注册而返回 403，包括对“已有生效事实”的请求。新版对此情形返回明确的 409 `EFFECTIVITY_RECORDED`。
- 独立环境执行了 head → base → head，并单独执行 `s0_1010 → s0_1011 → s0_1010 → s0_1011`。往返时库中尚无新版处置记录。旧版操作和状态 CHECK 无法表示已保存的新版历史，已有处置记录的库需保留这些记录并采用前向修订。以下三个被替换的函数在回退前后 `pg_get_functiondef` 的 SHA-256 逐字相同。

| PostgreSQL 函数 | 回退后的 SHA-256 |
| --- | --- |
| `assert_quality_change_receipt` | `3cfeac6a3bd34105c557cc7855be979bfc5d1a00f39c8519ef54a64ad8d64ef0` |
| `definition_change_order` | `2d73442dd09081c2d0c972b38adb2113e59da654b0c430e619180f6973e6ea40` |
| `definition_change_project` | `14d002441fcfd03e30f07d592015a8fd7770726bc489ccbb2a7c66a19b377290` |

## 验证范围

- [历史卡态与事务原子性](../../../../server/tests/change/execution/test_lifecycle_recovery_pg.py)覆盖缩小范围后拒绝移除已生效批次、到期后重新送审仍不能撤回已采用事实，以及收据丢失时重提交复用同一回执。
- [真实变更单的影响重评](../../../../server/tests/change/execution/test_order_preparation_chain.py)从已存在未知影响的受控变更单出发，退回草稿，在新的精确版本重新采集并计算影响，获得新的评估 ID。
- [小 Pai 工具资格](../../../../server/tests/agent/kernel/test_instructed_direct_p271.py)检查六项操作均为已注册的 T1 技能卡，普通对话及无人值守规则都要经过确认。真实库权限检查还确认 `pdos_agent` 对请求版本、当前指针和订单记录均无增删改权限，也不能直接执行状态转换函数。
- [页面组件回归](../../../../web/src/features/builds/build-change-orders.test.mjs)覆盖填写理由、单次保存和响应丢失后原键重试。变更页面及完成页面共 14 项通过，TypeScript 与新增组件 ESLint 通过。
- 专用 payload 已重新导出，合同校验覆盖 87 个规范操作、110 个规范事件和 70 个验收 ID。Ruff 检查全部本次修改的 Python 文件。

迁移、基线失败、最终 HTTP 及提交守卫的输出见[验收输出](verification.txt)。在已准备的原生变更单上单独检查政策到期。计算时移去计划期限与批准期限，达到原政策期限时返回草稿。同一时点去掉政策期限则返回 `RENEWAL_NOT_DUE`。[关键词匹配的测试文件](keyword-files.txt)共 50 个。

## 回归结果

最终候选的 8 项生命周期及原子性检查、4 项指定数据库及分层检查、原生影响重评、双专业批准后的两项实际配置实施、D957 冻结规格授权路径均通过。关键词与指定检查在同一 pytest 进程内完成，873 项通过、4 项失败、4 项准备阶段报错、1 项按原配置跳过、2 项负载测试依要求排除，耗时 1 小时 41 分 46 秒。

三项既有失败已用集成源码与 `s0_1010` 单独复现，分别是 D712 清单测试读取不存在的 `generic_candidates.RETIRED`、生命周期目录缺少集成基线已有的数据表，以及启动绑定用例仍期望 CAPA 事实所有者的 publisher 为空。完整 Field 采用、验证及关闭的单个回归用例超过 15 分钟，依协调人规则记为环境超时，测试进程已继续后续文件。

四个准备阶段错误均为 PostgreSQL `DiskFull`。最终标记库所在的 Docker 文件系统 `/dev/vda1` 容量为 59 GiB，可用 0 字节。涉及的用例为原生标题建议、现场变更批准及新 Run、现场反馈到影响评估，以及多 Run 质量链。随后最终标记库的容器以退出码 1 停止。这四项均在准备阶段中止，用例正文尚未执行。共享 VM 恢复容量后，由协调人在联合 PostgreSQL 检查点补跑。完整 Field 链保留为环境超时。其余已知失败在集成基线即可复现。

本工作目录中，以下命令使用标记校验后的最终隔离库。

```sh
.local/w22-p0c-ecn/alembic.sh current
.local/w22-p0c-ecn/pytest.sh -o faulthandler_timeout=600 tests/change/execution/test_lifecycle_recovery_pg.py
.local/w22-p0c-ecn/pytest.sh -o faulthandler_timeout=600 tests/change/execution/test_order_preparation_chain.py
```
