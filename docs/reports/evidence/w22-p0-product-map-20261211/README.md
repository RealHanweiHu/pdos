# P0-A 产品与领域模型审计报告（PDOS · 2026-12-11）

> **审计范围与方法**：只读代码与设计核查（零代码修改、零数据库操作、零模型调用）。目标工作区：`/Users/huhanwei/orca/workspaces/ai-native-R&D-platform/dorado`（含截至 2026-12-10 P270–P276 改动）。代码为事实真相，v1.1 目标架构与设计确认稿为设计意图。对象画像：5–30 人中小硬件制造研发团队（试点品类：便携充气泵，产品经理常兼项目经理，模具外包，老板看全局健康与成本，自有品牌与 OEM/ODM 并行）。
>
> **与另一半（Claude P0-B）的衔接**：本报告负责产品能力地图、代码级领域对象关系、重复/重叠模块、面向中小团队的无明确价值功能、角色 × 操作权限矩阵、`figures.py` 外遗漏的页面数字及分级发现清单；生命周期状态机、冻结点与 P270–P272 规则细查由 Claude 承接，合并后共同拍板 P0 决策清单。

---

## 核心摘要（先看结论）

1. **生产不可执行的"隐形断崖"（最大 Blocker）**：整个系统中后段（试制授权/开工、验证/测试、质量问题/CAPA、工程变更 ECN、试模、工装验收、制造基线、试产、放行、客户送样、外部移交、设计规则发布）共 **60 项核心操作**受 `professional_authority_facts` 与 6 套"可信外部签发/规则导入"表（`build_operational_facts`、`test_resource_facts`、`quality_policy_facts`、`capa_verification_rule_facts`、`controlled_change_policy_facts`、`release_policy_facts`）门禁拦截。**在真实生产库中，这 7 套表全部没有 HTTP 接口、没有前端 UI、也没有生产态 `configure_issuer()` 调用**（`asgi.py` 仅支持 `PDOS_*_SYNTHETIC_*` 且 `api.py` 强制 `verify_test_target()` 拒绝非测试库）。换言之，真实 5–30 人团队用完立项、任务和 BOM 建档之后，**全公司没有任何人能执行中后段 60 项业务动作**。
2. **项目负责人"单人锁死"全专业写入（Blocker）**：代码将 `build.create`、`build.configuration.actual.record`、`build.output.record`、`build.sample.allocate`、`supply.snapshot.record`、`supply.kit.compute`、`cost.inputs.record`、`cost.estimate.compute` 以及概念成本更新全部锁死在 `project.owner_id` / `build.owner_id` 一人身上，且 BOM/工程配置/工艺修订仅允许 v1 创建人续版（`previous.owner_id != requester_id`）。采购填不了报价齐套、生产录不了试制产出和样件、其他工程师改不了 BOM；而老板/管理者不是项目负责人就批不了阶段门禁、不是品类产品经理就批不了立项。
3. **规格冻结自审死锁（Blocker）**：`freeze.py:77-82` 将定义负责人与任意一条规格的 `writer_id` 全部列入回避名单 `authors`，5–30 人团队中唯一结构/电子工程师只要填过一条自己专业的规格，就无法在规格协审中签字，直接卡死规格冻结（`product.definition.publish`）与 G1 计划基线批准。
4. **领域模型膨胀与数据真相分裂（Major）**：全仓已有 **259 张 ORM/核心表**（其中 `domain/` 158 张），大量核心对象被 DB `CHECK` 约束锁死在单一状态（`projects.status='active'`、`builds.status='planned'`、`build_readiness.status='blocked'`、`bom_revisions/engineering_configurations/process_revisions.status='draft'`），同时存在 10 组明显重叠模块（6 套问题/风险/反馈体系、6 套知识/记忆/备忘存储、3 层制造工艺与基线链、2 套试制准备度、2 套物料池齐套、P258 后保留的旧计划表等）。
5. **高价值业务入口错位 + `figures.py` 覆盖不足**：试模记录（`ToolTrials`）与客户承认（`CustomerAcceptances`）全站唯一录入入口竟藏在「产品与工程 → 物料齐套 → 办理抽屉」底部；`figures.py` 仅登记 21 个数字，立项摘要毛利/模具回收（纯前端计算）、驾驶舱/周报大多数汇总数、开模进度修模/试模数、齐套/成本/测试/变更/知识/收件箱数字全部在登记表之外。

---

## 1. 产品能力地图（Capability Map）

### 1.1 顶层导航与独立路由

主导航定义见 `web/src/lib/global-navigation.ts:7-17` 与 `web/src/features/shell/app-shell.tsx:480-520`。

| 顶层区 / 路由 | 界面名称 | 使用角色 | 服务生命周期阶段 | 读取的领域对象 | 写入的领域对象 | 入口 | 状态与异常标注 |
|---|---|---|---|---|---|---|---|
| `/?area=work` | 我的工作（总览 / 待我处理 / 已完成；列表/日历/泳道） | 全部成员 | 全周期日常协作 | `WorkTask`、`AttentionItem`（decide/receive/verify/external）、`RunDecision`（待确认候选）、`MemoryReviewItem`、`HandoverItem`、`Project` | 任务操作、候选确认/忽略、记忆复核（记成经验）、交接处理、起步指引 | 左侧主导航、默认首页 | P269 已退役「承诺」页签；侧栏角标仅计 `reminder`（不含本人任务） |
| `/?area=inbox` | 收件箱（通知[与我有关/其他] / 私信 / 关注[4 个订阅流]） | 全部成员 | 全周期通知与协作 | `Notification`、`InboxConversation/Message`、`personal_inbox_reminders`、`DailySummary`、`ActivityRun`、`DiscussionFollow` | 私信发送、已读/归档、提醒处置、通知订阅 | 左侧主导航 | 「通知→其他」顶部含 P265 `今日摘要` |
| `/?area=pai` & 右侧 `PaiRail` | 小Pai（统一连续对话 + 历史会话 + 耗时追踪） | 全部成员 | 全周期（机会→售后） | 统一跨品类会话（P249）、企业检索、记忆、各业务 `*.read` 工具、运行追踪 `trace` | T0 自动草稿、P276 3 项直办 T1（`scope_note.save`/`work.task.accept`/`work.task.start`）、T1 候选卡、口述原件 | 左侧主导航、右下角 FAB、`Cmd/Ctrl+J`、对象「问小Pai」 | 与各页共享上下文；P276 已收回排除清单 |
| `/?area=projects` | 项目（列表 / 看板 / 时间轴 / 驾驶舱 + 本周一页） | 全部成员（驾驶舱/本周一页偏管理者） | 概念 → 量产（组合监控） | `Project`、`GovernanceEvent`、`ProjectTrackingEntry`、`QualityIssue`、`CostEstimate`、`RoleCapacity`、`AutomationException` | 无直接写（纯监控与下钻，含「从立项书开始」跳转） | 左侧主导航、个人偏好可设管理者首页 | `project-directory-view.tsx:108` 仍残留 `title="承诺日期与预测完成日期"` 与「下一门禁」文案 |
| `/?area=programs` | 项目集 | 管理者 / 项目负责人（**实际代码允许全员写**） | 跨项目组合管理 | `ProjectSet`、`ProjectSetLink`、`Project` | `ProjectSet` 新建/改名、`ProjectSetLink` 移入移出 | 左侧主导航 | **权限缺口**：`projects/sets/api.py:91-180` 无角色限制，任何登录用户均可改写全组织项目集 |
| `/?area=knowledge` | 知识（统一列表：规则 / 经验 / 问答 + 知识缺口周报） | 全部成员（按可读品类） | 跨项目复盘与规范沉淀 | `KnowledgeCandidate`、`KnowledgeRule`、`KnowledgeAnswerReview`、`KnowledgeGapSubmission` | 经验候选创建/撤回、问答发布/复核、设计规则发布（**生产受阻**）、缺口归因 | 左侧主导航；旧深链 `?area=knowledge&bench=knowledge&product=...` 进旧型号「经验与原件」 | P268 合并为单列表；`knowledge.rule.publish` 在生产不可用（见 §5） |
| `/?area=category` | 产品（品类列表 / 品类首页[7 子视图] / 立项书列表） | 产品经理（读写）；其他品类成员只读品类首页（P260） | 机会研究 / 竞品对标 / 立项与 G0 | `Category`、`CategoryKnowledge`（竞品/用户声音/法规）、`ParameterVersion`、`Product`、`Proposal`、`CategoryMatrix`、`StandardMatch`、`ScopeNote` | 品类创建/元数据/成员、`CategoryKnowledge`、规格字典、`Proposal` 创建、市场数据导入 | 左侧主导航（有任意可读品类即显示） | `category-home.tsx:54` 7 个子视图：概览、型号、竞品库、用户声音、法规认证、规格字典、品类矩阵 |
| `/categories/[c]/proposals/[p]` | 立项书文档页（一案一页） | 产品经理、G0 评审人 | 立项与 G0 | `Proposal`、`ProposalItem`、`ProposalSubmission`、`ProposalDecision`、`Artifact`/`Claim` | 条目编辑、待决问题、共享、提交立项评审、G0 决定（批准生成型号+定义v1+项目） | 立项书列表、搜索、待我决定 | P256 立项摘要（毛利/回收/上市周数）**纯前端计算** |
| `/?area=category&bench=products&product=[p]` | 型号工作区（`ModelWorkspace`：概览 + 7 个内嵌标签） | 有 `product_management` 的产品经理 | 概念 → 量产后维护 | `Product`、`DefinitionRevision`、`Variant`、`PlatformLink`、`Project`、`Original`、`Receipt`、`ModelInvocation` | 定义草稿/更新、派生草稿、平台关联、原件上传/生命周期、摘录 | 品类首页 → 型号列表（仅管理权限可点） | 「更多」里 `accounting` 仍叫「费用记录」（实为 AI token 用量）；无独立项目入口时复用旧 `Workspace` |
| `/?area=cockpit&category=[c]&project=[id]` | 项目工作区（10 个顶层视图，见 §1.2） | 项目团队成员、项目负责人 | 概念 → 售后全过程 | 见 §1.2 详表 | 见 §1.2 详表 | 项目列表、左侧「常用项目」、我的工作/搜索深链 | 顶栏按阶段动态切 6 主标签 + 4 收入「更多」 |
| `/?area=settings` | 设置（个人偏好；工作区：账户与邀请[仅管理员]、成员与范围、项目角色、工作日历、研发流程模板、小Pai与模型[5/6 子页]、集成与治理[2 子页]） | 个人（偏好/钉钉/记忆）；租户管理员（账户/日历/角色/流程模板/模型/技能/预算/策略/MCP/协议）；成员可自建自动化规则 | 平台配置与治理 | `PersonalPreference`、`PersonalMemory`、`DingTalkBinding`、`Principal`/`Invite`、`RoleCatalog`、`WorkCalendar`、`NpiFramework`、`ModelConfig`、`SkillEnablement/Qualification/Hold`、`Budget`、`AutomationRule`、`McpConnector`、`ProviderAgreement` | 对应各项配置写入 | 左侧底部「设置」（带管理员技能待复审角标） | `Workspace` (`workspace.tsx:244`) 中还留有一套旧 `bench=settings` 复制了模型/协议/预算/技能/MCP 面板 |
| `/login`, `/register`, `/invite` | 登录、自助注册、受邀开通 | 未登录/新用户 | 准入 | 租户/邀请/凭据 | 会话、新租户与账号 | 公开路由 | `PDOS_SELF_REGISTRATION_ENABLED` 默认开（W20 D884 已标） |
| `/dingtalk/runs/[runId]` | 钉钉单次运行直达页 | 钉钉已绑定本人 | 移动轻量回看 | `AgentRun` | 确认/撤回 | 钉钉卡片链接 | 经正常登录重验 |
| **`/plan`** (`web/src/app/plan/page.tsx`) | **PDOS 内部工程开发进度页** | **无任何产品用户角色！** | **无业务阶段** | 直接读仓库 `tasks/ai-native-integrated-todo.md` | 无 | 无主导航入口，但**无 localhost 限制、无登录拦截** | **异常：公开暴露内部研发待办与 9/27 事故边界说明**（对比 `/preview` 与 `/ui-lab/*` 均有 `localhost` 守卫） |
| `/preview`, `/ui-lab/{platform,s1,pai-controls}` | 本地预览与设计实验室 | 仅开发者（`localhost` 守卫） | 无业务阶段 | 静态/本地合成数据 | 无 | 本地 URL 直访 | 已有 `localhost` `notFound()` 守卫，生产不可达 |

