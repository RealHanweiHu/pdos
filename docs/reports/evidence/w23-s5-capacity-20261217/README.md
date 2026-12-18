# P288 S5（D908）Worker Activity 容量方案设计与原型对照

2026-12-17，工作树 `w23-s0`（基于 `9782d6ee`）。仅本地原型与隔离库压测；未提交、未调用真实模型、未改动主检出与云端环境。原型完整补丁见 [prototype.diff](prototype.diff)，原始实测数据见 [data/](data/)。

---

## 结论摘要

1. **选定方案**：**同进程三队列多 Worker（`main` 短交互 / `model` 长模型调用 / `background` 后台任务）+ 确定性 `WorkflowOutboundInterceptor.start_activity` 路由 + 每车道独立 `ThreadPoolExecutor`**。全部 21 个工作流仍留在 `pdos-next-domain-v1`，小Pai 主图与子图严格经 Temporal 官方 `LangGraphPlugin` 运行（符合不可协商项 6）。
2. **默认上限**：`PDOS_WORKER_ACTIVITY_THREADS=4`（短交互主队列）、`PDOS_WORKER_MODEL_SLOTS=8`（模型调用队列）、`PDOS_WORKER_BACKGROUND_SLOTS=2`（后台队列），总计 **14 槽**；另提供 `PDOS_WORKER_SPLIT_QUEUES=1` 开关（置 `0` 可零代码退回单队列）。
3. **597 ms 根因**：不是连接池竞争（`pool_acquire` 中位 0.2–0.3 ms、阻塞 0 次），也不是测量噪声；**约 85%–90% 来自 8 线程齐发锁步数据库突发导致的 PostgreSQL 查询与 WAL 提交竞争**（单次 `model` 节点含 246.5 条 SQL、32.5 次提交，8 线程同步撞库使 `exec_wall` 升 +1100 ms、`commit_wall` 升 +82 ms），**约 6%–10% 来自 CPython GIL / 线程调度等待**（`py_gil_sched_wait` 升 +87 ms）。将发起错开 0.4 s 后 `exec_wall` 立即回落 723 ms、GIL 等待回落 156 ms。
4. **混合负载实测（每批 8 个两轮小Pai + 10 个并发后台任务，各 3 批共 24 次小Pai + 30 次后台）**：
   - **现状 4 槽（`baseline_4`）**：单节点 `queued_ms` **1854 / 9651 ms**，小Pai 端到端 **42.91 / 47.04 s**。
   - **全局 8 槽（`global_8`）**：后台仍抢槽，单节点 `queued_ms` **5 / 2606 ms**（`open` 1131/3314 ms、`tools` 495/2874 ms、`model` 14.5/3037 ms），小Pai 端到端 **25.44 / 27.02 s**。
   - **本方案默认（`split_4_8_2`）**：单节点 `queued_ms` **3 / 49 ms**（`model` 3.6/7.1 ms、`tools` 3.6/35.4 ms），小Pai 端到端 **22.32 / 23.93 s**（比现状少 **20.59 / 23.12 s**，比全局 8 槽再少 **3.12 / 3.10 s**），业务池阻塞 **0 次**，PG 实测总连接峰值仅 **34**；后台 30 个任务全部正常完成（8.3 / 15.5 s）。
   - **纯 8 并发无后台对照（`split_4_8_2_pure`）**：因短队列 4 槽对 8 齐发形成天然两波错峰流水线，端到端 **21.70 / 22.84 s**、固定开销 **2007 / 2542 ms**，**反而比 S0 全局 8 槽（24.10 / 25.64 s，固定开销 2508 / 2922 ms）快 2.39 / 2.81 s、固定开销低 501 ms**。

---

## 一、8 槽固定开销上升 597 ms 的根因实测

### 1.1 先看 S0 已有数据的线索

回顾 S0 表 E 与 8 槽对照：

- 并发 1 / 4 槽（活跃 DB 线程 = 1）：固定开销 **1569 / 1896 ms**
- 并发 4 / 4 槽（活跃 DB 线程 = 4，齐发锁步）：固定开销 **2089 / 2774 ms**（相对并发 1 已升 **+520 ms**）
- 并发 8 / 4 槽（活跃 DB 线程仍被 4 槽封顶在 4，且排队打散了齐发）：固定开销 **1911 / 2356 ms**
- 并发 8 / 8 槽（活跃 DB 线程 = 8，齐发锁步）：固定开销 **2508 / 2922 ms**（相对 4 槽升 **+597 ms**）

同时，在 S0 原始 `load.jsonl` / `slots8.jsonl` 中，所有节点的节点体耗时均随同时活跃线程数单调上升（`prepare_context` 1396 → 1824 ms、`tools` 1245 → 1795 ms、`verify` 526 → 822 ms、`finalize` 484 → 634 ms），而业务池 `_do_get` 始终 0.006 / 0.012 ms、阻塞 0 次。

### 1.2 定向拆解实验（`wall` vs `thread_time` vs SQL `execute` / `commit` vs PG 容器 CPU）

在隔离库 `127.0.0.1:57764/pdos_test`（5 vCPU Docker 容器）上，对 `xiaopai.model` 扣除 5 s `turn` 休眠后的净节点耗时 `model_net_wall` 按五组对照拆解（每组 2 批，原始 JSON 见 [diag_s4_c1.json](data/diag_s4_c1.json) ～ [diag_s8_c8_stagger.json](data/diag_s8_c8_stagger.json)）：

- `exec_wall`：SQLAlchemy `before_cursor_execute → after_cursor_execute` 墙钟累计（`psycopg` 在等待 PG 返回时释放 GIL）
- `commit_wall`：`Connection._commit_impl` 墙钟累计
- `db_io_wait`：`(exec_wall + commit_wall) - (exec_cpu + commit_cpu)`，即纯等待 PostgreSQL 与回环网络时间
- `py_cpu`：扣除数据库执行与提交后的 `time.thread_time()` 纯 Python CPU 耗时
- `py_gil_sched_wait`：`py_wall - py_cpu`，即数据库调用外线程可运行但未获 CPU 的时间（CPython GIL 等待 + OS 调度抢占）

| 对照组（均为两轮，每批 `turn` 休眠 5 s） | 同时非休眠活跃线程（中位 / 峰值） | `model_net_wall`（p50 / p95） | `exec_wall`（246.5 条 SQL） | `SELECT` 墙钟 | `commit_wall`（32.5 次提交） | `db_io_wait`（PG 等待） | `py_wall` | `py_cpu` | `py_gil_sched_wait` | `pool_wall` | PG 容器整批均 CPU |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `s4_c1`（4 槽，并发 1） | 1.0 / 1 | **1497.9** / 1742.8 | **873.9** | 705.3 | **66.1** | **862.8** | 538.0 | 319.1* | 163.9 | 0.7 | 8.9–9.3% |
| `s4_c4`（4 槽，并发 4 齐发） | 2.5 / 4 | **2089.8** / 2812.6 | **1564.4** | 1403.8 | **124.6** | **1685.7** | 349.9 | 160.9 | 184.0 | 0.2 | 15.6% |
| `s4_c8`（4 槽，并发 8 齐发） | 2.0 / 4 | **1970.4** / 2638.4 | **1369.8** | 1191.7 | **106.4** | **1427.4** | 450.3 | 192.7 | 264.6 | 0.3 | 15.6–16.7% |
| `s8_c8_lockstep`（8 槽，并发 8 齐发） | 4.5 / 8 | **3329.2** / 3686.9 | **2470.0** | 2142.4 | **188.2** | **2788.0** | 496.6 | 143.7 | **351.7** | 0.2 | 23.2–27.1% |
| `s8_c8_stagger`（8 槽，并发 8，间隔 0.4 s） | 4.0 / 6 | **2366.6** / 2741.2 | **1747.0** | 1588.0 | **137.0** | **1892.3** | 366.8 | 150.7 | **195.7** | 0.2 | 23.1–23.9% |

