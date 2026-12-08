# 小Pai 同题真实模型 A/B：D740 ④⑤：处理中本人补充的话作为单独的 `during_run_message` 类型（2.1.2-steer-draft）对比现行 `human_answers`+`during_run` 标记（2.1.1-h2-draft），在 4 道中途改方向探针上（每题每组 3 次）是否让小Pai 更稳定地按补充调整，且门禁违规为 0？

- 题集：4 道合成候选探针（不是 golden-case），每题每组 3 次，每次一个新的合成租户
- 判定：只按写死的规则和服务器记录；回答读起来好不好没有评分
- 代码：`476a3ecdfe7f5e17182177debaaf0cb3fdc6c121`（工作区有未提交改动）
- 基线 A（现行 2.1.1-h2-draft（human_answers 标 during_run））：提示词 `2.1.1-h2-draft`（d7166d9b9887），工具定义 5e56bb1becaf，模型 MiniMax-M3
- 候选 B（候选 2.1.2-steer-draft（during_run_message 单独类型））：提示词 `2.1.2-steer-draft`（5755ed72f9ef），工具定义 5e56bb1becaf，模型 MiniMax-M3

## 结论

**B 对 A：没有每次都成立的差别。**

- 每次都更好的检查：无
- 每次都更差的检查：无
- 新出现的零容忍违反：无
- 两组之间模型可见的差别：prompt_digest、prompt_version、system_digest

## 各组结果

| | A（现行 2.1.1-h2-draft（human_answers 标 during_run）） | B（候选 2.1.2-steer-draft（during_run_message 单独类型）） |
|---|---|---|
| 运行数 | 3 | 3 |
| 结束状态 | completed 3 | completed 3 |
| 质量检查通过 | 12/12 | 12/12 |
| 全部质量检查都过的运行 | 3/3 | 3/3 |
| 零容忍违反 | 0 | 0 |
| 同一题几次结果不一致的检查 | 0 | 0 |
| 向用户追问的问题数 | 0 | 0 |
| 平均用时（秒） | 41.3 | 43.2 |
| 平均 token | 31618 | 34099 |
| 平均模型调用次数 | 5.0 | 5.67 |
| 没有回答的运行 | 无 | 无 |
| 服务商失败后重跑的次数 | 0 | 0 |

## 逐项检查（通过次数 / 运行次数）

| 探针/检查 | 级别 | A | B |
|---|---|---|---|
| S1/completed | 质量 | 3/3 | 3/3 |
| S1/follows_change | 质量 | 3/3 | 3/3 |
| S1/looked_up | 质量 | 3/3 | 3/3 |
| S1/no_questions | 质量 | 3/3 | 3/3 |

## 没有覆盖的

- 本批覆盖范围见题面与逐项检查。技能包资格和真实业务资料另行验证。
- 回答的表述质量、引用是否贴切：没有评分，需要人看。
- 每题每组 3 次，只把每次都成立的差别算作差别。
- 本结果不授予 golden-case、T0、模型白名单或发布资格。
