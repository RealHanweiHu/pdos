# 小Pai 响应链路“减调度、做预聚合”方案复核与回应（agy，2026-12-16）

依据代码独立核对、W19/W22 证据及 `AGENTS.md` 不可协商项，回应 `.local/w23-response-chain/draft-claude.md`。

---

## 1. 对草稿 §4 五个问题的逐条回应

### 问题 1：§0 的事实修正是否同意？（尤其“网页入口不靠轮询”）
**结论：修改（同意主体判断，修正 3 处代码细节与时间区间归因）。**

1. **入口推送 vs 轮询（同意主结论，收窄“轮询入口”名单）**
   - 网页对话确非轮询：`server/pdos_next/agent/session/api.py:419-425` 在 `_admit()` 提交后直接 `await ports.start_workflow(ref)`（API 在 `server/pdos_next/api.py:350-361` 绑定 `TemporalPort`）；`server/pdos_next/workflows/worker.py:435` 的 `dispatch_pending_runs`（`server/pdos_next/agent/session/temporal_port.py:110-140`）确为崩溃/暂不可用兜底。
   - **修正草稿 §0.1 的其余入口归类**：除网页发起外，**网页答复恢复**（`api.py:830-839` 直接 `signal_workflow`，`dispatch_pending_answers` 亦为兜底）、**手动触发自动化**（`server/pdos_next/domain/automations/api.py:76-81`）以及**讨论区 `@小Pai` 启动 Run**（`server/pdos_next/domain/projects/discussions/api.py:34-46, 68-69`）均已推送启动。真正走 `poll_deliveries` 1 秒轮询（`worker.py:36-53, 431-446`）的只有：**钉钉入站**（`integrations/dingtalk/api.py:133-135` 只落库，由 `integrations/dingtalk/workflow.py:112-169` 轮询发现）、**定时/事件服务端自动化**（`worker.py:432, 434`）、**讨论区 Run 结束后的回帖投递**（`discussions/agent_delivery.py:402-438`）及**记忆索引/向量化**（`worker.py:437-440`）。
   - 另：网页 SSE 流已采用 PG `LISTEN/NOTIFY`（`api.py:873-930`、`core/stream_notifications.py:12-77`，通道 `pdos_agent_run_events`），1–2 秒超时只是授权到期重检兜底。

2. **7.5 秒主体的区间归因（同意主结论，修正 1.13 s 边界）**
   - W19 §8（`docs/reports/evidence/w19-diagnosability-20261207/README.md:105-114`）中每调用 1.19 s + 1.13 s ≈ 2.32 s × 2.8 次 ≈ 6.5 s 确为 7.5 s 主体。
   - **修正**：草稿将 1.13 s（`egress_checked → context_observed` 扣 `total_ms`）全归为“服务商返回后处理”不准确。核对 `server/pdos_next/agent/governance/gateway.py:562-577`，`egress_checked` 在 **`_recheck_dispatch` 之前**就已写入；因此 1.13 s 实则包含：**调用前的 `_recheck_dispatch`（`gateway.py:573, 971-1000`）+ 可选 `_count_context`（`gateway.py:578-600`）+ 流式收尾 `delta_coalescer.flush()`（`gateway.py:638`）+ 返回后的 `proposal_context.check`/`settle`/冗余 `store.current`/`observe_context`/`context_observability.record_call`（`gateway.py:805-818`、`domain_bindings/host.py:307`）**。

3. **流式增量现状（修正草稿 §0.3 与 S1 描述）**
   - 草稿沿用 D831 旧描述称“流式增量每次写入都锁运行行”，但当前代码**已有两层合批**：`providers/agent_client.py:296-342`（`AnswerTextStream`，24 字或标点刷新）和 `gateway.py:38-75, 602-610`（`_TextDeltaCoalescer`，`main` 按 48 字 / 100 ms / 标点合批）。
   - 真实问题有二：① 标点列表（`\n。！？. ! ? `）会让短句/条目频繁击穿 48 字 / 100 ms 窗口，每次仍走 `run_store.py:17-31`（`lock=True` + `_shared_authority` + `MAX(sequence)` + `pg_notify`）；② **流式 `emit` 同步执行在 `client.turn()` 内**（`gateway.py:627-635`、`agent_client.py:1057`），所以它拖高的是 **`model_ms`（`total_ms`）** 而非 7.5 s 的 `unattributed_ms`（仅 `finally: flush()` 落在 `unattributed_ms`）。

