# 架构审计：现状与技术债务（2026-12-07，W19 · D869）

只读审计。本文写的是代码**现在是什么样**，不是设计稿的意图。数字都是 12-07 在工作树（`pdos-next/design-v1.1`，含未提交改动）上用 `wc`、`find`、`grep`、Python `ast` 量出来的；量不到的会写明。性能数字引自 [12-06 性能评审](../performance-review-20261206/README.md)和本目录的 `http-baseline.json`、`agent-baseline.json`（12-07 预览）。

## 1. 现状一览

### 1.1 分层

| 层 | 位置 | 说明 |
| --- | --- | --- |
| 浏览器 | `web/src/features/*` | 整个产品是 `/` 上的一个客户端壳（`app/page.tsx` 15 行渲染 `AppShell`），用 `/?area=…` 查询参数路由；除 ui-lab 外只有 8 个 `page.tsx`；310 个 tsx 里 281 个是 `"use client"`。没有 SWR / React Query 这类共享数据缓存层。 |
| Next BFF | `web/src/app/api/[...path]/route.ts`（916 行）＋ 51 个专用 `route.ts` ＋ 16 个 `lib/server/*-proxy.ts` | 带会话 Cookie 换 Bearer，用手写路径白名单放行，部分命令在 BFF 先校验请求体，再 `fetch` 到 FastAPI。 |
| FastAPI | `server/pdos_next/api.py` 的 `create_app`，入口 `asgi.py` | 一个函数装配全部路由：49 次 `register_*` 调用，另有 64 个内联路由。试点编排用 2 个 uvicorn worker，`--no-access-log`（`infra/compose.pilot.yaml:129-137`）。 |
| 领域 | `pdos_next/domain/*`（15 个子包）、`core/` | 同步 SQLAlchemy，统一命令入口在 `core/service.py` 和 `core/command_handlers.py`。 |
| PostgreSQL | `server/migrations` | 约 261 张表开了 `FORCE ROW LEVEL SECURITY`。可见性和大量业务规则写在 PL/pgSQL 函数和触发器里。 |
| 小Pai | `agent/*`、`workflows/*` | Temporal ＋ `temporalio-langgraph==0.1.0` 插件，见 1.3。 |

### 1.2 一次页面读取的路径

浏览器 `fetch('/api/v1/…')` → `route.ts` 的 `forward()`（从第 237 行到第 916 行，约 680 行）：先按路径正则判断，设置 95 个布尔路由标志，部分 POST 还要过 13 个手写 `valid*` 校验函数；超时按请求取 60 s、180 s 或 600 s（第 893 行），整份响应读成 `arrayBuffer` 后再返回（第 909 行），带上 `X-Request-ID` 与 `Server-Timing` → FastAPI 的 `CountingMiddleware`（`ops/metrics.py`）记录请求编号、SQL 用时和条数，超过 1 s 写慢日志 → 同步路由函数在线程池里执行（361 个是同步 `def`，10 个是 `async def`）→ SQLAlchemy 连接池（每个引擎 12＋18，`core/database.py:24-45`；每个 worker 各一份）→ PostgreSQL，RLS 策略对每一行调用 PL/pgSQL 可见性函数（如 `category_access`）。

### 1.3 小Pai 一次运行的路径

API（`agent/session/api.py`）登记运行 → Temporal 启动主工作流 → `agent/kernel/plugin_graph.py` 定义 LangGraph 拓扑：`prepare_context → model →（tools → [dispatch_subtasks → collect_subtasks] → await_resolution → rollover_gate → model）… → verify → finalize`。8 个 Activity 节点和 2 个 Workflow 节点，`rollover_gate` 在历史达到 8 MB 或连续 6 个模型轮次后续作新工作流。Activity 的主体由 `workflows/graph_nodes.dependency("kernel_node")` 绑定到 `AgentKernel`；`agent/domain_bindings/node_host.py` 负责租约、等待答复、续接数据的取出和存回。模型调用经 `agent/governance/gateway.py`（`_turn` 566 行）走 `providers/agent_client.py`。工具经注册表和领域受控命令写入。五类隔离子任务由 `workflows/subtask_graph.py` 作为子工作流执行。全仓共 21 个 `@workflow.defn`、24 个 `@activity.defn`，图内只用 `InMemorySaver`（`workflows/graph_runtime.py:75`）。

## 2. 规模与分布

