# 评测数据集索引（W19，2026-12-07）

这一页回答三件事：有哪些标准测试数据集、每套用来判定什么、怎样跑以及跑完怎样定位失败。决策记录见确认稿 [P259](../design/2026-10-08-pdos-next-design-confirmation.md#p259)。

**现状一句话**：题集都在，全部是**候选**（合成内容、未经人工审阅），没有一套是可信根（golden-case）。可信根要等用户审阅签名（清单 D30、D686），在那之前，下面所有结果只能用来比较改动前后，不授予 T0、模型白名单或发布资格。

## 1. 数据集

| 数据集 | 判定什么 | 规模 | 判分 | 状态 | 运行工具 |
| --- | --- | --- | --- | --- | --- |
| [xiaopai-v0](xiaopai-v0/README.md) | 岗位问答的检索与回答质量；多轮上下文携带 | 40 道岗位题 + 12 道上下文题，24 份合成资料 | 检索 recall@k 自动；回答按[评分规程](xiaopai-v0/rubric.md)人工 | 候选，待 D30 逐题审阅 | `tools/xiaopai_recall_baseline.py`（检索，免模型）、`tools/xiaopai_real_eval_runner.py`（真实模型） |
| [xiaopai-prompt-ab-v0](xiaopai-prompt-ab-v0/README.md) | 一处“模型看得到的改动”（提示词、工具定义、消息摆放）有没有用 | 12 道规则探针 + 历史时效、摆放等专题集 | 写死的规则；可加 `xiaopai_prompt_judge.py` 盲评 | 候选 | `tools/xiaopai_prompt_ab.py`、`tools/xiaopai_prompt_judge.py` |
| [xiaopai-memory-v0](xiaopai-memory-v0/README.md) | 记忆召回、提案触发、时间线 | 16 条时间线、33 个探针（调参集 13 条 / 验收集 3 条） | 规则 | 候选；验收集调参时不看 | `tools/xiaopai_memory_gates.py`、`tools/xiaopai_memory_timeline_baseline.py` |
| [rfq-extraction-qualification-v1](rfq-extraction-qualification-v1/README.md) | 首个 T0 资格：客户询价单抽取 | 10 例原件 + 参考要点 | 召回/误报按要点 | 未签名草稿（D686） | `tools/rfq_qualification_batch.py`、`tools/rfq_qualification_review_sheet.py` |
| [d793-g0-critic-v0](d793-g0-critic-v0/cases.jsonl) | G0 独立评审的判别力 | 20 例 | 规则 | 候选 | `tools/xiaopai_critic_eval.py` |
| 技能包契约回放（无独立目录） | 技能包输出契约、确定性回放 | 每个技能包自带 | 规则，免模型 | CI 可跑 | `tools/xiaopai_skill_eval.py` |
| 业务模拟（无独立目录） | 整条业务链上真人式提问的完成度、工具失败、候选采纳 | 短/长/缺口三组脚本 | 工具健康与结果统计 | 候选 | `tools/xiaopai_business_simulation.py`，结果用 `tools/xiaopai_tool_health.py` 汇总 |

## 2. 两档回归

- **免模型档（每次改动可跑，不花钱）**：`xiaopai_recall_baseline.py`（检索）、`xiaopai_skill_eval.py`（技能契约回放）、`xiaopai_memory_gates.py`（记忆规则门）。这三项加服务端受影响测试，是“优化有没有引入新问题”的第一道检查。
- **真实模型档（花钱，按清单授权跑）**：`xiaopai_real_eval_runner.py`、`xiaopai_prompt_ab.py`、`xiaopai_business_simulation.py`。真实模型批量调用要先有授权（AGENTS.md“必须保留的批准与验收边界”），跑前先查证据目录和并行会话，避免重跑。

## 3. 跑完怎样定位：每个失败都落到一次运行的追踪

真实模型档的每道题都是一次小Pai运行，结果文件记有 `run_id`。失败或变慢的题，直接看那次运行经过了哪些节点、调了几次模型、带了什么上下文、调了什么工具、时间花在哪：

```bash
server/.venv/bin/python tools/xiaopai_trace.py --runtime <runtime.json> --run <run_id>
```

同一批题前后两次的耗时与用量，用性能基线比较（详见 [W19 证据](../reports/evidence/w19-diagnosability-20261207/README.md)）：

```bash
server/.venv/bin/python tools/perf_baseline.py agent --runtime <runtime.json> --since <批次开始日期> --out after.json
server/.venv/bin/python tools/perf_baseline.py compare before.json after.json
```

## 4. 缺口

1. 没有可信根：D30（52 题逐题审阅）和 D686（rfq 资格集签名）都在等用户，约各 1 小时。
2. 题集各自一套格式（JSON、JSONL、Markdown），没有统一的“题 → 期望 → 判分 → 运行编号”记录格式；新题集按 `xiaopai-prompt-ab-v0` 的结构写。
3. 免模型档还没有接进一个命令里一次跑完；目前按上表分别运行。
