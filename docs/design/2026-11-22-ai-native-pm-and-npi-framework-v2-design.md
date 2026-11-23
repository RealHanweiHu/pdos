# AI-Native 项目管理与 NPI 框架 2.0 设计

日期：2026-11-22。**状态：已批准方向并进入分批实施；生效决策记录见[设计确认稿](2026-10-08-pdos-next-design-confirmation.md) P141–P144。**

依据：[完整目标架构 v1.1](2026-10-08-pdos-complete-target-architecture-v1.1.md) §01–§06、§08；[设计确认稿](2026-10-08-pdos-next-design-confirmation.md) P33、P34、P41、P58–P66、P76、P115–P117、P123、P137–P140；[DC-11 AI 写入分级政策](2026-09-20-ai-direct-write-tier-policy.md)；[NPI 框架草案 v0.2](2026-11-01-npi-framework-agent-task-planning-design.md)；[项目团队、驾驶舱与 @提及](2026-11-01-project-team-cockpit-mentions-design.md)。

## 1. 背景与核心问题

PDOS 在底层治理（T0/T1/T2 写入分级、四时间分离、运行回执与按运行撤回、受众交集核对）和硬件对象链（品类 → G0 → 定义 → 项目 → Build → 验证 → 问题/变更 → 试产 → 放行）上已形成明确壁垒。但结合 2026-11-22 真实预览走查与代码审查，项目管理与 NPI 框架在日常工程流转中存在四处结构性错位：

1. **执行健康度与门禁准备度混同（失真）**：`governance/npi_outcomes.py` 将当前阶段尚未完成的出口成果判为 `UNKNOWN`，而 `governance/rules.py` 将 `gate_state == "UNKNOWN"` 排在 `overdue` 与 `normal` 之前，导致所有正常推进中的在研项目常年显示「待核对」，且掩盖已发生的「承诺逾期」与「节点滑期」风险。
2. **NPI 框架 v0.2 存在死锁与制造断档**：
   - `npi/starter.py` 的标准新品与派生起点框架未配置 `definition_review_roles`，导致开箱发布后项目无法签署规格冻结（`product.definition.publish`），进而卡死 G1 基线；
   - `npi/planning.py` 仅支持已固定框架升级，`framework_id` 为空的项目无法后补绑定框架（D651）；
   - `npi/rules.py` 强制任务角色与出口成果角色完全相等（`OUTCOME_ROLE_MISMATCH`），阻碍跨专业合流（如电子/结构产出初版 BOM 支撑采购归口成本核对）；
   - 工期检查只认特定 JSON 原件，排斥同品类历史实测区间与负责人人工经验估算（`human_estimate`），迫使 G1 前伪造 JSON 原件；
   - EVT/DVT 阶段缺少工艺路线、PFMEA 及产线工装/EOL 治具前置成果，导致 PVT 永久红线 `eol_test_capability` 悬空；派生框架缺少新模、锂电安全等条件成果与试产直通率指标；
   - 阶段成果与系统内 `BOMRevision`、`Build`、`ToolTrial`、`FixtureAcceptance`、`ReleasePackage` 等真实业务记录未直连，工程师需重复交任务附件。
3. **小Pai 在项目执行期处于「半盲」状态**：
   - `agent/domain_bindings/tools.py` 缺少项目任务、计划、承诺、外部等待和团队的结构化只读工具；
   - `project_work_task_context.py` 仅按 UUID 顺序截断前 20 条任务（未区分已完成/取消与进行中），且不含成果键、接收人和退回意见；
   - 周期起草的状态更新候选未写入持久 `domain_candidate` 事件，进不了负责人「要我决定」（D480）。
4. **日常操作仪式感过重与日历未贯通**：
   - `WorkSourcePicker` 隐藏了已获数据库守卫支持的原生文本依据（`registered_native_text`），亦无行内直接登记现场/会议依据入口；
   - `work/service.py` 拒绝传入 `calendar_id`（返回 503），跟进与升级计算尚未接入租户 `work_calendar`。

## 2. 行业对标与 AI-Native 设计原则

对照 2025–2026 主流产品（Linear Agents / Triage / Pulse、Notion Custom Agents、Asana AI Studio、Motion、Dart AI、ClickUp Autopilot、飞书项目 IPD AI 节点、Flow Engineering、Duro、Propel MCP）以及 Height.app 关停教训，确立 PDOS 项目管理的四条 AI-Native 原则：