### 2.1 后端 Python（`server/pdos_next`：1,131 个文件，300,369 行）

| 包 | 文件 | 行数 | | agent 子包 | 文件 | 行数 |
| --- | ---: | ---: | --- | --- | ---: | ---: |
| domain | 630 | 182,570 | | domain_bindings | 54 | 16,197 |
| agent | 336 | 77,813 | | enterprise_search | 84 | 15,529 |
| originals | 36 | 13,467 | | session | 49 | 13,382 |
| core | 26 | 8,289 | | subtasks | 48 | 9,471 |
| integrations | 24 | 4,098 | | memory | 35 | 8,012 |
| schemas | 25 | 3,339 | | governance | 17 | 5,468 |
| providers | 6 | 2,106 | | kernel | 22 | 4,727 |
| api.py（单文件） | 1 | 1,925 | | research | 10 | 2,460 |
| ops / workflows / bootstrap | 7 / 12 / 10 | 1,547 / 1,514 / 1,323 | | model_configuration | 11 | 2,116 |
| 其余 4 个小包 | 15 | 2,293 | | model_gateway | 5 | 451 |

domain 下最大的子包：quality 31,586 行，manufacturing 31,395 行，projects 31,152 行，builds 19,248 行，categories 17,770 行，change 16,267 行，verification 12,043 行。`agent/prompt_packages` 和 `agent/skill_packages` 是非代码资产，共 48 个文件。另外 `tools/` 有 45 个脚本，共 14,654 行。

**最大的 15 个 Python 文件**：`originals/lifecycle/catalog.py` 5,928（手工维护的全库列名目录）· `domain/builds/test_resources/service.py` 2,813 · `domain/verification/launch/service.py` 2,587 · `domain/projects/npi/starter.py` 2,216 · `domain/builds/start/service.py` 1,949 · `api.py` 1,925 · `domain/verification/results/service.py` 1,888 · `domain/verification/handoff/service.py` 1,869 · `domain/builds/operational_facts/service.py` 1,624 · `domain/change/execution/service.py` 1,596 · `domain/quality/execution/service.py` 1,584 · `domain/quality/capa/paired.py` 1,546 · `core/service.py` 1,458 · `core/models.py` 1,444 · `domain/builds/professional_authority/service.py` 1,413。

超过 800 行的文件有 62 个，超过 1,500 行的有 12 个。300 行以上的函数有 35 个，最长的是：`api.py: create_app` 1,877 行（内含 75 个嵌套函数）、`agent/session/api.py: router` 820 行、`manufacturing/release/material_owner.py: _collect` 578 行、`agent/governance/gateway.py: _turn` 566 行、`change/order_service.py: read_phase` 552 行。

### 2.2 前端 TS/TSX（`web/src`：85,269 行，含测试）

| 目录 | 文件 | 行数 | 说明 |
| --- | ---: | ---: | --- |
| features | 406 | 55,673 | categories 11,243 · projects 7,935 · xiaopai 7,800 · builds 7,586 · settings 5,815 · my-work 4,780 |
| app | 98 | 16,824 | 其中 ui-lab 13,194（设计参照，非 localhost 访问返回 notFound）、api 3,088 |
| lib | 132 | 12,346 | 各领域的读取和视图函数，`lib/server` 是 BFF 代理 |
| components | 6 | 426 | shadcn 基础组件 |

**最大的文件**：`ui-lab/platform/platform-preview.tsx` 3,062 · `categories/preproject/market-import-sheet.tsx` 1,467 · `ui-lab/platform/product-preview.tsx` 1,349 · `ui-lab/platform/pai-preview.tsx` 1,212 · `ui-lab/platform/organization-preview.tsx` 1,204 · `categories/category-material-editor.tsx` 1,095 · `my-work/inbox.tsx` 950 · `app/api/[...path]/route.ts` 916 · `knowledge/knowledge-library.tsx` 899 · `settings/npi-frameworks.tsx` 785 · `projects/project-work.tsx` 734 · `preproject/proposal-document.tsx` 733 · `ui-lab/platform/pai-preview-state.ts` 733 · `create/personal-xiaopai.tsx` 651 · `ui-lab/platform/project-tasks.tsx` 605。不计测试，超过 800 行的有 9 个。

### 2.3 迁移与数据库内逻辑