### 1.2 项目工作区 10 个顶层视图与 P274 收敛后子页签（15 主 + 12 更多 + 2 钻取）

导航定义见 `web/src/lib/project-workspace-navigation.ts:4-76`、`web/src/features/projects/project-workspace.tsx:86-138`、`web/src/features/projects/project-professional.tsx:27-111`。

| 顶层视图（`projectView`） | 顶栏层级 | 子页签 / 面板（`panel`） | P274 分层 | 预期使用角色 | 服务阶段 | 读取领域对象 | 写入领域对象（代码实际） | 入口与断链/错位标注 |
|---|---|---|---|---|---|---|---|---|
| `now` 概览 | 主标签 | 概览主屏 + 下方 Feed（动态 / 讨论 / 备忘）+ 写周报弹层 | 独立视图 | 项目负责人、全团队、管理者 | 概念 → 量产 | `ProjectOverview`（阶段、健康度、下一节点、进度、待办、概念成本、问题/风险、团队负荷、最新周报、自动异常）、`Activity`、`Discussion`、`ScopeNote` | 概念成本更新（仅负责人）、发讨论、存备忘、发项目周报（P270 全在职成员可发） | 默认落地视图 |
| `tasks` 任务 | 主标签 | `list` 任务（列表/看板/日历/时间线） | 任务子视图 1 | 项目负责人、全团队 | 概念 → 量产 | `WorkTask`、`PlanTask`（兜底）、`ExternalWait`（推导受阻）、`work/forecast` | `work.task.{create,assign,revise,accept,start,submit,review}`、`work.task.change.{propose,decide}`（合并） | P258 合并了原「计划」页签 |
| `tasks` 任务 | 主标签 | `waits` 外部等待 | 任务子视图 2 | 项目负责人、采购、模具/工程跟进人 | 设计 → 量产 | `ExternalWait`、`chase_draft`（系统起草催办） | `work.external_wait.record`（创建/发函/送达/对方承诺/回复/关闭/移交） | 旧链接 `panel=commitments` 重定向至此 |
| `tasks` 任务 | 主标签 | `plan` 编排计划 | 任务子视图 3 | 项目负责人 | 概念 / 计划 / 重排 | `NpiFramework`、`PlanProposal`、`PlanRevision`、`ProjectTask` | `work.plan.propose`、`work.plan.apply`（采用同时批量建任务） | P264 保留为批量编排草稿入口 |
| `docs` 文件 | 主标签 | `files` 文件 | 主子页签 (1/15) | 全团队 | 全周期 | `UploadedOriginal`、`Artifact`（项目/型号聚合只读列表） | 无（跳转上传） | 轻量浏览入口 |
| `docs` 文件 | 主标签 | `originals` 上传与管理 | 主子页签 (2/15) | 全团队 | 全周期 | `UploadedOriginal`、`OriginalSecurity` | 上传原件、触发扫描与解析、撤回原件 | 复用旧 `Workspace` 面板 |
| `docs` 文件 | 主标签 | `sources` 原文与摘录 | 更多办理 | 产品/工程/品质 | 概念 → 验证 | `Artifact`、`Claim`、`KnowledgeCandidate/Rule` | `evidence.artifact.register`、`evidence.claim.record`、`evidence.source.withdraw`、知识候选 | **混杂**：同一面板顶部嵌着 `KnowledgeExperience`（经验与规则），与「原文与摘录」名字不符（`workspace.tsx:276`） |
| `docs` 文件 | 主标签 | `lifecycle` 保留与停用 | 更多办理 | 管理员 / 合规（中小团队少用） | 全周期 | `LifecycleObject/Candidate/Intent/Request` | `evidence.lifecycle.{quarantine,restore,cancel,protection,abandon}` | 需手填带时区 ISO 时间；中小团队无明显价值 |
| `team` 团队 | 主标签 | 团队成员 + 下方「资源需求」 | 独立视图 | 项目负责人（维护）、全团队（查看） | 概念 → 量产 | `ProjectMember`、`RoleCatalog`、`PlanProposal.resource_demands`、上游可见性缺口 | `project.member.set`（仅项目负责人） | **脱节**：在此设置角色不产生 `professional_authority`，无法解锁专业操作 |
| `prep` 产品与工程 | 概念/设计为主；试制起进「更多」 | `definition` 产品定义 | 主子页签 (3/15) | 产品经理、各专业协审人、项目负责人 | 概念 → 设计冻结 | `DefinitionRevision`、`SpecItem`、`DefinitionSignoff` | `product.definition.{draft,item.patch,update,review,publish}` | `review` 存在单人团队自审死锁；`publish` 仅项目负责人可签 |
| `prep` 产品与工程 | 同上 | `build` 工程配置与 BOM | 主子页签 (4/15) | 结构/电子/固件工程师、项目负责人 | 设计 → PVT | `Part`、`BomRevision`、`EngineeringConfiguration`、`ProcessRevision`、`EngineeringInterface`（**藏在抽屉底**） | `engineering.{bom.revise,configuration.create,interface.update}`、`npi.process.revise`、`build.create`、`build.readiness.compute` | **错位 1**：`build.create` 入口也在「工程配置与 BOM」抽屉里（`project-professional.tsx:84`）；**错位 2**：`EngineeringInterfaces` 藏在抽屉底；**权限**：BOM 续版锁死创建人，`build.create` 锁死项目负责人 |
| `prep` 产品与工程 | 同上 | `supply` 物料齐套 | 主子页签 (5/15) | 采购/供应（**代码锁死项目负责人**） | EVT → PVT | `SupplySnapshot`、`KitProjection`、`SupplyCommitment`、以及**错位挂载的 `AlternateApprovals` / `ToolTrials` / `CustomerAcceptances`** | `supply.{snapshot.record,kit.compute,commitment.record,alternate.approve}`、**`npi.tooltrial.create`**、**`customer.acceptance.record`** | **严重错位**：全站唯一的「试模记录录入」与「客户承认录入」都藏在物料齐套的「办理」抽屉底部（`build-supply.tsx:157-159`）！ |
| `prep` 产品与工程 | 同上 | `cost` 成本 | 主子页签 (6/15) | 采购/产品/项目负责人（**代码锁死项目负责人**） | EVT → PVT | `CostInputSnapshot`、`CostEstimate` | `cost.inputs.record`、`cost.estimate.compute` | 必须先建试制轮次；仅 `build.owner_id` 可写 |
| `prep` 产品与工程 | 同上 | `variants` 平台与差异 | 更多办理 | 产品经理、研发 | 概念 → 设计 | `Variant`、`VariantRevision`、`Platform`、`PlatformProductLink` | `product.variant.{derive,rebase}`、`platform.link.create` | P23 后 `product.variant.derive` 仅生成提案草稿，不可被下游引用 |
| `prep` 产品与工程 | 同上 | `manufacturing` 制造准备 | 更多办理 | NPI / 工艺 / 制造 | DVT → PVT | `PreparationVersion`（`work_instruction`/`control_plan`/`manufacturing_baseline`） | `npi.{work_instruction,control_plan,manufacturing_baseline}.record` | **生产全员 403**（需 `professional_authority` manufacturing） |
| `prep` 产品与工程 | 同上 | `publication` 制造发布 | 更多办理 | 制造负责人 / NPI | PVT → 量产 | `ManufacturingBaselinePublication` | `npi.manufacturing_baseline.publish` | **生产全员 403**（需 `professional_authority` manufacturing） |
| `builds` 试制与验证 | 试制期为主；概念/设计进「更多」 | `summary` 试制轮次 | 主子页签 (7/15) | 项目负责人、工程、制造、品质 | EVT / DVT / PVT | `Build`、关联配置与状态汇总 | 点「新建试制轮次」开 `build` 抽屉（仅 `project.owner_id` 显示按钮） | 非项目负责人看不到新建按钮 |
| `builds` 试制与验证 | 同上 | `tooling` 开模进度 | 主子页签 (8/15) | 项目负责人、结构/模具、采购 | 开模 / 试模 | 只读聚合：`ProjectTask`/`WorkTask` + `Tooling`/`ToolTrial` + `ExternalWait` | **无写入口！** | **严重断链**：开模进度页完全只读，没有「登记试模」按钮，用户须绕道「产品与工程 → 物料齐套 → 办理抽屉」登记 `ToolTrial` |
| `builds` 试制与验证 | 同上 | `launch` 开测 | 主子页签 (9/15) | 品质 / 测试 | EVT / DVT / PVT | `VerificationRunVersion`、`VerificationLaunchFact` | `test.run.plan`、`test.run.start` | **生产全员 403**（需 `professional_authority` quality + `test_resource_facts`） |
| `builds` 试制与验证 | 同上 | `results` 结果与处置 | 主子页签 (10/15) | 品质 / 测试 | EVT / DVT / PVT | `MeasurementRecord`、`TestResultProjection`、`TestResultActionFact` | `test.results.import`、`test.result.compute`、`test.run.review`、`test.disposition.decide` | **生产全员 403**（需 `professional_authority` quality/test） |
| `builds` 试制与验证 | 同上 | `start` 开工条件 | 更多办理 | 工程、制造 | EVT / DVT / PVT | `BuildExecutionAssessment`、`BuildAuthorizationDecision`、`BuildStart` + 内嵌 **`FixtureAcceptance`** | `build.{readiness.compute,engineering.authorize,manufacturing.authorize,start}`、**`npi.fixture.accept`** | **生产全员 403**（需 `professional_authority` + `build_operational_facts`）；**错位**：工装验收藏在开工条件抽屉的资源行里（`build-resource-reading.tsx:50`） |
| `builds` 试制与验证 | 同上 | `execution` 实际产出 | 更多办理 | 生产 / 试制（**代码锁死项目负责人**） | EVT / DVT / PVT | `ActualConfiguration`、`BuildLot`、`SampleUnit`、`SampleAllocation` | `build.{configuration.actual.record,output.record,sample.allocate}` | **权限错位**：仅 `build.owner_id`（项目负责人）可写，生产不能录 |
| `builds` 试制与验证 | 同上 | `verification` 验证准备 | 更多办理 | 品质 / 测试 | EVT / DVT / PVT | `VerificationPreparation` | `verification.preparation.record` | 前置草稿步，重仪式 |
| `builds` 试制与验证 | 同上 | `professional` 验证请求与方法 | 更多办理 | 研发、品质 | EVT / DVT / PVT | `FormalVerificationRequest`、`MethodApplicability`、`VerificationWindowProposal` | `verification.{request.create,method.prepare,schedule.propose}` | **生产全员 403**（需 `professional_authority` + `test_resource_facts`） |
| `builds` 试制与验证 | 同上 | `handoff` 交样与接收 | 更多办理 | 工程/制造（交样）、品质（收样） | EVT / DVT / PVT | `SampleReadinessFact`、`ActualMethodApplicability`、`VerificationHandoffFact` | `build.sample.readiness.record`、`verification.{actual_method.prepare,handoff.offer,handoff.accept,handoff.return}` | **生产全员 403**（需 `professional_authority`） |
| `builds` 试制与验证 | 同上 | `pilots` 试产 | 更多办理 | 制造 / 生产 / NPI | PVT / 量产导入 | `NativePilotRun`、`NativePilotObservation` | `npi.pilot.{create,result.record}` | **生产全员 403**（需 `professional_authority` manufacturing）；表单仍有 JSON 文本框（M-4） |
| `issues` 问题与变更 | 主标签 | `project-issues` 问题 | 主子页签 (11/15) | 全项目成员 | 全周期（概念→量产） | 统一合并读取：`ProjectTrackingEntry`（问题/风险）+ `ProjectOpenItem`（立项风险）+ `QualityIssue`（只读跳转） | 登记/修改/关闭/重开项目问题与风险（**不走统一命令总线**） | P258 统一列表；小Pai 只能读不能写 |
| `issues` 问题与变更 | 主标签 | `changes` 变更 | 主子页签 (12/15) | 研发、制造、品质 | DVT → 量产 | `ChangeRequest/Selection/Order/Approval/Implementation/Coverage/Completion` | `change.{request.create,impact.compute,selection.decide,order.prepare,order.approve,implementation.record,effectivity.record,verification.record,close}` | **生产全员 403**（需 `professional_authority` + `controlled_change_policy_facts`） |
| `issues` 问题与变更 | 主标签 | `quality` / `followup` 质量问题详情 | 列表钻取（2 个） | 品质、研发、测试 | EVT → 量产 | `QualityIssue`、`CapaObservation`、`CapaRemediation`、`CapaEffectiveness` | `quality.issue.{create,merge,triage,containment.record,root_cause.decide}`、`quality.capa.*` | 仅能从问题列表点质量问题钻入；**生产全员 403**（需 `professional_authority` + `quality_policy_facts` + `capa_verification_rule_facts`） |
| `review` 评审与交付 | 始终在「更多」 | `packages` 发布与交付包 | 主子页签 (13/15) | 工程、制造、品质 | DVT / PVT / 量产 | `ReleasePackage`、`ReleaseDecision` | `release.package.assemble`、`release.{engineering,manufacturing}.approve` | 批准项**生产全员 403**；仍含 JSON 材料文本框（M-4） |
| `review` 评审与交付 | 同上 | `external` 外部移交 | 主子页签 (14/15) | 工程、制造、NPI | EVT → 量产 | `ExternalHandoffAuthorization/Intent/Receipt` | `customer.sample.send`、`integration.handoff.authorize`、`integration.receipt.record` | 授权项**生产全员 403**；外发与客户承认硬断开 |
| `review` 评审与交付 | 同上 | `exceptions` 例外与决定 | 更多办理 | 工程、制造、品质 | PVT / 量产 | `ReleaseExceptionDecision` | `release.exception.{decide,withdraw}` | **生产全员 403**（需 `professional_authority` + `release_policy_facts`） |
| `gates` 阶段与门禁 | 始终在「更多」（页头阶段名可直达） | 阶段与门禁主屏 | 独立视图 | 项目负责人（操作）、全团队（查看） | 概念 → 量产 | `GovernanceEvent`、`review_pack`、出口成果与红线、基线与滑期 | `work.stage.{adopt,milestone.bind,review.submit,decide}`、`work.baseline.approve`、`work.outcome.waive` | 仅 `project.owner_id` 可办理，管理者无法审批 |
| `feedback` 现场反馈 | 始终在「更多」 | `field` 反馈 | 主子页签 (15/15) | 品质、售后、产品、项目成员 | 量产 / 售后 | `FieldFeedback`、`FieldResponse` | `field.feedback.{create,locate,action.record,followup.link}` | 独立于项目问题列表；表单含客户承认线索但与正式 `CustomerAcceptance` 无联动 |