1. **双速协同（0.1s 人类操作 + 异步环境智能体）**：不让人类日常进展登记等待大模型，也不要求为日常协同伪造文件；把重确认留给承诺变更、豁免和门禁决定。
2. **零填表推进（Zero-Entry Progress）**：工程师在专业模块完成的 `DefinitionRevision`、`BOMRevision`、`Build`、`ToolTrial`、`FixtureAcceptance`、`TestRun`、`ReleasePackage` 直接作为 NPI 出口成果的客观就绪依据，不强制到任务页重复上传附件。
3. **委托而非卸责（Delegate, Never Abdicate）**：小Pai 不做项目成员或任务主责人；人将信息整理、查漏、对比、影响重排委托给小Pai，串内展示过程、追问与权限感知确认卡。
4. **确定性守底线，智能体做编排**：排期、浮时、健康度、日历推算、常规超时提醒全部由确定性代码计算（零 LLM）；小Pai 负责立项拆解、纪要/消息结构化摄取、异常连锁重排方案和 Gate 前置预检。

## 3. 五大升级架构

### 3.1 双轨健康度与门禁准备度分离（P141）

- **门禁准备度（Gate Readiness）**：保持严格不变——当前阶段出口条件、框架出口成果、评审指标逐项给出 `READY / READY_WITH_CONDITIONS / UNKNOWN / BLOCKED`（不折算任务比例或百分比），存在 `UNKNOWN` 或 `BLOCKED` 时禁止批准阶段通过。
- **项目执行健康度（Execution Health）**：五档（`有阻塞`、`待核对`、`有风险`、`待批准`、`正常`）反映当前推进状态：
  1. **有阻塞（`blocked`）**：门禁存在硬阻塞（`BLOCKED`）；
  2. **有风险（`risk`）**：存在逾期未履行承诺（`overdue > 0`）、下一门禁里程碑预测晚于基线或未履行承诺（`slipped`），或门禁带固定例外条件（`READY_WITH_CONDITIONS`）；
  3. **待批准（`pending_approval`）**：有效阶段评审已提交，等待具名阶段决定；
  4. **待核对（`unknown`）**：尚未采用阶段模板、G0/定义固定来源不可用或已失效、或进入规划及后续阶段但尚无当前计划的具名批准基线；
  5. **正常（`normal`）**：阶段已采用、基线已批准（或处于概念阶段）、固定依据有效、无硬阻塞、无逾期承诺与节点滑期——阶段在途尚未交付的出口成果留在「门禁准备度」展示，不再将正常在途项目误判为「待核对」，也不再掩盖逾期承诺风险。

### 3.2 NPI 框架 2.0（P142）

1. **标准起点框架完备化**：
   - 新品与派生标准起点内置默认 `definition_review_roles`（`mechanical`、`electronics`、`quality`、`process_factory`），开箱即可走通专业协审 → 规格冻结 → G1 基线；
   - **产品研发 × 制造导入双主线阶梯**：新品框架在 `evt` 增加 `initial_process_fixture_plan`（初版工艺路线与关键工装/EOL 治具方案，`process_factory`），在 `dvt` 增加 `pfmea_fixture_acceptance`（PFMEA 与产线工装/测试治具首件验收，`process_factory`），为 `pvt` 的 `eol_test_capability` 红线提供真实前置支撑；
   - **派生框架补强**：增加 `dvt` 验证阶段（支持轻量合并）、条件成果（`mold_t1_samples`、`safety_fmea`、`battery_transport_certification`、`work_instructions`）及 `pvt` 整机直通率门槛（≥ 95%）；
   - **模块化特征扩展**：风险与裁剪属性支持 `has_id_enclosure_change`、`has_pcba_change`、`is_line_transfer` 等特征键，按特征决定条件成果适用性。
2. **无框架项目补挂（收口 D651）**：`project.framework_id is None` 的项目允许经项目负责人一次确认绑定当前品类已发布的同类型框架版本。
3. **成果归口角色与协办角色解耦**：`Outcome.role` 定义为归口主责角色；框架检查要求每个适用且未豁免的出口成果**至少有一个 `role == outcome.role` 的主交付任务**，同时允许其他专业角色的协办任务关联同一 `outcome_key` 共同支撑，消除跨专业合流时的误拒。
4. **四级工期依据**：
   - `category_historical`：同品类已完成项目中同成果键或同角色任务的真实耗时区间；
   - `artifact`：已核对原件中的排期区间；
   - `human_estimate`：非自动运行下由项目负责人确认提交的经验工期区间（`estimate_source="human_estimate"`）；
   - `unknown`：立项初稿无依据时保留 `(None, None)`。