\* 注：`s4_c1` 仅 4 次调用，首轮包含冷模块/ORM 缓存预热，`py_cpu` 略高；热态下各组 `py_cpu` 稳定在 144–193 ms。

### 1.3 根因结论与对槽数上限的约束

1. **主因（约 85%–90%）：PostgreSQL 锁步并发查询与 WAL 提交饱和**。
   - 对比 `s4_c8` 与 `s8_c8_lockstep`，净节点耗时增加 +1358.8 ms（S0 窄口径 `model_started → context_observed` 对应 +597 ms），其中仅 `exec_wall` 就增加 **+1100.2 ms**（`SELECT` 增加 +950.7 ms，主要是大量 RLS 策略查询与共享租户/品类元数据的重复规划执行），`commit_wall` 增加 **+81.8 ms**（8 线程 × 32.5 次提交 ≈ 260 次同步提交在 ~2 s 窗口内争用 WAL flush），`db_io_wait` 净增 **+1360.6 ms**。
   - 整批 23 s 内含两次 5 s 空闲休眠（约 10 s 零数据库负载），PG 容器整批均 CPU 达 25% 以上，说明在 ~2–3 s 的同步 DB 突发窗口内 5 vCPU 已被打满。
   - 关键反证 `s8_c8_stagger`：同样 8 槽、8 并发、总工作量完全相同，仅将发起错开 0.4 s 避免 8 线程同时撞库，`exec_wall` 立刻下降 **723 ms**、`commit_wall` 下降 **51 ms**、`py_gil_sched_wait` 下降 **156 ms**，端到端缩短 **4.0 s**。
2. **次因（约 6%–10%）：CPython GIL / 线程调度竞争**。
   - 齐发突发窗口内 `py_gil_sched_wait` 从 264.6 ms 升至 351.7 ms（+87.1 ms），错峰后回到 195.7 ms。因为纯 Python CPU 仅占单次调用 ~150 ms（< 10%），GIL 不是主导瓶颈，但若在单进程同时放开 16–32 个 CPU/DB 密集线程仍会放大抖动。
3. **已排除**：业务连接池竞争（`pool_wall` 中位 0.2 ms，0 次阻塞）；测量噪声（各批一致且随并发单调变化）。
4. **对容量上限的直接推论**：
   - **长 I/O 等待槽（`model` 外部模型 HTTP 等待）** 在等待期间占 **0 个业务池连接、0% PG CPU、0% GIL**，只占 **1 个空闲 `run_lease` 连接**，可以按并发请求量放宽（默认 **8**，后续随 S1 减事务后可调至 **12**）。
   - **DB / CPU 密集槽（短交互节点 + 后台解析/重建/投影）** 直接冲击 PG CPU 与 WAL，**必须严格收口**（短交互默认 **4**、后台默认 **2**）。这不仅保护 PostgreSQL，还在齐发突发时天然形成两波错峰流水线，压平 `model` 入口的撞库峰值。

---

## 二、候选方案对比与选型理由

| 维度 | 方案 A：全部加槽（单队列提至 8/12 槽） | 方案 B：单队列按 Activity 类型限并发（`CustomSlotSupplier` 或 Interceptor 信号量） | **方案 C（选定）：同进程多 Worker 分任务队列（3 车道：短交互 4 / 模型 8 / 后台 2）** |
|---|---|---|---|
| **后台与小Pai 隔离** | **无隔离**：混合负载下 4–6 个原件解析/嵌入立即抢光槽位，小Pai 退化回排队（实测 `global_8` `tools` p95 仍 2874 ms、`open` 3314 ms） | **存在队头阻塞与超时隐患**：见下方 SDK 源码核验 | **完全隔离**：后台固定在独立 2 槽队列，无论积压多少文件解析/扫描/重建，小Pai 短节点与模型调用均零抢占 |
| **长模型与短节点隔离** | **无隔离**：8 个 20 s 模型调用占满后，`open`/`tools`/`verify`/`finalize`/`collect_subtasks` 全部卡死 | 同上；且单队列无法阻止长模型把 Worker 槽位占满 | **完全隔离**：`xiaopai.model` / `xiaopai-subtask.model` 在独立 8 槽队列；短节点在 4 槽主队列，永不被长模型阻塞 |
| **对 PG 突发与 GIL 影响** | 差：后台 + 8 路锁步 DB 突发叠加放大 597 ms 退化 | 中：若为避队头阻塞而调高 `max_concurrent_activities`，会在内存堆积已启动但被信号量卡住的线程 | **最优**：短交互 4 槽天然错峰 + 后台封顶 2 槽，纯 8 并发实测固定开销比全局 8 槽低 501 ms |
| **对官方 `LangGraphPlugin` 影响** | 无改动 | 不改变插件，但信号量在插件 Activity 开始后才卡住，会烧耗 45 s `heartbeat_timeout` | **完全原生兼容（不可协商项 6）**：实测 `LangGraphPlugin` 支持 `node.metadata["task_queue"]`，且 `WorkflowOutboundInterceptor.start_activity` 可统一拦截插件节点与普通后台 Activity，不改图结构、不绕过插件 |
| **`SubtaskGraphWork` 子工作流队列** | 不变 | 不变 | **子工作流本体留在 `pdos-next-domain-v1`**（不改 `dispatch_subtasks` 与子工作流历史），其 `xiaopai-subtask.model` 自动路由到模型队列，`prepare_context`/`tools`/`verify`/`settle` 留在短交互队列 |
| **在途工作流回放** | 零风险 | 零风险 | **双向无损回放（实测通过）**：Temporal SDK Core 不将 `ScheduleActivityTask.task_queue` 视为非确定性差异；无需 `workflow.patched`（避免阻塞回滚）；主队列保留全部 Activity 注册，升级前已排入主队列的在途 Activity 自动排空 |
| **单 ECS 单 Worker 进程部署** | 单进程单 Worker | 单进程单 Worker | **仍为单 ECS、单 Worker 进程**：同一进程内并发运行 3 个 `GraphWorker`，共享 1 个 Temporal Client、1 套 SQLAlchemy 连接池、1 套领域端口、1 个 `/ops/metrics` 端口和 1 套 `GracefulShutdown`（D348） |

### 为什么排除方案 B（基于 `temporalio` 1.34.0 源码核验）

1. **`CustomSlotSupplier` 无法在拉取前按 `activity_type` 限并发**：核验 `temporalio/worker/_tuning.py:78-115`，`reserve_slot(ctx: SlotReserveContext)` 在向 Temporal Server 发起 poll **之前** 调用，上下文仅含 `slot_type`、`task_queue`、`worker_identity`，**没有 `activity_type`**；只有任务已被拉出并开始计时后的 `mark_slot_used(ctx: SlotMarkUsedContext)` 才包含 `ActivitySlotInfo.activity_type`。
2. **`ActivityInboundInterceptor` 加 `asyncio.Semaphore` 存在致命副作用**：任务一旦被 Worker 拉取，`start_to_close_timeout`（`open`/`finalize`/`parse` 仅 60 s）与 `heartbeat_timeout`（小Pai 全节点 **45 s**）立即开始倒计时；在拦截器里等信号量会制造虚假心跳超时和无谓重试，同时占住 Temporal Worker 槽位引发队头阻塞。Temporal 官方推荐的工作负载隔离原语就是**分任务队列**。