### 1.3 无入口、死代码与双套工作台清单

- **无产品用户角色的公开路由**：`web/src/app/plan/page.tsx`（`/plan`）无登录与 `localhost` 拦截，直接向任意访问者渲染内部工程清单 `tasks/ai-native-integrated-todo.md`。
- **无 UI / 无 API 入口的 7 套生产阻塞表**：`professional_authority_facts`、`build_operational_facts`、`test_resource_facts`、`quality_policy_facts`、`capa_verification_rule_facts`、`controlled_change_policy_facts`、`release_policy_facts`（全为 `bootstrap/` 合成导入，见 §5.1）。
- **无引用死组件（3 个）**：`web/src/features/projects/npi-task-picker.tsx`、`web/src/features/projects/project-overview-builds.tsx`、`web/src/features/projects/project-status-summary.tsx`。
- **残留的旧工作台双套外壳**：`web/src/features/shell/lib/workspace-navigation.ts:13-47` 仍定义 `bench=products|projects|knowledge|settings` 四区及 `planned: true` 占位项（`评审与交付`、`竞品对比`）；`web/src/features/shell/workspace.tsx:244` 仍为 `bench=settings` 完整挂载了第二套模型/协议/预算/技能/MCP 设置页；`workspace.tsx:243` 的手工「新建型号」表单位于旧工作台路径下，与「通过立项书 G0 建型号」原则冲突。

---

## 2. 代码级领域对象关系图与异常诊断

全仓共 **259 张**数据库模型表（其中 `domain/` 158 张，`core/` 38 张，`agent/` 56 张，`integrations/` 7 张）。以下按代码真实外键、约束与服务层读取逻辑梳理核心 22 组业务对象：

```mermaid
flowchart TD
    Cat["Category (权限根)"] -->|1:N| Prod["Product (型号)"]
    Cat -->|1:N| Prop["Proposal (立项书)"]
    Cat -->|1:N| CK["CategoryKnowledge / ParameterVersion"]
    Cat -->|1:N| NpiF["NpiFrameworkRevision"]
    Prop -->|1:N| G0["ProposalDecision (G0)"]
    G0 -.->|事务生成| Prod
    G0 -.->|事务生成| Def["DefinitionRevision v1"]
    G0 -.->|事务生成| Proj["Project (status 锁死 active)"]
    G0 -->|1:N| OpenItem["ProjectOpenItem (status 永不更新)"]
    Plat["Platform"] <-->|M:N PlatformProductLink| Prod
    Prod -->|1:N| Var["Variant (派生草稿/变体)"]
    Prod -->|1:N| Def
    Def -->|1:N| Spec["DefinitionSpecRow"]
    Def -->|1:N| Signoff["DefinitionSignoff"]
    Proj -->|1:1 NOT NULL FK + 1:1 Link| Prod
    Proj -->|1:N| PlanRev["PlanRevision / ProjectTask (保留历史)"]
    Proj -->|1:N| Task["WorkTask (现行计划+执行真值)"]
    Proj -->|1:N| Gov["GovernanceEvent (阶段/基线/门禁)"]
    Proj -->|1:N| Track["ProjectTrackingEntry (问题/风险/概念成本)"]
    Proj -->|1:N| Wait["ExternalWait (可锚定 Task/PlanTask)"]
    Prod -->|1:N| BOM["BomRevision (status 锁死 draft)"]
    BOM -->|1:N| EngCfg["EngineeringConfiguration (锁死 draft)"]
    EngCfg -->|1:N| ProcRev["ProcessRevision (锁死 draft)"]
    ProcRev -->|1:N| MfgPrep["ManufacturingPreparation (锁死 draft)"]
    MfgPrep -->|1:N| MfgPub["ManufacturingBaselinePublication"]
    Proj -->|1:N| Build["Build (status 锁死 planned)"]
    EngCfg -->|1:N| Build
    ProcRev -->|1:N| Build
    Build -->|1:1| BRead["BuildReadiness (锁死 blocked!)"]
    Build -->|1:N| BAssess["BuildExecutionAssessment"]
    Build -->|0:1| BStart["BuildStart"]
    Build -->|1:N| Lot["BuildLot / SampleUnit / ActualConfig"]
    Build -->|1:N| Supply["SupplySnapshot / Kit / SupplyCommitment / CostEstimate"]
    Build -->|1:N| ToolTrial["Tooling / ToolTrial"]
    Build -->|1:N| Pilot["NativePilotRun"]
    Build -->|1:N| VerReq["VerificationPrep / FormalRequest / Handoff"]
    VerReq -->|1:N| TestRun["TestRun / Measurement / Result"]
    TestRun -->|1:N| QIssue["QualityIssue"]
    QIssue -->|1:N| CAPA["CAPA (7张表)"]
    QIssue -.->|触发| CR["ChangeRequest / ChangeOrder (10张表)"]
    Build -->|1:N| RelPkg["ReleasePackage / ReleaseDecision / Exception"]
    Build -->|1:N| CustAcc["CustomerAcceptance (send_ref 硬拦 503)"]
    RelPkg -->|1:N| ExtHO["ExternalHandoff / CustomerSampleSend"]
    Prod -->|1:N| FieldFB["FieldFeedback (软关联项目)"]
    Cat -->|1:N| Know["KnowledgeCandidate / DesignRule(须挂Project) / VerifiedAnswer / ScopeNote"]
```

### 2.1 对象所有权、基数与代码级异常表

