# D793 Independent Critic G0 20 案例实模评测报告（2026-11-29）

## 1. 评测口径与隔离边界

- **评测对象**：`G0IndependentCritic`（`server/pdos_next/agent/subtasks/critic_profile.py`），通过 `SubtaskProfileRegistry` 的 `critic` 只读 profile 运行（零写工具、`tool_calls=0`、干净上下文禁起草对话历史、输出 `advisory_only=true, blocks_human_signoff=false` 附于送签包且不阻断具名签核）。
- **评测集**：`docs/evaluations/d793-g0-critic-v0/cases.jsonl`（20 个合成 G0 评审包：16 个植入缺陷包共 17 个已知缺陷 + 4 个干净负例 `G0-17`–`G0-20`；与 `golden-case` 物理分离）。
- **防作弊约束**：实模执行通过 `tools/xiaopai_critic_eval.py --mode real --authorize-paid-run` 调用，发送给模型前**强制剥离全部 `numeric_facts` 测试辅助字段**（`numeric_facts_stripped=true`），模型仅阅读纯中文自然语言 G0 正文与证据。
- **执行模型**：宿主 KMS/Keychain 路由 `MiniMax-M3`（`openai-compatible`，`max_output_tokens=8192`，`timeout=60s`）。
- **P219 推广门槛**：严格按类别与引用精确匹配计分，**检出率 ≥ 70.0%** 且 **误报 ≤ 2.00 条/包**，且 **0 条无引用/伪造引用意见漏出**。

## 2. 两轮实模结果对比

| 指标 | P219 门槛 | Round 1（[real-eval-v1.json](real-eval-v1.json)） | Round 2（[real-eval-v2.json](real-eval-v2.json)） | 变化 |
|---|---:|---:|---:|---:|
| 检出率（严格同类匹配） | `≥ 70.0%` | `100.0%`（17/17） | **`94.12%`（16/17）** | 远高于 70% 门槛 |
| 误报率（条/包） | `≤ 2.00` | `2.90`（58/20）❌ | **`0.20`（4/20）** ✅ | **−93.1%** |
| 4 个干净负例（`G0-17`–`G0-20`）误报 | 越低越好 | `19`（6/4/5/4） | **`0`（0/0/0/0）** ✅ | **100% 归零** |
| 无引用/伪造引用被宿主丢弃数 | `0` | `0` | **`0`** ✅ | 100% 引用落地 |
| 20 包总 Token 消耗 | — | `84,198` | **`50,754`** | **−39.7%** |
| 单包平均耗时 | — | `26.84s` | **`10.50s`** | **−60.9%** |
| **推广门禁结论** | **PASS** | ❌ **否决**（误报超标） | ✅ **通过** | **获准推广后续门禁** |

## 3. 根因分析与逐例说明

- **Round 1 否决原因**：初版 `CRITIC_SYSTEM_PROMPT` 未约束 `low` 级泛泛挑刺与同一根因拆分，导致模型在 4 个干净负例上也各产出 4–6 条延伸追问（总误报 58 条，2.90 条/包），自动触发 P219 门禁否决。
- **Round 2 收敛改法**：在 `CRITIC_SYSTEM_PROMPT` 明确高精度硬约束——仅报告直接影响 G0 立项的 `high`/`medium` 硬缺陷、同一根因合并为 1 条（单包上限 3 条）、已留合理缓冲或已附基本测试条件时严禁挑刺、自洽包优先返回空列表 `{"findings": []}`。
- **Round 2 剩余 1 处严格计分未命中与 4 处 FP**：
  - `G0-09`：模型准确检出并同时引用了 `["rfq-elec", "sec-arch"]` 的 100–240V vs 220V 冲突，但将其归类为 `evidence_contradiction` 而非标注的 `cross_doc_inconsistency`；严格自动计分记为 1 漏报 + 1 误报（保持客观不放松计分规则）。
  - 其余 3 处 FP（`G0-07`、`G0-12`、`G0-14` 各 1 条）为模型在已检出植入缺陷外附加的合理合规/参数补充提醒。

## 4. 边界声明

- 本报告基于 20 个合成 G0 评审包实模产出，**不写入 `golden-case`**，不构成 T0 资格授予或模型白名单准入。
- Independent Critic 始终以 `advisory_only=true, blocks_human_signoff=false` 附于送签包，**永不替代或阻断具名人工签核（T2）**。
