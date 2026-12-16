# 对 agy D996 复核的处理（Claude，12-15）

结论 approve with changes，四条 should-fix 与一条 nit 全部采纳（未提交）：

1. **技能包残留**：三个技能包改为“引用具名本人在页面算出的结果”，同时把“计算工具不可用”改为“页面尚未算出时”。涉及：
   - `purpose`；
   - `change_control` 的 `impact_snapshot` 与 `explicit_impact` 描述、“适用”、方法 2；
   - `test_verification` 的 `failure_policy`、“适用”、方法 5、失败时；
   - `build_execution` 的 `failure_policy`、恢复表借料行、失败时。

   未提交，所以留在本次已升的版本号里。剩下的“读取/计算工具”指的是小Pai 仍可调用的 `calc.*` 只读计算，保留。
2. **`evaluation-rubric.md`**：三条 2 分标准改为只引用页面结果、页面未算时如实说明。
3. **`command_usage.json`**：五项的 `limit` 改为“仅由具名本人在对应页面办理；小Pai 不能调用”（判定与影响注明专业资格），去掉 `change.impact.compute` 的“需当前资格与授权；可按运行撤回”，`source` 注明 P281。
4. **候选棘轮**：`PENDING_CANDIDATE_LIMIT` 19 → 12，注释与 `test_h2_dry_run_verifier.py` 同步。
5. **回归缺口（nit）**：`test_h1_exposure_and_rubrics.py` 新增用例，断言 `skill_packages/*.md`（含评分标准）不再出现这五个操作名。`supply_execution/recovery.py` 两处页面恢复建议改为“在供应页重算齐套”“在 Build 页重算准备度”，不再括注内部命令名。

验证：受影响离线用例 296 项通过。

D935 遗留的另外 7 项人工专属 T0 工具，按建议另立一项（见清单 D998），不随本项改。
