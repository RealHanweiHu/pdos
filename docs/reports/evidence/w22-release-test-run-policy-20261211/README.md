# 发布政策读取真实测试结果

D959/D960 的量产门禁用例发现，内置 `test_run_status` 对有真实运行记录的试验也返回 UNKNOWN。发布材料已固定运行快照、执行计划摘要和当前指针，但传给政策的对象一直标为非当前，求值器还少读了一层快照。[原始发现](../w22-p0-d959-d960-20261211/README.md)

修复沿用现有 `verification_current_runs`。读取器从与材料水位相同的查询中核对型号、运行 ID、不可变版本行 ID 和运行修订。政策消费经摘要校验的运行快照。该修复复用 D958 的实装配置、固定修订及具名沿用检查，数据库仍为 `s0_1009`。

## 政策表达式

- `{"op":"test_run_status","status":"results_pending"}` 判断运行的生命周期。当前运行处于指定状态时，检查为 `satisfied`；另一已知状态为 `blocked`。被取代、缺失或无法核对的版本为 `unknown`。
- `{"op":"test_run_result","result":"pass"}` 判断验证领域已经最终返回的测量结论。当前运行的真实结果为 pass 时满足，fail 时阻断。没有最终回传事实或结论尚不能判定时为 unknown。可指定 `result:"fail"` 核对失败事实。发布审批沿用原有具名签核。

## 验证

`server/tests/manufacturing/release_transactions/test_run_policy_pg.py` 在标记隔离的真实 PostgreSQL 上登记并导入受控发布政策，上传合成原始测量，执行验证领域的捕获、导入、计算和评审，再经发布包输入与写入接口读取政策结果。测量使用同一规则的区间内与区间外读数。两个用例均使用生产求值器。

| 真实数据情形 | `test_run_status = results_pending` | `test_run_result = pass` | 工程评估 |
| --- | --- | --- | --- |
| 试验正在执行，还没有最终测量结论 | blocked | unknown | BLOCKED |
| 最终测量合格，运行进入 results_pending | satisfied | satisfied | READY |
| 最终测量不合格，同样进入 results_pending | satisfied | blocked | BLOCKED |
| 指定已被评审修订取代的原运行版本 | unknown | unknown | UNKNOWN |
| 当前版本已评审，最终结果仍合格或不合格 | blocked | 对应 satisfied 或 blocked | BLOCKED |

原包在运行换版时由 current 变成 needs_recheck。重新绑定当前测试版本并装配新包后，仅前移制造配置修订也会让该包回到 needs_recheck，并返回明确的 `configuration_recheck`。这些状态均从已保存的发布包详情读取。

同一份测试在本次修复前的 D958 代码、同一标记隔离库和迁移头 `s0_1009` 上重跑，两例均在最终业务断言失败。合格、不合格、尚在执行和已评审的真实运行都得到 `(unknown, unknown, UNKNOWN)`，被取代的版本也为 UNKNOWN。

政策原文按 `PolicyMaterial` 序列化，经真实发布政策所有者导入。两个真实 PostgreSQL 用例与原有政策、材料、权限所有者回归共 **74 项通过**。

D960 的阶段用例位于另一份任务基线。[D960 用例补丁](d960-default-predicate.patch) 去掉替换求值器的代码，直接要求指定试验处于 planned 状态。补丁已在协调人集成树上通过 `git apply --check`。在本工作树使用 D960 自身的真实已处置失败试验、同一政策与发布包输入运行至发布包写入，内置求值器给出 BLOCKED，发布包保存成功。

另外 **10 项通过**，包括上述 D960 实际发布包、D958 三项配置与具名沿用保护、实际发布政策与独立签核事务、阶段结果投影、迁移与 ORM 一致性、数据库函数副本及两项导入边界。合计 **84 项通过**。变更 Python 文件的 Ruff 检查及合同验证通过。集成 D960 用例补丁时可在集成树上继续执行其完整阶段风险签核流程。