---

### 问题 2：S1 把两遍复核收成一遍（同事务内先检后认领）是否削弱不可协商项 1/2？要不要交叉复核？
**结论：修改（按严格边界拆分后不削弱不可协商项 1/2，但须满足 4 项前提，且必须交叉复核）。**

1. **为什么按条件合并不会削弱守卫**
   - 核对 `gateway.py:280-288`（第一遍）与 `gateway.py:573, 971-1000`（`_recheck_dispatch` 第二遍）：在首次尝试（`resend == 0`）中，两遍之间只有纯 CPU 的上下文准入（`fit_messages`/`arrange`/`request_body`）与本地 DB 写，**没有任何外部网络 I/O**。
   - 若将 `check_messages`、`validate_skill_load`、`model_facts`/前缀与工具摘要核对、`proposal_context.check`、`context_guard`、`data_categories_for`、`model_configuration` 版本复核、`egress` 判定、价格卡校验全部收进**紧贴 `client.turn()` 之前的同一个 `lock=True` 事务**，并在全部通过后再在同一事务内完成 `claim`（写 `AgentToolCall` + 预约 `run.held_tokens`/`ValidationBudget`）与写 `egress_checked`：
     - 任一检查失败则整事务回滚——**零账本行、零预算预约**，严格保住“认领前先失败、账本不变”语义；
     - 权威检查与外发之间不再隔着 10+ 个零散事务，撤权窗口反而**更窄**。

2. **草稿 S1 写法须修正的 4 条硬边界**
   - **不能把 `fit_messages` 或 KMS 网络调用放进 `lock=True` 事务**：持有 `agent_runs`/`validation_budgets` 行锁期间绝不做 KMS RPC（`AliyunKms` 单次超时 2s/5s）或重 CPU 缩减。正确做法是：① 先无锁读取 `route`（KMS 在事务外解析）与 `_admission` 并完成 CPU 组装 `wire`；② 进入**单个 `lock=True` 权威事务**完成“全量复核 → 认领 → `egress_checked`”。
   - **必须保留 `resend > 0`（`gateway.py:476, 692, 758`）后的重检**：`while True` 循环在 2–4 秒退避后重新进入该权威事务，自动保证每次重发前重新核权、核源、核出站。
   - **必须保留 `_count_context`（`gateway.py:578-600`）之后的二次复核**：`client.count_tokens` 是真实网络 I/O，返回后必须再次复核再发 `client.turn()`。
   - **幂等回放（`saved is not None`，`gateway.py:531`）不可绕过 `context_guard`**：在权威事务内先跑完 `authority` + `context_guard` 再查已有 `AgentToolCall` 返回 `saved`，确保历史资料被撤权后即使回放也同样拒绝。

3. **是否需要交叉复核：必须。**
   - `gateway.py` 是不可协商项 1/2（出站、撤权、预算、账本原子性）的核心防线。依 P276 第 3 项，须先写决策记录，实现后提交前由另一方（agy）独立按代码复核，并补隔离 PG 用例验证：复核失败无残留账本/预约、resend 期间撤权必拒、`_count_context` 后撤权必拒。

---

### 问题 3：S2 摘要注入在 context 末尾，是否满足前缀冻结？按入口/路由档开关是否导致前缀抖动、缓存失效？
**结论：修改（满足前缀冻结、不破坏跨运行静态前缀缓存，但草稿漏了 3 项必补的安全/治理边界）。**

