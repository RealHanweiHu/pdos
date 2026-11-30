# 阿里云百炼 Qwen Embedding + Reranker 实测与 OpenAI 横向对比报告

- **日期**：2026-11-29
- **端点与网络**：阿里云百炼华北 2（北京）境内直连（无代理）
  - Embedding：`https://dashscope.aliyuncs.com/compatible-mode/v1/embeddings`
  - Reranker：`https://dashscope.aliyuncs.com/compatible-api/v1/reranks`
- **凭据**：经 `LocalKeychainKms` 解析 `acs:kms:local:0:secret/pdos-dashscope-api-key`（无密钥落盘）
- **测试环境**：隔离 `pdos_test`（PG16 + `pgvector 0.8.6`，迁移头 `s0_0952`），独立新建合成租户，与 [OpenAI `text-embedding-3-large` 实测](../embedding-text-embedding-3-large-20261129/result.md) 使用完全相同的 24 份文档、28 道官方检索题、4 组跨词语义改写与 D550 记忆情景用例
- **原始结构化结果**：[result.json](result.json)

---

## 1. 接口兼容性实测发现

| 模型 | 维度行为 | 单批上限（PDOS 现为 `MAX_BATCH=16`） | 现行代码直接兼容 |
| --- | --- | --- | --- |
| `qwen3.7-text-embedding` | 支持 `dimensions=1536` | **支持 `batch=16`** | **是（零改动直通）** |
| `text-embedding-v4` | 支持 `dimensions=1536` | **上限 `10`**（`batch=16` 返回 `400 InvalidParameter`） | 需先将批次上限调整至 `≤10` |
| `qwen3.7-text-embedding-flash` | 请求 `1536` 时固定返回 `1024` 维 | 未测满批 | 配置维度须填 `1024` |
| `qwen3.7-text-rerank` | `/compatible-api/v1/reranks` `200 OK` | 单次 Top-10 候选正常 | 需新增独立 Reranker 适配层（当前设计未内置） |
| `qwen3-rerank` | `/compatible-api/v1/reranks` `200 OK` | 单次 Top-10 候选正常 | 同上 |

---

## 2. 官方 28 题企业检索基准横向对比（P30 Shadow）

所有混合与重排方案均严格遵循权限与编号红线：**4/4 权限负向 0 泄露**（Reranker 仅对已通过 RLS 过滤的候选重排）、**4/4 精确编号通道优先保留**、Exact 与 Iterative HNSW Top-5 一致。

| 方案 | Hits@5 | Macro Recall@5 | MRR | `QUA-04` 排名 (`issue`, `lab`) | 查询嵌入 p50/p95 | 精排 p50/p95 | 端到端 p50 | 出站 |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- |
| 纯关键词（现默认） | 27/28 | 97.92% | 0.9792 | `#1, #10` | — | — | ~41 ms | 本地 SQL |
| OpenAI `text-embedding-3-large` (1536d) | 28/28 | 100.00% | 0.9792 | `#1, #5` | 526.5 / 598.8 ms | — | ~636 ms | 境外代理 |
| **百炼 `qwen3.7-text-embedding` (1536d)** | **28/28** | **100.00%** | **1.0000** | `#1, #5` | **166.3 / 267.4 ms** | — | **~287 ms** | **境内直连** |
| **百炼 `text-embedding-v4` (1536d)** | **28/28** | **100.00%** | **1.0000** | **`#1, #4`** | **164.5 / 356.1 ms** | — | **~260 ms** | **境内直连** |
| `qwen3.7-text-embedding` + **`qwen3.7-text-rerank`** | **28/28** | **100.00%** | **1.0000** | **`#2, #1`** | 166.3 / 267.4 ms | **165.0 / 319.2 ms** | **~452 ms** | **境内直连** |
| `qwen3.7-text-embedding` + `qwen3-rerank` | 28/28 | 100.00% | 1.0000 | `#1, #2` | 166.3 / 267.4 ms | 200.5 / 270.7 ms | ~487 ms | 境内直连 |
| `text-embedding-v4` + **`qwen3.7-text-rerank`** | **28/28** | **100.00%** | **1.0000** | **`#2, #1`** | 164.5 / 356.1 ms | **162.9 / 241.3 ms** | **~423 ms** | **境内直连** |

---

## 3. 跨词语义改写探测（4 题，显著换说法）

| 题号 | 目标文档 | 纯关键词 | OpenAI 3-large | `qwen3.7-embed` | `embedding-v4` | **`+ qwen3.7-rerank`** | **`+ qwen3-rerank`** |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `SEM-01` | `qua_lab_report` | 未命中 | #4 | #3 | #3 | **#1** (`0.749`) | **#1** (`0.576`) |
| `SEM-02` | `eng_pilot_archive` | #8 | #3 | #3 | #3 | **#1** (`0.838`) | **#1** (`0.490`) |
| `SEM-03` | `eng_thermal_report` | #4 | #2 | #3 | **#1** | **#1** (`0.952`) | **#1** (`0.506`) |
| `SEM-04` | `eng_shield_trial` | #2 | #1 | #1 | #1 | **#1** (`0.400`) | **#1** (`0.355`) |

- **`qwen3.7-text-rerank` 4/4 全部精准推至第 1 名**，且正负样本相关性分差明显优于 `qwen3-rerank`，时延也更低（p50 `163–165 ms` vs `193–201 ms`）。

---

## 4. 全链路与 D550 记忆情景向量验证（`qwen3.7-text-embedding`）

- **企业后台索引全链路**：T1 预览确认 → `EmbeddingActivities.plan` / `embed` 分 2 批（16 + 8）完成 24 篇文档向量化，耗时 **3.19 秒**，消耗 **5,081 input tokens**（比 OpenAI 的 6,471 tokens 少 21.5%），实扣 `382 micro-USD`（`held = 0`），幂等重放 **0 额外调用**。
- **D550 记忆情景向量（`owner_session`）**：正常会话实嵌 `25 tokens` 落库，私有上下文会话严格排除；零共同关键词查询“哪几家打气筒厂商的成本和发货周期对比”由纯关键词 **0 命中** 变为向量融合 **1/1 命中目标情景**。
- **精排 Token 成本参考**：Top-10 候选单次精排平均约 `2,213` tokens（32 题合计 `70,820` tokens），按百炼 ¥0.5 / 百万 tokens 估算约 **¥0.0011 / 次查询**。

---

## 5. 选型建议

1. **首选 Embedding**：**阿里云百炼 `qwen3.7-text-embedding`（1536 维）**（或把 `MAX_BATCH` 调为 `10` 后选用 **`text-embedding-v4`（1536 维）**）。相比 OpenAI `text-embedding-3-large`：中文 MRR 更高（`1.0000` vs `0.9792`）、境内直连快 3 倍（`~165 ms` vs `~527 ms`）、无跨境出站合规压力、综合费用低一半以上。
2. **Reranker 结论**：**`qwen3.7-text-rerank`** 在跨词查询与多证据排序（`QUA-04` 双目标进 Top-2、`SEM-01~04` 全部 #1）上收益明确且仅增 `~165 ms` 与 ¥0.001/次，值得作为下一阶段可选精排层纳入（须保留 RLS 过滤后重排、精确编号优先、P26 出站审计与费用预算控制）。