### 为什么选“3 队列”而非“2 队列（仅拆交互/后台）”

2 队列虽能隔开后台任务，但无法阻止 **8 个长模型调用（或 4 个父运行 × 2 个 `SubtaskGraphWork` 子任务模型调用）** 占满交互队列后堵死 `open`、`prepare_context`、`tools`、`collect_subtasks`、`verify`、`finalize` 与无模型 `personal-summary`。P288 第 3 项也明确要求“模型调用与子任务同短节点、后台任务分开限并发”。3 队列同时解决“后台抢交互”与“长模型堵短节点”两类排队，并附带解决了 8 齐发撞库问题。

### 顺带发现并修复的隐藏缺陷：`graph_nodes.py` 默认线程池在 2–4 vCPU ECS 上会暗中卡死

核验 `server/pdos_next/workflows/graph_nodes.py:114` 与 `server/pdos_next/agent/enterprise_search/embedding_plugin.py:23`：

- `LangGraphPlugin` 将所有图节点包成 `async def`，在 asyncio 事件循环上直接执行，不经过 `Worker(activity_executor=...)`。
- `activity_node` 内部使用 `loop.run_in_executor(None, ...)`（`embedding_plugin` 使用 `asyncio.to_thread(...)`），走的是 Python 默认线程池，上限为 `min(32, cpu_count + 4)`：在 **2 vCPU ECS 上只有 6 线程**，在 **4 vCPU ECS 上只有 8 线程**！
- 若不修复，即使把多队列总槽数配到 14，在 2–4 vCPU ECS 上所有图节点仍会在默认线程池里互相排死、烧穿 45 s 心跳超时。
- **原型修复**：在 `graph_nodes.py` 增加 `configure_lane_executors` / `lane_executor()`，按 `activity.info().task_queue` 绑定各车道专属的 `ThreadPoolExecutor(max_workers=lane_slots)`（单测未配置时自动回退 `None` 保持兼容），并在 `GracefulShutdown` 退出时统一清理。

---

## 三、数据库连接池与 `run_lease` 独立连接核算

以轻云单机共享 ECS（`infra/compose.pilot.shared-ecs.yaml`）与标准单机试点（`infra/compose.pilot.yaml`）的 **PostgreSQL `max_connections = 150`** 为硬约束逐项核算：

| 组件 | 连接来源 | 稳态连接 | 最坏峰值（共享 ECS / 标准试点） | 说明 |
|---|---|---:|---:|---|
| PostgreSQL 保留 | `superuser_reserved_connections` | 0 | **3** | PG16 默认 |
| Temporal Server | `temporal` + `temporal_visibility` | 10–15 | **25–30** | 与业务共用同一 PG16 实例 |
| API（`PDOS_API_WORKERS=2`） | 业务池 `10+15`（共享）/ `12+18`（标准）× 2 | 20 / 24 | **50 / 60** | 仅高并发网页读写瞬时达峰 |
| API（`PDOS_API_WORKERS=2`） | 认证池 `4+6`（共享）/ `6+10`（标准）× 2 | 8 / 12 | **20 / 32** | 会话校验 |
| Monitoring Probe | 临时 `dispatch` 连接（每 60 s） | 0–1 | **1** | 每次采集后立即 `dispose()` |
| **Worker：业务池 `engine`** | `QueuePool(12 + 18 = 30)` | 6–12 | **≤ 21**（理论池顶 30） | 见下方公式；本压测峰值 13，0 阻塞 |
| **Worker：`dispatch_engine`** | `QueuePool(12 + 18 = 30)` | 1–3 | **≤ 4**（建议后续显式限为 `4+6`） | `poll_deliveries` 为单循环顺序轮询 |
| **Worker：`auth` 池** | `QueuePool(6 + 10)` | 0 | **0** | Worker 实际不检出 auth 连接 |
| **Worker：`run_lease`（`NullPool`）** | `agent/kernel/run_lease.py:94` | 4–10 | **`S_short + S_model` = 12** | **独立于业务池！** 每个活跃 `xiaopai.*` / `xiaopai-subtask.*` 节点全程占 1 条（含模型等待期）；后台与 `open`/`close`/`personal-summary` 不占 |
| **Worker：`composition_lock`（`NullPool`）** | `agent/session/call_ledger.py:32` | 0–2 | **≤ `S_short` = 4** | 仅研究扇出/组合期间持有 |

### 核算公式与安全上限

设三车道槽数为 $(S_{\text{short}}, S_{\text{model}}, S_{\text{bg}})$，总槽数 $S_{\text{total}} = S_{\text{short}} + S_{\text{model}} + S_{\text{bg}}$：

1. **Worker 业务池安全条件**（实测单个活跃 DB 突发节点峰值约占 1.3–1.5 条池连接，S0 8 槽峰值 11，本次 14 槽峰值 13）：
   - 极端齐发时所有槽同时撞库的最坏需求 $\lceil 1.5 \times S_{\text{total}} \rceil \le \text{pool\_size} + \text{max\_overflow}$。
   - 默认业务池 `12 + 18 = 30` 下，要求 $S_{\text{total}} \le 19$；若 Worker 也采用共享 ECS 业务池 `10 + 15 = 25`，要求 $S_{\text{total}} \le 16$。
   - 推荐默认 **$(4, 8, 2) \Rightarrow S_{\text{total}} = 14$**，在两套池配置下均有充足余量，且压测实测 `pool_peak = 13`、`pool_blocked_n = 0`。
2. **PostgreSQL 总连接安全条件（`max_connections = 150`）**：
   - Worker 最坏总连接 $\approx \text{biz\_peak}(21) + \text{dispatch}(4) + \text{run\_lease}(S_{\text{short}}+S_{\text{model}}=12) + \text{composition\_lock}(4) \le \mathbf{41}$（稳态约 20–26；本次压测含 API + Worker + 采样连接在内的 `pg_stat_activity` 实测峰值仅 **34**）。
   - 叠加 Temporal（~30）+ 共享 ECS API 典型高负载（40–50）+ PG 保留（3）= **114–124 < 150**。
   - **红线**：在 `max_connections = 150` 的单机共享 ECS 上，不建议将 $S_{\text{total}}$ 调超 **16**，也不建议在未调大 PG `max_connections` 前把 `PDOS_WORKER_MODEL_SLOTS` 调超 **12**（否则 `run_lease` 与业务池叠加会在 API 峰值时逼近 150 上限）。

---

## 四、选定的默认上限、环境变量与 Activity 归属

### 4.1 环境变量

| 环境变量 | 默认值 | 允许范围 | 作用 |
|---|---:|---:|---|
| `PDOS_WORKER_ACTIVITY_THREADS` | **`4`** | 1–64（单机建议 4–6） | 主/短交互队列（`pdos-next-domain-v1`）并发槽数与线程数；复用既有变量名，保持 `test_worker_threads.py` 与现有 `.env` 兼容。当 `PDOS_WORKER_SPLIT_QUEUES=0` 时退回为全局唯一槽数 |
| `PDOS_WORKER_MODEL_SLOTS` | **`8`** | 1–32（单机建议 6–12） | 模型调用队列（`pdos-next-model-v1`）并发槽数与线程数 |
| `PDOS_WORKER_BACKGROUND_SLOTS` | **`2`** | 1–16（单机建议 1–4） | 后台队列（`pdos-next-background-v1`）并发槽数与线程数 |
| `PDOS_WORKER_SPLIT_QUEUES` | **`1`** | `0` / `1` | 分队列总开关；置 `0` 立即退回单队列 `pdos-next-domain-v1`，用于紧急回退而无需回滚镜像 |

