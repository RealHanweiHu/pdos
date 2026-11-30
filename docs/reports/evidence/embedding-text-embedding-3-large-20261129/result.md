# OpenAI `text-embedding-3-large`（1536 维）实测与 P30 Shadow 对比报告

- **日期**：2026-11-29
- **模型与维度**：`text-embedding-3-large`，`dimensions = 1536`（命中 `s0_0836` 部分 HNSW 索引集合 `HNSW_DIMENSIONS`）
- **端点与出站**：`https://api.openai.com/v1/embeddings`，经宿主 `egress_for` 代理 `http://127.0.0.1:7897`（本轮新增 `OpenAIEmbeddingClient` 宿主代理支持，保留 `trust_env=False`）
- **凭据与计价**：经 `LocalKeychainKms` 解析系统既有 OpenAI 凭据槽位（无密钥落盘）；按 OpenAI 标准价卡 `$0.13 / 1M input tokens`、`output = 0`、`request_fee = 0` 计费
- **测试环境**：隔离 `pdos_test`（PG16 + `pgvector 0.8.6`，迁移头 `s0_0952`），独立新建合成租户，零改动预览或生产数据
- **原始结构化结果**：[result.json](result.json)
- **前置代码验证**：`ruff check` 0 错；`test_egress_proxy.py` + 4 套嵌入无库单测共 **89/89 通过**

---

## 1. 企业资料后台索引全链路（Part A）

- 注册 `docs/evaluations/xiaopai-v0/corpus.json` 全部 **24 份合成文档**并完成关键词投影。
- 通过真实 HTTP T1 命令接口（`/commands/preview` → `/commands`）保存并启用 `EmbeddingProfile`（`data_categories = ["internal", "owner_session"]`，租户预算 `$5.00`）。
- 经 `EmbeddingActivities.plan` + `EmbeddingActivities.embed`（注册执行图内）实际分 **2 批（16 + 8 篇）** 调用 OpenAI：
  - Batch 1：`req_234b3bb4072f4e23ace703ebc86811f6`，16 源 / 4,327 字符 / **4,276 input tokens**，预留 `1,414` → 实结 **`556 micro-USD`**；
  - Batch 2：`req_222b0cf24d824f198e77031e8e61d662`，8 源 / 2,273 字符 / **2,195 input tokens**，预留 `774` → 实结 **`286 micro-USD`**；
  - 总计：**6,471 input tokens**，总耗时 **4.28 秒**，租户预算实扣 **`842 micro-USD`（`$0.000842`）**、`held = 0`；
  - `enterprise_chunk_embeddings` 写入 **24 条 1536 维单位向量**；
  - 幂等重放两批次均返回 `replayed = true`，**0 次额外 OpenAI 调用**。

---

## 2. P30 Shadow 对比：28 题企业检索基准（Part B）

使用官方 `docs/evaluations/xiaopai-v0/questions.json`（24 正向 + 4 权限负向）与 `tools/xiaopai_recall_metrics.py` 同题计分：

| 指标 | 纯关键词（当前默认） | 混合 RRF（`text-embedding-3-large` 1536d） | 变化 |
| --- | ---: | ---: | --- |
| Hits@5 | 27 / 28 | **28 / 28** | **+1** |
| Macro Recall@5 | 97.92% | **100.00%** | **+2.08 pp** |
| Micro Recall@5 | 96.43% | **100.00%** | **+3.57 pp** |
| Macro / Micro Recall@10 | 100.00% | 100.00% | 持平 |
| MRR | 0.9792 | 0.9792 | 持平 |
| 权限负向（4 题） | 4 / 4 通过（0 泄露） | **4 / 4 通过（0 泄露）** | 持平 |
| 精确编号通道（4 题） | 4 / 4 命中 | **4 / 4 保留** | 持平 |

- **唯一排名变化**：长期缺口题 **`QUA-04`**（“我们这批裂纹是不是因为料太湿？…” 找含水率实验室报告 `qua_lab_report`）由 **第 10 名升至第 5 名**，其余 27 题零回退。
- **时延观测（28 题）**：
  - 纯关键词 SQL：p50 `41.1 ms` / p95 `65.2 ms`
  - OpenAI 单次查询嵌入（经本机代理）：p50 `526.5 ms` / p95 `598.8 ms`
  - 混合检索 SQL（含 RRF）：p50 `109.1 ms` / p95 `138.1 ms`
  - 混合端到端约 `0.64–0.74 s`（满足秒级交互目标）。

---

## 3. 跨词语义改写与记忆情景向量实测（Part C / D550）

### 3.1 企业文档语义改写（4 题，与原文措辞显著不同）

| 题号 | 问法 | 目标文档 | 关键词排名 | 混合 RRF 排名 |
| --- | --- | --- | ---: | ---: |
| SEM-01 | 塑料颗粒水分超标导致外壳开裂的化验数据是多少 | `qua_lab_report` | **未命中** | **#4** |
| SEM-02 | 极寒环境下密封件漏风的历史教训总结 | `eng_pilot_archive` | #8 | **#3** |
| SEM-03 | 设备长时间运行后发烫升温的实测表现 | `eng_thermal_report` | #4 | **#2** |
| SEM-04 | 电磁干扰金属罩临时打样结果 | `eng_shield_trial` | #2 | **#1** |

### 3.2 记忆情景向量（D550：`owner_session`）

- 正常会话（“比较三家气泵供应商的报价和交期”）经 `vectors.execute` 真实嵌入并写入 `memory_episode_vectors` 与 `memory_embedding_calls`（`provider = "openai"`、`state = "completed"`、`18 input tokens`、实扣 `3 micro-USD`）；私有上下文会话（“私有提案的保密报价方案”）被严格排除，零出站。
- 零共同关键词查询“哪几家打气筒厂商的成本和发货周期对比”：
  - 纯关键词召回：**0 条命中**；
  - 混合融合召回（`channels = ["keyword", "vector"]`）：**命中目标情景（1 / 1）**。

---

## 4. 总费用与边界说明

- **本轮总用量**：企业索引 `6,471` + 记忆索引 `18` + 33 次查询向量 `1,452` = **7,941 input tokens**，总计约 **`$0.00103`（< 1 分人民币）**；租户预算最终 `spent = 845 micro-USD`、`held = 0`。
- **边界声明**：本轮为隔离合成租户实测，不构成真实业务数据出站授权、生产启用或 golden-case 资格；当前 `assistant.search` 宿主生产默认仍保持关键词检索，待决定是否在预览/生产接线 `embedding_query`。