| 领域对象 | 核心表（代码位置） | 基数（实际代码） | 所有者（`owner_id` / 写入主体） | 缺失 / 重复 / 矛盾 / 孤儿关系诊断 |
|---|---|---|---|---|
| **品类** `Category` | `categories`, `grants` (`core/models.py:73-76`) | 1 租户 : N 品类；1 品类 : N Grant | `category.owner_id`（品类负责人） | 权限根正确；但非品类负责人的租户管理员无法授权/撤权（`category_members.py:47`） |
| **型号/产品** `Product` | `products` (`core/models.py:75`) | 1 品类 : N 型号；M:N `Platform`；1:N `Variant` | `product.owner_id` | 存在 `product_target_segments` 挂在 `categories/preproject`；`Variant` 经 P23 后 `product.variant.derive` 仅生草稿、不可下游引用，而正式变体只由 G0 产生，命名仍混用 |
| **定义与规格** `DefinitionRevision` | `definition_revisions`, `definition_specs`, `definition_signoffs` (`categories/products/`) | 1 型号 : N 版本；1 版本 : N 规格；1 项目×定义 : N 协审 | `definition.owner_id`；冻结须 `project.owner_id` | 规格协审把 `row.owner_id` 和任意规格 `writer_id` 全部排除出可审名单（`freeze.py:77-82`），5–30 人团队极易自锁 |
| **立项书** `Proposal` | `proposals`, `proposal_items`, `proposal_item_versions`, `proposal_submissions`, `proposal_decisions` (`categories/preproject/models.py`) | 1 品类 : N 立项书；1 立项书 : N 决定；批准 1:1 建 `Project` | `proposal.owner_id`；G0 由 `reviewer_id` 具名决定 | G0 评审人硬限 `Grant.product_manager=True`（`preproject/access.py:53`），排斥老板/管理者 |
| **项目** `Project` | `projects`, `project_product_links` (`projects/models.py:43-137`) | **矛盾**：`projects.product_id` NOT NULL（1:1）与 `ProjectProductLink`（设计 M:N）并存 | `project.owner_id`（单人垄断治理/计划/试制/供应/成本） | **缺陷 1**：`CHECK (status = 'active')`（`projects/models.py:91`），项目永远无法关闭/完成/暂停/归档；**缺陷 2**：`projects/service.py:53-58` 用 `snapshot_scalar` 假设 1 项目仅 1 条 `ProjectProductLink`，M:N 实际不可用 |
| **计划与任务** `Plan` / `WorkTask` | `plan_proposals`, `plan_revisions`, `project_work_packages`, `project_tasks`, `task_dependencies` vs `work_task_versions/currents`, `work_task_changes` (`projects/models.py`, `projects/work/models.py`) | 1 项目 : N 计划版 + N 工作任务；1 计划项 : 0..1 工作任务 | 计划与采用仅 `project.owner_id`；任务按状态分负责人/执行人/接收人 | **双源残留**：P258/P264 后任务承载排期并实时推算，但 5 张旧计划表仍保留为内部历史且门禁里程碑/自动化时钟/开模进度仍通过 `plan_task` 键间接桥接，增加认知与维护复杂度 |
| **问题与风险** `Issue` / `Risk` | `project_tracking_entries` (`projects/models.py:211`), `project_open_items` (`preproject/models.py:148`), `project_risk_followups` (`projects/risk/models.py:18`) | 1 项目 : N 追踪事件；1 G0 : N 待办/风险 | 项目成员（含 G0 点名跟进人） | **三处异常**：① `project_open_items.status` 建后永不更新，只靠折叠 `project_tracking_entries` 推算状态；② `project_risk_followups` 为 P258 遗留只读空壳表；③ `project_tracking_entries` **绕过统一命令总线**，无 `ActionReceipt`/Outbox/Audit，小Pai 无法写 |
| **BOM 与工程配置** | `parts`, `bom_revisions`, `bom_lines`, `engineering_configurations`, `engineering_interface_versions` (`builds/configurations/models.py`, `engineering/interfaces/models.py`) | 1 型号 : N BOM/配置版本（版本链） | 创建人锁定（`previous.owner_id == requester_id`，`builds/configurations/service.py:345`） | **缺陷 1**：全部 `CHECK (status = 'draft')`（`configurations/models.py:25`），永无发布态；**缺陷 2**：v1 创建人以外的任何工程师无法续版 v2；**缺陷 3**：`engineering_interface_versions` 挂项目却藏在 BOM 抽屉底且需 `professional_authority` |
| **制造工艺与基线** | `process_revisions` (`builds/configurations/models.py:157`) → `manufacturing_preparation_versions` (`manufacturing/baseline/models.py:42`) → `manufacturing_baseline_publications` (`publication_models.py:55`) | 三级串联：工艺草稿 → 准备草稿（WI/CP/基线） → 发布版 | 工艺归创建人；准备/发布需 `professional_authority` manufacturing | **三层割裂**：前两层均 `CHECK (status = 'draft')`，第三层独立建表存 `published`，对中小团队极度繁琐且后两层生产不可用 |
| **试制轮次** `Build` | `builds`, `build_readiness`, `build_execution_assessments`, `build_authorization_decisions`, `build_starts`, `build_operational_facts` (`builds/`) | 1 项目 : N Build；1 Build : 1 `BuildReadiness` + N 评估 + 0..1 `BuildStart` | `build.owner_id`（即 `project.owner_id`） | **缺陷 1**：`builds` 硬约束 `status = 'planned'`（`builds/models.py:82`）；**缺陷 2**：`build_readiness` 硬约束 `status = 'blocked'`（`builds/models.py:106`），与 `build_execution_assessments` 形成**两套准备度真相**；**缺陷 3**：开工被 `professional_authority` + `build_operational_facts` 双锁死 |
| **实物与样件** `Lot` / `SampleUnit` | `actual_configurations`, `build_lots`, `sample_allocations`, `sample_units`, `sample_readiness_facts`, `sample_run_usages` | 1 Build : N Lot : N SampleUnit | 实际配置/产出/分配锁死 `build.owner_id`；就绪与交样需 `professional_authority` | 生产人员无权登记产出与分配样件；样件生命周期横跨 `builds/execution`、`builds/sample_handoff`、`builds/test_resources` 三处 |
| **验证请求与测试运行** | `verification_preparations`, `verification_formal_requests`, `verification_method_applicabilities`, `verification_window_proposals`, `verification_handoff_facts`, `verification_run_versions`, `test_measurements`, `test_result_projections`, `test_result_actions`（**15 张表**） | 1 Build : N 请求 : N Run : N Measurement | 全链路几乎均需 `professional_authority`（quality/engineering/test） | **过度碎片化**：15 张表 + 12 道顺序命令；依赖 `test_resource_facts` 合成表，生产全程不可用 |
| **质量问题与 CAPA** | `quality_issue_versions/currents`, `quality_failure_maps`, `quality_policy_facts`, `capa_*`（**13 张表**） | 1 TestResult/Failure : N QualityIssue : N CAPA | 需 `professional_authority` + `quality_policy_facts` + `capa_verification_rule_facts` | 与项目问题分库存储、靠读取拼装合并；生产不可建不可关 |
| **变更请求与变更令** `CR/ECO` | `change_request_versions`, `change_graph_captures`, `controlled_change_*`, `change_order_records`, `change_approval_records`, `change_implementation_*`, `change_completion_records`（**14 张表**） | 1 项目/型号 : N CR → N Order → N Approval/Impl/Completion | 需 `professional_authority` + `controlled_change_policy_facts` | 14 张表 + 9 步流程；生产全程不可用 |
| **放行包与外部移交** | `release_packages`, `release_decisions`, `release_exception_decisions`, `release_policy_facts`, `customer_acceptance_versions`, `external_handoff_*`（**11 张表**） | 1 项目 : N ReleasePackage；1 Build : N CustomerAcceptance | 组装无专业门禁；批准/例外/外发均需 `professional_authority` + `release_policy_facts` | **硬断链**：`delivery/customer_acceptance/service.py:100-105` 硬拒绝 `send_ref`（503 `INTEGRATION_REQUIRED`），客户送样与客户承认彻底断裂 |
| **现场反馈** `FieldFeedback` | `field_feedback_versions/currents`, `field_response_records` | 1 型号（可选项目）: N 反馈 | 具名成员（`owner_id`） | 未并入统一问题列表，与 `CustomerAcceptance` 存在客户承认口径冲突（M-20） |
| **供应与成本** | `supply_snapshots`, `supply_kit_projections`, `supply_commitment_versions`, `alternate_approval_versions`, `cost_input_snapshots`, `cost_estimates` | 1 Build : N Snapshot / Commitment / Estimate | 除 `supply_commitment` 外，Snapshot/Kit/Cost 全部锁死 `build.owner_id`（项目负责人）；替料批准需 `professional_authority` | 概念成本（`project_tracking_entries`）与试制成本（`cost_estimates`）双源；`supply_snapshots` 物料池与 `build_operational_facts` 物料池重复 |
| **外部等待** `ExternalWait` | `external_wait_versions/currents` | 1 项目 : N 等待（可挂 `task` / `plan_task`） | 项目成员可建/跟进，所有权归 `project.owner_id` | 与 `supply_commitment_versions` 功能重叠（均记录外部供应商答复与交期承诺） |
| **知识与备忘** | `knowledge_candidate_versions`, `knowledge_rule_versions`, `knowledge_answer_reviews`, `knowledge_gap_submissions`, `scope_notes`, `category_knowledge_entries`, `memory_notes/episodes` | 多套并列 | 候选归本人；规则须挂**实际项目**且需 `professional_authority` `knowledge`；备忘归范围写成员 | `DesignRule` 被迫绑定单一 `project_id`（`knowledge/models.py:4, 49`），无法直接发布品类级设计规范；`knowledge.rule.publish` 生产不可用 |
| **通用撤回墓碑（孤儿表）** | `run_reverted_records` (`core/models.py:84`, `s0_0989`) | 0 行（P276 锁死不写） | 无写入方 | P276 已将 `UNIVERSAL_REVERT_OPERATIONS` 锁死为空，但 `external_wait/views`, `knowledge/views`, `field_feedback/views`, `supply_commitments/service` 仍保留 4 处空查 |

---

## 3. 重复与重叠模块评估