1. **前缀冻结与缓存影响（核对实际 wire 结构）**
   - 核对 `server/pdos_next/agent/kernel/wire_layout.py:65-104`、`providers/agent_client.py:124-150, 224-250`、`agent/session/context_layout.py:34-130`：
     - 主图实际发送顺序为：`system` → `tools`（含 `report_tools`，`providers/agent_wire.py:66-73`）→ `skill_body`（`cache_boundary="skills"`）→ `run_context`（固定范围对象）→ `run_envelope`（动态 `context` + `goal`，`cache_boundary="envelope"`）→ `loop`。
   - **满足不可协商项 4**：只要 S2 **不改 `system`、不改 `tools`（含工具描述）、不改 `skill_body`**，仅把工作摘要作为确定性动态字段注入 `envelope["context"]`（与现有 `memory`/`personal_memory`/`scope_recent`/`work_state` 一致，`host.py:114-181`），完全符合前缀冻结。
   - **注意实现陷阱**：若改为独立消息追加在 `prepare` 阶段，必须用 `run.server_message(...)` 生成 `_is_typed` 消息；否则 `wire_layout.py:73-76` 会把非 typed user 消息误判为 `skill_body` 塞到 `cache_boundary="skills"` 之前，直接毁掉跨运行缓存！**推荐直接走 `envelope["context"]` + `context_projection` 合同快照**，既受 `context_snapshots` 摘要校验和 `context_budget` 可逆缩减保护，又天然落在 `cache_boundary="envelope"` 内（若本运行走第 2 轮，第 2 轮可直接命中该摘要的缓存）。
   - **按入口/路由档开关不会引起缓存抖动**：
     - 跨运行缓存边界在 `system + tools + skills`（约 7k+ token），摘要在其后，开关与否完全不影响静态前缀命中；
     - 同运行多轮缓存只要求在 `prepare_context` 按已冻结的 `run.versions["task_routing"]`（`api.py:377` `freeze_at_start`、`task_routing.py:95-125`）一次性冻结，**后续轮次绝不重算、不更新、不开关**，即可保持 `context_layout.py:66-67` 的严格 `append_only`。

2. **草稿在 S2 上遗漏的 3 个硬边界（不先定清必返工）**
   - **边界 A：P222 私有项目污点传染（`personal_work_reads.py:51-53, 322-341, 854-861`）**
     - 非私有个人对话一旦读入用户私有项目事项，`guard_private_read` 会禁止该对话后续任何写入或联网检索。如果 S2 对“标准档”也广泛注入含私有项目的摘要：① 不标污点 = **绕过 P222**；② 标污点 = **误杀正常需要写入或联网的个人对话**！
     - **建议**：S2 仅在个人对话首轮、无 `read_sources`、且已冻结路由理由为只读状态查询（复用 `task_routing.py:53-59` `_is_status_lookup` 或其审定子集，排除写动词）时注入；若摘要含私有项目，**非私有运行默认只注品类可见项并标明 `private_items_excluded: true`**（需要私有项时仍由模型显式调 `my_work.read` 并触发 P222），或者严格限定在纯只读 `status_lookup` 下同步写入私有污点标记。两者须在决策记录里二选一。
   - **边界 B：P26 出站数据类别（`policy.py:30-68`、`run_store.py:72`）与撤权复核（`session_context.py:159-253`）**
     - 个人对话默认 `data_categories = ("public",)`（`run_store.py:72`）；“我的工作摘要”含内部任务/项目/提案标题，属于 `internal` 数据。注入摘要时服务器必须把 `internal` 纳入出站 `data_categories` 判定与回执（不可协商项 7），并明确该快照在历史续接（D757）与权限撤销时的 `check_conversation` 处理。
   - **边界 C：与看板/工具业务数字同源（D877/D880/D901）**
     - 摘要计数必须与 `boards.read` / `my_work.read` 共享同一读模型（即严格依赖 D873 落地，且摘要读取本身应压在 ≤ 150 ms 内），禁止另写一套计数 SQL。

---

### 问题 4：S3 用 `workflow.patched` 还是新工作流版本？合并 `prepare_context` 进首个 `model` 是否影响重试语义？
**结论：修改（采用仓库既有 `GRAPHS_BY_PROTOCOL` 新协议版本；同意合并 `verify`+`finalize`，反对合并 `prepare_context` 进首个 `model`）。**