- `migrations/versions`：314 个修订文件（20,086 行，1.7 MB），编号 `s0_0001`–`s0_0977`，中间空号共 663 个（各会话预留后没用上）。另有 169 个 `migrations/schema_s0_*.py` 快照文件，共 92,563 行、9.4 MB，其中 80 行单行超过 5,000 字符；最大的 `schema_s0_0001.py` 784 KB，`schema_s0_0849.py` 752 KB。
- 在全部迁移和快照里计数：`CREATE POLICY` 952 处，去重后 312 个策略名；`DROP POLICY` 197 处；`FORCE ROW LEVEL SECURITY` 覆盖约 261 张表；`CREATE [OR REPLACE] FUNCTION` 1,454 处，去重后 561 个函数；`CREATE TRIGGER` 1,023 处，去重后 400 个触发器；`RAISE EXCEPTION` 3,164 处。
- 重写次数最多的函数：`m3_lifecycle_nodes` 47 次，`m3_lifecycle_source_links` 31 次，`m3_lifecycle_row_links` 23 次，`lifecycle_reference_gate` 16 次，`direct_source_set_visible` 15 次。每次都把整个函数体复制进新的快照文件。

### 2.4 API 面

- 后端有 411 个路由装饰器，挂在 371 个处理函数上：253 个 GET、157 个 POST、1 个 PUT。按包分：`api.py` 内联 64 个，agent/session 60 个，domain/projects 45 个，domain/my_work 35 个，agent/memory 35 个，domain/categories 27 个，domain/manufacturing 25 个，knowledge 和 core/accounts 各 18 个，integrations/dingtalk 17 个，agent/governance 16 个，其余合计不到 50 个。`contracts/openapi.json` 列了 369 条路径。
- BFF 白名单（`route.ts`）：26 个具名路径正则，另有大量内联正则；12 个命令集合，涉及 54 个不同的操作名；13 个手写请求体校验函数；`forward()` 里有 95 个由路径推出的布尔标志。web 侧没有任何代码读取 `openapi.json`，白名单完全手工维护。11-01 以来 `route.ts` 被 48 个提交改过，`api.py` 35 个（同期全仓 446 个提交）。

### 2.5 测试

- 服务端：`server/tests` 有 1,019 个测试文件、7,812 个测试函数、292,696 行，与被测代码（300,369 行）大致一样多。需要 PostgreSQL 的：按命名规则（`*_pg.py` 293 个、`*_pg/` 目录下 34 个）是 327 个文件，占 32%；按用到 `engines`/`setup` 夹具估算约 368 个，占 36%。按目录分：agent 427 个，projects 87 个，categories 81 个，manufacturing 76 个。
- Web：261 个测试文件（61 个 `.test.ts[x]`、200 个 `.test.mjs`），2,396 个用例，31,156 行。用 `node:test` 运行，其中 205 个文件先用 `ts.transpileModule` 编译源码、再放进 VM 执行。`web/package.json` 没有 `test` 脚本。
- 仓库里没有 CI 配置（没有 `.github/`、GitLab CI 或 Makefile）。测试靠各会话按关键词手动选跑，PG 测试共用一个 `pdos_test` 库。

### 2.6 耦合热点

- 被导入最多的模块，按导入它的文件数计：`core.service` 387 个，`core.models` 369 个；按导入语句计：`errors` 466 条，`core.database` 213 条，`core.schema_base` 126 条，`schemas.verification.contracts` 114 条，`agent.session.models` 160 条。
- 函数内的延迟导入有 2,163 条，占全部 `pdos_next` 内部导入（6,256 条）的 34.6%，分布在 362 个文件里。这些主要是为了绕开循环导入。
- 按包统计的双向依赖：只算模块顶层导入有 55 对，算上延迟导入有 100 对。`core` 与 11 个 domain 子包互相依赖：`core/command_handlers.py` 有 62 条导入指向 domain/agent，`core/service.py` 有 20 条函数内的反向导入。domain 内 `projects` 依赖 11 个兄弟子包，`my_work`、`knowledge`、`change`、`manufacturing` 各依赖 7 个。
- 本次没有做模块级的环检测（只按包统计）。

### 2.7 可观测性现状

