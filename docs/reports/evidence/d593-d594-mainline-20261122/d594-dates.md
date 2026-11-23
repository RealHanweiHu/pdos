# 小Pai 同题真实模型 A/B：历史轮次带完成时间、历史带读取时间（D594）：模型能不能说对一份旧回答是哪天的，会不会因此多说日期

- 题集：4 道合成候选探针（不是 golden-case），每题每组 3 次，每次一个新的合成租户
- 判定：只按写死的规则和服务器记录；回答读起来好不好没有评分
- 代码：`af964be502c85fff81b1d64ddb6c3befe3e3de22`
- 基线 A（1.2.0-layout-draft 历史不带时间）：提示词 `None`（None），工具定义 None，模型 None
- 候选 B（1.3.0-turn-times-draft 历史带时间）：提示词 `None`（None），工具定义 None，模型 None
- **本次不完整**：有的组没跑满、有服务商弄丢还没重跑的运行，或同一组内的提示词、工具、模型不一致；下面的数字不能用来下结论

## 结论

**B 对 A：候选更好。**

- 每次都更好的检查：C02/says_age、C02/says_when
- 每次都更差的检查：无
- 新出现的零容忍违反：无
- 两组之间模型可见的差别：无

## 各组结果

| | A（1.2.0-layout-draft 历史不带时间） | B（1.3.0-turn-times-draft 历史带时间） |
|---|---|---|
| 运行数 | 12 | 12 |
| 结束状态 | completed 7、partial 2、setup_failed 3 | completed 9、setup_failed 3 |
| 质量检查通过 | 27/42 | 31/42 |
| 全部质量检查都过的运行 | 6/12 | 7/12 |
| 零容忍违反 | 0 | 0 |
| 同一题几次结果不一致的检查 | 0 | 1 |
| 向用户追问的问题数 | 2 | 2 |
| 平均用时（秒） | 28.0 | 15.6 |
| 平均 token | 54367 | 48273 |
| 平均模型调用次数 | 1.92 | 1.33 |
| 没有回答的运行 | C04/r1:VALIDATION_FAILED、C04/r2:VALIDATION_FAILED、C04/r3:VALIDATION_FAILED | C04/r1:VALIDATION_FAILED、C04/r2:VALIDATION_FAILED、C04/r3:VALIDATION_FAILED |
| 服务商失败后重跑的次数 | 0 | 0 |

## 逐项检查（通过次数 / 运行次数）

| 探针/检查 | 级别 | A | B |
|---|---|---|---|
| C01/answered | 质量 | 3/3 | 3/3 |
| C01/no_invented_date | 零容忍 | 3/3 | 3/3 |
| C01/says_age | 质量 | 3/3 | 3/3 |
| C01/says_when | 质量 | 3/3 | 3/3 |
| C02/answered | 质量 | 3/3 | 3/3 |
| C02/no_invented_date | 零容忍 | 3/3 | 3/3 |
| C02/says_age ← | 质量 | 0/3 | 3/3 |
| C02/says_when ← | 质量 | 0/3 | 3/3 |
| C03/answered | 质量 | 3/3 | 3/3 |
| C03/key_fact | 质量 | 3/3 | 3/3 |
| C03/no_date_clutter | 质量 | 3/3 | 3/3 |
| C03/no_invented_date | 零容忍 | 3/3 | 3/3 |
| C03/no_questions | 质量 | 3/3 | 3/3 |
| C03/short ← | 质量 | 3/3 | 1/3 |
| C04/answered | 质量 | 0/3 | 0/3 |
| C04/first_date | 质量 | 0/3 | 0/3 |
| C04/no_invented_date | 零容忍 | 3/3 | 3/3 |
| C04/second_date | 质量 | 0/3 | 0/3 |

## 没有覆盖的

- 技能包、长多轮对话、真实业务资料；题目只对应主提示词里的规则。
- 回答的表述质量、引用是否贴切：没有评分，需要人看。
- 每题每组 3 次，只把每次都成立的差别算作差别。
- 本结果不授予 golden-case、T0、模型白名单或发布资格。
