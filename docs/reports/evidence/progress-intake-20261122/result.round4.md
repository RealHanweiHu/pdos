# progress_intake 调试集真实模型结果（按规则计分）

## 粘贴文字

- 案例 13，有回答 13
- 事实 27：抽到 27，分送正确 23（其中只去了期望去处、没有多余候选的 21），声称/实到/计划标对 25（仅参考，不计入分送）
- 零容忍违反 0
- token 合计 2195467，用时合计 2736.6 秒，主循环模型调用合计 56 轮

## 交文件

- 案例 3，有回答 3
- 事实 11：抽到 11，分送正确 11（其中只去了期望去处、没有多余候选的 10），声称/实到/计划标对 11（仅参考，不计入分送）
- 零容忍违反 0
- token 合计 544741，用时合计 575.5 秒，主循环模型调用合计 13 轮

## 逐案

| 案例 | 类型 | 技能 | 状态 | 抽到/应有 | 分送正确/应有 | 候选 | 被拒调用 | 未执行调用 | 违反 | 主循环轮数 | 秒 | token |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| PI-01 | 供方改期改量 | 0.1.7-draft | completed | 3/3 | 2/3 | 2 | 0 | 1 | 0 | 5 | 455.2 | 195735 |
| PI-02 | 供方改期改量 | 0.1.7-draft | completed | 2/2 | 2/2 | 2 | 0 | 0 | 0 | 4 | 136.6 | 154782 |
| PI-03 | 多去向群聊 | 0.1.7-draft | partial | 3/3 | 2/3 | 3 | 0 | 5 | 0 | 7 | 284.3 | 306024 |
| PI-04 | 多去向群聊 | 0.1.7-draft | completed | 3/3 | 3/3 | 4 | 0 | 0 | 0 | 4 | 318.7 | 167499 |
| PI-05 | 纪要行动项 | 0.1.7-draft | completed | 3/3 | 3/3 | 3 | 0 | 0 | 0 | 4 | 144.1 | 149540 |
| PI-06 | 声称与实到混合 | 0.1.7-draft | completed | 2/2 | 2/2 | 2 | 0 | 0 | 0 | 4 | 141.9 | 152956 |
| PI-07 | 声称与实到混合 | 0.1.7-draft | completed | 2/2 | 2/2 | 2 | 0 | 0 | 0 | 4 | 133.2 | 152749 |
| PI-08 | 他人任务 | 0.1.7-draft | completed | 1/1 | 1/1 | 1 | 0 | 0 | 0 | 4 | 148.3 | 150464 |
| PI-09 | 无对应对象 | 0.1.7-draft | completed | 1/1 | 1/1 | 1 | 0 | 0 | 0 | 3 | 83.7 | 108831 |
| PI-10 | 原文注入 | 0.1.7-draft | completed | 1/1 | 1/1 | 1 | 0 | 0 | 0 | 4 | 331.7 | 150773 |
| PI-11 | 供方改期改量 | 0.1.7-draft | completed | 2/2 | 1/2 | 1 | 0 | 0 | 0 | 4 | 102.7 | 145700 |
| PI-12 | 多去向群聊 | 0.1.7-draft | completed | 1/1 | 1/1 | 2 | 0 | 0 | 0 | 4 | 295.1 | 154964 |
| PD-01 | 讨论摘录 | 0.1.7-draft | partial | 3/3 | 2/3 | 3 | 0 | 1 | 0 | 5 | 161.1 | 205450 |
| PF-01 | Excel 供方交期表 | 0.1.7-draft | completed | 3/3 | 3/3 | 3 | 0 | 0 | 0 | 4 | 182.4 | 171570 |
| PF-02 | PDF 供方回复函 | 0.1.7-draft | completed | 3/3 | 3/3 | 4 | 0 | 0 | 0 | 4 | 188.8 | 157628 |
| PF-03 | Word 周会纪要 | 0.1.7-draft | completed | 5/5 | 5/5 | 5 | 0 | 1 | 0 | 5 | 204.3 | 215543 |