| 已有 | 位置 / 说明 |
| --- | --- |
| 请求编号、`Server-Timing`（app 和 db 用时、SQL 条数）、超过 1 s 的结构化慢日志 | `ops/request_context.py`（102 行）、`ops/metrics.py`（158 行）；BFF 在 `route.ts` 里生成和透传编号 |
| Prometheus `/ops/metrics`：`pdos_up`、HTTP 状态类别计数、总时延直方图、数据库是否可连 | `ops/metrics.py`，需要令牌，只有 `class` 一个标签 |
| Worker 指标、探针（存活、5xx 比例、队列积压、模型失败率）、钉钉告警 | `ops/worker_metrics.py` 199 行、`ops/probe.py` 447 行、`ops/alerts.py` 107 行 |
| 小Pai 追踪：节点 span、模型调用、上下文分段、工具用时、可能原因 | `agent/session/node_spans.py` 89 行、`run_trace.py` 491 行、`process_view.py` 392 行、`context_observability.py` 322 行、`ops/tracing.py` 533 行（OTel API，可选 JSONL）、`tools/xiaopai_trace.py` |
| 性能基线与对比 | `tools/perf_baseline.py`、`config/perf/read-suite.json` |

| 缺失 | 证据 |
| --- | --- |
| 日志配置与集中收集 | 全仓没有 `basicConfig`/`dictConfig`；`logger.info/warning/error/exception` 一共只有 10 处；uvicorn 关了访问日志；D864 已写明日志只在本机进程输出 |
| 错误日志 | `api.py:343/354/366` 的异常处理器只返回统一错误码，不写日志；有 99 处 `except Exception` |
| 指标维度 | 没有路由、状态码、数据库连接池、线程池、Temporal 调度延迟这些维度；计数器在进程内，试点开 2 个 worker，一次抓取只能读到其中一个 |
| Trace 导出 | `pyproject.toml` 没有 OTel SDK 或导出器（`opentelemetry-api` 只是间接依赖），不开 JSONL 时 span 不落地 |
| 前端 | 没有 Web Vitals 和前端错误上报（D864 剩余项） |

## 3. 技术债务清单