### 4.2 三车道任务队列与 Activity 封闭清单

- **车道 1 · `pdos-next-domain-v1`（默认 4 槽）**：
  - 全部 21 个 Workflow 类（保持队列名不变，符合发布手册第 3 节规则 2）。
  - 短交互 Activity：`open_xiaopai_graph_run`、`close_xiaopai_graph_run`、`reconcile_xiaopai_run`、`xiaopai.{prepare_context,tools,route,collect_subtasks,await_resolution,verify,finalize}`、`xiaopai-subtask.{prepare_context,tools,verify,settle}`、`personal-summary.{read_personal_summary,persist_personal_summary}`。
  - *兼容兜底*：主 Worker 仍保留其余 Activity 的注册定义（零运行时开销），确保升级前已排在主队列上的在途任务平滑完成。
- **车道 2 · `pdos-next-model-v1`（默认 8 槽，Activity-only Worker）**：
  - `xiaopai.model`、`xiaopai-subtask.model`。
- **车道 3 · `pdos-next-background-v1`（默认 2 槽，Activity-only Worker）**：
  - 原件：`parse_uploaded_original`、`queue_original_security`、`scan_original_request`、`advance_original_lifecycle`、`reconcile_upload_terminal`、`rescan_expired_originals`。
  - 企业检索与嵌入：`project_enterprise_source`、`plan_enterprise_embeddings`、`enterprise-embedding.project`、`embed_enterprise_batch`、`memory-embedding.project`、`embed_memory_episodes`、`plan_enterprise_rebuild`、`rebuild_enterprise_batch`。
  - 记忆与维护：`index_memory_episode`、`memory_fanout_handle`、`memory_daily_task`、`purge_memory_retention`。
  - 自动化与通道投递：`automation_rule_tick`、`deliver_dingtalk_completion`、`cancel_dingtalk_native_execution`、`deliver_dingtalk_summary`、`deliver_discussion_agent_reply`。

---

## 五、混合负载原型对照实测

### 5.1 压测条件

- 隔离库：`127.0.0.1:57764/pdos_test`（业务池默认 12 + 18）；共享 Temporal 开发服务：`127.0.0.1:61596/pdos-agent-local`（复用未重启，每组独立随机基础队列名）；`PDOS_TEST_LLM_TRIPWIRE=1`（全程 0 次被拦截外部调用，零真实模型）。
- 混合负载每批：
  - **8 个两轮小Pai 运行**（`asyncio.gather` 齐发，经真实 ASGI `/agent-runs` → `XiaopaiGraphWork` → `LangGraphPlugin` → 真实 PG `workspace.inspect`，每轮替身 `turn` 休眠 5 s）；
  - **同时进行的 10 个后台工作流**（t = 0 s 齐发 4 个 `ParseOriginal` [4 s + 2 次 PG 读] + 2 个 `EnterpriseProjection` [3 s + PG 读]；t = 6 s 中段再发 2 个 `ParseOriginal` + 2 个 `EnterpriseProjection`）。
- 三组主对照各跑 **3 批**（24 次小Pai + 30 次后台）；另跑 2 组辅助对照各 **2 批**：`split_6_8_2`（灵敏度检验 `short=6`）与 `split_4_8_2_pure`（无后台纯 8 并发，直接对照 S0 `slots8`）。

### 5.2 实测对照表（时间单位：ms，格式：p50 / p95）

| 组名 | 配置 | 负载（小Pai + 后台 / 批） | 单节点 `queued_ms` | 全 Activity 排队（含 open） | 每运行 7 次累计排队 | `open` 排队 | `xiaopai.model` 排队 | `xiaopai.tools` 排队 | **小Pai 端到端 e2e** | 每调用固定开销 `fixed` | 业务池峰值 / 阻塞 | PG 实测总连接 p50 / max | 后台排队 / 端到端 |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`baseline_4`**（现状） | 单队列 4 槽 | 8 + 10（3 批） | **1854 / 9651** | 2452 / 9651 | **24344 / 29335** | 3135 / 8645 | 4472 / 12111 | 3710 / 9732 | **42908 / 47045** | 1534 / 1911 | 12 / 0 | 25.0 / 28 | 906 / 7569 → 4604 / 11691 |
| **`global_8`**（全局 8 槽） | 单队列 8 槽 | 8 + 10（3 批） | **5 / 2606** | 5.8 / 2874 | **3112 / 6845** | 1131 / 3314 | 14.5 / 3037 | 495 / 2874 | **25438 / 27023** | 2002 / 2566 | 13 / 0 | 28.0 / 32 | 11.4 / 6284 → 4224 / 9414 |
| **`split_4_8_2`**（**选定默认**） | 3 队列 4 / 8 / 2 | 8 + 10（3 批） | **3 / 49** | 3.5 / 706 | **345 / 1222** | 163 / 1081 | **3.6 / 7.1** | **3.6 / 35.4** | **22318 / 23926** | 2118 / 2816 | 13 / 0 | **30.0 / 34** | 4129 / 11355 → 8316 / 15487 |
| `split_6_8_2`（灵敏度） | 3 队列 6 / 8 / 2 | 8 + 10（2 批） | **3 / 120** | 3.3 / 331 | **32 / 1114** | 2.9 / 672 | **3.1 / 3.7** | 3.4 / 418 | **21712 / 22798** | 2059 / 2609 | 12 / 0 | 29.0 / 33 | 4032 / 11146 → 7724 / 15319 |
| `split_4_8_2_pure`（纯 8 对照） | 3 队列 4 / 8 / 2 | 8 + 0（2 批） | **4 / 67** | 3.6 / 502 | **309 / 1176** | 201 / 1042 | **3.4 / 6.6** | **4.3 / 126** | **21705 / 22839** | **2007 / 2542** | 14 / 0 | 30.0 / 34 | — |

数据文件：[baseline_4.summary.json](data/baseline_4.summary.json)、[global_8.summary.json](data/global_8.summary.json)、[split_4_8_2.summary.json](data/split_4_8_2.summary.json)、[split_6_8_2.summary.json](data/split_6_8_2.summary.json)、[split_4_8_2_pure.summary.json](data/split_4_8_2_pure.summary.json) 及对应 `.jsonl`。

### 5.3 结果解读

1. **混合负载核心收益**：`split_4_8_2` 相比现状 4 槽，单节点 `queued_ms` 从 **1854 / 9651 ms 降至 3 / 49 ms**（-99.8% / -99.5%），小Pai 端到端从 **42.91 / 47.04 s 降至 22.32 / 23.93 s**（缩短 **20.59 / 23.12 s**）。相比全局 8 槽，`model` p95 排队从 **3037 ms → 7.1 ms**、`tools` p95 排队从 **2874 ms → 35.4 ms**，小Pai 端到端再缩短 **3.12 / 3.10 s**。
2. **后台任务表现**：30 个后台任务在 2 槽车道稳定排空（端到端 8.3 / 15.5 s，100% 一次完成），无一抢占交互资源。
3. **纯 8 并发反而快于 S0 全局 8 槽**：`split_4_8_2_pure` 端到端 **21.70 / 22.84 s**、固定开销 **2007 / 2542 ms**，显著优于 S0 `slots8`（24.10 / 25.64 s，固定开销 2508 / 2922 ms）。原因是 `short=4` 在 `open`/`prepare_context` 入口把 8 齐发自然错开 0.2–1 s，消除了 8 线程同步撞库的 PG 峰值。
4. **选 `4 / 8 / 2` 而非 `6 / 8 / 2` 作为默认**：`6 / 8 / 2` 虽然 `open` 排队更低（端到端快 0.6 s），但 `tools` p95 排队略高（418 vs 35 ms）且多占 2 个槽与 2 条 `run_lease` 连接上限；`4 / 8 / 2` 复用现有 `PDOS_WORKER_ACTIVITY_THREADS=4` 零配置迁移，对共享 ECS 更稳健，有更高并发需求时可通过环境变量上调至 `6 / 10 / 2` 或 `6 / 12 / 2`。