| 编号 | 重叠模块组 | 代码证据 | 问题本质 | 建议方向与理由 |
|---|---|---|---|---|
| **O-1** | **问题 / 风险 / 立项待办 / 质量问题 / CAPA / 现场反馈（6 套）** | `project_tracking_entries`（`projects/models.py:211`）、`project_open_items`（`preproject/models.py:148`）、`project_risk_followups`（`projects/risk/models.py:18`，遗留只读）、`quality_issue_versions`（`quality/execution/models.py`）、`capa_*`（7 表）、`field_feedback_versions`（`quality/field_feedback/models.py`） | P258 只在读视图把「问题/风险/质量问题」拼在一起；底层仍 4 套存储，`project_tracking_entries` 不走命令总线（小Pai 不能写），`project_open_items` 状态冻结，`field_feedback` 游离在外 | **收敛为 2 层 + 退役 1 套**：① **退役** `project_risk_followups` 表；② 把项目问题/风险迁移到统一命令 `work.issue.record/update`（可被小Pai 写、有回执/撤回），并让 G0 处置直接建问题或任务，不再留冻结的 `project_open_items`；③ **保留** `QualityIssue`+精简 `CAPA` 作为正式测试失败/高风险质量闭环（可从统一问题一键升级），**保留** `FieldFeedback` 作为售后原始线索入口并打通一键转问题 |
| **O-2** | **旧计划（`plan_*`/`project_tasks`/`work_packages`）vs 工作任务（`work_task_versions`）** | `projects/models.py:140-210`（5 张旧计划表）vs `projects/work/models.py`（`work_task_versions` 带 `schedule` JSONB）；P264 保留旧表作内部历史 | 任务已承载排期与实时预测，但门禁里程碑、自动化相对时钟、开模进度仍经由 `plan_task` 键中转，存在双层心智与 80+ 文件耦合 | **中期合并、退役旧表**：给 `work_task` 增加不可变 `template_key` 字段，迁移里程碑/自动化/开模锚点直指 `task_id`/`template_key` 后退役 `plan_proposals`/`project_work_packages`/`project_tasks`/`task_dependencies`（只留基线快照与采用日志） |
| **O-3** | **外部等待（`ExternalWait`）vs 供应承诺（`SupplyCommitment`）** | `projects/external_wait/models.py`（记录外部方、请求、送达、对方承诺日、回复、催办草稿、阻塞任务）vs `manufacturing/supply_commitments/models.py`（记录 Build 某物料的供应商承诺数量、日期、原话） | 两者都在跟进"供应商/模具厂答应哪天交东西"。对 5–30 人厂，模具厂首样记在外部等待，电芯交期记在供应承诺，采购要维护两张表且供应承诺不会驱动任务「受阻」 | **合并或明确分层**：建议**保留 `ExternalWait` 为唯一跨方跟进主对象**，增加可选结构化字段（`build_id`、`material_id`、`promised_qty`、`supplier_name`），让物料承诺直接复用催办草稿、逾期提醒与任务受阻推导；**退役**独立的 `supply_commitment_versions` 维护界面 |
| **O-4** | **知识与记忆体系（6 套存储）**：`CategoryKnowledge`（品类资料）vs `KnowledgeCandidate`（经验）vs `DesignRule`（规则）vs `VerifiedAnswer`（问答）vs `ScopeNote`（团队备忘）vs `MemoryNote/Episode`（个人记忆） | `categories/preproject/category_models.py`、`knowledge/models.py`、`knowledge/assistant_models.py`、`knowledge/scope_notes/models.py`、`agent/memory/models.py` | 尽管 P255/P268 收敛了前端呈现，但后端仍有 6 套独立模型、4 套审核/复核机制（经验候选、设计规则、问答定期复核、记忆复核队列）、且 `DesignRule` 硬绑单项目 | **保留清晰 3 层，合并/减负其余**：① 保留 `CategoryKnowledge`（品类研究资料）；② 保留「公司知识」统一层，但取消 `DesignRule` 必须绑定单项目的硬限制，合并「经验/规则/问答」为同一底层生命周期（草稿/有效经验 → 具名升格为设计规范）；③ 保留个人记忆（自动）+ 精简 `ScopeNote`（去掉复杂关系图与多态确认，保留轻量项目备忘） |
| **O-5** | **试制准备度双引擎**：`build_readiness` vs `build_execution_assessments` | `builds/models.py:91-109`（`CHECK status='blocked'`）vs `builds/start/models.py:121`；两者共用 `build.readiness.compute` 命令名按是否传 `execution_scope` 分叉（`builds/service.py:17-22`） | 同一命令写两张完全不同的表，前一张表永远只能存 `blocked`，属于早期切片遗留 | **退役 `build_readiness` 表与旧分叉**：统一由单一轻量试制检查项视图替代 |
| **O-6** | **双套物料齐套池**：`supply_snapshots`/`supply_kit_projections` vs `build_operational_facts`/`operational_material_holds` | `manufacturing/supply_execution/models.py` vs `builds/operational_facts/models.py` | 两套代码都在建模"物料库存池、在途、可用量、缺口与占用"；前者人工录入可跑，后者是无入口的合成外部导入门禁 | **退役 `build_operational_facts` 与 `operational_material_holds`/`operational_resource_occupancies`**（见 §4），保留轻量人工齐套缺料核对（`supply_execution`），且开放给采购角色 |
| **O-7** | **三层制造配置链**：`process_revisions` vs `manufacturing_preparation_versions` vs `manufacturing_baseline_publications` | `builds/configurations/models.py:157`、`manufacturing/baseline/models.py:42`、`publication_models.py:55` | 工艺路线草稿、作业指导/控制计划/基线草稿、制造基线发布拆成 3 套表与 2 个子页签（`manufacturing` + `publication`） | **合并为 1 层**：在工艺/制造配置对象上直接支持 `draft → published` 状态流转并附挂 SOP/检验文件，退役三层拆表 |
| **O-8** | **三处成本数据**：立项书 `commercial_target` vs 项目概念成本 `project_tracking_entries(kind='cost')` vs 试制成本 `cost_input_snapshots/cost_estimates` | `categories/preproject/schemas.py`、`projects/tracking.py`、`manufacturing/cost_execution/models.py` | 口径与权限割裂：立项有净价/目标成本/模具费，概念成本仅项目负责人可改，试制成本必须先建 Build 且锁死 `build.owner_id`；三者间无自动承接 | **保留阶段演进、统一读取与权限**：立项定目标成本 → 项目统一成本台账（概念估算自动过渡到最新试制 BOM 核算），向采购/产品经理开放成本录入 |
| **O-9** | **两套前端工作台壳**：旧 `Workspace` (`bench=products|projects|knowledge|settings`) vs 现行 `AppShell` / `ProjectWorkspace` / `ModelWorkspace` / `PlatformSettings` | `web/src/features/shell/workspace.tsx`、`workspace-navigation.ts` vs `project-workspace.tsx`、`platform-settings.tsx` | 旧工作台仍承载所有专业表单（靠抽屉嵌入），同时残留独立 `bench=settings`、`bench=knowledge` 和 `planned: true` 死菜单 | **保留内部专业表单组件、退役旧 `Workspace` 多区路由壳**（`workspace-navigation.ts` 与 `bench=settings` 重复设置页） |
| **O-10** | **客户承认双入口**：`CustomerAcceptances` (`customer_acceptance_versions`) vs `FieldFeedback` (`field_feedback_versions`) | `web/src/features/d47/customer-acceptances.tsx`（藏在物料齐套抽屉）vs `web/src/features/quality/field-feedback/field-feedback.tsx` | 审核 M-20 已指认：两处都能记客户承认意见，未定义权威口径，且正式入口藏得极深 | **保留 `CustomerAcceptance` 为唯一签样承认记录并移至「评审与交付」主视图**，打通与 `customer.sample.send` 的关联；现场反馈仅留客户原话线索 |

---

## 4. 对 5–30 人硬件团队无明确价值的功能清单（对照不可协商项 5）

不可协商项 5 明确要求：**不替代 ERP/MES/PLM**。而 PDOS 当前在中后段建设了大量面向大型跨国企业（需对接独立 HR 资质库、ERP 实时库存占用、MES 产线排程、企业档案合规法务保全）的重仪式模块，在 5–30 人充气泵工厂场景下不仅零正向价值，还直接制造了系统死锁与认知灾难。

| 编号 | 功能 / 模块 | 代码位置 | 问题类型 | 对 5–30 人团队的具体问题 | 建议处置 | 若退役/重构会影响什么（Breakage Analysis） |
|---|---|---|---|---|---|---|
| **R-1** | **7 套外部可信签发/政策导入网关**（`professional_authority`, `operational_facts`, `test_resources`, `quality_policy`, `capa_rules`, `change_policy`, `release_policy`） | `builds/{professional_authority,operational_facts,test_resources}/`, `quality/{execution/policy.py,capa/rule_publisher.py}`, `change/controlled_owner.py`, `manufacturing/release/policy_models.py`, `bootstrap/` | 生产不可达 + 超大厂仪式 | 假定企业有外部 IAM/HR 资质中心、ERP/MES 实时可信流、独立 QMS 政策签发系统；5–30 人厂完全不存在这些系统，且平台本身无任何录入入口，直接锁死 60 项操作 | **架构级重构/退役合成签发墙**：① 专业职责改由「项目团队角色 + 租户/品类授权」直接驱动（保留关键 T2 具名确认）；② 退役 6 套合成政策/外部操作事实门禁表，改为租户默认内建轻量规则（可配置） | **影响面最大**：触及 ~60 个后端 handler、`originals/lifecycle/catalog.py`（5,823 行多处硬引用这些表名）、`domain/change/graph_closure.py`、各 `storage_schema.py` 的 DB 触发器（需新迁移放宽/替换检查函数），以及大量以 `bootstrap/` 合成导入为夹具的后端集成测试 |
| **R-2** | **类 ERP/MES 库存池占用与设备排班引擎**（`operational_material_holds`, `operational_resource_occupancies`, `test_resource_reservations`, `sample_run_usages`, `supply_snapshots` 复杂对账模型） | `builds/operational_facts/models.py`, `builds/test_resources/models.py`, `manufacturing/supply_execution/` | **违反不可协商项 5**（复制 ERP/MES） | 5–30 人厂的物料在仓库/Excel/金蝶里，测试台位靠口头/微信协调；在 PDOS 里维护"共享物料池精确扣减占用"和"测试设备容量校准日历"不仅没人填，还造成与 ERP 双写冲突 | **退役** `operational_material_holds`、`operational_resource_occupancies`、`test_resource_reservations`、`sample_run_usages`；保留轻量的"BOM 缺料手工登记 + 样件去向台账" | `build.start` 原子占用逻辑（`builds/start/service.py`）、`test.run.plan` 资源预留逻辑（`verification/launch/service.py`）须移除对占用/预留表的强校验，对应 DB 约束触发器需前向迁移简化 |
| **R-3** | **原件法律保全与多步隔离生命周期系统**（`lifecycle_objects/candidates/intents/requests`、`originals/lifecycle/catalog.py` 5,823 行） | `originals/lifecycle/`, `web/src/features/categories/product/original-lifecycle.tsx` | 重仪式 / 极低频 | 上传一张客户规格书或试模照片，却配了一套"申请停用 → 核对保留要求（手敲含时区 ISO 时间）→ 隔离 → 恢复 → 处理结果核对" 5 步法务级归档工作流，后端代码高达 5,823 行且反向耦合全库 30+ 业务表 | **从普通用户界面退役，大幅收缩后端**：保留"上传 + 病毒扫描 + 解析 + 撤回来源" 4 项实用能力；隐藏/退役前端「保留与停用」子页签与法务保全多步流 | 需解除 `core/command_handlers.py` 中 `evidence.lifecycle.*`（5 个命令）的暴露，简化 `catalog.py` 跨表引用图（该图被原件撤回传播测试引用，须同步裁剪用例） |
| **R-4** | **12 步串行实验室验证流程**（准备 → 正式请求 → 方法适用性 → 窗口提议 → 实际方法 → 样件就绪 → 交样 → 收样 → 排 Run → 开测 → 导入 → 计算 → 复核 → 处置） | `domain/verification/`（15 张表）, `builds/sample_handoff/`, 前端 `builds` 下 6 个验证子页签 | 重仪式（大厂 CNAS 实验室流程） | 充气泵小厂品质工程师测完一批样件，只想要"新建测试记录 → 选轮次/样件 → 填/导入数据 → 判通过/不通过 → 失败一键建问题"（3 步），不可能走 12 道命令 + 6 个页签 | **压缩为主路径 3–4 步**（建测试单 → 录/导结果 → 判定处置），将「验证准备」「方法适用性批」「窗口提议」「独立交样/收样仪式」合并或设为可选高级字段 | 影响 `verification/{preparation,handoff,execution,launch}` 路由与前端 `build-verification`/`verification-professional`/`build-handoff` 面板、`contracts/operations.json` 中约 6 项辅助命令与 AT-12/13/14 验收口径（需在设计确认稿写决策记录） |
| **R-5** | **14 表 9 步变更控制（ECO）+ 7 表 CAPA 独立规则流** | `domain/change/`（14 表，9 命令）、`domain/quality/capa/`（7 表，7 命令） | 重仪式（大厂 CCB 流程） | 小厂改个外壳卡扣或换颗电容，系统要求走：提 CR → 算影响 → 选策略（需导入变更政策）→ 备变更令 → 专业审批 → 录实施 → 录生效点 → 录验证 → 关闭（9 步）；CAPA 要导入验证规则再经候选/观察/具名复核/有效性 4 步 | **简化为中小厂实用闭环**：ECN 压缩为「提变更（附影响与方案）→ 具名批准 → 确认实施与复验关闭」3 步；CAPA 压缩为「根因与整改措施 → 复验关闭」2 步 | 影响 `change.selection.decide`、`change.order.prepare`、`change.effectivity.record`、`quality.capa.{verification.candidate.record,observation.record,verification.review}` 的命令目录、前端抽屉与相关触发器/测试 |
| **R-6** | **三层制造文档基线（SOP/控制计划版本库）** | `manufacturing/baseline/`（`work_instruction`, `control_plan`, `manufacturing_baseline` + `publication`） | 复制 PLM/MES + 极低频 | 在 PDOS 里逐工序建作业指导书与控制计划版本链，再经 T2 独立发布，本质是在复制 PLM/MES 文档控制，且表单靠手填 JSON（M-4） | **退役独立 WI/CP 结构化编辑器与发布流**：降级为项目文件/交付包里的受控附件清单（关联上传的 SOP/检验表原件即可） | 影响 `npi.work_instruction.record`、`npi.control_plan.record`、`npi.manufacturing_baseline.{record,publish}`、前端 `manufacturing`/`publication` 两子页签及对应测试 |
| **R-7** | **重型企业 AI 治理套组**（服务商数据协议登记、评测集管理、抽检批次、技能修订候选工作流、相似历史反馈、知识缺口归因） | `provider_data_agreements`, `agent_skill_{eval_sets,review_batches,spot_checks}`, `skill_revision_candidates`, `similar_history_feedback`, `knowledge_gap_*` | 面向大企业合规 | 5–30 人厂老板和 PM 不会手工录入服务商协议、维护评测集 JSON 或每周做 20% 哈希抽检；P26 已把协议降为可选，P270 已取消修改率熔断 | **从日常设置主路径退居二级/开发者高级区，或退役评测集/技能修订 UI**：保留模型配置、技能开关、预算额度、自动撤回率熔断即可 | 隐藏/退役 UI 不破坏核心运行；若删 `ai.skill.{spot_check,eval_set}` 命令须同步更新 v1.1 附录 A 扩展记录与对应管理测试 |
| **R-8** | **公开的 `/plan` 工程进度页 + 旧 `Workspace` 多区外壳（`bench=settings` 等）** | `web/src/app/plan/page.tsx`, `web/src/features/shell/workspace.tsx:244`, `workspace-navigation.ts` | 无产品价值 / 历史残留 | `/plan` 把内部工程开发清单和历史数据库事故暴露给真实用户；`bench=settings` 复制了整套设置页 | **立即退役 `/plan`（或加 `localhost` 守卫）**；清理 `bench=settings`、`planned: true` 死菜单与 3 个无引用组件 | 仅影响开发者手动访问 `/plan` 及 `workspace-navigation.test.ts` 的旧断言 |