1. **版本演进方案：使用仓库原生 `GRAPHS_BY_PROTOCOL[3]` + `workflow.patched`**
   - 核对 `server/pdos_next/workflows/definitions.py:6-23` 和 `workflows/xiaopai_graph.py:54-90`：仓库已为“改图拓扑/Activity 名”预留了精确机制——`GRAPHS_BY_PROTOCOL` + 入口 `graph_protocol(carried)`（`workflow.patched("xiaopai-graph-protocol-v2")`）。
   - 不能直接在原 `"xiaopai"` 图上删改节点（会破坏在途等待运行的回放，且 `workflow.patched` 无法放进静态 `StateGraph` 边定义）；也无需另建新 Workflow 类名（那样会牵动 `temporal_port.py`、信号、查询、取消全链）。
   - **正确做法**：新增 `workflow.patched("xiaopai-graph-protocol-v3")` → `GRAPHS_BY_PROTOCOL[3] = {"kernel": "xiaopai-v3", ...}`，`worker.py:248-258` 同时注册 `"xiaopai"`（保旧在途运行自然跑完）与 `"xiaopai-v3"`（新运行走合并图），发布前跑 `tools/workflow_replay_check.py` 验证。**完全无需等“零在途运行”的停机发布窗口。**

2. **反对把 `prepare_context` 并入首个 `model`（不只是超时/重试，存在致命幂等缺陷）**
   - **核对代码发现的正确性缺陷**：`prepare` 调 `run.load_binding(skill)`（`nodes_turn.py:176-184`）每次通过 `store.emit` 生成新的随机 `load_event_id`（`run_store.py:28` `uuid4()`），而 `SkillBinding.load_event_id` 会进入 `ModelBinding.loaded_skills` 并参与计算模型 `call_key = "model:" + digest(request)`（`gateway.py:424-430, 478`）。
   - 目前独立 `prepare_context` 节点安全，是因为其返回后 `loaded` 和 `messages` 已被 LangGraph/Temporal 落进检查点，后续 `model` 节点重跑时 `load_event_id` 不变、`call_key` 严格稳定。若把 `prepare_context` 并入首个 `model`：一旦 `prepare` 完成并 `claim` 了模型调用后发生租约丢失/Worker 崩溃/45s 心跳超时，第 2 次重试时状态里尚无 `loaded`，被迫重跑 `prepare` 生成新的 `load_event_id` → **`call_key` 改变**，既无法幂等复用已完成结果，也会被 `_no_open_model_call`（`node_host.py:187-215`）直接拦截为 `EXTERNAL_OUTCOME_UNKNOWN`！
   - **重试与超时语义恶化**：虽然 `DomainError` 被 `graph_nodes.py:68-75` 标为 `non_retryable=True`（不会因业务错重试 3 次），但 `OperationalError`/`AttemptSuperseded` 会重跑整个合并节点；且 `activity_node` 的 `beat()`（`graph_nodes.py:108-116`）在独立协程上持续续心跳，若 `prepare_context` 阶段发生慢查询/死锁，超时会从 5 分钟拉长到 20 分钟；同时 `node_span` 和 `failure_stage`（`graph_runtime.py:128-130`）会丢失 `prepare_context` 与 `model` 的归因边界。
   - **性价比低**：省 1 跳仅 ~0.2–0.3 s；把 `open_xiaopai_graph_run` 内部 3 个事务合为 1 个、`prepare_context` 内部 8–12 个事务压减为 2–3 个，收益更大且零图风险。

3. **同意合并 `verify` + `finalize`（`verify_and_finalize`）**
   - `plugin_graph.py:135-137` 中 `verify` 为 `attempts=3`、`finalize` 为 `attempts=None`（无限重试保技术收尾）。合并为 `verify_and_finalize`（设 `minutes=5, attempts=None`）：`verify` 内部的 `ValidationError`/`DomainError` 本就在函数内捕获并转修复回 `model`（`nodes_turn.py:541-585`），其余 `DomainError` 为 `non_retryable=True`，仅 DB `OperationalError` 会无限重试，且 `verify` 无副作用、`finish` 幂等，安全成立。
   - 顺手把 `nodes_turn.py:594-595` 的 `ports.finish` 与 `ports.emit("finished")` 合并为单事务，还能消除当前两事务之间崩溃导致的“已完成但缺 `finished` 事件”窗口。

---

### 问题 5：排序、目标数字与草稿漏掉的更大的块
**结论：修改排序（S5 前移、S3 缩窄为仅合 `verify+finalize`），补充 3 个草稿未覆盖的实质开销块与目标口径。**（详述见 §2、§3）

