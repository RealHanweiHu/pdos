# W19 可诊断基线 · 2026-12-07

决策 [P259](../../../design/2026-10-08-pdos-next-design-confirmation.md#p259)，清单 [W19](../../../../tasks/ai-native-integrated-todo.md#w19-diagnosability)（D863–D870）。验收条件：每一个重要问题都可以复现、定位、衡量，并验证修复效果；小Pai 能看一次请求经过了哪些节点、调用了几次模型、带了什么上下文、调用了什么工具、为什么慢。

## 1. 怎样用

| 想知道 | 用什么 |
| --- | --- |
| 这一次小Pai 请求怎么走的、为什么慢 | 运行页“处理过程”里的 **耗时与调用链**；或 `tools/xiaopai_trace.py --runtime <runtime.json> --run <run_id>` |
| 最近哪些运行最慢、慢在哪 | `tools/xiaopai_trace.py --runtime <runtime.json> --slowest 20 --since <日期>` |
| 页面某个请求慢在服务端哪里 | 浏览器网络面板看响应头 `Server-Timing`（`app` 服务端用时、`db` SQL 用时与条数、`bff` 转发往返）和 `X-Request-ID`；API 日志里 `slow_request` 一行按同一编号找到路由、SQL 条数和最慢的一条语句 |
| 页面点了一下、小Pai 开始干活，两者怎么对上 | 运行的追踪显示 `request_id`，与那次页面请求的 `X-Request-ID` 相同 |
| 优化有没有效果、有没有变慢 | 改前改后各跑一次 `tools/perf_baseline.py http …` / `agent …`，再 `perf_baseline.py compare before.json after.json`（超容差退出码 1） |
| 有哪些评测题集、失败怎么定位 | [评测数据集索引](../../../evaluations/README.md) |

## 2. 小Pai 一次请求的追踪

数据来源都是运行已经记下的：新增的 `node_span` 事件（每个节点一次尝试：节点名、第几次、排队、等租约、用时、结果），模型调用账本（模型、状态、token、服务商计时、要求调用的工具、加载的技能），`context_observed` / `context_projected` / `skill_loaded` 事件（上下文分段、注入字段、前缀变化），工具起止与失败事件（含隔离子任务里的工具）。追踪只含名称、编号、计数与耗时，不含提示词、消息、参数或结果原文。

时间构成：模型 / 工具 / 子任务 / 节点内其他处理（上下文装配、数据库读写、校验）/ 排队与租约 / 节点外间隔（工作流调度、开始与收尾）/ 等人回答。“可能的原因”按影响排序：首个输出慢（≥8 秒）、输出长、单次输入大（≥3 万 token）、缓存命中低、模型调用多（>4 次）或占比高、工具慢（≥2 秒）或失败、排队（≥2 秒）、等租约（≥1 秒）、重试、节点开销、调度间隔、上下文装不下。阈值只用于排序提示。

示例（预览，节点记录之前的旧运行，[文本](sample-trace-30bce597.txt) / [JSON](sample-trace-30bce597.json)）：总 40.0 秒，模型 4 次 24.4 秒（首个输出 3.8 秒，缓存 64–94%），工具 3 次 7.6 秒（`result.read` 每次约 2.5 秒），另有 8.0 秒不在模型和工具里；每次调用的上下文分段 system 3607、tools 3619、envelope 538，loop 从 423 涨到 5624；注入字段 assistant_depth、goal、personal_preferences、sources、work_state。

## 3. 基线（12-07，预览库，临时 API 8911，工作树代码）

### 页面读取（[http-baseline.json](http-baseline.json)，每项预热 1 次后 5 次）

| 读取 | p50 | p95 | SQL 时间 p50 | SQL 条数 |
| --- | ---: | ---: | ---: | ---: |
| 我的工作看板 `boards` | 1,104 ms | 1,209 ms | 2,392 ms | 123 |
| 小Pai 待我决定 `run-decisions` | 1,032 ms | 1,257 ms | 1,555 ms | 94 |
| 项目概览 `overview` | 552 ms | 716 ms | 471 ms | 91 |
| 项目驾驶舱 | 220 ms | 450 ms | 174 ms | 50 |
| 项目列表 | 120 ms | 134 ms | 96 ms | 32 |
| 要我决定 `attention?queue=decide` | 117 ms | 132 ms | 86 ms | 8 |
| 起步引导 | 94 ms | 316 ms | 74 ms | 24 |
| 项目详情 | 67 ms | 75 ms | 48 ms | 19 |
| 登录态 `session` | 34 ms | 45 ms | 22 ms | 7 |
| 小Pai 会话列表 `agent-conversations/unified` | **149,632 ms**（单次） | — | 204,940 ms | 32 |

SQL 时间可以大于墙钟：看板等读取在多个连接上并行。会话列表没有放进 5 次重复（每次都要压共享库两分多钟），单独量了 1 次，见 D866。

### 小Pai 运行（[agent-baseline.json](agent-baseline.json)，11-28 起 23 个运行，19 个完成或部分完成）

| 度量 | p50 | p95 |
| --- | ---: | ---: |
| 活动耗时 / 运行 | 30.9 s | 108.8 s |
| 首个输出 / 运行 | 1.4 s | 3.5 s |
| 模型调用次数 / 运行 | 2 | 7 |
| 模型用时 / 运行 | 23.8 s | 64.9 s |
| 模型和工具之外的时间 / 运行 | **7.5 s** | **32.3 s** |
| 单次调用首个输出 | 1.3 s | 3.5 s（最大 14.0 s） |
| 单次调用总用时 | 6.1 s | 25.9 s（最大 56.7 s） |
| 单次调用输入 token | 11,468 | 19,921 |
| 单次调用缓存命中 | 78% | 94% |
| `workspace.inspect` 单次 | 572 ms | 2,964 ms（最大 9.5 s） |

19 个运行里出现最多的原因：模型和工具之外有大段时间（19 次）、工具慢（14 次）、模型占比高（8 次）、模型调用多（5 次）。[最慢 15 个运行](slowest-runs-20261207.txt)。

## 4. 当场发现、已登记的问题

- **D866（P1）小Pai 会话列表 150 秒打不开**。`/v1/personal/agent-conversations/unified` 32 条 SQL、累计 205 秒；BFF 60 秒超时变 503，页面一直“正在读取会话…”。数据库里看到同一族 `WITH readable_sessions …` 查询并发跑 1 分钟以上。定位到 `agent/session/session_views.py`、`session_presentation.py`（P249 的统一列表）。修完用 `perf_baseline.py http` 对照本基线验证。
- **D867 运行里说不清的时间**。每次运行 p50 7.5 秒不在模型或工具里，旧运行没有节点记录无法细分；预览 Worker 重启后新运行会带 `node_span`，届时可拆成整理上下文、节点内数据库读写和调度间隔。
- 看板 123 条 SQL、待我决定 94 条（与 [12-06 性能评审](../performance-review-20261206/README.md)一致），慢日志现在每次都会记下来。

## 5. 验证

- 服务端：
  - `tests/agent/kernel/test_run_trace_pg.py`（真实 Temporal 主图整链，隔离 pdos_test）通过：节点依次为整理上下文、调用模型、执行工具、调用模型、核对、收尾，各带排队/租约/用时；2 次模型调用及其上下文分段与要求的工具；工具用时；内容不外泄；公开事件流不带 `node_span`。
  - `tests/ops/test_request_context.py` 3 项（请求编号沿用/新建、Server-Timing 只计本请求 SQL、慢日志只记路由模板与语句文本）通过；`tests/ops/test_tracing.py` 修了 12-05 起的既有失败（测试替身缺 `data_categories`）后 5 项通过。
  - 受影响回归：按关键词（图插件、子任务、事件流、过程视图、等待与答复、`run_node`）选出 56 个文件（[清单](regression-files.txt)），隔离 pdos_test 上 330 通过、104 跳过、9 失败（[摘要](regression-summary.log)）。把节点记录换成空操作（测试插件，不改源码）重跑这 9 项，结果相同，节点记录不是原因；其中过程视图一项是测试替身缺 `facade_kind`（过程视图早先加了该列），读取绑定与注入指令几项落在其他会话有未提交改动的工具与模型适配代码上。本组没有改它们。
- Web：`route-run-trace.test.mjs` 3 项（追踪路径放行、请求编号转发与回带、Server-Timing 过滤）、BFF 全部路由用例 214 项、`run-process.test.mjs` 14 项（含“耗时与调用链”渲染）、`lib/run-trace` 4 项通过；改动文件 tsc、eslint 无错。`features/xiaopai` 全部 300 项中 1 项失败（`run-candidates.test.mjs` 通用候选标签与服务器白名单的 `work.task.start`），来自其他会话对 `generic_candidates.py` 的未提交改动，与本组无关。
- 整链：临时 API（8911，工作树代码，工作流关）+ 临时 Web（3043），浏览器内经 BFF 取回 `30bce597` 的追踪 200，响应带 `X-Request-ID` 与 `Server-Timing: app;dur=339.8, db;dur=81.5;desc="8 queries", bff;dur=343.0`；慢日志当场记下看板请求。运行页面板的浏览器目视检查没做成：会话列表本身打不开（D866），面板只由渲染用例覆盖。

## 6. 没做、要注意的

- 预览的 API（8901）与 Worker 没有重启，所以预览上的新运行还没有 `node_span`、页面请求还没有 Server-Timing；重启前核对预览库迁移版本与在跑的运行，并先问正在用预览的会话。
- 请求编号与 `Server-Timing` 只经通用转发 `[...path]/route.ts` 到浏览器；`web/src/lib/server/` 的 16 个专用代理（含会话列表）还没转发，见[架构审计](architecture-audit.md) A4。
- 服务端异常处理不记日志（审计 A5）；日志只在本机进程输出，没有集中收集与检索；Web 页面自身的渲染耗时没有采集。
- 上下文只给结构（字段、分段、token、摘要）。要看某次调用送给模型的原文，只能从 Temporal 历史解码，还没有现成命令。
- 用户体验全面走查（D870）没在本轮做。

## 7. D866 会话列表修复

**原因**（预览库 `EXPLAIN ANALYZE`，以预览账号在行级安全下只读执行）：可读会话 CTE 被估成 1–2 行，实际 53–66 行。规划器因此用嵌套循环：每个会话都经 `ix_kernel_project_runs (tenant, requester)` 把发起人的全部 157 个运行重读一遍，逐行做行级安全检查（`kernel_read_set_visible`、`kernel_project_visible`、品类与产品可见性），外面再套一层会话循环，约“会话 × 会话 × 运行”次检查；隐藏运行头（工作状态里的目标）也在循环里重算（66 × 31 ms）。三个范围（个人、两个品类）并行执行，分别 16 s、57 s、130 s。

**修法**（`server/pdos_next/agent/session/session_views.py::_runs`，统一列表、按品类列表和会话运行页共用）：先在 `agent_runs` 自己的行级安全下只读一次可读会话的运行（`readable_session_runs AS MATERIALIZED`），再按原来的连接条件绑定会话范围；合并后的运行头 `readable_run_heads` 也只算一次。行级安全策略、连接条件和返回字段都没改，没有加索引或迁移。

| 度量 | 修前 | 修后 |
| --- | ---: | ---: |
| 进程内 `read_unified_list`（同一预览数据） | 147.3 s | 0.87–1.05 s（3 次） |
| 最慢一条 SQL | 130.4 s | 0.33 s |
| 接口 `GET /v1/personal/agent-conversations/unified`（临时 API 8911） | 149,632 ms（1 次） | p50 466 ms，p95 627 ms（5 次，[http-after-d866.json](http-after-d866.json)） |

**等价**：用 HEAD 的 `_runs` 与修后代码对同一数据逐字节比较（除时间戳）：统一列表“进行中”50 条、搜索“立项”9 条、个人范围 23 条，完全一致；修后两步之间另比较了 5 组（含“已归档”和单个品类），也一致。

**回归**：按关键词（会话列表、会话呈现、运行页、历史目标）选 25 个文件（[清单](d866-regression-files.txt)），隔离 pdos_test：215 通过、5 跳过、3 失败（[日志](d866-regression.log)）。`test_retrieval_feedback_pg` 两项在 W19 回归里就失败（与本修复无关）；`test_citation_inheritance_pg` 一项单独重跑通过（共享测试库并发，且该文件与企业检索代码有其他会话的未提交改动）。`test_session_views.py` 两条 SQL 形状断言改为新列名，并加断言“只读可读会话的运行、只读一次”，9 项通过。

**同时量的其他页面**：`perf_baseline.py compare` 把看板、待我决定、项目列表、驾驶舱、概览标为慢 25–83%。这些接口不经过改动的代码，SQL 条数一模一样，测量时本机负载约 8.5（其他会话在跑测试），按噪声记，没有据此下结论；比较要在同等负载下重测。

## 8. D867：说不清的时间去了哪里

旧运行没有节点记录，但每条运行事件都有时间。把 11-28 起 19 个完成或部分完成的运行里相邻事件的间隔按“从哪一步到哪一步”汇总（只读，预览库）：

| 相邻事件 | 次数 | 中位 | 合计 | 含义 |
| --- | ---: | ---: | ---: | --- |
| `egress_checked → context_observed` | 54 | 7.41 s | 518 s | 一次模型调用：服务商用时 + 返回后处理 |
| 其中扣掉服务商 `total_ms` | 54 | **1.13 s**（p90 1.86 s） | | 返回后到计量写入：结算、成本、前缀比较 |
| `model_started → egress_checked` | 54 | **1.19 s** | 61 s | 调用前：装配消息、预约额度、出站判定 |
| `accepted → context_projected` | 18 | 1.03 s | 30 s | 受理到上下文就绪 |
| `context_observed → finished` | 19 | 0.92 s | 25 s | 核对与收尾 |
| `working_state_updated → model_started` | 35 | 0.37 s | 15 s | 下一个模型节点开始 |

每次模型调用前后约 2.3 秒、每次运行约 2.8 次调用，合计约 6.5 秒，就是基线里 p50 7.5 秒“模型和工具之外”的主体。

**代码层面**：用替身模型跑真实 Temporal 主图（`test_run_trace_pg.py`），用测试插件把每个节点线程包进 cProfile（不改源码）。两轮的运行，节点里共 4.8 秒，替身模型本身不耗时：

| 项 | 次数 | 累计 |
| --- | ---: | ---: |
| 运行事务 `ScopeLoader.transaction` | 168 | 2.46 s |
| 授权复核 `ScopeLoader._shared_authority` | 97 | 1.11 s |
| `tenant_session`（含以上） | 220 | 1.09 s 自身 |
| 租约守护 `lease_watch` | 12 | 4.09 s（包住整个节点体） |
| 节点记录 `node_span` 写入 | 12 | 0.21 s |

结论：时间花在大量小事务和每个事务里的授权复核上。复核是有意的（撤权立即生效），不在节点内缓存，因为缓存会让写入落在撤权之后。减少事务、合并节点（`verify` 并入 `finalize`、`prepare_context` 并入首个模型节点）已是 D831，改图结构影响在途工作流回放，要随发布窗口做。`result.read` 约 2.5 秒是有意的整份重读核权，12-06 的修复已让多数情况不再触发；剩下的就是被重读的“我的工作”读取本身（D873）。

## 9. 其余补充（12-07 晚）

- **模型原文解码**：`tools/xiaopai_model_input.py --runtime <runtime.json> --run <id> [--turn N] [--system] [--out FILE]`。从 Temporal 历史取每个 `xiaopai.model` 节点的输入与结果：送给模型的循环消息（信封、助手轮、工具结果）原样输出，模型回复，加上账本里的模型版本、提示词版本与摘要、工具定义摘要、技能、已披露工具；`--system` 打出该提示词版本冻结的全文。原文含发起人的对话与工具结果，只输出到终端或仅本人可读（0600）的文件。预览运行 `30bce597` 的 4 次调用与账本逐一对上。
- **浏览器请求记录**：`web/src/lib/browser-api.ts` 每次调用自带 `X-Request-ID`，`web/src/lib/request-log.ts` 留本页最近 50 次调用（路径只保留编号、去掉查询值），控制台 `__pdosRequests()` 取用；错误对象带 `requestId`。用例 3 项通过；`lib`、`shell`、`my-work` 前端用例 412 项全过。
- **16 个专用代理不逐个改**（理由见清单 D864）。试改后，这些代理的 12 个测试文件约 80 个用例因各自手写依赖表与逐字请求头断言而失败；已全部还原，改由 BFF 合并为生成式转发时一并带上（审计 A3）。
- **看板与“待我决定”**：量过、未改，原因与下一步见清单 D873。
