# 小Pai Agent OS 与技能包体系规划（P218，经 P219 评估修订）

**状态**：2026-11-27 定稿为 [P218](2026-10-08-pdos-next-design-confirmation.md#p218)（取代渐进版 [P215](2026-10-08-pdos-next-design-confirmation.md#p215)）；同日按源码逐项复核后由 [P219](2026-10-08-pdos-next-design-confirmation.md#p219) 修订。本文只作架构与分期规划，不改冻结的 [v1.1 原稿](2026-10-08-pdos-complete-target-architecture-v1.1.md)。活动拆解与追踪以[整合执行清单](../../tasks/ai-native-integrated-todo.md#harness-v2-roadmap)（`D780`–`D793`）为准。

---

## 0. 本次修订做了什么

P218 的方向成立：工具面太宽、技能包契约与文案混在一起、内核扩展点散落、高风险送签前缺独立复核。但逐项对照代码后，有四类问题需要改：

1. **基线有几处写错**，导致个别支柱在重做已有的东西（见 §1 更正列）。最明显的是子任务：现在已经是一个 `xiaopai-subtask` 插件图加 5 个隔离 profile，并不是“5 套独立子图”。
2. **两处说法与现行安全规则冲突**：“新增品类零资格失效”“Guidance 改动不废资格”与 v1.1 §06.12“变更后重审”相抵；T0 资格现在绑定技能摘要（含正文）、工具摘要、模型摘要和提示词摘要（`governance/policy.py` `qualified()`），改文案或叠加品类参考都会改变模型行为，不能免审。
3. **一处概念混淆**：P218 说用 6 阶段 Middleware “取代散装 `HostPorts`”。`HostPorts` 是内核通往领域的 15 个端口（读、写、准备、回执、恢复、核验、事件），正是它让内核保持零业务名；真正散落的是另一组钩子（`hooks.pack/unpack/hydrate/dehydrate/answer/resolution/final` 与 `registry.skill_hooks`）。端口保留，只把钩子收成有序管线，并写清每一段跑在 Workflow 还是 Activity。
4. **排序没有按证据和时点来**：14 项按“支柱”分四波，没有逐项的度量门槛；而且改工具定义、技能格式、提示词都会让 T0 资格失效，这类改动应赶在试点资格审阅开始**之前**做完；没有实测压力的项目（上下文编译器、批量探索、Critic）应等试点轨迹出来再定规模。

修订后的原则：**先做改变资格摘要的事，后做需要真实轨迹才能定规模的事；每项带基线、目标和否决条件。**

### 不可协商边界（不变）

1. 只有一个 Agent（小Pai），经注册工具、MCP 与技能包完成工作。
2. Temporal + LangGraph 插件是唯一执行路径；有副作用的节点是 Activity；密钥、凭据、令牌、签名 URL 不进 graph state、runtime context 或工作流历史。“不背历史兼容包袱”只适用于代码结构，不适用于 Temporal 历史：在途运行仍按 `workflow.patched` 回放。
3. 租户/品类/项目范围、T0/T1/T2、技能启停与资格（含 P165 私有草稿例外）、模型档位、出站政策都由服务器判定；AI 对业务表零直接写权限。
4. 主循环不开放任意 Bash 或代码执行；定量计算沿用 P214 断网只读沙箱与宿主复算；冻结前缀不插动态业务状态。
5. 自动化永不写 golden-case；付费实模批量评测、部署与真实外发须显式授权。

---

## 1. 实测基线（2026-11-27，`s0_0952`，本次复核）

| 维度 | 实测 | 对 P218 原描述的更正 |
|---|---|---|
| 工具面 | 注册 208 项，主循环可见 203 项：39 项常驻（定义约 29k 字符，是 P195 固定准入 15,417 token 的主体），164 项技能门控 | 数字正确 |
| 无归属门控工具 | 37 项门控工具没有任何技能引用 | 它们已经**不可见、不可调用**（`ToolSpec.requires_loaded_skill` 同时约束披露与授权），问题在于意图不清和缺 CI 守门，不是暴露面泄漏；D780 是小活，不是支柱 |
| 技能包 | 19 个单文件草稿 + 1 个未启用草稿，共约 3,200 行 | 只有 5 个（`category_framing`、`progress_intake`、`proposal_drafting`、`public_research`、`work_management`）各带约 105 行 `WireAgentOutput` 输出 schema；其余 14 个只有 11–29 行。“19 份重复 Schema”应为 5 份；6/19 有 `tool_group`，4/19 有 `x-memory` |
| T0 资格绑定 | 技能摘要（key、版本、用途、操作、元数据、**正文**）+ 工具摘要 + 模型摘要 + 提示词摘要 + ≥10 个审阅案例 | 任何文案、工具定义或提示词改动都会让资格失效，这是设计意图（§06.12），不是缺陷 |
| 内核 | `agent/kernel/` 20 个文件、约 3,800 行；`test_architecture.py` 限 ≤20 文件并做 AST 零业务名检查 | 正确 |
| 扩展点 | `HostPorts`（15 个领域端口）+ `hooks`（7 个运行钩子）+ `registry.skill_hooks` | 应整理的是后两者，不是端口 |
| 子任务 | 一个 `xiaopai-subtask` 插件图，5 个 profile（research、extract、mcp、assistant_extract、assistant_compare），读器白名单在 `subtasks/profiles.py`；分析沙箱（P214）另走 | 已经统一；D790 只剩“新增 profile 的登记方式”和新 profile 本身 |
| 缓存观测 | `providers/client.py` 已按 OpenAI `cached_tokens` 和 Anthropic `cache_read/creation_input_tokens` 记账；`agent_client.py` 已打 Anthropic 双断点 | 账本层观测已有；主力模型 MiniMax-M3、gpt-6-sol 不走 Anthropic 原生，继续扩 Anthropic 断点收益有限，应改为与厂商无关的“稳定前缀”约束 |
| 上下文清理 | D591 批缩减在约 950 次真实调用中触发 0 次 | 目前没有上下文压力的证据；4 层上下文编译器应等长任务样本 |
| 档位路由 | `session/model_binding.py` 已有 `CapabilityTier` 与按隔离类型取档，档位在运行创建时冻结进 `versions` | 缺的是 `reasoning` 档映射、设置页、同级切流，不是从零接线 |
| 进度状态 | `session/work_state.py`（S5）与 `kernel/context_runtime.py` 的 `server_progress` 两处 | 正确，合并有价值 |

---

## 2. 逐项评估

| 项 | P218 原方案 | 评估 | 修订 |
|---|---|---|---|
| D780 双表解耦 | `exposure` 三态，27 项 `human_only`，零孤儿 | 方向对，收益是可读性和守门 | 降为小活：加 `exposure` 字段与 CI 守门即可；不改授权路径 |
| D792 ≤10 原语 | 合并 25+ 读工具为 `workspace.search/inspect` 等，`<3k token` | 最大的可度量收益（常驻定义约占固定准入一半以上），也是最大的回归风险：多态工具会丢掉逐工具的 `scope_requires`、`max_result_tokens` 和会话历史 ACL 闭包（`conversation_acl.py`） | 改为**门面**：对外一个 `inspect(kind, ref)`，对内仍逐 kind 分派到现有已登记读规格，ACL、范围、结果上限逐 kind 保留；目标改为相对值，须 A/B 通过才删旧工具 |
| D785 Ref-First | 通用 `RefProjectionSpec` | P208 已证载荷 −43.8%、token −46.7%，值得推广 | 保留，按重表单逐个接入 |
| D781 技能包目录化 | 目录包 + `verifiers.py` + 三层解耦 | 去重 5 份大 schema 与拆出 `references/` 有价值；但把 `verifiers.py` 放进技能包会让技能包变成代码，挡住将来租户自定义技能，也让技能摘要依赖 Python 文件 | 技能包**只放数据**（manifest、SKILL.md、references、evals）；校验器留在服务器代码里按 ID 注册，manifest 只引用 ID。三层摘要保留，但资格规则按 §3.2 |
| D789 品类叠加层 | 按品类挂载参考段，零资格失效 | 品类叠加层是对的扩展方式；“零资格失效”不成立 | 叠加层有自己的摘要；变化时对应技能在该品类降为 T1，经复放审阅后恢复（§3.2） |
| D783 评分细则 | 补 6 个工程技能 rubric，缺则拒绝构建 | 对，且便宜 | 保留，放第一阶段 |
| D782 微内核 + 6 段 Middleware | 取代 `HostPorts`，解除 20 文件上限 | 端口不该被取代；6 段里 Authority、Verifier、Audit 都要查库，必须在 Activity 里跑，Routing 在运行创建时已冻结，不在每轮里决定 | 保留端口；把 7 个钩子和 `skill_hooks` 收成 3 个插入点的有序管线（§3.3）；20 文件上限换成行数预算，AST 红线不变 |
| D788 统一 `WorkingState` | 合并 `work_state`、`server_progress`、`plan_steps` | 两个进度来源确实会漂移 | 保留，放第二阶段 |
| D786 上下文编译器 | 4 层冷热 + 骨架卸载 + 交接胶囊 | 现有实测没有压力（D591 触发 0 次）；先做骨架卸载这一层即可 | 拆成两步：骨架 + 句柄先做（成本低，配合 D792 门面）；分层编译器和交接胶囊等长任务样本触发 |
| D784 档位路由与切流 | 三档 + 同级切流 + 方言封装 | 已有一半；切流对试点可用性有实际价值 | 保留，补 `reasoning` 映射、设置页和切流；切流只在同一白名单、同一数据类别政策下发生，并记入回执 |
| D790 统一子任务运行时 | 5 套子图收编 | 已统一 | 改为：profile 登记表化（一处登记读器、档位、预算）+ 按需新增 profile；`Batch Explore` 等出现真实跨项目盘点场景再建 |
| D793 Independent Critic | T2 送签前独立找茬 | 价值可信，但每次送签多一次 `reasoning` 档调用，且 D682 已有零 LLM 门禁预检 | 只补确定性预检覆盖不到的部分；输出是附在送签包上的带引用意见，**不阻断人工签核**；先在 G0 一个门试点，以合成案例的检出率和误报率决定是否推广 |
| D791 评测工厂 | 技能 CI/CD 双门禁 + 健康台 + 轨迹回归池 | 双门禁是资格复放（§3.2）的前提，应提前；健康台依赖试点真实信号 | 拆开：门禁与复放提前到第二阶段；健康台与回归池放试点之后 |

---

## 3. 修订后的架构

```mermaid
flowchart TB
    Entry["入口：对话 / 页面动作 / 讨论串 / 钉钉 / 事件 / 定时\n服务器绑定 RunScope"]
    subgraph Kernel["内核（Temporal 插件 + LangGraph，零业务名）"]
        Loop["主循环：prepare_context → model → route → tools → verify → finalize"]
        Pipe["运行管线：before_model / around_tool / before_finish"]
        Ports["HostPorts：读 · 准备 · 写 · 回执 · 恢复 · 核验 · 事件"]
        Loop --- Pipe
        Loop --- Ports
    end
    subgraph Tools["工具面"]
        L0["常驻原语（门面）：inspect · search · result.read · skill.load · subtask.dispatch · ask_user · propose_context"]
        L1["技能披露：强类型写动作（Ref-First）与专用计算"]
        L2["隔离子任务：xiaopai-subtask 插件图 + 登记的 profile"]
    end
    subgraph Skills["技能包（纯数据）"]
        C["契约：manifest（操作、档位、投影、校验器 ID）"]
        G["指引：SKILL.md + references/"]
        O["品类叠加层：品类检查项、规范、scope_note"]
        E["评测：rubric + cases"]
    end
    Domain["领域服务：业务事实、校验器、批准"]
    Entry --> Kernel
    Kernel --> Tools
    Skills --> L1
    Ports --> Domain
    C -. 校验器按 ID .-> Domain
```

### 3.1 工具面：门面原语 + 技能披露 + Ref-First

- **`exposure` 字段**（D780）：`always` / `skill_gated` / `human_only`。`human_only` 的命令留在领域命令目录，服务 HTTP、页面、契约覆盖和历史回放，不进 Agent 披露与授权。CI 守门：每个 `skill_gated` 工具至少被一个技能引用，或显式标 `human_only`。另 10 项业务缺口按 P218 归属（`field_feedback` 新技能、`customer.sample.send` → `release_handover`、`project.create` → `proposal_drafting`、知识沉淀 4 项随 `experience_distillation`）。
- **常驻原语门面**（D792）：
  - `inspect(kind, ref, view?)`：`kind` 是服务器按 `RunScope` 下发的枚举，只含本次运行可读的类别；服务器按 kind 分派到现有已登记读规格，逐 kind 保留 `scope_requires`、`max_result_tokens`、会话历史 ACL 闭包和读回执。
  - `search(query, kinds?)`：合并 `evidence.search`、`memory.search`、`category.knowledge.list` 等检索入口，结果统一带 `citation_id` 和句柄。
  - `result.read`、`skill.load`、`subtask.dispatch`、`ask_user`、`propose_context` 沿用或改名。
  - 常规回复继续走原生正文流式；`WireAgentOutput` 在所有白名单模型都支持原生输出后才删，隔离子任务的证据类型不受影响。
- **Ref-First 写动作**（D785）：把 P208 `extraction_ref` 和 P217 `research_ref` 抽成通用 `RefProjectionSpec`：模型只给引用，服务器核对原文版本与对象修订后组装写载荷。按 `rfq_extraction`、测试读数导入、供方承诺、变更单的顺序接入。

### 3.2 技能包：纯数据、三层摘要、资格按层处理

```text
skills/<skill_key>/
  manifest.yaml     # 契约：triggers、stages/tool_groups、tier_policy、memory_recipe、ref_projections、output_profile、verifier_ids
  SKILL.md          # 工作方法，不重复 JSON Schema
  references/       # 按需展开的参考切片（不进首轮）
  evals/
    rubric.yaml     # 评分维度与零容忍红线（缺则构建失败）
    cases.jsonl     # 技能回归用例（与 golden-case 物理分离）
```

- 小技能可以保留单文件，只有需要 `references/` 或 `evals/` 时才用目录；加载器两种都认。
- 校验器、`finish_policy`、`preload_when` 的实现留在 `agent/domain_bindings/` 按 ID 注册；manifest 只写 ID 与参数。技能包里没有可执行代码。
- `output_profile` 替代 5 份约 105 行的复制 schema。

**三层摘要与 T0 资格**（D781、D789；同时回答 P218 留下的“Guidance 改动是否独立放行”）：

| 改了什么 | 资格怎么办 |
|---|---|
| 契约（操作、档位、投影、校验器 ID）、工具定义、提示词、模型 | 照现行规则失效，须新的具名审阅 |
| 指引（`SKILL.md`、`references/`） | 失效，技能自动退回 T1（一次确认）。恢复办法：对该租户已审阅的案例集做确定性复放 + 规则评分，并把结果差异交给原审阅人一次确认；确认记录作为新的审阅证据 |
| 品类叠加层 | 只影响该品类：该技能在该品类退回 T1，恢复办法同上；其他品类不受影响 |

这样新品类接入不用改技能代码，也不会波及其他品类；但凡改变模型所见内容的改动都留有人看过的证据。P165 私有草稿例外不受影响。

### 3.3 内核：端口不动，钩子收成管线

- `HostPorts` 保留，必要时按职责拆成读端口、写端口、事件端口三个 Protocol，不改语义。
- 现有 7 个运行钩子和 `registry.skill_hooks` 收成 3 个插入点的有序管线，每个处理器声明名称、顺序、运行位置：
  - `before_model`：上下文组装、骨架卸载、尾注（Workflow 内，只做纯计算）；
  - `around_tool`：授权复核、准备与干跑校验、结果封装、回执（Activity 内）；
  - `before_finish`：确定性收尾、完成校验、最终结果封装（Activity 内）。
- 撤权即停、停滞熔断、预算这类已有逻辑原地保留，只在管线里登记顺序，不重写。
- `test_architecture.py`：AST 零业务名、零领域导入不变；“≤20 文件”换成“内核总行数 ≤5,000 且单文件 ≤600 行”，防止内核长胖的目的不变。
- 管线改动用 `workflow.patched` 包住，在途运行回放通过才合入。

### 3.4 上下文与进度

- **统一 `WorkingState`**（D788）：合并 S5 `work_state`、`server_progress` 与多步 `plan_steps`，一个事实源同时供尾注与前端过程树投影。
- **骨架 + 句柄**（D786 第一步）：超过 `max_result_tokens` 的只读结果默认落账本，上下文只留结构化骨架和 `result.read` 句柄；清理继续遵守 D591 批最小释放量和证据/回执 fail-closed。
- **稳定前缀约束**：冻结前缀（系统提示 + 常驻原语 + 技能目录）在一次运行内字节不变，技能与叠加层只追加；用账本已有的缓存读写字段按厂商统计命中率。Anthropic 双断点保持现状。
- **分层编译器与交接胶囊**（D786 第二步）：触发条件是长任务样本里出现上下文触顶或 D591 实际触发；没有触发就不做。

### 3.5 隔离子任务

- **profile 登记表**（D790）：在一处登记 profile 的读器、默认档位、预算和结果类型，替代 `profiles.py` 里的 `PAGE_READERS` 字典与散落的 `*_registration.py`。
- **Compute Sandbox 扩展**：沿 P214 加 CPK、公差、成本/排期 What-If，零凭据、零任意代码、宿主复算。
- **Batch Explore**：有真实跨项目盘点场景时再建；建时继承 RLS/ACL，逐对象核对可读性，零写零外网，结果带 `citation_id`。
- **Independent Critic**（D793）：
  - 只在 D682 确定性门禁预检之后运行，只查预检覆盖不到的内容（证据与结论矛盾、跨文档不一致、漏掉的工况）；
  - 干净上下文、零写权限、`reasoning` 档，输出带引用的意见附在送签包上，不阻断具名签核；
  - 先在 G0 评审包试点；以 20 个合成案例（植入已知缺陷）测检出率和误报率，检出率 ≥70% 且误报 ≤2 条/包才推广到规格冻结、制造放行、CAPA 关闭。

### 3.6 模型档位与切流

- 补 `reasoning` 档映射和设置页；档位仍在运行创建时冻结，模型不能自选。
- 同级切流：只在同一租户白名单、同一档位、同一服务商数据类别政策下切换，切换记入运行回执；工具调用中途不切，只在模型调用边界切。
- 厂商方言继续收在 `providers/quirks.py`；如需 `providers/codecs/` 再拆。

### 3.7 评测与治理

- **技能门禁**（D791 第一步）：`Contract → Deterministic Replay → Rule Scorer → Position-Debiased Semantic Judge → Cost/TTFT/Cache`。复放与规则评分不花钱，可进 CI；语义盲评调用真实模型，属付费批量调用，按次授权。它同时是 §3.2 资格恢复的复放工具。
- **健康台与回归池**（D791 第二步）：试点产生真实撤回率、修改率、追问率之后再建；脱敏失败轨迹进候选池，人工审核，永不自动写 golden-case。

---

## 4. 分期与门槛

排序依据：改变资格摘要的改动赶在试点资格审阅（W11）之前；需要真实轨迹定规模的放到试点之后。不新增阶段审批，按 v1.1 §09 与附录 B 判定。

| 阶段 | 条目 | 门槛（基线 → 目标；否决条件） |
|---|---|---|
| **H1 · 试点前必须定型**（改变工具、技能、提示词摘要） | D780、D783、D781、D792、D785（首个技能） | D780：CI 守门通过，无归属门控工具 37 → 0。D783：rubric 19/19。D781：5 份复制 schema → 0，技能包内无可执行文件，摘要分层通过单测。D792：固定准入 15,417 → ≤9,000 token；P195 同题集首轮工具选择正确率不下降、门禁违规 0；任一不满足则保留旧工具不删。D785：`rfq_extraction` 写载荷 token 下降 ≥30% |
| **H2 · 内核整理与可用性** | D782、D788、D786 第一步、D784、D787、D791 第一步 | D782：钩子管线替换后全部历史回放通过，内核满足行数预算。D788：前端过程树与尾注同源，S5 用例不回归。D786①：大结果默认句柄化，D591 与 fail-closed 用例全过。D784：同级切流在隔离环境注入限流可恢复，回执记录切换。D787：T1 通用确认卡棘轮 45 → ≤19。D791①：复放 + 规则评分进 CI |
| **H3 · 试点数据驱动** | D789、D793、D790、D786 第二步、D791 第二步 | D789：新增一个品类只加叠加层数据即可运行，其他品类资格不变。D793：G0 合成案例检出率 ≥70%、误报 ≤2/包才推广。D790：profile 登记表化；Batch Explore 有真实场景才建。D786②：仅在长任务样本触顶时启动。D791②：有试点真实信号后建 |

H1 内部顺序：D780、D783 先做（半天到一天量级，无风险）；D781 与 D792 都会改摘要，合在同一个检查点一起改，只让资格失效一次。