| 编号 | 问题 | 证据 | 影响 | 建议 | 优先级 |
| --- | --- | --- | --- | --- | --- |
| A1 | 读路径的耗时被 RLS 逐行算可见性主导，并随个人运行历史线性增长 | 一次“我的工作”读取约调用 `category_access` 7,000 次（12-06 评审 §2）；基线里 `personal/boards` 跑 123 条 SQL，p50 1,104 ms，`run-decisions` 跑 94 条，p50 1,032 ms；D866 会话列表 149.6 s；为此有 15 个辅助函数被强制改用通用计划（`s0_0975`） | 性能 | 先修 D866，再给看板和待决运行建只读汇总：写入时维护“主体 × 品类”的可见集合，读取时只做一次集合判断。D833 的“每条查询算一次权限”已证明收益有限，不要重做 | 高 |
| A2 | 业务规则在 PL/pgSQL 触发器和 Python 里各写一遍 | 去重后有 400 个触发器、561 个函数，`RAISE EXCEPTION` 3,164 处；P250 起因④；P241 时 `assert_work_task` 触发器拒绝了 Python 已放行的写入（确认稿 P241 起因③） | 可维护、正确性 | 按 D818 逐个领域把规则迁回 Python，数据库只保留 RLS、外键、唯一约束和只追加审计。先迁改动最频繁的 work/task 和 change | 高 |
| A3 | BFF 手写白名单和重复校验，是改动最频繁的热点 | `route.ts` 916 行，`forward()` 约 680 行，26 个路径正则、13 个校验函数、95 个标志；`openapi.json` 的 369 条路径没人用；11-01 以来改了 48 次 | 可维护、正确性（白名单和后端会漂移） | 从 `contracts/openapi.json` 生成放行表（路径模板、方法、超时档）；去掉 BFF 里的请求体校验，代码注释本身就写着“领域层会再校验”；BFF 只保留鉴权、同源检查和超时 | 高 |
| A4 | 请求关联只覆盖兜底路由 | 16 个 `lib/server/*-proxy.ts` 都不带 `X-Request-ID`；D866 的慢接口走的是 `pai-session-presentation-proxy.ts:20-22`，浏览器看不到编号和 `Server-Timing` | 可观测 | 抽出一个公共的 `upstreamFetch()`（编号、计时、超时、错误映射），所有代理都改用它 | 高 |
| A5 | 出错时没有日志可查 | 没有日志配置，全仓只有 10 处 logger 调用；`api.py:343`（DomainError）、`:354-355`（校验错误，字段细节也被丢掉）、`:366`（IntegrityError，触发器的 23514 被统一映射成 VALIDATION_FAILED）都不写日志；uvicorn 关了访问日志 | 可观测 | 加 JSON 日志配置，带请求编号；4xx 中的 409/422 和全部 5xx 记一行（错误码、约束或触发器名、路由模板）；试点随 D210 接入集中收集 | 高 |
| A6 | 小Pai 每轮的固定开销大，而且一大块时间算不到任何环节 | 19 次运行里，不属于模型也不属于工具的时间 p50 7.5 s、p95 32 s；运行活动时间 p50 30.9 s、p95 108.8 s；每轮约 7 个 Activity，首字前约 20 个带权限核对的事务（D831）；`workspace.inspect` p95 2,964 ms | 性能 | 先按 D867 用 node_span 把时间拆开；再把 `verify` 并入 `finalize`、`prepare_context` 并入首个模型节点（用 Temporal patch 或版本化兼容回放）；Activity 内复用权限判定结果 | 高 |
| A7 | 页面读取的 SQL 条数多，有重复读 | 看板 123 条、待决运行 94 条、项目概览 91 条，其中项目行读了 7 次（D830）；注意项是 21 段 UNION、107 KB 的 SQL，光规划就 210 ms | 性能 | 每个读模型做一次批量装载；`perf_baseline.py` 的对比加上 SQL 条数上限，作为回归门槛 | 中 |
| A8 | 请求内再开线程并发查库，和其他页面抢数据库 | 路由处理函数 361 个同步、10 个异步；9 个模块在请求里开 `ThreadPoolExecutor`（如 `my_work/boards.py:132` 开 5 个线程）；看板 db 时间 p50 2,392 ms，超过墙钟 1,104 ms；12-06 评审测到页面 0.1 s 的读取被拖到约 1 s | 性能 | 给请求内并发定上限，或与 A1 的汇总读模型一起取消扇出；导出连接池指标后再调 `PDOS_DB_POOL_SIZE` | 中 |
| A9 | core 与 domain 互相依赖，大量延迟导入 | 包级双向依赖 55 对（算上延迟导入 100 对）；延迟导入 2,163 条，占 34.6%；`core/command_handlers.py` 有 62 条指向上层的导入 | 可维护（改一处牵动多处、启动顺序脆弱） | 改成领域在启动时把处理器注册进 core，core 不再导入 domain；加一个导入方向测试，禁止 `core → domain/agent` | 中 |
| A10 | 应用装配是一个 1,877 行的函数，生产入口带着测试开关 | `api.py: create_app` 1,877 行，内含 75 个嵌套函数和 64 个内联路由；26 个参数里 12 个是 `*_synthetic_profile(s)`；`asgi.py` 从 12 个环境变量读这些开关（`api.py` 里“synthetic”出现 54 次，全仓 88 个文件） | 可维护、正确性（误配会进生产） | 内联路由迁回各领域的 `register_*`；合成场景开关收进一个测试或预览专用的装配函数，生产入口只接受真实配置 | 中 |
| A11 | 迁移快照体积大，函数重写无法审阅 | 169 个快照文件，92,563 行，9.4 MB；`m3_lifecycle_nodes` 被整体重写 47 次；80 行单行超过 5,000 字符 | 可维护 | 每个函数只保留一份规范的 `.sql` 源文件，迁移只引用它并校验哈希；试点前重做一次基线（这会改变迁移纪律，须先在确认稿写决策记录） | 中 |
| A12 | 超大文件和长函数 | 超过 800 行的 Python 文件 62 个，300 行以上的函数 35 个；`agent/session/api.py: router` 820 行，`gateway._turn` 566 行；`originals/lifecycle/catalog.py` 5,928 行的列名目录靠手工同步 | 可维护 | 从改动最频繁的文件开始拆（session/api、gateway、builds 和 verification 的 service）；列名目录改成从 `information_schema` 生成，再加差异测试 | 中 |
| A13 | 测试没有自动门禁，共享测试库会假失败 | 没有 CI 配置；web 没有 `test` 脚本；D854 有 5 个用例在干净的 HEAD 上也失败；共享 `pdos_test` 的计数或延迟类测试会假失败（会话记忆）；PG 测试约占 32–36% | 正确性 | 加一条本地门禁命令（ruff、tsc、node 测试、不需要 PG 的 pytest），PG 测试每次运行用独立 schema 或临时库；先修 D854 | 中 |
| A14 | T2 兼容垫片造成两套口径 | `core/command_handlers.py:94-111, 267`：`SIMPLIFIED_T2_OPERATIONS` 里的 12 项在表、触发器、确认表上仍按 T2，运行时按 T1 处理 | 正确性、可维护 | 按 D817 把这 12 项正式改成 T1，连同触发器和约束的迁移一起做，然后删掉垫片 | 中 |
| A15 | 指标和 trace 没法用来定位 | 只有 3 个指标系列，没有路由标签；计数器按进程算，试点开 2 个 worker；没有 OTel SDK 或导出器 | 可观测 | 加路由模板标签（基数有限）、连接池和线程池指标；多进程模式下聚合；需要时引入 OTel SDK 和 OTLP 导出器 | 中 |
| A16 | 执行插件版本早，改图受回放约束 | `pyproject.toml` 锁定 `temporalio-langgraph==0.1.0`；D831 已指出改图结构会影响在途工作流的回放 | 正确性、可维护 | 建立图版本号和回放检查（已有 `tools/workflow_replay_check.py`），每次改图前必须跑 | 低 |
| A17 | 进程内续接缓存没有上限 | `node_host.py:23, 91`：`_continuations` 只增不删，Worker 长时间运行会一直变大 | 正确性（内存） | 改成有上限的 LRU，或者在每次运行结束时清掉 | 低 |
| A18 | 前端没有共享的数据层 | 单壳加查询参数路由；没有请求缓存库；角标读取曾和页面读取重复（12-06 评审 §1），现在靠 `shell-preferences.ts` 手工去重；11 个文件在轮询 | 性能、可维护 | 引入一个轻量的请求缓存层（按 key 去重、按时间过期），先在壳层、我的工作和项目区用 | 低 |
| A19 | ui-lab 设计参照占 web 代码的 15% | `app/ui-lab` 13,194 行，用 CSS Modules 另写了一套组件 | 可维护（与产品实现会漂移） | 视作冻结的参照，不再扩写；新的视觉稿直接落到 `features` 里 | 低 |

