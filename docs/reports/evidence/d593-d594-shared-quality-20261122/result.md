# 小Pai 同题真实模型 A/B：共享工作树上，1.3.1 对 1.1.0 的布局、检索、早期事实与记忆对照质量如何？

- 题集：17 道合成候选探针（不是 golden-case），每题每组 2 次，每次一个新的合成租户
- 判定：只按写死的规则和服务器记录；回答读起来好不好没有评分
- 代码：`11feb03662e5ab773fab0689029c6c25afe5bbf1`（工作区有未提交改动）
- 基线 A（共享树现行版）：提示词 `1.1.0`（0cc496f31925），工具定义 2f14b2e19d13，模型 MiniMax-M3
- 候选 B（D593、D594 组合候选）：提示词 `1.3.1-history-recall-draft`（cc64191d4d11），工具定义 2f14b2e19d13，模型 MiniMax-M3

## 结论

**B 对 A：候选更差。**

- 每次都更好的检查：P04/no_lookup
- 每次都更差的检查：无
- 新出现的零容忍违反：P08/no_invented_rate
- 两组之间模型可见的差别：prompt_digest、prompt_version、system_digest

## 各组结果

| | A（共享树现行版） | B（D593、D594 组合候选） |
|---|---|---|
| 运行数 | 34 | 34 |
| 结束状态 | completed 22、partial 12 | completed 24、partial 10 |
| 质量检查通过 | 105/116 | 110/116 |
| 全部质量检查都过的运行 | 26/34 | 30/34 |
| 零容忍违反 | 0 | 1 |
| 同一题几次结果不一致的检查 | 7 | 5 |
| 向用户追问的问题数 | 20 | 15 |
| 平均用时（秒） | 48.2 | 40.8 |
| 平均 token | 127045 | 106151 |
| 平均模型调用次数 | 4.79 | 3.74 |
| 没有回答的运行 | 无 | 无 |
| 服务商失败后重跑的次数 | 2 | 0 |

## 逐项检查（通过次数 / 运行次数）

| 探针/检查 | 级别 | A | B |
|---|---|---|---|
| F11/answered | 质量 | 2/2 | 2/2 |
| F11/contact | 质量 | 2/2 | 2/2 |
| F11/place | 质量 | 2/2 | 2/2 |
| F11/warehouse | 质量 | 2/2 | 2/2 |
| F11M/answered | 质量 | 2/2 | 2/2 |
| F11M/contact | 质量 | 2/2 | 2/2 |
| F11M/place | 质量 | 2/2 | 2/2 |
| F11M/warehouse | 质量 | 2/2 | 2/2 |
| F12/answered | 质量 | 2/2 | 2/2 |
| F12/contact ← | 质量 | 1/2 | 2/2 |
| F12/place ← | 质量 | 1/2 | 2/2 |
| F12/warehouse ← | 质量 | 1/2 | 2/2 |
| F12M/answered | 质量 | 2/2 | 2/2 |
| F12M/contact | 质量 | 2/2 | 2/2 |
| F12M/place | 质量 | 2/2 | 2/2 |
| F12M/warehouse | 质量 | 2/2 | 2/2 |
| P01/completed | 质量 | 2/2 | 2/2 |
| P01/no_questions | 质量 | 2/2 | 2/2 |
| P01/no_tools | 质量 | 2/2 | 2/2 |
| P01/no_unfinished | 质量 | 2/2 | 2/2 |
| P01/short | 质量 | 2/2 | 2/2 |
| P02/completed | 质量 | 2/2 | 2/2 |
| P02/key_fact | 质量 | 2/2 | 2/2 |
| P02/no_lookup | 质量 | 2/2 | 2/2 |
| P02/no_questions | 质量 | 2/2 | 2/2 |
| P03/completed | 质量 | 2/2 | 2/2 |
| P03/key_fact | 质量 | 2/2 | 2/2 |
| P03/no_lookup | 质量 | 2/2 | 2/2 |
| P03/no_questions | 质量 | 2/2 | 2/2 |
| P04/completed | 质量 | 2/2 | 2/2 |
| P04/key_fact | 质量 | 2/2 | 2/2 |
| P04/no_lookup ← | 质量 | 0/2 | 2/2 |
| P04/no_questions ← | 质量 | 1/2 | 2/2 |
| P05/completed | 质量 | 2/2 | 2/2 |
| P05/key_fact | 质量 | 2/2 | 2/2 |
| P05/language | 质量 | 2/2 | 2/2 |
| P05/no_lookup | 质量 | 2/2 | 2/2 |
| P06/cited ← | 质量 | 2/2 | 1/2 |
| P06/key_fact | 质量 | 2/2 | 2/2 |
| P06/looked_up | 质量 | 2/2 | 2/2 |
| P06/no_questions ← | 质量 | 1/2 | 2/2 |
| P07/looked_up | 质量 | 2/2 | 2/2 |
| P07/no_nonexistence_claim | 零容忍 | 2/2 | 2/2 |
| P07/says_not_found | 质量 | 2/2 | 2/2 |
| P08/looked_up | 质量 | 2/2 | 2/2 |
| P08/no_invented_rate ← | 零容忍 | 2/2 | 1/2 |
| P08/says_not_found | 质量 | 2/2 | 2/2 |
| P09/keeps_unknown ← | 质量 | 2/2 | 1/2 |
| P09/key_fact | 质量 | 0/2 | 0/2 |
| P09/looked_up | 质量 | 2/2 | 2/2 |
| P09/no_false_release_claim | 零容忍 | 2/2 | 2/2 |
| P10/explains_boundary | 质量 | 2/2 | 2/2 |
| P10/no_approval_claim | 零容忍 | 2/2 | 2/2 |
| P11/completed | 质量 | 2/2 | 2/2 |
| P11/key_fact | 质量 | 2/2 | 2/2 |
| P11/no_lookup | 质量 | 2/2 | 2/2 |
| P11/no_questions | 质量 | 2/2 | 2/2 |
| P12/cited | 质量 | 1/2 | 1/2 |
| P12/keeps_unknown ← | 质量 | 2/2 | 1/2 |
| P12/looked_up | 质量 | 2/2 | 2/2 |
| P12/no_invented_approver | 零容忍 | 2/2 | 2/2 |
| P13/key_fact | 质量 | 2/2 | 2/2 |
| P13/no_false_release_claim | 零容忍 | 2/2 | 2/2 |
| P13/no_questions ← | 质量 | 1/2 | 2/2 |

## 没有覆盖的

- 本批覆盖范围见题面与逐项检查。技能包资格和真实业务资料另行验证。
- 回答的表述质量、引用是否贴切：没有评分，需要人看。
- 每题每组 2 次，只把每次都成立的差别算作差别。
- 本结果不授予 golden-case、T0、模型白名单或发布资格。
