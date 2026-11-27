# PDOS Agent OS 与 Skill Bundle OS 终局架构规划（P218）

**状态**：已由用户 2026-11-27 确认按第一性原理终局理想态定稿并纳入清单（确认稿 [P218](2026-10-08-pdos-next-design-confirmation.md#p218)，升维取代渐进版 [P215](2026-10-08-pdos-next-design-confirmation.md#p215)，基于 Wave 2 `s0_0952` + P216/P217 实测基线）。本文仅作终局架构与分阶段重构规划，不改冻结的 [v1.1 原稿](2026-10-08-pdos-complete-target-architecture-v1.1.md)。活动拆解与追踪以[整合执行清单](../../tasks/ai-native-integrated-todo.md#harness-v2-roadmap)（`D780`–`D793`）为准。

---

## 0. 文档定位、不可协商边界与 5 处既有冲突纠正

在 2026-11-25 至 11-27 完成 P0/P1 Agent Harness（[P202–P209](2026-10-08-pdos-next-design-confirmation.md#p202)、[P214](2026-10-08-pdos-next-design-confirmation.md#p214)、[P216–P217](2026-10-08-pdos-next-design-confirmation.md#p216)）后，本规划从**第一性原理**出发，结合 2026 年主流 Agent Harness（Claude Code / Agent SDK、OpenAI Codex Harness、Manus Context Engineering、Anthropic Tool/Caching & Eval 体系）与 PDOS 企业级硬件研发协作底线，定义小Pai 的终局目标架构 **PDOS Agent OS**（7 大原生支柱）。

### 不可协商红线（AGENTS.md 1–7）
1. **单 Agent 拓扑不变**：只有一个 Agent（小Pai），经能力总线、MCP 与目录化 Skill Bundle 完成工作；不拆多 Persona 业务 Agent。
2. **Temporal + LangGraph 唯一路径不变**：有副作用节点走 Activity，受控子任务走 Temporal 插件子工作流；密钥、凭据、令牌、签名 URL 永不进入 graph state、runtime context 或工作流历史。
3. **零信任服务器授权不变**：租户/品类/项目范围、T0/T1/T2 写入分级、技能启停与资格（含 P165 私有草稿例外）、模型档位路由、出站政策一律由服务器判定，AI 对业务表零直接写权限。
4. **安全沙箱与前缀纪律不变**：不向主循环开放任意 Bash 或自由代码执行，定量计算沿用 P214 断网只读不可变镜像与宿主独立复算；冻结前缀严禁插入动态业务状态。
5. **可信根与外发边界不变**：自动化评测与轨迹回收永不自动写入 golden-case；付费实模批量评测、云上部署与真实外发仍须显式授权。

### 对原 P215 规划 5 处源码冲突/重复的显式纠正
| 原 P215 项 | 源码核查发现的冲突/重复 | 本终局版（P218）纠正方案 |
|---|---|---|
| `D782` 新增 5 阶段 Hook 文件 | `test_architecture.py` 硬限 `agent/kernel/ <= 20` 文件（现恰为 20），且 `graph.py` 已有 `HostPorts`/`hooks` | 保留 AST 零业务名/零领域导入红线，**解除人为 20 文件上限**，重构为微内核包 + 统一 **6 阶段 Middleware 管线**取代散装 `HostPorts` |
| `D780` 物理删 27 项 `human_only` 出注册表 | 契约覆盖与历史运行回放依赖 `default_registry()` 含全量命令 | **双表解耦**：`Domain Command Catalog` 保留全量命令供 HTTP/回放；`Agent Action Space` 以 `exposure="human_only"` 在披露与授权层彻底屏蔽 |
| `D786` 重写 Anthropic 双断点缓存 | `providers/agent_client.py`（L83/L237）已实现 system + 末消息双 `cache_control: ephemeral` | 取消重复造轮子，改为**复用既有双断点 + 接入 OTel 真实缓存读写观测**并扩展稳定技能/Overlay 断点 |
| `D786` 无约束 Micro-Compaction | 与 D591 批清理最小释放量（防缓存抖动）及证据/回执 fail-closed 保护存在张力 | 纳入 **Active Context Compiler（Tier 2 Offload-by-Default）**：大结果默认落盘仅留骨架 + 句柄，清理严格遵守 D591 批释放阈值与 fail-closed |
| `D781` 单摘要技能改版连带废除 T0 | 单文件混放安全契约与工作流文案导致“改一字废全租户 T0 资格” | 升级为 **Skill Bundle 三层解耦**（`Contract Digest` 管资格与安全、`Guidance Layer` 独立评测、`Category Overlay` 数据面零代码扩展） |

---

## 1. 现状基线与终局对比（截至 2026-11-27 `s0_0952`）

| 维度 | 当前基线（Wave 2 `s0_0952` + P216/P217） | 终局理想态（PDOS Agent OS） |
|---|---|---|
| 首轮常驻工具面 | 203 主循环工具（39 零技能常驻 + 164 门控，含 37 孤儿） | **≤10 个 Layer 0 内核原语（`<3k token`）**，纯管理命令彻底隔离，0 孤儿工具 |
| 技能组织形态 | 19 个单文件 `*-draft`（重复粘贴 ~90 行 Schema）+ 1 未启用草稿 | **目录化 Skill Bundle OS**（Contract / Guidance / Category Overlay 三层解耦） |
| 新品类接入成本 | 靠通用文案或改技能代码（易触发 T0 资格失效） | **零技能代码改动、零资格失效**（纯 Category Overlay 数据面挂载） |
| 内核扩展机制 | 散装 `HostPorts` + 20 文件硬限 + 业务特判散落 | **微内核 + 6 阶段声明式 Middleware 管线**（保留 AST 零业务名红线） |
| 上下文与进度 | `work_state` 与 `server_progress` 分裂；清理偏整块移除 | **Active Context Compiler（4 层冷热）+ 统一 `WorkingState` + 骨架卸载** |
| 子任务与复核 | 5 套独立子图（`extract`/`research`/`mcp`/`assistant`/`sandbox`） | **统一 Subtask Profile 运行时（4 标准 Profile 含 T2 Independent Critic）** |
| 候选质量拦截 | 部分业务缺项在用户点预览时才暴露 | **VerifierMiddleware 当场自修 + T2 独立 Critic 前置找茬** |
| 模型与质量进化 | 主模型单档为主，`CapabilityTier` 未接线，6 工程技能缺 Rubric | **三档服务器端路由 + 同级切流 + 100% 技能 CI/CD 双门禁 + Trace-to-Eval 飞轮** |

---

## 2. 全景架构图（PDOS Agent OS）

```mermaid
flowchart TB
    subgraph Entry["统一入口面（对话 / 页面动作 / 讨论串 @小Pai / 钉钉 / 业务事件 / 定时）"]
        E1["服务器绑定 RunScope（租户×品类×项目×对象×RLS×预算×数据类别）"]
    end

    subgraph Kernel["Micro-Kernel 微内核（Temporal 插件 + LangGraph 状态机 · 零业务名）"]
        direction TB
        MW["6 阶段声明式 Middleware 管线\n① Authority → ② Routing → ③ Context → ④ Verifier → ⑤ ExecutionControl → ⑥ AuditTelemetry"]
        CC["Active Context Compiler（4 层冷热分层）\nTier0 冻结镜像 | Tier1 技能与Overlay | Tier2 骨架与Handle | Tier3 统一WorkingState尾注"]
        MW <--> CC
    end

    subgraph Action["3 层能力总线（解耦 领域命令目录 vs Agent 认知动作空间）"]
        L0["Layer 0 极简内核原语（≤10 个常驻，<3k token）\nworkspace.search / workspace.inspect / artifact.open / result.read\nskill.activate / subtask.dispatch / ask_user / propose_context"]
        L1["Layer 1 技能动态披露层（按 Stage/Group 追加）\n强类型写动作（Ref-First 服务器投影）+ 专用计算"]
        L2["Layer 2 统一受控子任务运行时（Temporal 插件子工作流）\n① Untrusted Reader ② Batch Explore ③ Compute Sandbox ④ Independent Critic"]
    end

    subgraph SkillOS["Skill Bundle OS（目录化 · 三层解耦 · 编译期契约）"]
        SC["Contract Layer（manifest.yaml + verifiers.py · 决定 T0 资格）"]
        SG["Guidance Layer（精简 SKILL.md + 按需 references/）"]
        SO["Category Overlay（品类检查项/规范/scope_note · 数据面动态注入）"]
    end

    subgraph Fabric["Model-Agnostic Fabric & Eval Factory"]
        MF["三档路由 fast / standard / reasoning + Provider Quirks/Codecs + 同级故障切流"]
        EF["CI/CD for Skills（规则+盲评双门禁）↔ OTel Trace-to-Eval ↔ 质量自动降级 ↔ 经验沉淀飞轮"]
    end

    Entry --> Kernel
    Kernel --> Action
    SkillOS --> L1
    SkillOS --> CC
    Kernel <--> Fabric
```

---

## 3. 七大核心支柱设计

### 支柱 1：能力总线双表解耦（≤10 原语 + 写动作 Ref-First）
- **拆开两张表**：`Domain Command Catalog` 保留全部领域命令（含 27 项治理与原件生命周期命令）服务 HTTP、页面、审计与历史回放；`Agent Action Space` 仅面向小Pai 认知交互，纯管理命令标记 `exposure="human_only"` 彻底屏蔽于 Agent 披露与授权之外。
- **Layer 0 极简常驻原语（≤10 个，固定前缀 `< 3,000 token`）**：
  - `workspace.search` / `workspace.inspect`：统一检索与对象读视图，由服务器按 `RunScope` 路由到品类/提案/项目/Build/任务/承诺/记忆/历史，取代 25+ 个零散 `*.read` / `*.list` 工具；
  - `artifact.open` / `result.read`：原件与大结果句柄分页续读；
  - `skill.activate`：加载技能或子阶段工具组；
  - `subtask.dispatch`：统一派发受控隔离子任务；
  - `ask_user` / `propose_context`：结构化澄清追问与记忆/约束提议（常规回复永远原生正文流式，彻底淘汰旧 `WireAgentOutput`）。
- **Layer 1 写动作全面 Ref-First**：抽象 P208 `extraction_ref` 与 P217 `research_ref` 为通用 `RefProjectionSpec` 原语，推广至 RFQ 规格、测试读数、供方承诺与变更单，服务器核对原文版本与对象修订后组装完整写载荷。

### 支柱 2：Skill Bundle OS（目录化三层解耦包）
```text
skills/<skill_key>/
  manifest.yaml    # 机器契约：triggers、stages/tool_groups、tier_policy、memory_recipe、ref_projections、output_profile
  SKILL.md         # 纯认知工作流（≤2,500 字），零重复 JSON Schema
  references/      # 按需展开的参考切片（CEHub 687 条检查项、NPI 门禁、异常恢复矩阵），不占首轮加载
  verifiers.py     # 技能专属确定性前置检验、防重规则与注册式 finish_policy
  evals/
    rubric.yaml    # 强制评分维度与零容忍红线（缺 rubric 拒绝构建）
    cases.jsonl    # 技能专属回归与盲评用例集（与 golden-case 物理分离）
```
- **三层解耦**：① **Contract Layer（Contract Digest）** 管工具边界、写入档位、验证器与投影规则，决定安全边界与 T0 资格；② **Guidance Layer**（`SKILL.md` + `references/`）独立版本追踪与 A/B 评测；③ **Category Overlay** 由服务器按 `category_id × skill_key` 动态挂载品类专属检查项、参数规范、NPI 蓝图与已核实 `scope_note`（`business_fact: true, instruction: false`），**新增品类零技能代码改动、零资格失效**。
- **37 项无归属门控工具清零**：
  - **27 项标 `human_only`**（保留于领域注册表，彻底移出 Agent 暴露面）：AI 治理/预算/模型配置 13 项（`ai.automation.{activate,draft.save,pause}`、`ai.budget.configure`、`ai.model_call.reconcile`、`ai.run.revert`、`ai.skill.{enable,eval_set.register,qualify,review.record,spot_check.record}`、`model.configuration.save`、`provider.agreement.register`）、嵌入与 MCP 治理 4 项（`embedding.{call.reconcile,profile.save}`、`mcp.{connector.allow,tool.grant}`）、成员授权/原件与知识撤回 10 项（`category.member.grant`、`category.knowledge.withdraw`、`evidence.artifact.register`、`evidence.lifecycle.{cancel,protection.record,quarantine,restore,upload.abandon}`、`evidence.{original,source}.withdraw`）。
  - **10 项归入业务技能补齐闭环**：`field.feedback.{create,locate,action.record,followup.link}` → 新增 `field_feedback` 技能；`customer.sample.send` → `release_handover`（`samples` 组，T2-prepare-only）；`project.create` → `proposal_drafting`（T2-prepare-only）；`scope_note.{save,retire}`、`knowledge.candidate.create`、`knowledge.rule.publish` → 随 `experience_distillation` 转正及核心技能场景开放。

### 支柱 3：微内核 + 6 阶段声明式 Middleware 管线
保留 `test_architecture.py` 的 AST 零业务名、零领域模型导入红线，解除 20 文件人为上限，以统一 6 阶段 Middleware 替代散装 `HostPorts` 与散落特判：
1. `AuthorityMiddleware`（RLS、范围绑定、撤权即停、出站判定）
2. `RoutingMiddleware`（服务器端 `CapabilityTier` 路由、故障切流、Quirks/Codecs）
3. `ContextMiddleware`（Active Context Compiler、句柄卸载、批清理与 Handoff Capsule）
4. `VerifierMiddleware`（回滚子事务同源 `inputs() + preview` 干跑预检与结构化 `repair_hint` 当场自修）
5. `ExecutionControlMiddleware`（统一 `WorkingState`、停滞熔断、技能注册式 `finish_policy` 短路）
6. `AuditTelemetryMiddleware`（不可变账本、幂等恢复、成本结算、全链路 OTel Span）

### 支柱 4：Active Context Compiler & 统一 `WorkingState`
- 合并 `S5 work_state`、`server_progress` 与多步 `plan_steps` 为唯一事实源 **`WorkingState`**（动态尾注 + 交接胶囊无损保留 + 前端过程树投影）。
- **4 层冷热分层（Cache-First）**：Tier 0 静态冻结镜像（System + ≤10 原语 + 极简目录）→ Tier 1 技能与 Overlay（单运行只追加，复用并观测 Anthropic 双断点缓存）→ Tier 2 事实工作集（Offload-by-Default 骨架 + 句柄，严格遵守 D591 批最小释放量与证据 fail-closed；触顶由零 LLM 编译器折为 Handoff Capsule）→ Tier 3 动态尾注（最新人类输入 / `STEERED` / `WorkingState`）。

### 支柱 5：统一受控子任务运行时（4 标准 Profile 含 Independent Critic）
将现有 5 套子图统一抽象为 Temporal 插件 **Subtask Profile 引擎**（统一继承 RLS/ACL/租约/账本）：
1. **Untrusted Reader**：原件解析抽取、公网研究（`research.fanout`）、第三方 MCP 返回（物理防间接注入，默认 `fast` 档）。
2. **Batch Explore / Audit**：跨 10+ 项目/多 Build/多文档并行只读盘点与对标（继承 RLS/ACL，零写零外网，回传带 `citation_id` 结论表，默认 `fast` 档）。
3. **Compute Sandbox**：扩展 P214 断网只读不可变镜像至 BOM 核对、测试读数/CPK 统计、公差与成本/排期 What-If（零凭据、零任意代码、宿主独立复算）。
4. **Independent Critic（高风险 T2 前置独立复核）**：G0 评审包、规格冻结、正式制造放行、CAPA 闭环前，以干净上下文 + 零写权限 + `reasoning` 档对照品类门禁与原始证据独立找茬，拦截漏项与矛盾后再送人工签核。

### 支柱 6：Model-Agnostic Fabric
服务器端三档能力路由（`fast / standard / reasoning`，运行创建冻结，模型永不自选）+ 同级白名单模型故障切流 + 厂商方言全封装于 `providers/codecs/` 与 `providers/quirks.py`。

### 支柱 7：Eval & Governance Factory
- **CI/CD for Skills & Prompts**：`Contract Gate → Deterministic Replay → Rule Scorer → Position-Debiased Semantic Judge → Cost/TTFT/Cache Gate` → 晋升 `1.0.0`。
- **Trace-to-Eval 自驱闭环**：OTel 指标与业务质量信号（撤回率、修改率、人工追问率）汇入 `Skill Health Console` 联动 `skill_quality.py` 自动降级暂停；脱敏失败轨迹进入回归候选池供人工审核（永不自动写 golden-case）；`experience_distillation` 沉淀的已确认知识经 Category Overlay 即时反哺同类项目。

---

## 4. 四波次实施路线图（清单 `D780`–`D793`）

| 波次 | 涵盖条目 | 核心交付与验收门槛 |
|---|---|---|
| **Wave H1 · 契约地基与 Skill Bundle 骨架** | `D780`、`D781`、`D783` | 双表解耦（27 项 `human_only` 仅禁 Agent 披露/授权，零孤儿门控工具）；目录化 Skill Bundle 规范与三层摘要落地（消除 19 份重复 Schema、泛化 `preload_when`/`finish_policy`/`recommended_tier`、补齐 `tool_group` 与 `x-memory`）；19/19 `rubric.yaml` 强制门禁 + `field_feedback` / `experience_distillation` 归属清零。 |
| **Wave H2 · 微内核、Middleware 与 ≤10 原语总线** | `D782`、`D792`、`D785`、`D787` | 解除 20 文件硬限并重构微内核 + 6 阶段声明式 Middleware（保留 AST 零业务名红线）；Layer 0 ≤10 常驻原语（`<3k token`）取代 25+ 零散读工具并淘汰旧 `WireAgentOutput`；通用 `RefProjectionSpec` 推广至重表单技能；`VerifierMiddleware` 回滚干跑自修 + D712 剩余 26 项 T1 确认卡收敛（棘轮 `45→≤19`）。 |
| **Wave H3 · 上下文编译器与三档异构路由** | `D784`、`D786`、`D788` | `CapabilityTier` 端到端宿主配置、设置页、服务器端路由与同级故障切流；合并 `WorkingState` 唯一事实源与前端过程树；Active Context Compiler（4 层冷热 + Offload-by-Default 遵守 D591 与 fail-closed + 复用并实测 Anthropic 双断点缓存）；严守 Temporal `workflow.patched` 历史回放。 |
| **Wave H4 · Category Overlay、统一子任务与 Eval 工厂** | `D789`、`D790`、`D793`、`D791` | Category Overlay 数据面挂载（新品类零代码扩展、零资格失效）；统一 Subtask Profile 运行时（含 `Batch Explore`、扩展 `Compute Sandbox` 与 **`D793` T2 Independent Critic 独立复核子图**）；`tools/xiaopai_skill_eval.py` 技能 CI/CD 双门禁、`Skill Health Console`、脱敏失败轨迹回归池与多模型准入矩阵。 |