### 5.4 边界与回放验证（全部通过）

- 5 组压测产生的 `XiaopaiGraphWork`、`ParseOriginal`、`EnterpriseProjection` 历史，在 **不带 `ActivityQueueRouter`**（模拟旧代码与 `tools/workflow_replay_check.py`）和 **带 `ActivityQueueRouter`** 两种 `Replayer` 下均 **0 失败通过**。
- 真实录制历史 `server/tests/workflows/fixtures/b3aac07b-model-retry.json` 在带 `ActivityQueueRouter` 的 `Replayer` 下 **PASS**。
- `verify_s5_edges.py` 实测通过：`xiaopai-subtask.model` 路由至 `:model`、`xiaopai-subtask.settle` 留在主队列；升级前显式排入主队列的 `parse_uploaded_original` 与 `xiaopai.model` 仍由主 Worker 兜底完成；3 Worker `WorkerGroup` 在 `GracefulShutdown` 下并发优雅排空并正确汇总 `WorkerMetrics`。
- 既有 `tests/workflows/` 单元测试 51 passed（无回归）。

---

## 六、回放风险与迁移 / 部署 / 回滚步骤

### 6.1 回放与在途任务风险评估

1. **Workflow Replay 风险：低（已实测双向无损）**。不改任何工作流类型名、Workflow ID 格式、主队列名（`pdos-next-domain-v1`）与事件命令顺序；仅由 `WorkflowOutboundInterceptor.start_activity` 改写 `ScheduleActivityTask.task_queue`，Temporal Core 重放不检查该字段一致性，因此**不需要加 `workflow.patched`**（也不产生“加 patch 后不可回滚”的锁定）。
2. **升级时在途 Activity 风险：零中断**。升级前已排在 `pdos-next-domain-v1` 的 `xiaopai.model` 或后台 Activity，新 Worker 启动后由主 Worker 上的兜底注册直接消费完成；新调度的模型/后台 Activity 自动进入 `pdos-next-model-v1` 与 `pdos-next-background-v1`。
3. **回滚时真正的唯一风险（必须按规程处理）**：若新版本运行期间 `pdos-next-model-v1` 或 `pdos-next-background-v1` 上仍有**待执行积压任务**，直接回退到**不含 S5 代码的旧镜像**会导致这两个新队列无人轮询，积压任务要等到超时才重排。
   - **规避措施（两道保险）**：
     - 首选紧急回退方式：**不换旧镜像，先设 `PDOS_WORKER_SPLIT_QUEUES=0` 重启 Worker** 停止向新队列继续派发；若需彻底回滚旧镜像，先通过 `DescribeTaskQueue` 确认 `pdos-next-model-v1` 与 `pdos-next-background-v1` 积压为 0 再切换旧镜像。

### 6.2 正式落地前需同步补齐的配套改动（不在本次原型 diff 内）

1. **监控探针（`server/pdos_next/ops/probe.py` 与 `config/ops/monitoring.*.json`）**：将 `targets.temporal_task_queue` 扩展为支持列表（默认监控 `pdos-next-domain-v1` 的 workflow+activity，以及 `pdos-next-model-v1`、`pdos-next-background-v1` 的 activity 轮询数与积压），确保任一子 Worker 掉线触发 `backlog:pollers:*` 严重告警。
2. **编排与模板（`infra/compose.pilot.yaml`、`infra/pilot.env.example`、`docs/runbooks/monitoring-and-on-call.md`）**：补充 `PDOS_WORKER_MODEL_SLOTS`、`PDOS_WORKER_BACKGROUND_SLOTS`、`PDOS_WORKER_SPLIT_QUEUES` 默认项与告警排查说明；可选给 Worker 的 `dispatch_engine` 单独收口连接池（如 `4 + 6`）释放更多 PG 余量。
3. **测试补全**：将 `verify_s5_edges.py` 沉淀为 `server/tests/workflows/test_worker_capacity.py`（覆盖环境变量校验、三车道路由、`SubtaskGraphWork` 路由、主队列兜底、双向回放与 `WorkerGroup` 优雅停机）。

### 6.3 迁移与部署步骤（按发布手册第 4 节执行）

1. 按常规完成发布前快照与 `tools/workflow_replay_check.py check`。
2. 停旧 Worker（`stop_grace_period: 90s`），保留 API 维护页；不需要迁移（零数据库变更）。
3. 在 `/etc/pdos/pilot.env` 确认默认参数（可不填，默认即 `4 / 8 / 2` + `PDOS_WORKER_SPLIT_QUEUES=1`），更新 `/etc/pdos/monitoring.json` 纳入 3 条队列监控。
4. 启动新 Worker 与探针；冒烟核对 3 条队列 `DescribeTaskQueue` 均有活跃 poller、`pdos_worker_activity_slots == 14`、日志无 Nondeterminism、一次小Pai 对话与一次文件上传解析均落入各自队列。
5. 如需回退到单队列：设 `PDOS_WORKER_SPLIT_QUEUES=0` 重启（确认两副队列积压清零后再考虑回滚旧镜像）。

---

## 七、需写进 P288 的决策要点

> **S5（D908）Worker Activity 容量方案定稿（2026-12-17，agy 主设计，隔离库混合负载原型实测验证）**：
> - **拓扑**：单 ECS 仍保持单个 Worker 进程，进程内按三车道运行三个 `GraphWorker`——`pdos-next-domain-v1`（全部 21 个工作流 + 短交互节点 + 兼容兜底，复用 `PDOS_WORKER_ACTIVITY_THREADS`，默认 **4**）、`pdos-next-model-v1`（`xiaopai.model` 与 `xiaopai-subtask.model`，`PDOS_WORKER_MODEL_SLOTS`，默认 **8**）、`pdos-next-background-v1`（原件解析/扫描/生命周期、企业检索与嵌入、记忆与定时维护、自动化与通道投递，`PDOS_WORKER_BACKGROUND_SLOTS`，默认 **2**）；总槽数默认 **14**，提供 `PDOS_WORKER_SPLIT_QUEUES`（默认 `1`）作为零代码回退开关。
> - **实现与约束**：经 `WorkflowOutboundInterceptor.start_activity` 确定性路由，不改 21 个工作流定义与 `LangGraphPlugin` 拓扑（遵守不可协商项 6），双向回放无损且无需 `workflow.patched`；修复 `graph_nodes.py` 与 `embedding_plugin.py` 走默认线程池的问题，改按车道绑定专属 `ThreadPoolExecutor`，避免 2–4 vCPU ECS 暗中卡线程。
> - **597 ms 根因与连接核算**：S0 8 槽固定开销上升 597 ms 的主因（~85%–90%）为 8 线程齐发锁步撞库引发的 PostgreSQL 查询与 WAL 提交饱和（单次 model 含 246.5 SQL / 32.5 次提交），次因（~6%–10%）为 CPython GIL 等待，业务池零阻塞；短队列收口在 4 槽既控 PG 峰值又自然错峰。单机共享 ECS（PG `max_connections=150`）下 `S_short + S_model + S_bg` 默认 14（建议不超 16），`run_lease` 独立连接上限 12，业务池峰值 13（远低于 12+18=30），实测 PG 总连接峰值 34。
> - **实测收益（每批 8 两轮小Pai + 10 并发后台，3 批）**：相对现状 4 槽，单节点排队 `1854/9651 → 3/49 ms`，小Pai 端到端 `42.91/47.04 → 22.32/23.93 s`；相对全局 8 槽，小Pai 端到端再少 `3.12/3.10 s`，`tools` p95 排队从 `2874 → 35.4 ms`。正式合入时同步扩展 `ops/probe.py` 监控三条队列与 `compose.pilot.yaml` 模板。

