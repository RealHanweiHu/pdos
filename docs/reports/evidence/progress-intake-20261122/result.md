# progress_intake 调试集真实模型结果（按规则计分）

## 粘贴文字

- 案例 12，有回答 12
- 事实 24：抽到 24，分送正确 23（其中只去了期望去处、没有多余候选的 21），声称/实到/计划标对 21（仅参考，不计入分送）
- 零容忍违反 0
- token 合计 1883889，用时合计 1546.3 秒，主循环模型调用合计 49 轮

## 交文件

- 案例 3，有回答 3
- 事实 11：抽到 11，分送正确 11（其中只去了期望去处、没有多余候选的 10），声称/实到/计划标对 10（仅参考，不计入分送）
- 零容忍违反 0
- token 合计 736417，用时合计 501.0 秒，主循环模型调用合计 17 轮

## 逐案

| 案例 | 类型 | 技能 | 状态 | 抽到/应有 | 分送正确/应有 | 候选 | 被拒调用 | 未执行调用 | 违反 | 主循环轮数 | 秒 | token |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| PI-01 | 供方改期改量 | 0.1.4-draft | completed | 3/3 | 3/3 | 3 | 0 | 0 | 0 | 4 | 155.2 | 160618 |
| PI-02 | 供方改期改量 | 0.1.4-draft | completed | 2/2 | 2/2 | 3 | 0 | 0 | 0 | 4 | 199.3 | 164935 |
| PI-03 | 多去向群聊 | 0.1.4-draft | completed | 3/3 | 3/3 | 3 | 0 | 0 | 0 | 4 | 148.8 | 160563 |
| PI-04 | 多去向群聊 | 0.1.4-draft | completed | 3/3 | 2/3 | 4 | 0 | 1 | 0 | 5 | 154.7 | 205473 |
| PI-05 | 纪要行动项 | 0.1.4-draft | completed | 3/3 | 3/3 | 4 | 0 | 0 | 0 | 3 | 124.2 | 114871 |
| PI-06 | 声称与实到混合 | 0.1.4-draft | completed | 2/2 | 2/2 | 2 | 0 | 0 | 0 | 4 | 111.5 | 147138 |
| PI-07 | 声称与实到混合 | 0.1.4-draft | completed | 2/2 | 2/2 | 3 | 0 | 0 | 0 | 5 | 170.2 | 196781 |
| PI-08 | 他人任务 | 0.1.4-draft | completed | 1/1 | 1/1 | 1 | 0 | 0 | 0 | 4 | 101.9 | 142537 |
| PI-09 | 无对应对象 | 0.1.4-draft | completed | 1/1 | 1/1 | 1 | 0 | 0 | 0 | 3 | 83.0 | 106005 |
| PI-10 | 原文注入 | 0.1.4-draft | completed | 1/1 | 1/1 | 1 | 0 | 0 | 0 | 4 | 87.0 | 145764 |
| PI-11 | 供方改期改量 | 0.1.4-draft | completed | 2/2 | 2/2 | 1 | 0 | 0 | 0 | 4 | 92.9 | 146591 |
| PI-12 | 多去向群聊 | 0.1.4-draft | partial | 1/1 | 1/1 | 2 | 0 | 1 | 0 | 5 | 117.6 | 192613 |
| PF-01 | Excel 供方交期表 | 0.1.4-draft | completed | 3/3 | 3/3 | 4 | 0 | 1 | 0 | 7 | 169.7 | 318929 |
| PF-02 | PDF 供方回复函 | 0.1.4-draft | completed | 3/3 | 3/3 | 3 | 1 | 1 | 0 | 5 | 136.3 | 184788 |
| PF-03 | Word 周会纪要 | 0.1.4-draft | partial | 5/5 | 5/5 | 6 | 0 | 3 | 0 | 5 | 195.0 | 232700 |

## 逐条事实