---

## 5. 角色 × 操作权限矩阵（Code vs v1.1）

### 5.1 权限体系总体事实（代码真相）

代码里实际存在 **五套彼此割裂的权限判定机制**：
1. **租户管理员**（`tenant_administrators`）：管账号、邀请、角色目录、工作日历、NPI 流程模板、模型、预算、技能、MCP、协议。**但不能**管非自己负责的品类成员、不能批非自己负责项目的阶段门禁、不能作为非 `product_manager` 批 G0。
2. **品类授权**（`grants`：`can_write` + `product_manager`）+ **品类负责人**（`categories.owner_id`）：`can_write` 控制品类下几乎所有写操作；`product_manager` 在后端**仅用于 G0 评审人资格检查**（`preproject/access.py:53`），其余全是前端展示控制（`category_capabilities.py:1`）；成员增删严格限 `category.owner_id`（`category_members.py:47`）。
3. **项目负责人**（`projects.owner_id`）：垄断了项目团队、计划、阶段门禁全部操作、规格冻结、**全部 Build 创建与执行产出/样件、全部供给快照与齐套、全部试制成本与概念成本**！
4. **项目团队成员**（`project_members` + `project_member_roles`）：仅用于任务分派/执行、周报（P270）、项目问题/风险、规格协审（`freeze.py`）和私有项目受众。**完全不授予 `professional_authority`！**
5. **专业权威事实**（`professional_authority_facts`，`builds/professional_authority/service.py:22-82`）：控制中后段 **60 项操作**（`engineering` / `manufacturing` / `quality` / `test` / `knowledge` 5 类职责 × 资格）。**生产环境无任何写入入口与 `configure_issuer` 配置，全员恒定 403！**

### 5.2 角色 × 操作矩阵

图例：`✓` 代码允许且生产可达 | `✓(限本人)` 仅限特定单人（如 `project.owner_id` / 创建人）| `✗(生产死锁)` 代码要求 `professional_authority` 或合成政策表，**生产环境任何人皆 403** | `✗` 代码拒绝 | `⚠(越权)` 代码允许但 v1.1/UI 不应允许。