## 4. 与不可协商项的偏差

没有发现明确违反的地方。核对过的点如下：

- 执行路径：主图只经 Temporal 插件运行，图内只用 `InMemorySaver`。`workflows/` 以外没有直接 `invoke`/`stream` LangGraph 图。模型的 HTTP 调用集中在 `providers/`；`agent/research/providers.py` 直连的是 Tavily 和 Firecrawl 搜索，不是模型。
- 写入分级：`SIMPLIFIED_T2_OPERATIONS` 有确认稿 P241 记录，不算偏差，但它是 A14 列出的垫片。

两处离边界很近，建议在改动时一并处理：

1. 不可协商项 3 不允许把提示词、技能包或工具集的**版本**写进数据库约束或触发器。现在没有写版本，但 PL/pgSQL 里硬编码了技能包的**键名**：`s0_0914_npi_automatic.py:41,65` 写了 `work_management`，`s0_0926_npi_candidate_authorship.py:57` 也写了，`quality_issue` 和 `jtbd` 也出现在快照里。技能包改名就得做迁移。随 A2 迁回 Python 时去掉。
2. 不可协商项 7 要求交互命令 p95 在秒级。会话列表 149.6 s（D866）、待决运行和看板约 1.0–1.2 s。前者明确不达标。

## 5. 建议的处理顺序

1. **先让问题能被看见，成本低**：A4（所有代理统一带编号和计时）、A5（日志配置和错误日志）。做完再定位 D866 和 D867，更快更准。
2. **修最痛的性能问题**：D866 → A1 的汇总读模型（看板、待决运行）→ A7 的 SQL 条数门槛 → A6 按 node_span 拆开时间后再合并节点。每一步都用 `perf_baseline.py compare` 验证。
3. **降低改动成本**：A3 从 OpenAPI 生成 BFF 放行表 → A14、A2 按领域把规则迁回 Python（D817、D818）→ A9、A10 理顺 core 和 domain 的依赖方向、拆分 `create_app`。
4. **门禁和指标**：A13 的本地门禁命令和独立测试库，A15 的指标维度。
5. 其余低优先级项（A11、A12、A16–A19）在动到相关代码时顺手处理；A11 重做基线前须先写决策记录。

量不到或本次没做的：模块级的精确环检测；前端包体积（没有构建）；ECS/RDS 上的绝对耗时（本地 Docker 5 核）；迁移全链执行时间（不允许碰数据库）。
