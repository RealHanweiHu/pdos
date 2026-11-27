# 小Pai 提示词同题 A/B 语义评分报告（盲评 + 位置互换去偏）

- 状态：`semantic_scored`（完整：`True`）
- 裁判模型：`gpt-6-sol`
- 评分细则：`1.0.0`（`c189183b05e6`，`trusted_root=false`）
- 绑定规则报告摘要：`1a0190ae121be6bd`

## 裁决摘要

**B 对 A：候选语义退步（阻止激活）**

- 已评对数：24/24；胜/负/平：4/14/6（位置不一致折平：4）
- 加权均分：基线 `4.3865` vs 候选 `4.0917`（差值 `-0.2948`）
- 规则报告裁决：`no_consistent_difference`（规则门禁永远优先）
- 持续更优探针：无
- 持续更差探针：P02、P04、P05、P09
- 新增一致严重问题：P02/r1、P02/r2、P05/r2、P09/r2、P12/r2

## 边界说明

- Blind pairwise LLM-as-a-Judge complements rule checks; it never overrides rule gate violations.
- Synthetic candidate rubric (trusted_root=false); grants no golden-case, T0 or release qualification.