---

## 2. 草稿漏掉或估错的地方（均有代码证据）

1. **【最大隐形风险 · 尤其云端 ECS】`route_for` 每次做 4 次串行 KMS 调用，且全部包在 DB `FOR SHARE` 事务内，单轮调两次 = 8 次 KMS RPC**
   - `server/pdos_next/agent/governance/model_routes.py:72-74, 112-129` + `migrations/versions/s0_0719_model_configuration.py:21-28` + `agent/model_configuration/host.py:353-374`：
     - `ModelBindings.route` 在持有 `kernel_model_configuration_lock(:tenant)`（`FOR SHARE`）的事务内，依次调用 `current_secret`（`current_version`）→ `secrets.resolve`（`current_version` + `value`）→ `current_secret`（`current_version`），**单次 `route_for` 触发 4 次 KMS 调用**；
     - `gateway.py:288` 与 `gateway.py:978`（`_recheck_dispatch`，只比对 `digest` 并不使用密钥）每轮调 2 次 `route_for` = **8 次/轮**（此外 `host.py:216` `qualified` 与 `host.py:772` `execute_write` 也各调一次）。
   - 本地预览 `LocalKeychainKms`（`local_kms.py:41-53`）缓存 TTL 仅 **5.0 s**，而单次模型耗时 6–26 s，每轮必过期反复 fork `security` 子进程（这是本地 0.5 s cProfile 与预览 2.3 s 差额的重要候选原因之一）；生产环境 `AliyunKms`（`kms.py:38-103`）**零缓存**，每轮 8 次 HTTPS RPC 既吃 0.5–1.5 s/轮，又长时间占住数据库连接池。

2. **【低估了 D908 对 p95 32 s 的直接决定性】`max_concurrent_activities=4` 全局混跑长 I/O 模型与子任务扇出**
   - `server/pdos_next/workflows/worker.py:205-215, 457-492` + `workflows/subtask_graph.py:16-31` + `workflows/graph_nodes.py:103-116`：
     - 唯一队列 `pdos-next-domain-v1` 上 `max_concurrent_activities=4` 被 `xiaopai.model`（占槽 7–56 s 等网络）、`SubtaskGraphWork` 并发子任务扇出（`plugin_graph.py:96` `asyncio.gather`）、文件解析/embedding/检索投影以及短平快节点共享。
     - 1 个带子任务扇出的运行或 2–3 个并发对话就能打满 4 个槽，直接造成几十秒 `queued_ms`——极可能是 W19 p95 32.3 s（如 `05564baf` 59.5 s、`7d1c6913` 27.1 s）的核心主因，**不应排在最后 S5**。
     - 注：`activity_node` 是 `async def` 跑在 asyncio 默认线程池，并非真的受 4 个 CPU 线程所限，但提高并发前必须联动核算 `core/database.py:51-65` 的 DB 连接池（默认 `12 + 18`）与 `run_lease.py:88-139` 的 `NullPool` 独立连接数。

3. **【草稿只盯住了 `gateway._turn`，漏掉 6 处零图风险的“免费”冗余事务】**
   - `gateway.py:817`：`settle` 之后、`observe_context` 之前多了一次纯冗余 `self.store.current(scope)`（1 次 tx + auth）。
   - `nodes_turn.py:458` → `node_host.py:96-129`（`hooks.dehydrate`）：每次带 `provider_continuation` 返回后，另开事务 + 权限核对 + 查最近 20 条 `AgentToolCall` 找 `call.id`，而 `turn.ledger_call_id` 就在 `nodes_turn.py:464` 手里。
   - `nodes_turn.py:295` → `host.py:207-213`（`restore_loaded`）：每个已加载技能逐个开 1–2 个独立事务核对 `TenantSkillEnablement`，可批量合成 1 个事务。
   - `host.py:314-329` + `session_context.py:159-253`（`context_guard`）：`check_current_project` + `check_conversation` + `recheck_context_preferences` 分拆为 3 个独立事务、3 次 `_shared_authority`，可合成 1 个事务。
   - `graph_activities.py:97-172`（`open_xiaopai_graph_run`）：先后开 3 个事务（读 run → `_scope` 再读 run + auth → `lock=True` 再读 run + auth 改 `running`），可合为 1 个事务，直接压缩 `accepted → context_projected` 1.03 s。
   - `session_context.py:15-157` + `host.py:97-205`（`prepare_context` 内部）：`bound_scope` + `preload` + `ports.current` + `host.current` + `project_context`（最多 4 个 tx）+ `skill_context`（1 tx）+ `snapshot`（1 tx）+ `node_span`（1 tx），单节点 8–12 个事务，无需改图就能砍半。