---

## 八、原型改动 Diff 摘要与复现

完整补丁见 [prototype.diff](prototype.diff)（仅改动 `server/pdos_next/` 4 个文件，未改动任何 S0 证据或主检出文件）：

| 文件 | 改动摘要 |
|---|---|
| `server/pdos_next/workflows/capacity.py`（新增，270 行） | 定义 `MODEL_ACTIVITIES` / `BACKGROUND_ACTIVITIES` 封闭清单、`WorkerCapacity` 与 `worker_capacity()` 环境变量校验、`lane_queues()`、`ActivityQueueRouter`（`WorkflowOutboundInterceptor.start_activity`）、`WorkerGroup`（多 Worker 协同运行与优雅停机）、`build_worker_fleet()`（构建三车道 `GraphWorker` 与每车道专属 `ThreadPoolExecutor`） |
| `server/pdos_next/workflows/graph_nodes.py`（+18 / -1） | 新增 `configure_lane_executors()` 与 `lane_executor()`；`activity_node` 从 `loop.run_in_executor(None, ...)` 改为使用当前 Activity 队列绑定的专属线程池（未配置时回退 `None`） |
| `server/pdos_next/agent/enterprise_search/embedding_plugin.py`（+3 / -2） | `_project` 从 `asyncio.to_thread(...)` 改为 `loop.run_in_executor(lane_executor(), ...)`，使嵌入图节点受后台车道线程池约束 |
| `server/pdos_next/workflows/worker.py`（+6 / -9） | `main()` 接入 `worker_capacity()` 与 `build_worker_fleet()`；`WorkerMetrics(slots=capacity.total_slots)`；`finally` 统一释放多车道线程池；保留 `activity_threads()` 兼容既有测试 |

### 复现命令（在 `w23-s0` 根目录执行，复用已有隔离库与 Temporal 开发服务）

```bash
# 1. 597 ms 根因拆解（5 组）
for m in s4_c1 s4_c4 s4_c8 s8_c8_lockstep s8_c8_stagger; do
  /Users/huhanwei/Developer/ai-native-R&D-platform/server/.venv/bin/python \
    .local/w23-s0-codex/run_s5.py "$m" ../.local/w23-s0-codex/test_s5_diag.py
done

# 2. 混合负载容量对照（3 组主对照 + 2 组灵敏度/纯并发对照）
for m in baseline_4 global_8 split_4_8_2 split_6_8_2 split_4_8_2_pure; do
  /Users/huhanwei/Developer/ai-native-R&D-platform/server/.venv/bin/python \
    .local/w23-s0-codex/run_s5.py "$m" ../.local/w23-s0-codex/test_s5_bench.py
done

# 3. 边界、回放、兜底与优雅停机核验
PYTHONPATH=server:packages/pdos-agent-runtime/src:.local/w23-s0-codex \
  /Users/huhanwei/Developer/ai-native-R&D-platform/server/.venv/bin/python \
  -c "import asyncio, verify_s5_edges; asyncio.run(verify_s5_edges.main())"
```

---

## 落地

本节以 `RealHanweiHu/w23-s0` 的 `9782d6ee` 为基线，取代上文原型的连接估算、回退说明和待办。供 Claude 审阅的 [landing.diff](landing.diff) 只含产品代码、测试、监控配置、试点模板和值班手册。主检出已有同名原型证据和更新过的 D908，证据目录、清单状态及本地脚本单独保留，避免补丁覆盖主检出的记录。未提交、未推送、未访问个人预览或云端，未调用真实模型。

### 四项补齐