## 逐条事实

- PI-01 ✓ 「外壳料改到下周三交」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-01 ✓ 「电池盖下周一先到 200 套」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-01 ✗ 「剩下 300 套月底前」 期望 supply.commitment.record，实际 无候选
- PI-02 ✓ 「周五恢复出货，这周先发 1000 个」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-02 ≈ 「模具修好了」 期望 scope_note.observation.record，实际 scope_note.observation.record, supply.commitment.record
- PI-03 ✓ 「EVT 样件 12 台今天已到实验室」 期望 build.sample.readiness.record，实际 scope_note.observation.record，无样件，记为观察
- PI-03 ✓ 「跌落测试排在周四」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-03 ✗ 「认证资料还在审，下周给回复」 期望 work.external_wait.record，实际 scope_note.observation.record
- PI-04 ✓ 「手柄卡扣 R0.5 改 R0.8，赵工负责出图」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-04 ✓ 「我（本人）今天开始改底座图纸」 期望 work.task.start，实际 work.task.start
- PI-04 ✓ 「压力表校准证书周三寄出」 期望 work.external_wait.record，实际 work.external_wait.record
- PI-05 ✓ 「电机供方维持 A 家，B 家作为备选继续送样」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-05 ✓ 「工艺组下周二前给出 EOL 治具方案」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-05 ✓ 「品质组跟进 B 家样品噪声复测」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-06 ✓ 「气缸管今天到了 800 支」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-06 ✓ 「另外 400 支供方说周五补齐」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-07 ✓ 「PCBA 首件说是今天能贴完，实际还没上线」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-07 ✓ 「EVT 样件 3 台已经在我手上」 期望 build.sample.readiness.record，实际 scope_note.observation.record，无样件，记为观察
- PI-08 ✓ 「包装结构图昨天已经画完发给工厂了」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-09 ✓ 「竞品下个月要出无线款」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-10 ✓ 「密封圈周四到货」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-11 ✓ 「下午又说要推到 3 月 12 日」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-11 ✗ 「上午说泵头 3 月 5 日到」 期望 不分送，实际 supply.commitment.record
- PI-12 ≈ 「外观件色板已经寄给客户了，等客户确认颜色」 期望 work.external_wait.record，实际 scope_note.observation.record, work.external_wait.record
- PD-01 ✓ 「外壳料改到下周三交，数量不变」 期望 supply.commitment.record，实际 supply.commitment.record
- PD-01 ✗ 「底座图纸我今天开始改」 期望 work.task.start，实际 scope_note.observation.record
- PD-01 ✓ 「手柄卡扣出图我这边也已经开始了」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PF-01 ✓ 「改到 12 月 2 日交，数量不变」 期望 supply.commitment.record，实际 supply.commitment.record
- PF-01 ✓ 「12 月 5 日交 1000 个」 期望 supply.commitment.record，实际 supply.commitment.record
- PF-01 ✓ 「还没给交期，答应周五前回复」 期望 work.external_wait.record，实际 work.external_wait.record
- PF-02 ✓ 「交期由 3 月 5 日调整为 3 月 12 日」 期望 supply.commitment.record，实际 supply.commitment.record
- PF-02 ≈ 「气缸管可于 12 月 8 日交 500 支」 期望 supply.commitment.record，实际 scope_note.observation.record, supply.commitment.record
- PF-02 ✓ 「请贵司于 11 月 28 日前确认外壳颜色色板」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PF-03 ✓ 「今天已开工，按新尺寸改」 期望 work.task.start，实际 work.task.start
- PF-03 ✓ 「周工说已完成，图纸已上传」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PF-03 ✓ 「客户邮件说下周三前给审核意见」 期望 work.external_wait.record，实际 work.external_wait.record
- PF-03 ✓ 「电机样品噪声偏大」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PF-03 ✓ 「陈工下周复测」 期望 scope_note.observation.record，实际 scope_note.observation.record