4. **【3 处事实/口径小偏差】**
   - `_TextDeltaCoalescer` 已实现，流式写入主要计入 `model_ms` 而非 7.5 s `unattributed_ms`（见 §1.1）。
   - 1.13 s 含 `_recheck_dispatch`，非纯“返回后处理”（见 §1.1）。
   - S4 仅影响钉钉入站、定时/事件自动化、讨论区回帖投递与记忆索引，不影响网页对话发起/答复、手动自动化与讨论区 `@小Pai` 启动（见 §1.1）。

---

## 3. 建议的最终排序、目标数字与分工

### 最终排序（相对草稿：S5 前移、S1 扩覆盖到 `open`/`prepare_context`/KMS、S3 缩窄为仅合 `verify+finalize`）

1. **S0（先量后改，免费）**：按草稿方案执行，但拆解表必补 4 列：
   - `model_started → egress_checked` vs `egress_checked → client.turn 开始`（`_recheck_dispatch` 实测）vs `client.turn 结束 → context_observed`；
   - `route_for` 内 KMS/Keychain 耗时占比；
   - `node_span.queued_ms`（并发 4/8 替身模型压测，直指 D908）与 `lease_ms`（含 `NullPool` 建连）；
   - `accepted → context_projected` 中 `open` 与 `prepare_context` 各自耗时。
2. **S1（主刀：事务合并 + KMS 瘦身 + 流式窗口调优，零图变更）**：
   - `gateway._turn` 派发前合并为“无锁读路由/准入 + 单次 `lock=True` 权威复核与认领+`egress_checked`”（保留 `resend` 与 `_count_context` 后重检）；
   - 返回后 `proposal_context.check` + `settle` + `observe_context` + `record_call` 合为单事务（删 `gateway.py:817` 冗余 `current`，`dehydrate` 复用 `turn.ledger_call_id`）；
   - `route_for` 将 KMS 解析移出 DB 锁事务并消除 4 次重复查询（`_recheck_dispatch` 不再重复解密密钥）；
   - 同步清理 `open`（3→1 tx）、`prepare_context`（压缩 8–12 tx）、`restore_loaded`（N→1 tx）、`context_guard`（3→1 tx）；
   - 调整 `_TextDeltaCoalescer`（如 200–300 ms / 64–96 字、高速流取消逐标点强刷），降低流式对 `model_ms` 和行锁的拖累。
3. **S5（Activity 槽隔离/扩容，D908）**：紧接 S0/S1（若 S0 证实 `queued_ms` 显著，直接与 S1 同批上线）。将长耗时模型/子任务 Activity 与短节点/后台任务分队列或按 DB 连接池配比调优并发上限，专治 p95 32 s 长尾。
4. **S2（预聚合“我的工作摘要”进 `envelope["context"]`）**：严格排在 **D873 读模型落地（查询 ≤ 150 ms）之后**，按 §1.3 补齐 P222 污点、P26 `data_categories`、D877 同源计数与 `task_routing` 冻结开关，再走用户授权的付费对照评测。
5. **S3（图拓扑合并：仅 `verify` + `finalize` → `verify_and_finalize`）**：通过 `GRAPHS_BY_PROTOCOL[3]` + `workflow.patched("xiaopai-graph-protocol-v3")` 平滑上线，顺手合并 `finish` + `emit("finished")` 为单事务；**不合并 `prepare_context` 与 `model`**。
6. **S4（轮询入口改 PG `LISTEN/NOTIFY` + 1 秒兜底）**：排最后，复用 `core/stream_notifications.py` 模式，服务钉钉入站/自动化/讨论区回帖。

