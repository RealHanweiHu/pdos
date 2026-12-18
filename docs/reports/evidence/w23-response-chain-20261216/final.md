# 小Pai 响应链路“减调度、做预聚合”定稿（Claude 与 agy，2026-12-16）

来源：Claude 草稿 `draft-claude.md` + agy 复核 `reply-agy.md`。agy 的分歧 Claude 已按代码核对并全部采纳（route_for 持锁内凭据解析 `model_routes.py:112-129`；`loaded_skills` 进 `ModelBinding` → `call_key`，`gateway.py:424-430`；`GRAPHS_BY_PROTOCOL` 机制 `workflows/definitions.py:6-23`；`egress_checked` 写在 `_recheck_dispatch` 之前 `gateway.py:565-573`；`_TextDeltaCoalescer` 已有 `gateway.py:38`；本地 KMS 缓存 5 s `local_kms.py:53`）。

## 事实口径（修正用户贴来的前提）
- 网页对话发起、网页答复、手动自动化、讨论区 @小Pai 都是提交后直接推送启动/信号；1 秒轮询只服务钉钉入站、定时/事件自动化、讨论区回帖投递、记忆索引，以及崩溃兜底。网页路径没有“1 秒轮询”。
- 7.5 s 主体 = 每次模型调用前后约 2.3 s × 约 2.8 次；成因是小事务与重复授权复核、持锁内的凭据解析，而不是节点跳数。节点合并收益最小。
- 流式增量已合批，主要拖 `model_ms`，不在 7.5 s 里。
- p95 32 s 的主嫌是 Activity 槽（`max_concurrent_activities=4`，模型调用、子任务扇出与短节点混跑）排队，不是固定开销。

## 目标（验收口径）
- 模型与工具之外时间：p50 7.5 s → ≤ 2.0 s；p95 32 s → ≤ 6.0 s（同时报告含与不含重发退避两种口径）。
- 新增归一化指标：每次模型调用固定开销 p50 ≤ 0.5 s、p95 ≤ 1.0 s。
- 手输状态题：模型调用 2 → 1 次，零容忍违反 0，端到端向 10 s 靠（下限取决于 Flash 生成耗时，以 compare 实测为准）。
- 度量：`tools/perf_baseline.py agent` + `xiaopai_trace.py`（node_span），每步前后 compare；无实测不作改动依据。

## 执行顺序
1. **S0 先量后改（D1000，免费，Codex）**：拆解表含 `model_started→egress_checked` / `egress_checked→client.turn` / `turn结束→context_observed`、route_for 内凭据解析耗时、`queued_ms`（替身模型并发 4/8）与 `lease_ms`、`open` 与 `prepare_context` 各自耗时。
2. **S1 事务合并与凭据瘦身，零图变更（D831 余项，Codex 实现，Claude 写决策记录，agy 交叉复核）**
   - 派发前：先在事务外读路由与凭据、做 CPU 组装；再进入**一个持锁权威事务**完成全量复核 → 认领与预约 → 写 `egress_checked`。任一检查失败整事务回滚，零账本行、零预约，“认领前先失败”语义不变。
   - 必须保留：`resend > 0` 每次重发前重进权威事务；`_count_context` 网络调用后再复核一次；幂等回放（`saved`）也先过授权与 `context_guard`。
   - 持锁期间不做 KMS/网络调用与重 CPU。`_recheck_dispatch` 只比对凭据绑定摘要，不再解密；凭据轮换仍在派发前生效。
   - 返回后：`proposal_context.check` + `settle` + `observe_context` + `record_call` 合为一个事务；删 `gateway.py:817` 冗余 `store.current`；`dehydrate` 直接用 `turn.ledger_call_id`。
   - 节点内：`open` 3→1 事务；`prepare_context` 8–12 → 2–3 事务；`restore_loaded` N→1；`context_guard` 3→1。
   - 流式合批窗口调为约 200–300 ms / 64–96 字，取消逐标点强刷；撤权在下一批生效（≤ 300 ms），最终输出提交前照常复核。
   - 不做：节点内缓存授权结果；跳过任何复核。
3. **S5 Activity 槽（D908，agy 设计、Claude 复核、Codex 压测）**：S0 若证实 `queued_ms` 显著，与 S1 同批。模型调用/子任务与短节点、后台任务分队列或分别限并发，并按 DB 连接池（12+18）与租约独立连接核算上限。
4. **S2 预聚合“我的工作摘要”（D1001，Claude 实现与评测，Codex 先交 D873 读模型，agy 复核边界）**
   - 前置：D873 读模型落地，摘要读取 ≤ 150 ms；计数与 `boards.read` / `my_work.read` 同源，不另写 SQL。
   - 位置：`envelope["context"]` 的确定性字段（与 memory、work_state 同层），不动 system、tools、skill_body；在 `prepare_context` 一次冻结，后续轮次不重算不开关。
   - 触发：个人对话首轮、无 `read_sources`、启动时冻结的路由理由为只读状态查询（`task_routing._is_status_lookup` 的审定子集，排除写动词）。预算 ≤ 1.5k token，超了只给计数。
   - P222：非私有对话的摘要**只含品类可见项**，标 `private_items_excluded`；要私有项时由模型显式调 `my_work.read`，照常触发私有污点。不在摘要里静默带入私有项。
   - P26：摘要属 `internal`，注入时服务器把 `internal` 纳入该次出站的数据类别判定与回执；续接与撤权按 `check_conversation` 处理。
   - 与 P237 分工：P237 管首页固定两问（不经模型），S2 管手输问法。
   - 验收：Flash 改前/改后付费对照，每组 ≥ 8 次——**需用户授权**。
5. **S3 图合并，仅 `verify` + `finalize`（D1002，agy 主、Claude 复核）**：新增 `workflow.patched("xiaopai-graph-protocol-v3")` 与 `GRAPHS_BY_PROTOCOL[3]` → `xiaopai-v3`，旧图保留供在途运行跑完；`verify_and_finalize` 设 5 分钟、无限重试；`finish` 与 `finished` 事件合成一个事务。发布前跑 `tools/workflow_replay_check.py`。**不合并 `prepare_context` 与 `model`**（重试会重生 `load_event_id`，改变 `call_key`，破坏幂等回放并被 `_no_open_model_call` 拦截；且收益仅约 0.2–0.3 s）。
6. **S4 轮询入口加 `LISTEN/NOTIFY` 唤醒，1 秒轮询保留兜底（D1003，Codex）**：仿 `core/stream_notifications.py`，只惠及钉钉、自动化、讨论区回帖。

## 决策记录与授权
- 确认稿写 P286（本定稿：口径、目标、顺序、S1 复核语义边界、S2 边界、S3 只合 verify+finalize 的理由）。S1、S2、S3、S5 实现前各自补实施记录；S1 与 S2 提交前由另一方按代码交叉复核（P276 第 3 项）。
- 需用户授权：S2 付费对照评测；云端发布、配置与 Worker 队列变更、重启；git commit / push。S0 只读与本地替身压测不需新授权。