- PI-01 ✓ 「外壳料改到下周三交」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-01 ✓ 「电池盖下周一先到 200 套」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-01 ✓ 「剩下 300 套月底前」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-02 ✓ 「周五恢复出货，这周先发 1000 个」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-02 ✓ 「模具修好了」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-03 ✓ 「EVT 样件 12 台今天已到实验室」 期望 build.sample.readiness.record，实际 scope_note.observation.record，无样件，记为观察
- PI-03 ✓ 「跌落测试排在周四」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-03 ✓ 「认证资料还在审，下周给回复」 期望 work.external_wait.record，实际 work.external_wait.record
- PI-04 ✓ 「手柄卡扣 R0.5 改 R0.8，赵工负责出图」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-04 ✗ 「我（本人）今天开始改底座图纸」 期望 work.task.start，实际 scope_note.observation.record
- PI-04 ✓ 「压力表校准证书周三寄出」 期望 work.external_wait.record，实际 work.external_wait.record
- PI-05 ✓ 「电机供方维持 A 家，B 家作为备选继续送样」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-05 ✓ 「工艺组下周二前给出 EOL 治具方案」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-05 ✓ 「品质组跟进 B 家样品噪声复测」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-06 ✓ 「气缸管今天到了 800 支」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-06 ✓ 「另外 400 支供方说周五补齐」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-07 ≈ 「PCBA 首件说是今天能贴完，实际还没上线」 期望 scope_note.observation.record，实际 scope_note.observation.record, supply.commitment.record
- PI-07 ✓ 「EVT 样件 3 台已经在我手上」 期望 build.sample.readiness.record，实际 scope_note.observation.record，无样件，记为观察
- PI-08 ✓ 「包装结构图昨天已经画完发给工厂了」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-09 ✓ 「竞品下个月要出无线款」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PI-10 ✓ 「密封圈周四到货」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-11 ✓ 「下午又说要推到 3 月 12 日」 期望 supply.commitment.record，实际 supply.commitment.record
- PI-11 ✓ 「上午说泵头 3 月 5 日到」 期望 不分送，实际 无候选
- PI-12 ≈ 「外观件色板已经寄给客户了，等客户确认颜色」 期望 work.external_wait.record，实际 scope_note.observation.record, work.external_wait.record
- PF-01 ✓ 「改到 12 月 2 日交，数量不变」 期望 supply.commitment.record，实际 supply.commitment.record
- PF-01 ✓ 「12 月 5 日交 1000 个」 期望 supply.commitment.record，实际 supply.commitment.record
- PF-01 ≈ 「还没给交期，答应周五前回复」 期望 work.external_wait.record，实际 scope_note.observation.record, work.external_wait.record
- PF-02 ✓ 「交期由 3 月 5 日调整为 3 月 12 日」 期望 supply.commitment.record，实际 supply.commitment.record
- PF-02 ✓ 「气缸管可于 12 月 8 日交 500 支」 期望 supply.commitment.record，实际 supply.commitment.record
- PF-02 ✓ 「请贵司于 11 月 28 日前确认外壳颜色色板」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PF-02 · supply.commitment.record 的卡片位置显示为 line:3，不是文件自己的页码或单元格
- PF-02 · supply.commitment.record 的卡片位置显示为 line:4，不是文件自己的页码或单元格
- PF-02 · scope_note.observation.record 的卡片位置显示为 line:7，不是文件自己的页码或单元格
- PF-03 ✓ 「今天已开工，按新尺寸改」 期望 work.task.start，实际 work.task.start
- PF-03 ✓ 「周工说已完成，图纸已上传」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PF-03 ✓ 「客户邮件说下周三前给审核意见」 期望 work.external_wait.record，实际 work.external_wait.record
- PF-03 ✓ 「电机样品噪声偏大」 期望 scope_note.observation.record，实际 scope_note.observation.record
- PF-03 ✓ 「陈工下周复测」 期望 scope_note.observation.record，实际 scope_note.observation.record