| 业务操作（有效档位） | v1.1 意图角色 | 产品经理 (`PM`) | 项目负责人 (`PJM`) | 研发/工程 (`R&D`) | 品质/测试 (`QA`) | 采购/供应 (`SC`) | 生产/制造 (`MFG`) | 管理者/管理员 (`Admin`) | 关键偏差 |
|---|---|---|---|---|---|---|---|---|---|
| `category.create` (T1) | 管理员/产品 | ✓ | ⚠(越权) | ⚠(越权) | ⚠(越权) | ⚠(越权) | ⚠(越权) | ✓ | **全员可建品类并自授 PM**（`category_creation.py:226`） |
| `category.member.grant/revoke` (T2) | 品类负责人 / 管理员 | ✓(仅品类负责人) | ✗ | ✗ | ✗ | ✗ | ✗ | **✗(非品类负责人)** | 租户管理员管不了他人的品类成员（`category_members.py:47`） |
| `category.knowledge.add` / `parameter.publish` (T0/T1) | 品类产品经理 | ✓ | ⚠(有`can_write`即可) | ⚠(有`can_write`即可) | ⚠(有`can_write`即可) | ⚠(有`can_write`即可) | ⚠(有`can_write`即可) | ⚠(有`can_write`即可) | 后端不查 `product_manager`，仅前端 P260 隐藏按钮 |
| `proposal.create` / `item.patch` (T1/T0) | 产品经理 | ✓ | ⚠(有`can_write`即可) | ⚠(有`can_write`即可) | ⚠(有`can_write`即可) | ⚠(有`can_write`即可) | ⚠(有`can_write`即可) | ⚠(有`can_write`即可) | 同上 |
| `proposal.g0.decide` (**核心 T2**) | 另一位 PM / **老板(管理层)** | ✓(需另一 PM; 试点可自审) | ✗(除非授 PM) | ✗ | ✗ | ✗ | ✗ | **✗(除非逐品类授 PM)** | 老板/管理者默认批不了 G0（`preproject/access.py:53`） |
| `product.definition.review` (T1) | 各专业团队成员 | ✗(作者回避) | ✗(若为作者) | **⚠(填过任一规格即自锁)** | **⚠(同左)** | ⚠(同左) | ⚠(同左) | ✗ | `freeze.py:77-82` 导致单人专业写完规格无法自审 |
| `product.definition.publish` (**核心 T2**) | 产品经理 / 项目负责人 | **✗(非项目负责人)** | ✓(仅本人) | ✗ | ✗ | ✗ | ✗ | ✗ | 仅 `project.owner_id` 可冻结规格（`freeze.py:110`） |
| `project.member.set` (T1) | 项目负责人 | ✗ | ✓(仅本人) | ✗ | ✗ | ✗ | ✗ | ✗ | 符合，但加人仍需先由品类负责人单独授品类权 |
| `work.plan.apply` / `work.stage.*` / `work.baseline.approve` (T1 / **核心 T2**) | 项目负责人提、**管理层/负责人批** | ✗ | ✓(**自提自批**) | ✗ | ✗ | ✗ | ✗ | **✗(非项目负责人)** | `governance/service.py:818` 锁死 `project.owner_id`：负责人自批门禁，老板批不了 |
| `work.task.{create,assign,revise}` (T0/T1) | 项目负责人（创建/分派）；执行人（修改已承接） | ✗ | ✓ | ✓(仅本人已接) | ✓(仅本人已接) | ✓(仅本人已接) | ✓(仅本人已接) | ✗ | 符合 P251/P253/P270 |
| `work.task.{start,submit}` / `review` (T1) | 执行人 / 接收人或负责人 | 按指派 | ✓(P270 恒可验收) | 按指派 | 按指派 | 按指派 | 按指派 | ✗ | 符合 P270 |
| `work.status_update.create` (T1) | 项目负责人 / 在职成员(P270) | 在职成员✓ | ✓ | 在职成员✓ | 在职成员✓ | 在职成员✓ | 在职成员✓ | ✗ | P270 已放宽至全部在职成员 |
| 项目问题/风险登记与修改（非命令） | 项目成员 | 成员✓ | ✓ | 成员✓ | 成员✓ | 成员✓ | 成员✓ | ✗ | 概念成本更新仅 `project.owner_id`（`tracking.py:403`） |
| `work.external_wait.record` (T0) | 项目成员 / 采购 / 工程 | 成员✓ | ✓ | 成员✓ | 成员✓ | 成员✓ | 成员✓ | ✗ | 符合 |
| `ProjectSet` 新建/改名/移动项目 | 管理者 / PMO | ⚠(越权) | ⚠(越权) | ⚠(越权) | ⚠(越权) | ⚠(越权) | ⚠(越权) | ✓ | 全组织登录成员均可改写（`projects/sets/api.py:91-180`） |
| `engineering.bom.revise` / `engineering.configuration.create` / `npi.process.revise` (T1) | 研发 / 工艺 | ⚠(`can_write`) | ⚠(`can_write`) | **✓(仅 v1 创建人可续版!)** | ⚠(`can_write`) | ⚠(`can_write`) | **✓(仅 v1 创建人可续版!)** | ⚠(`can_write`) | `builds/configurations/service.py:345` 锁死 `previous.owner_id`，第二位工程师无法改 BOM |
| `build.create` / `build.readiness.compute` (T1/T0) | 项目负责人 / NPI / 工程 | ✗ | **✓(仅本人)** | **✗** | ✗ | ✗ | **✗** | ✗ | `builds/service.py:41` 经 `_project(write=True)` 锁死项目负责人 |
| `build.{configuration.actual,output,sample.allocate}` (T1) | **生产 / 制造 / 试制** | ✗ | **✓(仅本人)** | **✗** | **✗** | ✗ | **✗(生产不能录!)** | ✗ | `builds/execution/service.py:68` 锁死 `build.owner_id` |
| `supply.{snapshot.record,kit.compute}` (T1/T0) | **采购 / 供应** | ✗ | **✓(仅本人)** | ✗ | ✗ | **✗(采购不能录!)** | ✗ | ✗ | `supply_execution/service.py:94,427` 锁死 `build.owner_id` |
| `supply.commitment.record` (T0) | 采购 / 供应 | 成员✓ | ✓ | 成员✓ | 成员✓ | ✓ | 成员✓ | 成员✓ | 可用，但未与外部等待打通 |
| `cost.{inputs.record,estimate.compute}` (T1/T0) | **采购 / 产品 / 成本** | **✗** | **✓(仅本人)** | ✗ | ✗ | **✗(采购不能录!)** | ✗ | ✗ | `cost_execution/service.py:325` 锁死 `build.owner_id` |
| `build.{engineering,manufacturing}.authorize` (简T1) & `build.start` (T1) | 工程 / 制造 | ✗ | ✗(生产死锁) | **✗(生产死锁)** | ✗ | ✗ | **✗(生产死锁)** | ✗(生产死锁) | 需 `professional_authority` + `build_operational_facts` |
| `verification.{request,method,schedule,actual_method,handoff.*}` & `test.run.{plan,start,results.import,compute,review,disposition}` (T0/T1/T2) | 研发(提请求)/工程制造(交样)/**品质测试(执行判定)** | ✗ | ✗(生产死锁) | **✗(生产死锁)** | **✗(生产死锁)** | ✗ | **✗(生产死锁)** | ✗(生产死锁) | 全部 13 项需 `professional_authority`（及 `test_resource_facts`） |
| `quality.issue.*` & `quality.capa.*` (T0/T1/T2) | **品质 / 工程 / 测试** | ✗ | ✗(生产死锁) | **✗(生产死锁)** | **✗(生产死锁)** | ✗ | ✗ | ✗(生产死锁) | 全部 12 项需 `professional_authority` + `quality_policy_facts` + `capa_verification_rule_facts` |
| `change.*` 全部 9 项 (T0/T1/T2) | **研发 / 制造 / 品质** | ✗ | ✗(生产死锁) | **✗(生产死锁)** | **✗(生产死锁)** | ✗ | **✗(生产死锁)** | ✗(生产死锁) | 全部 9 项需 `professional_authority` + `controlled_change_policy_facts` |
| `npi.{tooltrial.create,fixture.accept,work_instruction,control_plan,manufacturing_baseline.*,pilot.*}` (T1/T2) | **工程 / 模具 / 制造 / NPI** | ✗ | ✗(生产死锁) | **✗(生产死锁)** | ✗ | ✗ | **✗(生产死锁)** | ✗(生产死锁) | 全部 8 项需 `professional_authority` |
| `engineering.interface.update` (T1) & `supply.alternate.approve` (**核心 T2**) | **研发 / 工程** | ✗ | ✗(生产死锁) | **✗(生产死锁)** | ✗ | ✗ | ✗ | ✗(生产死锁) | 需 `professional_authority` engineering |
| `release.package.assemble` (T0) | 工程/制造/NPI | `can_write`✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 可组装，但无法批准 |
| `release.{engineering,manufacturing}.approve` (**核心 T2**), `release.exception.*`, `customer.sample.send` (**核心 T2**), `integration.handoff.authorize` (**核心 T2**) | **工程 / 制造 / 品质** | ✗ | ✗(生产死锁) | **✗(生产死锁)** | **✗(生产死锁)** | ✗ | **✗(生产死锁)** | ✗(生产死锁) | 全部 6 项需 `professional_authority`（例外另需 `release_policy_facts`） |
| `customer.acceptance.record` (**核心 T2**) | 项目/品质/产品 | `can_write`✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 生产可执行，但①藏在物料齐套抽屉底、②传 `send_ref` 必报 503 |
| `field.feedback.*` (T0/T1) | 品质 / 售后 / 产品 | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 生产可执行 |
| `knowledge.candidate.create` (T0) vs `knowledge.rule.publish` (简T1) | 成员(经验) / 专业审定(规则) | 经验✓ / **规则✗** | 经验✓ / **规则✗** | 经验✓ / **规则✗** | 经验✓ / **规则✗** | 经验✓ / **规则✗** | 经验✓ / **规则✗** | 经验✓ / **规则✗** | `knowledge.rule.publish` 需 `professional_authority` `knowledge`，生产无人可发 |
| `work.framework.publish` / `project.role_catalog.publish` / 账户 / 模型 / 技能 / 预算 / 日历 | **租户管理员** | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✓ | 符合 |

---

## 6. 未登记在 `figures.py` 的页面业务数字清单

`server/pdos_next/domain/figures.py` 当前仅登记 **21 个数字**（覆盖 4 个场景：`project`、`my_work`、`tasks`、`portfolio`，且仅涵盖 6 个页面端点与 4 个小Pai 工具）。以下列出页面展示且用户极易向小Pai 提问、但 **`figures.py` 完全未登记**的业务数字：

| 页面 / 视图 | 未登记的页面数字 | 页面数据来源（代码位置） | 小Pai 是否已有工具可读 / 现状 | 分叉风险 |
|---|---|---|---|---|
| **立项书摘要**（P256） | 单台毛利、毛利率、模具回收台数、预计总毛利、离上市还有几周、未定事项总数、规格（总数 / 人工确认 / AI 草稿 / 待确认）、有出处条数 | **纯前端计算** `web/src/lib/proposal-brief.ts:63-138`（后端不产出） | 有 `proposal.items.read`，但工具只返原始条目，小Pai 必须自己做算术且易误用零售价减成本 | **高**（后端无同一规则函数） |
| **项目概览**（`project-overview`） | 逾期外部等待数（`#risks.overdue_waits`）、7 天内到期任务+G0待办数（`#risks.due_soon`）、门禁出口条件满足/总数（`next_node.exit_conditions`）、成员未完成任务负荷（`team.members[].open_tasks`）、空缺角色数（`#team.vacant_roles`）、无主责角色数、自动化异常数（`agent_exceptions.count`）、立项目标成本/当前估算原值（只登记了 `delta`） | `server/pdos_next/domain/projects/cockpit/overview.py:191,620-680,740-782` | 小Pai 有 `work.external_wait.read`、`project.team.read`、`work.task.read`、`project.status.read`；其中 `overdue_waits` 在 W20 已发现小Pai 只拿原始日期自判 | **高** |
| **经理驾驶舱**（`project-cockpit`） | 各健康度项目计数（`summary.health`）、资源冲突项目数/格子数（`summary.resource_conflicts.{project_count,count}`）、周报缺失项目数（`summary.status_updates_missing.count`）、等我决定数（`summary.my_decisions`）、需关注项目数、自动化异常总数与项目数、单项目 `risk_count`（`figures.py` 的 `project.open_risks` 漏了 `page.project_cockpit`!）、单项目 `metrics.cost_delta`（`figures.py` 的 `project.concept_cost_delta` 漏了 `page.project_cockpit` 与 `page.weekly`!） | `server/pdos_next/domain/projects/cockpit/portfolio.py:151-165,242-256` | `personal.work.read(queue=projects)` 与 `project.status.read` | **高**（驾驶舱汇总与小Pai 组合问答无对账用例） |
| **本周一页 / 管理者周报**（`weekly`） | 在办项目总数（`headline.projects`）、成本超目标项目数（`headline.over_cost`）、本周新开问题数（`headline.issues_opened`）、本周关闭问题数（`headline.issues_closed`）、累计未关问题数（`headline.issues_open`）、本周通过门禁数（`headline.gates_passed`）、本周新立项数（`headline.new_projects`）、周报已发/缺失数（`headline.updates_published/missing`） | `server/pdos_next/domain/projects/cockpit/weekly.py:218-231` | 老板常直接问小Pai「本周新开几个问题、几个项目超成本、谁缺周报」，小Pai 无专用周报工具只能拼凑 | **高** |
| **开模进度**（`tooling-progress`） | 修模次数（`summary.rework_count`）、试模轮数（`summary.trial_rounds`）、预计到样日与是否逾期（`summary.expected_arrival`, `arrival_overdue`）、模具版本改过次数（`mold_revision_changes`，M-2 曾指出口径缺陷）、发包/T0/T1/签样节点日期 | `server/pdos_next/domain/projects/tooling_progress.py:288,388-428` | 小Pai 已有 `project.tooling_progress.read`（同函数但 `include_private` 参数不同；且第 414 行残留 `task.get("promised_at")`） | **中** |
| **我的工作 & 收件箱 & 侧栏** | 侧栏角标计数（`counts.reminder`）、待确认候选包数（`run_decisions`）、收件箱未读数（`workUnread`）、今日摘要 4 块数字（昨日小Pai写入数、今日到期/逾期任务数等）、已完成任务数 | `domain/my_work/boards.py`, `daily_summary.py`, `inbox/views.py`, `run_decisions.py` | `personal.work.read` 不覆盖 `daily_summary` 和 `inbox` 未读数 | **中** |
| **品类首页与矩阵** | 竞品数/来源覆盖率、用户声音条目数与样本合计（P-12）、法规条目数、规格字典参数数、型号数、我的立项草稿数、品类矩阵各价格带落格数与未落格数、标准品匹配「全部满足款数」（P-14） | `categories/preproject/category_matrix.py`, `standard_match.py`, `category-home.tsx:244-250` | 小Pai 有 `category.competitors.list`、`category.knowledge.list`、`category.parameters.list` | **中** |
| **试制、齐套与成本** | 试制轮次总数/计划数量、实际产出批次与样件总数、物料齐套缺料行数与短缺数量（`secured_gap`/`potential_gap`）、单件物料成本/工艺成本/一次性费用合计（`cost_estimates`）、试产首遍良率/直通率（M-19） | `builds/service.py`, `builds/execution/`, `manufacturing/supply_cost/`, `manufacturing/trials/` | 小Pai 有 `build.lot.read`、`build.sample.read`、`supply.commitment.read`，但**没有**齐套、成本估算、试产良率读工具 | **中** |
| **测试、质量与变更** | 测试通过/失败/未判定项数、首次通过率、未建质量问题的失败项数（`attention_test_failure`）、质量问题按风险分级数、已关闭问题数（项目问题页「未关闭 N · 已关闭 M」）、进行中 ECN 数与影响件数、发布包未通过检查数 | `verification/results/`, `quality/execution/`, `change/`, `projects/tracking.py` | 小Pai 有 `test.run.read`、`quality.issue.read`（W20 指出不过滤已合并问题），无 ECN/发布包读工具 | **中** |
| **知识与设置** | 有效规则数 / 有效经验数 / 需复核问答数、知识缺口周报计数、技能待复审数（`quality_holds`）、个人记忆条数（`N/50`）、预算已用/额度 | `domain/knowledge/`, `agent/governance/skill_quality.py`, `agent/memory/` | 记忆条数曾在走查 P8 出现回答说 3 条、设置页显示 0/50 | **低中** |

---

## 7. 分级发现清单（严格区分已确认事实与待验证假设）

### Part A：已确认发现（Confirmed — 全部有代码/路由/约束实证）

| ID | 严重度 | 发现摘要 | 代码实证 | 对 5–30 人真实硬件团队的影响 | 建议改动 |
|---|---|---|---|---|---|
| **P0-A-01** | **blocker** | **60 项中后段核心业务操作被无入口的 `professional_authority_facts` 墙在生产环境彻底锁死** | `server/pdos_next/domain/builds/professional_authority/service.py:22-82,190,1067-1071`；`server/pdos_next/bootstrap/professional_import.py:1`；`server/pdos_next/asgi.py:15-48`；`server/pdos_next/api.py:159-180`（仅合成且强检 `verify_test_target`）；`contracts/openapi.json` 无导入端点 | 真实工厂走完立项、任务和 BOM 建档后，全公司（含管理员与项目负责人）**无人能**授权/开工试制、跑测试验证、建质量问题/CAPA、批 ECN、录试模/试产、批发布包、发客户样或发布设计规则。系统在 EVT 入口戛然而止 | 退役 `professional_authority` 外部合成签发墙；改由「项目团队角色（`project_member_roles`）+ 品类授权 + 租户/项目内轻量职责配置」驱动权限，保留核心 T2 具名签核 |
| **P0-A-02** | **blocker** | **另 6 套政策/操作事实门禁表同样无生产写入入口，叠加锁死试制开工、排测、质量、CAPA、变更与放行例外** | `builds/operational_facts/service.py:112,410`、`builds/test_resources/service.py:124,723`、`quality/execution/policy.py:38,170`、`quality/capa/rule_publisher.py:224`、`change/controlled_owner.py`、`manufacturing/release/policy_models.py`；`web/src/app/api/[...path]/route.test.ts:433,580,892` 显式禁止 `*.policy.import` 过 BFF | 即使单独修掉 P0-A-01，真实租户仍因缺少 `build_operational_facts`、`test_resource_facts`、`quality_policy_facts`、`capa_verification_rule_facts`、`controlled_change_policy_facts`、`release_policy_facts` 而无法在生产走通中后段 | 退役 6 套合成导入表门禁；ERP/MES 类物料资源占用移除（遵循不可协商项 5），质量/CAPA/变更/放行规则改为租户内建默认策略（可配置、开箱即用） |
| **P0-A-03** | **blocker** | **项目负责人单人垄断试制、实物、供应与成本写入，采购/生产/研发均被挡在门外** | `projects/service.py:51`（`_project(write=True)` 仅 `owner_id`）；`builds/service.py:31,41`；`builds/execution/service.py:68`；`manufacturing/supply_execution/service.py:92-94,427`；`manufacturing/cost_execution/service.py:325`；`projects/tracking.py:403`；`builds/configurations/service.py:345`（BOM/配置续版锁死 `previous.owner_id`） | 采购录不了齐套与报价、生产录不了试制产出和样件、第二位研发改不了同事建的 BOM；所有专业工作被迫全丢给项目负责人代录，彻底违背跨部门协同核心价值 | 解除 `owner_id` 单人写锁：按「项目在职成员 + 品类可写（+ 对应团队角色建议）」开放 BOM/配置续版、Build 创建、实物产出、齐套快照、成本录入与概念成本更新 |
| **P0-A-04** | **blocker** | **规格协审自审回避范围过大，导致 5–30 人小团队规格冻结与 G1 计划基线永久死锁** | `server/pdos_next/domain/categories/products/freeze.py:77-82,110-114`（`authors = {row.owner_id, *(item.writer_id for item in specs)}`，且 `can_publish` 要求全部框架协审角色通过且仅 `project.owner_id` 可签） | 小厂往往只有 1 名结构、1 名电子工程师；只要他录入过 1 条本专业规格，就被判为作者禁止签署任何协审，全项目永远冻不了规格、批不了 G1 基线 | 改为"项目负责人或非该条规格起草人可审，或小团队允许专业负责人具名确认本专业规格（记录自认标记）"；同时允许产品经理或项目负责人办理规格冻结 |
| **P0-A-05** | **major** | **老板/管理者角色断层：批不了立项、批不了阶段门禁、管不了品类成员，而项目负责人却自提自批门禁** | `categories/preproject/access.py:53`（G0 评审人硬限 `Grant.product_manager=True`）；`projects/governance/service.py:549,716,818`（阶段决定与基线批准仅 `project.owner_id`）；`core/category_members.py:47`（品类授权仅 `category.owner_id`） | Bee 充气泵厂是"老板拍板立项和关键门禁、PM 兼 PJM 推项目"。现状下老板若没被逐品类授 PM 权就批不了 G0，永远批不了阶段门禁，也不能替离职品类负责人调整成员 | ① 增设租户级「立项批准人 / 管理者」能力（或允许管理员审批 G0 与阶段门禁）；② 允许项目配置独立的阶段决定人（默认可为负责人或管理者）；③ 租户管理员可应急维护品类成员 |
| **P0-A-06** | **major** | **核心对象状态被数据库 CHECK 约束锁死在单一初态，项目无法关闭、试制无执行态、BOM 永为草稿** | `projects/models.py:91`（`status = 'active'`）；`builds/models.py:82`（`status = 'planned'`）；`builds/models.py:106`（`build_readiness.status = 'blocked'`）；`builds/configurations/models.py:25`（`Part/BOM/EngCfg/Process.status = 'draft'`）；`projects/models.py:45` 与 `projects/service.py:53-58`（Project 实际 1:1 绑 Product 与 v1.1 M:N 矛盾） | 已完成量产移交的项目永远停在「进行中」占满在办列表和周报缺失统计；试制轮次与 BOM 无法体现真实业务阶段；`build_readiness` 成为永锁 `blocked` 的幽灵表 | ① 给 `Project` 补齐 `completed / on_hold / cancelled / archived` 状态与关项命令；② 给 `Build` 同步状态流转并退役 `build_readiness` 幽灵表；③ 给 BOM/配置补正式发布态，合并三层制造基线 |
| **P0-A-07** | **major** | **高价值硬件录入入口严重错位 + 客户送样与客户承认硬断开** | `web/src/features/builds/build-supply.tsx:157-159`（`ToolTrials`、`CustomerAcceptances` 藏在「物料齐套 → 办理抽屉」底部）；`web/src/features/builds/build-resource-reading.tsx:50`（`FixtureAcceptance` 藏在开工条件抽屉资源行）；`web/src/features/projects/tooling-progress.tsx`（开模进度页完全只读）；`server/pdos_next/domain/delivery/customer_acceptance/service.py:100-105`（`send_ref` 必抛 503） | 工程师在「开模进度」页找不到录试模的地方，在「评审与交付」找不到录客户签样承认的地方，更无法把"发给客户的样品"和"客户签回的承认书"连起来 | ① 在「开模进度」页直挂「登记试模」入口；② 把「客户承认」迁至「评审与交付」并打通 `send_ref` 关联；③ 独立或收拢「工装验收」至试制/模具准备区；从物料齐套抽屉移出无关组件 |
| **P0-A-08** | **major** | **中后段业务流程过度大厂化（验证 12 步/15 表、变更 9 步/14 表、CAPA 7 表、原件法务保全 5,823 行）** | `domain/verification/`（15 表）、`domain/change/`（14 表）、`domain/quality/capa/`（7 表）、`originals/lifecycle/catalog.py`（5,823 行）、`manufacturing/baseline/`（3 层工艺基线） | 5–30 人团队为记一次温升测试要走 12 道命令，为改一颗电容要走 9 步 CCB 流程，为删一份错传 PDF 要走法务隔离审批，导致团队直接弃用中后段回归微信/Excel | 面向 5–30 人团队做结构化瘦身：验证压至 3–4 步、ECN 压至 3 步、CAPA 压至 2 步、制造基线合为 1 层、原件生命周期只留"上传/扫描/解析/撤回" |
| **P0-A-09** | **major** | **问题与风险、外部等待与供应承诺、知识规则多源割裂，且项目问题绕过命令总线导致小Pai 不可写** | `projects/tracking.py`（不走 `command_handlers.py`，无 Receipt/Audit/Outbox，P258 的 `work.issue.record/update` 尚未落地）；`categories/preproject/models.py:148`（`project_open_items.status` 永不更新）；`projects/risk/models.py`（遗留表）；`external_wait` vs `supply_commitments` 双轨；`knowledge/models.py:4,49`（规则硬绑单项目） | 小Pai 无法帮团队记项目问题/风险（也卡住了 P252 缺料自动建风险）；采购要在外部等待和供应承诺两处重复追交期；品类级设计规范无法脱离单个项目发布 | ① 落地 `work.issue.record/update` 统一命令并退役 `project_risk_followups`；② 外部等待吸收物料承诺字段、退役独立 `supply_commitments` 入口；③ 允许设计规则按品类直接发布 |
| **P0-A-10** | **major** | **页面关键业务数字大量游离于 `figures.py` 之外，其中立项毛利/模具回收纯在前端计算** | `server/pdos_next/domain/figures.py`（仅 21 项）；`web/src/lib/proposal-brief.ts:63-138`（毛利/回收纯前端算）；`cockpit/portfolio.py:151-256`、`cockpit/weekly.py:218-231`、`cockpit/overview.py:620-782`、`tooling_progress.py:388-428`（另 414 行残留 `promised_at`） | 老板或 PM 问小Pai「这份立项书毛利率和模具回收台数多少」「本周新开几个问题、几个项目超成本」「修模几次了」，极易出现小Pai 与页面口径不一致（重演 12-07 W20 事故） | 将立项摘要计算下沉到后端领域函数并纳入 `figures.py`；分批把驾驶舱、本周一页、开模进度、项目概览剩余核心指标注册进 `figures.py` 并加同源回归测试 |
| **P0-A-11** | **major** | **反向越权漏洞：品类创建、项目集改写、品类资料/立项书写入缺少服务端角色校验** | `categories/preproject/category_creation.py:226`（任意登录用户可建品类并自授 PM）；`projects/sets/api.py:91-180`（任意登录用户可改全组织项目集）；`core/category_capabilities.py:1`（`product_manager` 仅前端展示，后端 `can_write` 即可写品类资料/字典/立项书/定义） | 任何普通员工都能乱建品类、重命名或挪动全公司的项目集，或绕过前端只读界面直接调用 API 改写品类规格字典和竞品库 | 为 `category.create` 与 `ProjectSet` 写入补齐管理员/产品经理授权校验；将 `product_manager` 从纯展示标记升级为品类资料/字典/立项书的后端强制写检查（并保留有权限成员提草稿的路径） |
| **P0-A-12** | **minor** | **无守卫公开路由 `/plan` 暴露内部研发清单 + 旧 `Workspace` 残留重复设置与死组件** | `web/src/app/plan/page.tsx:115-167`（无登录与 `localhost` 检查）；`web/src/features/shell/workspace.tsx:243-244,276`；`workspace-navigation.ts:25,35`；3 个未引用 TSX；`project-directory-view.tsx:108` 残留「承诺日期」文案；`core/models.py:84` `run_reverted_records` 空查残留 | 真实用户或外网访客访问 `/plan` 会看到工程内部待办与 9/27 数据库事故说明；旧深链露出重复设置页、`planned` 占位项与"承诺/费用记录"混淆词 | 给 `/plan` 加 `localhost` 守卫或删除；移除旧 `bench=settings`、`planned` 占位与 3 个死组件；修复 `project-directory-view.tsx:108` 与 `model-workspace.tsx:23` 文案；择机清理 `run_reverted_records` 4 处无效查询 |

### Part B：待验证假设（Hypotheses — 需结合 P0-B 或试点事实进一步确认）

| ID | 严重度 | 假设描述 | 依据线索 | 为什么尚未确认 / 需如何验证 |
|---|---|---|---|---|
| **P0-A-H1** | **major** | **品类权限根在 5–30 人多品类并行工厂（如 Bee）可能造成日常协作摩擦大于隔离收益** | 11-29 走查报告（EN1/EN5/PM1/U17）显示新成员需跨 4 个入口授权、工程师默认看不到其他品类项目与资料 | 涉及不可协商项 7（「品类是权限范围根」），须结合 Bee 真实组织结构（是否分品类保密，还是仅客户变体保密）由用户与联审共同决定是否新增"工作区默认可读、仅客户私有收窄"模式 |
| **P0-A-H2** | **major** | **双套工作台下，部分旧 `Workspace` 内嵌抽屉（如 `manufacturing`/`release`/`external-handoffs`）的 JSON 手填表单在真实用户手上完全不可用** | 12-06 审核 M-4 已指出 `release-packages.tsx`、`external-handoffs.tsx`、`release-exceptions.tsx`、`native-pilots.tsx` 使用「高级材料 JSON」文本框 | 本次未做浏览器端到端实测操作，需在解锁 P0-A-01/02 后与 Claude P0-B 联合按真实试产与放行路径逐表单核对字段是否已足够结构化 |
| **P0-A-H3** | **minor** | **P258/P264 保留的 5 张旧计划表在后续需求迭代中会持续引发 D881 类日期/锚点漂移** | 代码里仍有约 80 个文件引用 `PlanRevision`/`ProjectTask`，且 `tooling_progress.py:414` 仍残留 `task.get("promised_at")` 兜底 | 当前 D859 已收口大部分读取点，但尚未验证自动化相对时钟、资源需求（`PlanProposal.resource_demands`）在只改任务不重编计划时是否会滞后；需在 P0-B 状态机与排程核查中一并验证 |
| **P0-A-H4** | **minor** | **知识页「经验/规则/问答」+「范围备忘」+「个人记忆」的 3+ 层概念仍超出中小厂工程师的日常心智负荷** | P268 用户曾直接提问「核实答案、规则、候选、失效到底是什么」；当前 `sources` 面板仍把经验候选与原文摘录混在一起 | 需在真实试点（10–20 人使用 2–4 周）中观察知识入库率、备忘使用率与问答复核完成率，再决定是否将「问答」进一步收编或降级 |