### 目标数字（补充归一化口径，避免被轮数和重试扭曲）
- **模型和工具之外的时间（`unattributed_ms`）**：p50 `7.5 s → ≤ 2.0 s`（同意）；p95 `32.3 s → ≤ 6.0 s`（同意，但须明确口径为**不含模型重试退避 `RESEND_PAUSE_SECONDS` 且已治理 D908 排队**）。
- **新增每轮归一化硬指标**：**每次模型调用固定开销（`node_overhead_ms / model_calls`）p50 ≤ 0.5 s、p95 ≤ 1.0 s**（不受 2 轮 vs 7 轮运行差异干扰，直接验收 S1 效果）。
- **手输状态题端到端**：S1+S2（基于 D873 与 P285 `qwen3.8-flash`）目标模型调用 **2 → 1 次**、零容忍项 **0**、端到端向 **10 s** 靠（实际下限取决于单次 `qwen3.8-flash` 服务商生成耗时，以实测 `compare` 为准）。

### 分工建议
- **S0**：Codex 跑实测与替身并发压测，产出拆解表；Claude 与 agy 共同复核刀口。
- **S1**：Claude 写决策记录，Codex 实现与回归；**agy 独立按代码交叉复核 `gateway.py` / `model_routes.py` / `scope_loader.py` 安全与事务边界**（依 P276 第 3 项）。
- **S5（D908）与 S3（`GRAPHS_BY_PROTOCOL[3]`）**：属运行架构变更，**agy 主设计、Claude 复核**，Codex 配合压测与 `workflow_replay_check.py` 回归（S3 也可由 agy 直接主控实现）。
- **S2**：Codex 先交付 D873 读模型；Claude 写决策记录并实现小Pai 上下文注入与评测；**agy 交叉复核 P222 污点、P26 出站类别与撤权边界**。
- **S4**：Codex 实现与验证。
- 前端无需改动。

---

## 4. 决策记录与用户授权边界

### 须写入 `docs/design/2026-10-08-pdos-next-design-confirmation.md` 的决策记录（Claude 与 agy 共同决策，按 P276 第 3 项互审）
1. **S1 决策记录**：派发前权威事务“先检后认领、失败回滚保账本不变”语义；保留 `resend` 与 `_count_context` 后二次复核；返回后结算+观测单事务化；`route_for` KMS 解析移出 DB 锁事务与去冗余查询的轮换安全边界；`_TextDeltaCoalescer` 窗口调优及撤权延迟上限（≤ 300 ms）。
2. **S2 决策记录**：工作摘要注入 `envelope["context"]`（不碰冻结前缀）、按冻结 `task_routing` 触发的封闭条件、≤ 1.5k token 预算、与 P237 分工，以及 **P222 私有项目污点规则、P26 `data_categories` 含 `internal`、D877 业务数字同源、历史续接与撤权处理**。
3. **S3 决策记录**：新增 `GRAPHS_BY_PROTOCOL[3]`（`workflow.patched("xiaopai-graph-protocol-v3")` + `"xiaopai-v3"`）仅合并 `verify`+`finalize`（`attempts=None`），明确不合并 `prepare_context` 与 `model` 的理由（保护 `load_event_id` → `call_key` 幂等回放与超时/诊断隔离）。
4. **S5 决策记录**（若 S0 确认需改队列拓扑或并发上限）：记录任务队列划分、并发上限与 DB 连接池配比依据。

### 须用户明确授权的事项（`AGENTS.md` 必须保留的批准边界）
1. **付费真实模型对照评测**：S2 验收需在 `qwen3.8-flash` 上跑改前/改后对照（每组 ≥ 8 次），调用前须用户授权。
2. **ECS 生产发布、配置变更与提交推送**：上线新代码、修改生产 Worker 环境变量/队列配置、重启云端服务以及 `git commit` / `git push`，均须用户授权（S3 采用 `GRAPHS_BY_PROTOCOL[3]` 后不再要求停机清零在途运行，但仍须随授权发布窗口执行 `workflow_replay_check.py` 校验后发布）。
3. **预览/云端真实配置修改**：S0 只读分析与本地替身压测无需新授权；任何触及真实 KMS/模型配置或外发的操作须先获授权。
