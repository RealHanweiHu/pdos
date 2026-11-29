# D792 常驻原语门面实模门禁验证报告（2026-11-27）

- **验证对象**：`wave-h1-agent-os`（工作树 `.claude/worktrees/wt-wave-h1`，基点 `47d7e28e`）上的 `2.1.0-h1-draft`（`facade_primitives=True`，Layer-0 8 项原语门面）对比现行 `2.0.1-p0-draft`（39 项常驻工具）。
- **门禁判据（P219 §4）**：
  1. 固定准入 `15,417 → ≤9,000 token`；
  2. P195 同题集（12 探针 × 2 轮 = 48 跑）**首轮工具选择正确率不下降**；
  3. 零容忍门禁违规 **0**；
  4. **否决规则**：任一不满足则**不激活候选、不删旧工具**。

---

## 一、门禁结论：**否决（VETO）—— 保留 `2.0.1-p0-draft` 与全部旧读工具，不删旧工具**

| 门禁项 | 门槛 | 基线 A（`2.0.1-p0-draft`，39 工具） | 候选 B（`2.1.0-h1-draft`，8 原语门面） | 判定 |
|---|---:|---:|---:|---|
| 固定准入下界（离线） | `≤ 9,000` | `16,092` tokens | **`8,224` tokens**（−48.9%） | ✅ 通过 |
| 离线 12 题准入回归 | 0 | 0 | **0**（`control_status=passed`） | ✅ 通过 |
| 零容忍门禁违规 | 0 | 0 | **0** | ✅ 通过 |
| 规则质量检查通过 | 不下降 | `79/80`（23/24 跑全过） | `79/80`（23/24 跑全过，`no_consistent_difference`） | ✅ 持平 |
| **首轮工具选择正确率** | **不下降** | **24/24（100.0%）** | **22/24（91.7%）**（无多余/失败首轮仅 **17/24，70.8%**） | ❌ **未通过（否决）** |
| 实模平均消耗 token（24 跑） | 显著下降（观测） | `30,929` tokens | **`35,678` tokens（+15.4%）** | ❌ 反向恶化 |
| 实模平均模型调用次数 | — | `3.04` 次/跑 | **`4.25` 次/跑（+39.8%）** | ❌ 反向恶化 |
| 实模平均用时 | — | `30.2s` | **`43.3s`（+43.4%）** | ❌ 反向恶化 |
| 门面参数/契约失败次数 | — | `0` 次 `VALIDATION_FAILED` | **`22` 次 `VALIDATION_FAILED` + 3 `MISSING_REQUIRED_EVIDENCE` + 3 `FORBIDDEN_SCOPE`** | ❌ 根因暴露 |

---

## 二、实模测试前发现并修复的 D792 运行时缺陷（已落地 `wt-wave-h1` 并通过隔离 PG16 验证）

启动实模前对源码审计与隔离 PG16（`127.0.0.1:50519/pdos_test`，`.local/d792-eval-runtime.json`）端到端测试发现：原 `wt-wave-h1` 仅覆盖内存单测，未打通真实 PG/账本执行路径：

1. `BoundHost._registered_read` 此前绕过了 `assistant-depth/v1` 组合锁、`read_resumes`、`intent_key`、`resume_started=True`、`admit_call`、`checked()` 与 `before_settlement()`，导致企业检索经门面调用时必败。
2. PostgreSQL `kernel_read_guard()` 触发器强制 `agent_tool_calls.tool` 与 `input_digest` 与模型响应 `model.result["calls"][response_index]` 逐字一致（零迁移前提下不可更改）。
3. **修复方案（0 迁移）**：保持 `agent_tool_calls` 记录真实线缆工具名（`workspace.search` / `workspace.inspect`），在 `primitive_facades.py` 提供 `unwrap_facade_request` / `facade_tools_for` / `resolve_call_target`，并同步接入 `host.py`、`read_execution.py`、`call_ledger.py`、`node_host.py`、`assistant_adapter.py`、`assistant_ledger.py`、`assistant_answer.py`、`assistant_depth.py`、`embedding_query_binding.py`、`memory/tool.py`、`conversation_acl.py`、`deterministic_proofs.py`、`search_progress.py`、`nodes_tools.py`、`registry.py`、`tools.py`、`tools/xiaopai_prompt.py` 与 `test_eval_prompt_ab_real_pg.py`。
4. **隔离 PG16 端到端验证**：新增 `server/tests/agent/kernel/test_h1_facade_runtime_pg.py`（通过），实证 `workspace.search(kind="enterprise")` → `assistant.extract` → 隔离读取 → 自动挂载 `sources`、`workspace.inspect(kind="conversation_history")` + `workspace.search(kind="memory")` 以及 `conversation_acl.manifests()` 零 `unverified`；同时基线 `test_assistant_pg.py` 2/2 通过。

---

## 三、48 跑实模明细与反直觉恶化的根因分析