5. **领域事实直连取证（Zero-Entry Progress）**：`npi_outcomes.evaluate` 在原件任务验收与规格冻结之外，按同一产品与项目范围只读核对真实业务对象：
   - `initial_bom_suppliers` / `bom_v1`：当前模型存在有效 `BOMRevision`；
   - `evt_samples` / `dvt_samples`：本项目存在已开工或已有实制批次的对应 `Build`；
   - `mold_t1_samples`：本项目 `Build` 下存在测试处置结论为 `accepted` 的 `ToolTrial`；
   - `pfmea_fixture_acceptance`：本项目存在当前有效的 `FixtureAcceptance`（状态 `accepted`）；
   - `work_instructions`：本项目存在已登记作业指导书的 `ManufacturingBaseline`；
   - `first_production_release`：本项目存在当前有效且工程与制造均具名批准的 `ReleasePackage`。

### 3.3 小Pai 项目执行期感知底座（P143）

新增 5 个绑定当前项目范围（`scope_requires=("category_id", "product_id", "project_id")`）的结构化只读工具，均执行请求人普通 RLS 与运行绑定复核：

- `work.task.read`：按状态、负责人、成果键过滤分页读取任务当前版本（含 `outcomes`、`recipient_id`、计划关联、承诺摘要、最新提交与验收退回明细）；
- `work.plan.read`：读取当前计划修订、里程碑绑定、基线状态及最新预测区间/浮时；
- `work.commitment.read`：分页读取本项目个人承诺当前版本及履行核对状态；
- `work.external_wait.read`：分页读取本项目外部等待当前版本、升级状态与检查时间；
- `project.team.read`：读取项目当前成员、角色与主责人、空缺角色及未完成任务计数。

同时改进 `project_work_task_context.py`：启动信封内的 20 条任务摘要按活跃度排序（`in_progress`、`submitted`、`accepted`、`assigned`、`proposed` 优先于 `completed`、`cancelled`），保证活跃工作优先进入模型首轮视野。

### 3.4 状态更新候选、真实日历与轻量建单入口（P144）

- **状态更新候选进待办（收口 D480）**：`work.status_update.create` 在 `prepare_candidate` 中落盘 `domain_candidate`（`kind="status_update"`），`domain_candidates` 与个人 `run-decisions` 读取投影统一识别，负责人可在「我的工作 · 要我决定」直接预览并具名发布。
- **真实工作日历贯通（收口 D443 部分）**：`work/service.py` 放开 `calendar_id`，核验其属于当前租户已登记的 `WorkCalendar`；`business_days` 增加租户日历感知辅助函数，存在工厂日历时按含节假日与停线的规则推算并返回 `calendar_name` + `calendar_revision`。
- **轻量依据与一句话拆解入口**：前端 `WorkSourcePicker` 同时展示已登记原生文本依据（`registered_native_text`），并提供行内「直接登记现场/会议依据」快捷框（调用 `evidence.artifact.register` 后自动计算首行 SHA-256 并选中）；任务页工具栏新增「让小Pai 拆解任务」快捷入口，携带当前项目与 `work_management` 打开对话。

## 4. 分阶段建设路线

- **Batch 1 & Batch 2 核心（本轮闭环）**：落地 P141–P144（双轨健康度、NPI 框架 2.0 底座与事实直连、无框架补挂、四级工期、5 个项目只读工具、活跃任务优先上下文、状态更新候选进待办、日历核验、任务页行内原生依据与小Pai 拆解入口）。
- **Batch 3（后续闭环）**：T0 计划单事务批量物化性能优化（37.5s → 秒级）、讨论串内权限感知确认卡（D394）与任务委托 `WorkRequest`（D395）。
- **Batch 4（后续闭环）**：测试失败/变更/供应延期事件驱动的自动重排与恢复候选（D241）、会议纪要摄取技能包（D114）、冻结点与 Gate 前置 `Pre-Gate Pre-flight` 预检卡及跨项目台架/负载冲突驾驶舱投影（D402）。
