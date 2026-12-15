# 对 agy 第二轮复核（approve with changes）的处理说明

复核报告：[agy-review-2.md](agy-review-2.md)。

1. **`_reader` 只看内存里的 `agent_run_id`，没有核对库里的运行行。**
   - **已改**：`_reader` 在 `require_access` 之后调用 `core.service.check_run`，也就是命令执行时用的同一个 `command_run`。它锁定并核对库里的 `AgentRun`：租户、品类、型号、执行者、请求者、取消代次、调用 ID、运行仍在进行、预算未超。之后再核对执行者是启用中的 agent，请求者是启用中的 human。
   - 没有照抄报告里的字段清单，是为了避免两处各写一遍。
2. **缺少读取门禁的边界用例和“第二个运行续改”用例。**
   - **已补 3 项**，`test_supply_commitment_run_revert_pg.py` 现在共 12 项，全部通过：
     - **第二个运行续改**：同一发起人的第二次小Pai 运行改期了第一次运行建的承诺。第一次运行的整次撤回被拒（409），第二次运行因为只改了别人建的承诺，也被拒。
     - **请求者看不到的试制轮次**：由同事（peer）发起的运行，给本人的私有试制轮次建承诺，被拒（403）。
     - **只放行库里有、且仍在进行的运行**：旧 S0 `run_id`、库里不存在的运行、已结束的运行，用这三种上下文调用 `get_engineering`、`get_bom`、`get_process`，全部被拒。已结束的运行是 409“已结束运行不能开始新调用”，由运行自身状态拒绝；`list_configurations` 对这三种都返回 `NAMED_DECISION_REQUIRED`。
   - 直接覆盖 `project_planning_withdrawals` 那一支的数据库负例，按建议并入 D997，与外部等待的加固一起做。
3. **注释漂移。**
   - `bom_diff.get_bom_review` 的说明已改。
   - 测试文件开头的说明已补上新用例。
   - 导出说明（`exports/views.py`）是给用户看的文字。导出只由具名本人发起，“含具名本人”在那里仍然属实，所以没改。