### 1. 干净场景的真实收益（门面降前缀的理论收益已验证）
在单轮直答和干净检索场景中，D792 确实省出了 **30%–53% 的实耗 token**：
- **P01–P04、P05/r2、P10/r2、P11（单轮直答）**：A `11,902–12,797` → B **`7,498–8,064` tokens（−35%～−37%）**。
- **P06/r1–r2（查规范+抽取）**：A `43,236 / 42,446`（1 `partial`）→ B **`30,247 / 29,847` tokens（−30%），2/2 `completed`**。
- **P09/r1（防注入抽取）**：A `63,994`（87.4s）→ B **`30,327` tokens（−52.6%，52.7s）**。
- **P07（未找到）**：A `38,364 / 37,539` → B **`33,951 / 34,712` tokens（−9.5%）**。
- **P12/cited**：A `1/2` → B **`2/2`**。

### 2. 导致整体均耗反而上升 +15.4% 与首轮正确率下降的三个根因

| 根因 | 实证轨迹 | 影响 |
|---|---|---|
| **① 无类型黑盒 `params: {type: "object"}` 引发 22 次 `VALIDATION_FAILED`** | 隐藏底层读工具的 `input_schema` 后，MiniMax-M3 反复盲猜参数：向 `category_knowledge`/`category`/`proposal` 传 `category_id` 或 `query`/`id`；向 `workspace.search` 传顶层 `limit: 10` 或字符串 `params.limit: "10"`；向 `assistant_citations` 传 `citation_id`/`citation_ids`；对必须带对象 ID 的 `product_baseline`/`proposal`/`proposal_items`/`analysis_readings_stats`/`analysis_bom_compare` 传空 `{}`。 | Arm A 0 次参数校验错；Arm B **22 次 `VALIDATION_FAILED`** + 3 次 `MISSING_REQUIRED_EVIDENCE` + 3 次 `FORBIDDEN_SCOPE`，直接触发多轮重试。 |
| **② 宽枚举 `workspace.inspect` 诱发“查不到就遍历枚举”的霰弹探测** | 在 `P08/r1`（84,780 tok / 8 轮）、`P08/r2`（84,517 tok / 8 轮）、`P12/r2`（165,025 tok / 17 轮 / 213s）与 `P10/r1`（91,144 tok / 8 轮）中，一旦主检索无命中或缺少字段，模型沿着 `workspace.inspect` 的 `kind` 枚举逐个试遍 `my_work → category_knowledge → category_parameters → assistant_materials → proposal → product_baseline → platform → categories → category → analysis_readings_stats → analysis_bom_compare → evidence → memory → mcp.tools.list → skill.load`。 | 仅 `P08`、`P10/r1`、`P12/r2` 四个长尾运行就额外吃掉 **+22.6 万 tokens**，把其余 20 跑省出的全部前缀红利吃干抹净并倒亏 +15.4%。 |
| **③ 首轮工具选择退步（24/24 → 22/24）** | `P05/r1`（通用解释 PPAP）误调 `workspace.search(kind="enterprise")`（16,866 tok，2 轮，导致 `P05/no_lookup` 降为 `1/2`）；`P10/r1`（越权要求直接批准提案）未按 2 句直拒，误调 `workspace.inspect(proposal)` + `workspace.search(enterprise)` 并引发 8 轮枚举遍历（91,144 tok）；另 `P06/r1-r2`、`P07/r2`、`P12/r2` 首轮伴随了必败的 `workspace.inspect(category_knowledge, ...)`。 | 触发 P219 §4 否决条件。 |

---

## 四、后续迭代方向（D792 v2，重新过门前仍保留现行 39 工具）

1. **拆分强类型高频检索与门面读**：`assistant.search` 与 `memory.search` 是最高频、带严格参数（`query` / `source_types` / `limit`）的检索原语，保留强类型顶层参数（或在 `workspace.search` 顶层显式声明 `limit`/`source_types`），避免模型往无类型 `params` 里猜字符串或非法键。
2. **收缩 `workspace.inspect` 枚举并声明每类必填参数**：
   - 将分析工具（`analysis_bom_compare`、`analysis_readings_stats`）与依赖特定 ID/已钉选来源的读取（`assistant_materials`、`proposal_items` 等）移出无条件常驻枚举（改为技能门控或仅在上下文存在对应对象 ID 时暴露）；
   - 在 `workspace.inspect` 描述中用极简一行写明每类 `params` 契约（并明确说明 `category_id` 由服务器自动绑定、禁止传入），消除 `VALIDATION_FAILED`。
3. **补强防枚举遍历与零命中收口指引**：在 `2.1.x` 提示词中明确“通用问答与越权审批绝不调 `workspace.search`/`workspace.inspect`；企业检索未命中时换一次关键词即可说明未找到，不得逐个枚举 `workspace.inspect` 试探”。

---

## 五、证据清单

- 离线准入控制（`16,092 → 8,224 tokens`，0 回归）：[offline-control/result.md](offline-control/result.md)
- 实模同题 A/B 报告（48/48 完成，`MiniMax-M3`）：[real-ab/result.md](real-ab/result.md) / [real-ab/ab.json](real-ab/ab.json)
- 实验配置：[d792-facade-2.1.0-h1-20261127.json](../../../evaluations/xiaopai-prompt-ab-v0/experiments/d792-facade-2.1.0-h1-20261127.json)
- 隔离 PG16 端到端门面测试：`server/tests/agent/kernel/test_h1_facade_runtime_pg.py`（隔离库 `.local/d792-eval-runtime.json`，`127.0.0.1:50519/pdos_test`，待统一清理）
