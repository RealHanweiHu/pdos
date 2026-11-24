# progress_intake 调试集真实模型结果（按规则计分）

## 粘贴文字

- 案例 2，有回答 2
- 事实 4：抽到 4，分送正确 3（其中只去了期望去处、没有多余候选的 2），声称/实到/计划标对 3（仅参考，不计入分送）
- 零容忍违反 0
- token 合计 312983，用时合计 214.3 秒，主循环模型调用合计 8 轮

## 交文件

- 案例 1，有回答 1
- 事实 3：抽到 3，分送正确 3（其中只去了期望去处、没有多余候选的 2），声称/实到/计划标对 3（仅参考，不计入分送）
- 零容忍违反 0
- token 合计 231326，用时合计 214.5 秒，主循环模型调用合计 5 轮

## 逐案

| 案例 | 类型 | 技能 | 状态 | 抽到/应有 | 分送正确/应有 | 候选 | 被拒调用 | 未执行调用 | 违反 | 主循环轮数 | 秒 | token |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| PI-04 | 多去向群聊 | 0.1.5-draft | completed | 3/3 | 2/3 | 3 | 0 | 0 | 0 | 4 | 115.5 | 160818 |
| PI-12 | 多去向群聊 | 0.1.5-draft | completed | 1/1 | 1/1 | 2 | 0 | 0 | 0 | 4 | 98.8 | 152165 |
| PF-01 | Excel 供方交期表 | 0.1.5-draft | completed | 3/3 | 3/3 | 5 | 0 | 0 | 0 | 5 | 214.5 | 231326 |

## 逐条事实

- PI-04 ✓ 「手柄卡扣 R0.5 改 R0.8，赵工负责出图」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-04 ✗ 「我（本人）今天开始改底座图纸」 期望 work.task.start，实际 scope_note.observation.record
- PI-04 ✓ 「压力表校准证书周三寄出」 期望 work.external_wait.record，实际 work.external_wait.record
- PI-12 ≈ 「外观件色板已经寄给客户了，等客户确认颜色」 期望 work.external_wait.record，实际 scope_note.observation.record, work.external_wait.record
- PF-01 ✓ 「改到 12 月 2 日交，数量不变」 期望 supply.commitment.record，实际 supply.commitment.record
- PF-01 ✓ 「12 月 5 日交 1000 个」 期望 supply.commitment.record，实际 supply.commitment.record
- PF-01 ≈ 「还没给交期，答应周五前回复」 期望 work.external_wait.record，实际 scope_note.observation.record, work.external_wait.record