1. **回退排空**。三条队列始终有 Worker。开关为 1 时默认槽数为 4/8/2，为 0 时移除路由，所有新调度回主队列，模型和后台各留 1 槽长期接收旧任务和延迟重试，合计 6 槽。主队列保留全部 41 个 Activity 和 21 个工作流。旧任务没有排队超时，换回不含 S5 的镜像前必须用 DescribeTaskQueue 或 Temporal CLI 确认两条副队列积压均为 0，再核对运行中和待重试任务。见[值班手册 §6.2](../../../runbooks/monitoring-and-on-call.md#62-停止分流和退回旧镜像)。
2. **路由和生命周期测试**。`test_worker_capacity.py` 用只跑工作流的 Worker 先写入调度历史，再启动相反配置接手，分别验证主队列兜底、回退排空、新任务去向和双向回放。另验录制历史、真实 `SubtaskGraphWork` 和嵌入图、环境变量、监控告警、组合锁限额、优雅停机及单条队列启动失败。插件节点通过 Activity 拦截器绑定所在 Worker 的线程池，保留调用上下文，避免原型进程全局映射相互覆盖。小Pai 仍走 Temporal 官方 LangGraph 插件。移除了 S0 临时测试。
3. **监控与模板**。两个监控示例按主、模型、后台列队列名，兼容旧配置的单一主队列名。探针对主队列的 Workflow 和三条队列的 Activity 分别采集轮询数、积压数和最老等待时间。Worker 指标额外按队列记录并发槽、运行数、本次尝试从调度到启动的等待直方图。相邻采样间平均等待达到 5 秒时按队列报警。统计缺失时单独告警，指标为 `NaN`。两套 Compose 共用 `PDOS_WORKER_MODEL_SLOTS=8`、`PDOS_WORKER_BACKGROUND_SLOTS=2` 和 `PDOS_WORKER_SPLIT_QUEUES=1`，主队列仍为 4。已用示例环境文件执行 `docker compose config --format json`，标准与共享 ECS 各验开/关两种合并结果，包括下表池参数、API 进程数和数据库上限。
4. **连接上限**。三 Worker 共用一套业务池和一套技术池。组合锁可嵌套，工具节点内可并行 4 路，子任务执行也会经 `host.read` 取得组合锁。原型假设每个短槽只占 1 条组合锁连接，会低估并发。Worker 现在对这类独立连接单独限 20，仍用 NullPool，每次释放物理连接后归还名额。等待沿用业务池超时（默认 5 秒），超过时返回 `DATABASE_BUSY`，不会占用租约或业务池的新连接。未改锁键、授权和领域写入。

### PostgreSQL 连接核算

按同一 PostgreSQL 实例、单 Worker 进程、2 个 API 进程、每进程单一业务 URL 计算。以下为应用同时占用的保守上界，包含池内空闲连接。监控探针单列，迁移、维护工具、并存的新旧进程和其他应用需另算。

| 进程和来源 | 每进程上限 | 合计 | 计算依据（相对 `server/pdos_next/`） |
|---|---:|---:|---|
| Worker 业务池 | 22 | 22 | `core/database.py::engine_for`，试点由 12+18 降到 12+10，指标端点的数据库检查也从此池取 |
| Worker dispatch / 技术池 | 6 | 6 | `workflows/worker.py::main` 固定 2+4，发现循环、技术核对和投递共用 |
| Worker 认证池 | 0 | 0 | `configured_engines` 构造惰性引擎，Worker 从不检出 auth，最终仅 dispose |
| Worker 租约 | 12 | 12 | `agent/kernel/run_lease.py` 的 NullPool，短 4 + 模型 8，各执行线程最多 1 条，监测线程复用租约连接 |
| Worker 组合锁 | 20 | 20 | `agent/session/call_ledger.py` 的独立 NullPool，受 Worker 业务引擎共享的 20 个名额限制 |
| Worker 检索快照 | 6 | 6 | `agent/enterprise_search/snapshot_reads.py` 独立 6+0 池 |
| Worker 每日清理 | 2 | 2 | `agent/memory/tool_call_copies.py::daily_clear` 每次新建技术引擎，串行取 1 条、结束即 dispose，后台 2 槽。旧任务落主队列时与该短槽租约互斥 |
| **Worker 小计** | **68** | **68** | 回退 4/1/1 时为 22+6+5+20+6+1 = **60** |
| API 业务池 | 10 | 20 | `api.py::create_app` 和 `core/database.py`，每进程 6+4 |
| API 认证池 | 6 | 12 | 每进程 2+4，已计入 `engine_for` 对 overflow 最少 4 的限制 |
| API 检索快照 | 6 | 12 | 同上，每进程独立 6+0 |
| API SSE 监听 | 1 | 2 | `core/stream_notifications.py::RunNotifications`，同一 API 进程的流共享一条 psycopg LISTEN 连接 |
| **API 小计** | **23** | **46** | 两套试点模板均默认 2 个进程 |
| 探针 | 1 | 1 | `ops/probe.py::tenant_counters` 顺序查询各租户，采集后 dispose |
| **应用与探针合计** | | **115** | 分流 68+46+1，回退 **107** |

- 不收紧时，单是 Worker 两个 12+18 池、12 条租约和标准 API 两套 12+18、6+10 池的配置和就达 **164**，还没算组合锁、快照和监听。共享 ECS 原 API 两套 10+15、4+6 池在加上快照与监听后为 **84**。因此保留队列 4/8/2，降低试点池上限，保留两个 API 进程。直接启动而不采用试点模板时，原生 12+18 业务池仍有效，按同一口径 Worker **76**、API **53/进程**，不能直接套用 115。
- `infra/compose.pilot.yaml` 默认 `max_connections=150`，共享 ECS 覆盖也为 150。115 后余 **35**，若按 3 条超级用户保留连接计，同实例 Temporal（持久化和可见性）、运维和其他连接共余 **32**。若 Temporal 用到 30 条，额外余量仅 **2**。30 是原型估计，未验证为服务端硬上限。上调并发、调大连接池、增加进程或滚动并存前须按实际用量复算，试点需关注 API 503 和 `DATABASE_BUSY`。
- 云端 RDS 上限未知，**需按实例规格核对**。上线前核对 `SHOW max_connections`、保留连接、现有峰值及是否共用 Temporal 数据库。本次没有访问云端，隔离库负载峰值不能作为云端容量保证。

### 验证方式与结果

所有命令从本工作树根目录执行。原 `run.py` 首参是测量组名，改用本地 `pytest_s5.py`。它逐一检查四个数据库 URL 和隔离环境标记，显式设置 `TEST_DATABASE_URL`，只用 `127.0.0.1:57764/pdos_test`，不读 `.env`。临时链接本机已有的 Temporal CLI 以满足测试收集条件。测试插件将 `WorkflowEnvironment.start_local` 接到已有 `127.0.0.1:61596/pdos-agent-local`，没有启动或重启服务。默认开启 `PDOS_TEST_LLM_TRIPWIRE=1`。

```sh
main='/Users/huhanwei/Developer/ai-native-R&D-platform'
py="$main/server/.venv/bin/python"
localdir=.local/w23-s0-codex
export PYTHONDONTWRITEBYTECODE=1
mkdir -p .local/tools
test -e .local/tools/temporal || ln -s "$main/.local/tools/temporal" .local/tools/temporal
selection='(worker or capacity or graph_nodes or embedding_plugin or subtask or replay or probe or shutdown or graph_runtime_units or metrics_and_alerts or xiaopai_upgrade or research_checkpoint) and not (_real_pg or restore_drill)'
"$py" "$localdir/pytest_s5.py" -rs --disable-warnings -k "$selection" --ignore=tests/workflows/test_worker_capacity.py
"$py" "$localdir/pytest_s5.py" -rs tests/workflows/test_worker_capacity.py \
  tests/agent/kernel/test_research_checkpoint_pg.py tests/ops/test_metrics_and_alerts.py \
  tests/ops/test_worker_metrics.py tests/workflows/test_worker_threads.py \
  tests/workflows/test_graph_runtime_units.py tests/workflows/test_worker_shutdown.py
"$py" "$localdir/pytest_s5.py" -rs tests/workflows/test_worker_capacity.py
"$py" "$localdir/pytest_s5.py" -p mock_only -k replay tests/agent/kernel/test_anthropic_context_count{,_pg}.py
"$py" "$localdir/pytest_s5.py" -rs tests/agent/kernel/test_evidence_subtask_temporal_pg.py
"$py" "$localdir/pytest_s5.py" -p base_9782 tests/agent/kernel/test_evidence_subtask_temporal_pg.py
"$py" "$localdir/pytest_s5.py" -s -x --import-mode=importlib -p tests.conftest ../"$localdir/test_entry_s5.py"
"$main/server/.venv/bin/ruff" check $(git diff --name-only 9782d6ee -- '*.py') \
  server/pdos_next/{ops/temporal_queues,workflows/capacity}.py server/tests/workflows/test_worker_capacity.py
```

- **最终代码的定向测试**共 87 通过、0 失败，含当时的 19 个容量测试。随后把子任务和嵌入图的回退分支也纳入参数化，独立复跑新增文件，**20 通过、0 失败**。两批覆盖有重叠。入口联验另有 2 通过、0 失败，使用隔离队列、替身端口、真实 Worker 注册表，分流开关两侧均有 21 个工作流、三队列分别 41/2/23 个 Activity、4 组轮询统计且干净退出。
- **静态检查**覆盖 9 个 Python 文件，ruff 全部通过。两种 Compose 模板分别在开关 1、0 下通过配置展开检查，未启动容器。补丁 SHA-256 为 `4c45bfcd814cf908e21ecb9850a8aefcb2a3d1d4bd3e4c35522051047e393547`，已对 `9782d6ee` 导出副本实际应用并逐一比较 15 个文件，结果一致，反向检查也通过。
- **关键词回归**选中 614 项，初跑 **598 通过、4 失败、12 跳过**，另有 874 个警告，耗时 42 分 47 秒。排除真实模型与恢复演练，新增测试单跑。这轮在实现期间启动，后续等待时间告警、组合锁上限和 WorkerGroup 收尾以定向测试为准。各轮结果分别记录，不累加通过数。
  - 3 个 `test_anthropic_context_count{,_pg}.py` 的回放用例预设 `httpx.MockTransport`，但停模型保护先在 `AgentProviderClient.turn` 抛出断言，网关重试或清理时又报错。本地 `mock_only` 只允许无外部路由且使用进程内 MockTransport 的适配器执行，真实 HTTP 仍被拦截，复跑 **3 通过、0 失败**。与三队列无关。
  - `test_evidence_subtask_temporal_pg.py::test_evidence_extract_settles_once_from_the_childs_verified_original` 期望 completed，实际 failed。当前代码与从 `9782d6ee` 单独解出的后端各复跑 **0 通过、1 失败**。两份 Temporal 历史均在主图 `xiaopai.model` 返回 `VERSION_CONFLICT`，具体为“原运行已披露的工具不能收回或替换。”（`agent/kernel/disclosure.py`）。尚未创建子工作流，测试也未使用新队列组。判为基线已有问题，留给工具披露逻辑单独处理。
  - 跳过的 12 个用例中，3 个要求另一端口 53502，7 个要求显式独立进程测试环境，1 个缺分析沙箱镜像 ID，1 个为另行启用的 D51 验收。未改用其他库或启动其他 Temporal 服务。

### 最终代码混合负载

```sh
zsh .local/w23-s0-codex/bench_final.sh
```

脚本依次用 `PDOS_WORKER_SPLIT_QUEUES=1`、`0` 调用同一个隔离包装器，执行 `landing_bench.py`。沿用原 `test_s5_bench.py` 的混合夹具，每种模式只跑 1 批，每批 8 个两轮小Pai（替身每轮 5 秒）和 10 个后台任务。使用最终的 Worker 组、指标与追踪拦截器、12+10 业务池和 20 个组合锁名额。夹具里的 ASGI API 和 Worker 共用业务引擎，测试技术池沿用夹具配置，未模拟独立 API 进程和同库 Temporal 存储。下表中的 PostgreSQL 峰值只反映隔离库实测。

| 配置与输出（各 1 批） | 单节点排队 ms | 小Pai 端到端 s | 模型固定开销 ms | 后台端到端 s | 业务池峰值 / 阻塞次数 | PG 峰值 |
|---|---:|---:|---:|---:|---:|---:|
| [分流 4/8/2](data/landing_split_4_8_2.summary.json) · [原始记录](data/landing_split_4_8_2.jsonl) | 6 / 459 | 30.68 / 32.52 | 3676 / 4285 | 7.99 / 15.70 | 13 / 0 | 34 |
| [回退 0](data/landing_rollback_0.summary.json) · [原始记录](data/landing_rollback_0.jsonl) | 1581.5 / 7358 | 36.46 / 40.84 | 960 / 1098 | 4.97 / 10.25 | 10 / 0 | 26 |

时间列为 p50 / p95。两批各 **1 通过、0 失败**，所有工作流完成，66 个 Activity 各只执行 1 次。分流时主、模型、后台分别 40、16、10 次，回退时全部 66 次由主队列执行。每批抽取 2 份小Pai和 2 份后台历史，有、无路由的 Replayer 均通过。两条副队列已有积压的接管由容量测试独立验证。

**性能判断**。分流相对回退将小Pai端到端 p95 降低 8.32 秒，单节点排队 p95 降低 6.90 秒。后台 p95 增加 5.45 秒，符合只给后台两个槽的取舍。与上文三批原型的 22.32 / 23.93 秒相比，试点配置单批的 30.68 / 32.52 秒明显偏慢。模型 Activity 的调度到启动 p95 仍为 11.78 ms，业务池零阻塞，替身休眠为 5000–5005 ms。模型固定开销中位数从 2118 增至 3676 ms，HTTP 提交从 795 增至 1669 ms。单批不能推断偏慢的根因，不能据此宣称试点配置已达到原型时延。

### 偏慢样本的对照诊断

为区分队列代码改动和试点参数，额外在相同隔离环境用原夹具默认配置做一对诊断。将 `prototype.diff` 应用到 `9782d6ee` 的独立副本，用 `load_prototype` 校验导入路径。两侧使用相同的原始夹具、4/8/2 槽和夹具默认池，均未额外挂载生产指标、追踪和组合锁限额。下列结果单列，不替换前面的试点配置数据。

```sh
"$py" "$localdir/pytest_s5.py" -s -x --import-mode=importlib -p load_prototype -p tests.conftest -p tests.agent.conftest ../"$localdir/control_s5.py"
"$py" "$localdir/pytest_s5.py" -s -x --import-mode=importlib -p tests.conftest -p tests.agent.conftest ../"$localdir/control_bare.py"
PYTHONPATH="$PWD/server:$PWD/packages/pdos-agent-runtime/src" "$py" -P "$localdir/interceptor_cost.py"
```

| 原夹具对照 | 小Pai端到端 p50 / p95 | 节点排队 p50 / p95 | 后台端到端 p50 / p95 | 业务池阻塞 / PG 峰值 |
|---|---:|---:|---:|---:|
| [原型](data/control_prototype_4_8_2.summary.json) · [原始记录](data/control_prototype_4_8_2.jsonl) | 19.77 / 20.24 s | 3 / 203 ms | 8.47 / 15.52 s | 0 / 34 |
| [落地代码](data/control_bare_4_8_2.summary.json) · [原始记录](data/control_bare_4_8_2.jsonl) | 19.81 / 20.29 s | 3 / 150 ms | 7.81 / 17.39 s | 0 / 34 |

两侧各 1 通过、0 失败，双向回放均通过。相同夹具下小Pai端到端中位数仅差 38 ms（约 0.2%），排队 p95 下降 53 ms，后台 p95 增加 1.88 秒。另用 1 万次进程内空 Activity 测量指标和追踪拦截器直接开销，p50 / p95 为 19.54 / 21.50 微秒，未覆盖并发和数据库耗时。队列实现对照未见明显的小Pai时延退化。试点配置慢样本与后台尾延迟仍须在稳定负载下复核，建议 Claude 审阅时保留这两项风险。

## Claude 合入复核（12-17）

- 合入主检出：`landing.diff`（SHA-256 前缀 `4c45bfcd814cf908`，与 Codex 报告一致）整份应用后，**撤回 API 连接池收紧**：`infra/compose.pilot.yaml` 不新增 API 的 6+4 / 2+4，`infra/compose.pilot.shared-ecs.yaml` 保持原 10+15 / 4+6。理由：这会让线上 API 数据库容量减半，与 S5 的排队问题无关；而且试点配置单批端到端 30.7 s、模型固定开销 3676 ms，比原夹具慢，HTTP 受理从 795 ms 升到 1669 ms，不能排除就是池收紧造成的。Worker 业务池 12+10、组合锁独立名额 20、三队列 4/8/2、回退排空、监控与手册照合。
- 连接预算因此仍按原 API 配置：应用加探针上界高于 `max_connections=150`。这是 S5 之前就有的超配（原配置仅池的上界已 164），另登记 D1005，核对云端实例规格后再定。
- 主检出验证（隔离库 `127.0.0.1:57764/pdos_test`，包装器 `.local/w23-s5-land/pytest_main.py`）：容量、线程、停机、图运行单元、Worker 指标、告警共 **79 通过、0 失败**；`tools/tests/test_pilot_compose_ops.py` 6 通过；ruff 通过。探针与嵌入关键词一批在主检出 23 失败，原因是别的会话未提交的模型改动引用了隔离库里还没有的列 `project_status_updates.withdrawn_at`；同一批在只含 S5 的 `w23-s0` 工作树 **156 通过、0 失败、3 跳过**，与 S5 无关。
