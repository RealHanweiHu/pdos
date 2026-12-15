# 对 agy 第一轮复核（block）的处理说明

复核报告：[agy-review.md](agy-review.md)。逐条处理如下。

1. **（阻断）撤销指针的数据库守卫没有核对自己在不在本次撤回清单里，NPI 部分撤回时可以搭车删除。**
   - **已改**：`s0_1025` 的 `require_supply_commitment_withdraw()` 按 agy 的写法改了。现在只认同事务内这样一张 `ai.run.revert` 回执：它的 `supply_commitment_changes` 里列有这条承诺，`removed_revision` 也要对得上。另外，回执带 `project_planning_withdrawals`（NPI 部分撤回，它声明保留外部结果）时一律拒绝。错误信息改为 “...receipt that lists it”。
   - **验证**：新用例“清单漏一条”让领域层删掉两个指针，但回执只列一条。结果 422，两个指针都还在，重试后成功。库日志确认拒绝来自这个守卫。
   - **没改的部分**：外部等待的同名守卫（`s0_1001` 的 `require_external_wait_withdraw()`）有同类隐患，记为后续，见清单。
2. **D995 在写事务里另借一条连接读需求，有连接池互锁的风险，也违背需求加载的单事务约定。**
   - **已改**：按 agy 推荐的方式改了。`builds/configurations/service.py` 新增只读门禁 `_reader`，只用于 `get_bom`、`get_engineering`、`get_process`。它放行具名本人，或者服务器绑定的小Pai 运行（执行者是启用中的 agent，请求者是启用中的 human；带 S0 `run_id` 的旧运行不放行）。
   - 所有配置写入、`list_configurations` 和其他模块直接调用的 `_human` 都不变。行可见范围仍由 PostgreSQL 按请求者判定。
   - `supply_commitments._demand` 改回在当前写事务内读取，第二条连接去掉了。
3. **另有 5 个确定性计算的免资格项小Pai 实际调用不通**（`supply.kit.compute`、`cost.estimate.compute`、`build.readiness.compute`、`change.impact.compute`、`test.result.compute`，都卡在 `supply_execution._human`）。
   - 认同，但这次不扩大改动范围。要么移出 `private_drafts.RULES`，要么逐项打通，这需要逐项判断，另立 D996 记入清单。
4. **测试缺口。**
   - **已补**：
     - 同一次运行“建立、改期、关闭”整体撤回；
     - 同一次运行建两条承诺，加上清单漏一条时原子回滚并可重试；
     - 小Pai 承诺本轮固定需求以外的物料会被拒（403 `FORBIDDEN_SCOPE`）；
     - 非发起人预览撤回被拒（403）；
     - 个人关注撤回前有这条跟进提示，撤回后消失。
   - **没补**：NPI 混合运行加违规搭车删除没有做端到端用例，原因是 NPI 自动动作加上承诺的混合运行搭建成本高。这条路径已由第 1 条的守卫条件直接挡住：清单必须列出这条承诺，且不能是 NPI 部分撤回回执。“清单漏一条”用例实际触发了这个守卫。
5. **小问题。**
   - (a) **已改**：`revert.py` 的范围检查收紧为 `current.product_id != run.product_id`，与 SQL 一致。
   - (b) 引用扫描的成本与 D935/D967 相同，记入性能专项，不在这次改。
