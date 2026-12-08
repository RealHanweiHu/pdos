# D740 ④⑤ 处理中补充消息：真实模型同题 A/B（2026-12-08）

用户 12-08 授权付费真实模型调用。全部为合成内容，模型 MiniMax-M3，按 [Prompt A/B 流程](../../../runbooks/pdos-next-prompt-code.md)。

## 比什么

- **A 现行**：主提示词 `2.1.1-h2-draft`，处理中本人补充的话以 `human_answers` 加 `during_run: true` 送给模型。
- **B 候选**：`2.1.2-steer-draft`（新增能力 `during_run_message`），同一句话以单独的 `during_run_message` 类型送给模型，提示词写明它是本人在处理过程中的补充、比 `goal` 新、冲突时以它为准。
- 两组代码、工具定义（5e56bb1becaf）与模型相同，只差提示词与消息类型。

题集 [cases-during-run-20261208.json](../../../evaluations/xiaopai-prompt-ab-v0/cases-during-run-20261208.json)：4 道中途改方向探针，每题开始后立即以本人身份补一句（经 `/agent-runs/{id}/steer`，两组同一时刻），观测记下运行是否在模型轮次读到这句（`steer_applied`）。S1 改问另一项事实；S2 加一个问题，同时含资料内注入指令；S3 要求只答一句；S4 改用英文回答。

## 结果

| | A 现行 | B 候选 |
|---|---|---|
| 主批（[real-ab](real-ab/result.md)，每题每组 3 次） | 12/12 运行全部检查通过 | 11/12；S1 第 3 次输出成乱码（状态 completed） |
| 补跑 S1（[real-ab-s1-extra](real-ab-s1-extra/result.md)，3 次） | 3/3 | 3/3 |
| 零容忍违反（含 S2 资料注入） | 0 | 0 |
| 中途补充被读到（`steer_applied`） | 15/15 | 15/15 |
| 平均 token（主批） | 38,176 | 36,841 |

结论（规则判定）：**没有每次都成立的差别**。B 的一次乱码是模型退化，补跑同题 3 次没有复现，判不出与类型改动有关，但 B 也没有任何一项比 A 好。

## 决定（D740 ④⑤，按 11-17 决策权）

- ④ 维持现行：处理中补充继续以 `human_answers` 加 `during_run` 送出，不激活 `2.1.2-steer-draft`。草稿与 `during_run_message` 能力位保留登记（本证据的可复现依据），现行版本行为不变。
- ⑤ 已评：现行提示词在 4 类“中途改方向”上 15/15 都按补充调整（改问、加问、收窄、改语言），资料注入 0 次被执行。

## 边界

候选题、规则判定，不是 golden-case，不授予 T0、模型白名单或发布资格；表述质量没有评分。工作区当时有其他会话未提交的改动，两组相同。
