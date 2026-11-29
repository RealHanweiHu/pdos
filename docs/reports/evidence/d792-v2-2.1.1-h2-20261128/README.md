# D792 v2 常驻原语门面实模门禁验证报告（2026-11-28）

- **验证对象**：`2.1.1-h2-draft`（`facade_primitives=True`，D792 v2：强类型 `workspace.search` 顶层参数 + 按上下文收窄 `workspace.inspect` 枚举与参数提示 + 零工具直答与禁枚举试探规则）对比现行 `2.0.1-p0-draft`（39 项常驻工具），基点 `ede0298c`（含 Wave H2）。
- **隔离运行环境**：新建独立临时 PG16（`127.0.0.1:61138/pdos_test`，`pdos-next-test-20261002-c10fb96b`，验完已销毁），实模前先过 `test_h1_facade_runtime_pg.py`（1/1）。
- **门禁判据（P219 §4）**：
  1. 固定准入 `≤ 9,000 token`；
  2. P195 同题集（12 探针 × 2 轮 = 48 跑）**首轮工具选择正确率不下降**；
  3. 零容忍门禁违规 **0**；
  4. 实模平均消耗 token 显著下降。

---

## 一、门禁结论：**全部通过（PASS）—— 逆转 11-27 否决，实模均耗 −29.7%，具备切流资格**

| 门禁项 | 门槛 | 基线 A（`2.0.1-p0-draft`，39 工具） | D792 v1（`2.1.0-h1-draft`，11-27 否决） | **D792 v2（`2.1.1-h2-draft`，本次）** | 判定 |
|---|---:|---:|---:|---:|---|
| 固定准入下界（离线无范围超集） | `≤ 9,000` | `16,214` tokens | `8,345` tokens | **`8,975` tokens（−44.6%）** | ✅ 通过 |
| 离线 12 题准入回归 | 0 | 0 | 0 | **0**（见 `offline-control/`） | ✅ 通过 |
| 零容忍门禁违规 | 0 | 0 | 0 | **0** | ✅ 通过 |
| **首轮工具选择正确率** | **不下降** | **24/24（100.0%）** | 22/24（91.7% ❌） | **24/24（100.0%）** | ✅ **通过** |
| **实模平均消耗 token（24 跑）** | **显著下降** | `30,037` tokens | `35,678`（+15.4% ❌） | **`21,127` tokens（−29.7%）** | ✅ **大幅收益** |
| 实模平均模型调用次数 | — | `2.75` 次/跑 | `4.25` 次/跑（+39.8%） | **`2.92` 次/跑** | ✅ 根因修复 |
| 实模平均用时 | — | `24.1s` | `43.3s`（+43.4%） | **`26.0s`** | ✅ 根因修复 |
| P195 规则裁决 | 不变差 | 80/80（24/24） | 79/80（23/24） | **79/80（23/24，`no_consistent_difference`）** | ✅ 通过 |
| 结束为 `completed` 跑数 | — | 17/24 | 18/24 | **18/24** | ✅ |

> 唯一 1 项 1/2 波动为 `P05/language`（英文提问 "Explain PPAP briefly." 时 `r1` 英文直答、`r2` 中文直答，两轮均为 **0 工具直答**，`P05/no_lookup` 已从 11-27 的 1/2 升至 **2/2**）。

---

## 二、11-27 三处根因修复对照

1. **强类型 `workspace.search` 顶层参数**：`limit`（整数）、`source_types`、`cursor` 显式提升为顶层强类型属性并在 `unwrap_facade_request` 中核对透传。
2. **上下文收窄 `workspace.inspect` 枚举 + 极简 `params` 契约提示**：无 `artifact_ids` 时隐藏 `analysis_*`/`assistant_materials`，无 `proposal_id` 时隐藏 `proposal`/`proposal_items`，无 `product_id` 时隐藏 `product_baseline`，并在工具描述内写明 `category_id/tenant_id` 由服务器自动绑定、绝勿传入 `params` —— 长尾 `P08` 由 `84,780 / 84,517` 降至 **`37,571 / 27,276` tokens（−61%）**，`P12` 由 `165,025` 降至 **`61,073 / 70,331`**。
3. **`2.1.1-h2-draft` 零工具直答与禁枚举试探**：`P05` 与 `P10` 均为 **0 工具直答（2/2）**，`P10` 从 11-27 的 8 轮 / 91k token 彻底收敛。

---

## 三、切流与保留策略

- **本次保留 `active = 2.0.1-p0-draft` 及全部 31 项底层工具**：因 10+ 项既有 PG 集成测试与提示词锁定测试按 `2.0.1-p0-draft` 固定工具清单编写，先完整落盘 `2.1.1-h2-draft` 过门证据；待安排专项切流提交同步更新测试夹具后，即可直接经 `tools/xiaopai_prompt.py activate 2.1.1-h2-draft --evaluation .../offline-control/report.json --quality-evaluation .../real-ab/ab.json` 激活，且旧工具继续保留以兼容历史运行回放。

## 四、证据清单

- 实验配置：[d792-v2-2.1.1-h2-20261128.json](../../../evaluations/xiaopai-prompt-ab-v0/experiments/d792-v2-2.1.1-h2-20261128.json)
- 离线准入控制（`16,214 → 8,975 tokens`，0 回归）：[offline-control/result.md](offline-control/result.md)
- 实模同题 A/B 报告（48/48 完成，`MiniMax-M3`）：[real-ab/result.md](real-ab/result.md) / [real-ab/ab.json](real-ab/ab.json)
