# D681：A3 首版计划重试（2026-11-25）

个人预览，HEAD `7fba0d3c`（服务端代码与 D757 定稿时重启加载的一致），MiniMax-M3。经调度会话按规则放行，只跑 1 次。运行 `993ff345`，09:30–09:34，项目 A3（`d46d6312`）。运行期间没有睡眠，接着交流电。

## 结果

- partial，5 次模型调用，用了 338,707 / 1,233,616 token，花费 0.0936 美元。
- 首版计划没有写进 A3：`current_plan_id` 仍为空，没有计划回执。
- **D642 第③条已在真实运行里验证**：3 次 `work.plan.apply` 的 `draft` 都回来了（12,624、12,785、12,774 字符），没有截断，也没有为空。11-22 的 `58d9bd34` 里 3 次都是 null。
- D681 ②：投影没有被拒，运行走过了第一次调用。③ 里的时区、工作包归属两类拒收这次没出现，也没有去读检查清单，最大输入 80,918。

## 三次提交怎么被退回（[rejections.json](rejections.json)，取自 Temporal 历史）

1. 参数校验：`reason` 放在了顶层而不是 `draft` 里；第 1 个任务的 `duration_min_minutes` 和 `duration_max_minutes` 写成了字符串。
2. 参数校验：`draft.expected_project_revision` 漏了；工期仍是字符串。
3. 结构通过（工期全部留空），框架检查没过，7 处问题：
   - `battery_transport_certification`：`TASK_BASIS_MISMATCH`、`REDLINE_UNCOVERED`；
   - planning、design、evt、dvt、pvt 五个里程碑：`MILESTONE_EXIT_NOT_COVERED`。

第三次的回复同时带了 `next_step.action=stop`：工具失败提示（D246）按“同类原因连续 3 次”叫停，三次都是 `VALIDATION_FAILED`。目标文字允许“按框架检查反馈最多修正一次”，但前两次花在参数格式上，这一次修正没机会做，模型按提示停下，在 unfinished 里写明了缺口。

## 结论

- MiniMax 丢 `draft` 已经解决。
- 首版计划现在卡在两件事上：
  - 模型一次写对 `work.plan.apply` 的参数形状：`reason` 的位置、`expected_project_revision`、工期是整数；
  - 框架检查的修正机会被参数错误耗掉，因为两类错误共用 `VALIDATION_FAILED`，失败计数没有分开。

## 文件

- `analysis.json`：调用、花费、准入。
- `rejections.json`：服务器对三次提交的原始答复，只有错误码、路径和检查项。
- `trigger.py`、`watch.py`、`analyse.py`：触发、观察和统计脚本。
