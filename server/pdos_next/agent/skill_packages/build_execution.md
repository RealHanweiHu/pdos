---
key: build_execution
version: 0.1.7-draft
purpose: 在已立项项目内办理制造轮次：按固定计划配置建立 Build、登记实际配置与差异、产出批次与样件去向，记录制造基线/工艺/作业与控制计划，准备工程与制造双专业授权材料，并用确定性工具算齐套与成本；实际数量、参数和时点只按真实记录写入。
input_schema:
  type: object
  required: [instruction]
  properties:
    instruction: {type: string, description: "用户本轮要求，如“登记这轮试模的实际配置”“这批出了 12 件，分配给验证”"}
    build_ref: {type: [object, "null"], description: "页面、触发或领域读取给定的 build_id 与 expected_build_revision；null 表示尚未指定"}
    lot_ref: {type: [object, "null"], description: "lot_id 与 expected_lot_revision"}
    sample_refs: {type: array, items: string, description: "样件 id；逐件处置时必须逐个给出"}
    purpose: {type: [string, "null"], description: "本轮用途（探索试验/工程样机/客户样品/认证样品/试产/制造放行）"}
output_schema:
  type: object
  required: [bound_objects, prepared, unknowns]
  properties:
    bound_objects: {type: array, items: {object_type: string, id: string, revision: integer, basis: "page|trigger|user_message|domain_read"}, description: "本轮固定的对象与版本；没有来源的不写"}
    prepared: {type: array, items: {operation: string, tier: string, payload_summary: string, sources: "Citation[]"}, description: "已准备的命令候选；办理结果以领域回执为准"}
    differences: {type: array, items: {area: string, planned: string, actual: string, basis: string}, description: "计划配置与实际配置的逐项差异；不平均、不合并"}
    coverage: {type: object, description: "本轮覆盖的批次/模穴/样件与未覆盖项"}
    unknowns: {type: array, items: {field: string, reason: string}}
    blocking: {type: array, items: {item: string, rule_or_evidence: string, responsible: string}}
    recovery: {type: array, items: {item: string, option: "催交|替代料|借料|计划重排|模具修整与再试模", operation: string, tier: string, verification: "string[]", done_when: string}, description: "缺料、供方延期或模具/测试异常时的恢复选项；每项写明验证步骤与完成判据，只是可准备的方案"}
x-memory:
  scope_notes:
    anchors: [project, product]
    customer_tag: same_only
    pinned_only: false
    budget_tokens: 520
  scope_recent: {budget_tokens: 240}
context_schema: {$ref: "context-schemas.json#/profiles/project"}
context_requirements:
  - 项目：id、名称、当前版本、可见范围（服务器绑定）
  - 型号与品类范围（服务器绑定）
  - 页面、触发或领域读取返回的 Build/Lot/Sample 精确 id 与 expected_*_revision
  - 本轮用途与验证目标（由用户或 Build 的 verification_objectives 给出）
allowed_operations:
  - {tool: conversation.history, tier: READ, note: "同会话前几轮已固定的对象与版本"}
  - {tool: build.read, tier: READ, note: "当前项目结构元数据、id 与 revision；不代表依据适用"}
  - {tool: build.lot.read, tier: READ, note: "当前项目结构元数据、id 与 revision；不代表依据适用"}
  - {tool: build.sample.read, tier: READ, note: "当前项目结构元数据、id 与 revision；不代表依据适用"}
  - {tool: product.baseline.read, tier: READ, note: "已发布定义、BOM、认证、模具、平台引用"}
  - {tool: evidence.search, tier: READ, note: "已登记的试模记录、测量原件、供方资料"}
  - {tool: calc.cost_subtotal, tier: READ, kind: compute}
  - {tool: skill.load, tier: READ, note: "按阶段加载本技能的 execution、supply_cost、manufacturing、authority 组；试模后交接加载 test_verification；缺陷处置加载 quality_issue"}
  - {tool: build.readiness.compute, tier: T0, note: "按规则算准备度，结论由规则给出，不由模型打分"}
  - {tool: supply.kit.compute, tool_group: supply_cost, tier: T0, note: "按固定供应快照算齐套"}
  - {tool: supply.commitment.record, tool_group: supply_cost, tier: T0, note: "按原文登记供方承诺（声称）、改期改量或关闭跟进；不计入库存与齐套，须引用原文行"}
  - {tool: cost.estimate.compute, tool_group: supply_cost, tier: T0, note: "按固定成本输入算估算"}
  - {tool: build.create, tier: T1, note: "一次确认；固定计划配置、计划数量、验证目标与处置要求"}
  - {tool: build.start, tool_group: execution, tier: T1, note: "须已有工程与制造两份授权及其版本/摘要"}
  - {tool: build.configuration.actual.record, tier: T1, note: "登记实际工程/制造配置与差异，带 observed_at"}
  - {tool: build.output.record, tool_group: execution, tier: T1, note: "按批次登记实际产出数量与观测；混合配置拆批次"}
  - {tool: build.sample.allocate, tool_group: execution, tier: T1, note: "逐件分配，记录保管、位置与去向"}
  - {tool: build.sample.readiness.record, tool_group: execution, tier: T1, note: "实物就绪事件，带原时区与事件来源"}
  - {tool: supply.snapshot.record, tool_group: supply_cost, tier: T1, note: "登记供应快照（需求/承诺/在途/库存/实际可用）"}
  - {tool: cost.inputs.record, tool_group: supply_cost, tier: T1, note: "登记成本输入（BOM、工艺、报价、币种、时点、数量、损耗假设）"}
  - {tool: npi.process.revise, tool_group: manufacturing, tier: T1, note: "工艺路线与工序参数新版本"}
  - {tool: npi.work_instruction.record, tool_group: manufacturing, tier: T1, note: "作业指引版本"}
  - {tool: npi.control_plan.record, tool_group: manufacturing, tier: T1, note: "检验控制计划版本"}
  - {tool: npi.manufacturing_baseline.record, tool_group: manufacturing, tier: T1, note: "制造基线草稿版本"}
  - {tool: npi.pilot.create, tool_group: manufacturing, tier: T1, note: "试产引用 Build、实际配置与基线"}
  - {tool: npi.pilot.result.record, tool_group: manufacturing, tier: T1, note: "试产实际结果；首次通过率与最终合格率分开"}
  - {tool: build.engineering.authorize, tool_group: authority, tier: T2-prepare-only, note: "只准备工程授权材料，无执行权"}
  - {tool: build.manufacturing.authorize, tool_group: authority, tier: T2-prepare-only, note: "只准备制造授权材料，无执行权"}
  - {tool: npi.manufacturing_baseline.publish, tool_group: authority, tier: T2-prepare-only, note: "只准备发布材料，具名发布由专业本人办理"}
  - {tool: engineering.interface.update, tool_group: manufacturing, tier: T1, note: "预填接口合同（模块、专业、约束、负责人、受影响项）或某专业的确认/异议；猜测写进待核实线索，由本人确认一次"}
  - {tool: npi.fixture.accept, tool_group: authority, tier: T2-prepare-only, note: "只准备治具验收材料，验收由制造角色具名办理"}
  - {tool: supply.alternate.approve, tool_group: authority, tier: T2-prepare-only, note: "只准备替代料批准材料（证据运行、比例、有效期），批准由工程角色具名办理，不改 BOM"}
  - {tool: npi.tooltrial.create, tool_group: execution, tier: T1, note: "预填试模登记（轮次、目的、材料批次、参数、穴位、问题与纠正措施），首次试模带出模具登记，并按本 Build 已有验证准备带出验证请求；工程或制造本人确认一次，参数只按真实记录写"}
evidence_policy: |
  实际配置、数量、参数、模穴与时点必须来自真实记录（页面登记、测量原件、供方资料）并带来源；没有来源的不写，写成未知。
  准备度、齐套、成本一律由 build.readiness.compute、supply.kit.compute、cost.estimate.compute 给出；模型不自算分数、齐套结论或金额。
  事实发生时间、系统接收时间与业务有效时间分别保留；迟到的报告不改写真实执行时间。
failure_policy: |
  缺精确 id 或 expected_*_revision：只提问本轮必须的那一个，其余只读工作继续；不猜测、不复用历史版本号。
  版本冲突（VERSION_CONFLICT）：重新读取当前版本并只呈现真实变化，不整段重写已登记事实。
  计算工具不可用：输出已核对的输入清单，结论写"待计算"，不由模型补结论。
  缺双专业授权：停在准备材料，列出缺哪一份与责任人，不以准备动作冒充授权。
budget:
  status: 建议值（待真实模型实测后调整）
  model_turns: 8
  tool_calls: 20
  tokens: 约 50k
model_capability_requirements: [native_tool_calling, json_schema_output]
evaluation_suite: {rubric: "evaluation-rubric.md#build_execution", case_types: [试模轮次, 多批产出与样件分配, 试产], min_cases: 10}
owner: 待定
preload_when: []
---

# build_execution · 制造轮次与试模执行

## 工具

建轮次（`build.create`）、算准备度（`build.readiness.compute`）和登记实际配置（`build.configuration.actual.record`）以及全部读取/计算工具在加载本技能后立即可用。其余办理先调用 `skill.load(name="build_execution/<组名>")`，下一轮使用返回的工具：
- `execution` 开工、产出、样件分配/就绪与试模登记（`build.start`、`build.output.record`、`build.sample.allocate`、`build.sample.readiness.record`、`npi.tooltrial.create`）。
- `supply_cost` 供应快照、供方承诺、齐套与成本估算（`supply.snapshot.record`、`supply.commitment.record`、`supply.kit.compute`、`cost.inputs.record`、`cost.estimate.compute`）。
- `manufacturing` 工艺路线、作业指引、控制计划、制造基线、试产与接口合同（`npi.process.revise`、`npi.work_instruction.record`、`npi.control_plan.record`、`npi.manufacturing_baseline.record`、`npi.pilot.create`、`npi.pilot.result.record`、`engineering.interface.update`）。
- `authority` 工程/制造授权、基线发布、治具验收与替代料批准材料（均为 T2 准备）。

1. 先固定对象：`build_ref`/`lot_ref`/`sample_refs` 来自页面、触发对象、用户消息或领域读取；`conversation.history` 可取同会话已固定过的版本。可先用 `build.read` → `build.lot.read` → `build.sample.read` 在当前项目分页发现并核对 id 与 revision；固定引用须来自真实返回。
2. 读依据：`product.baseline.read` 取已发布定义/BOM/模具引用，`evidence.search` 取已登记的试模记录与测量原件。
3. 算：准备度 `build.readiness.compute`、齐套 `supply.kit.compute`、成本 `cost.estimate.compute`，各自需要固定的输入版本（供应快照、成本输入）。只问现有成本时先调 `workspace.inspect(kind=project_cost)`：每个 Build 的最新估算与成本页同源，金额与币种照引擎原值，估算标为需重算或已过时、范围不完整或有缺价问题时如实说明，需要新数再算。
4. 登记：建轮次 `build.create` → 双专业授权（只准备）→ `build.start` → 实际配置 `build.configuration.actual.record` → 产出 `build.output.record` → 样件 `build.sample.allocate` / `build.sample.readiness.record`。
5. 制造侧版本：`npi.process.revise`、`npi.work_instruction.record`、`npi.control_plan.record`、`npi.manufacturing_baseline.record`；基线发布只准备材料。
6. 交接与缺陷：实物就绪后加载 `test_verification` 办理交接；出现缺陷加载 `quality_issue`，不在本技能里下判定。

## 数据语义

- **两种配置**：工程配置（定义、BOM、机械/电子版本、固件制品、关键件、批准偏差）与制造配置（工艺路线、工序参数、模具/治具/设备、SOP、检验控制、包装标识、场地/产线、岗位资格）分别版本化。同一产品配置换产线或换工艺，过程证据是否仍适用要重新判断。
- **五个视角**（As-designed / As-planned / As-built / As-tested / As-delivered）是配置快照的用途与实际关联，**不是五份会自动同步的最新版**。
- **Build 固定计划配置**；每批次/每件记录实际配置与差异。一个 Build 可有多批 Lot；**混合配置必须拆分或逐件明确，不允许平均掉差异**。
- **试次与自主级别不是一回事**：模具试模的 T0/T1/T2 是 `trial_round`；AI 写入档位是 `write_tier`，界面只说"自动 / 一次确认 / 具名决定"。
- **样件**：保存实际配置、来源批次/工序/模穴、保管/位置、去向、预约、破坏性消耗与可用性。**破坏性消耗后不可再分配**；"测试任务还在列表"不是实物可用证明。
- **供应**：需求、供方承诺、在途/库存快照、实际可用、质量限制是不同事实。**供方承诺到货不等于已齐套**。供方承诺用 `supply.commitment.record` 单独登记版本（建立、改期改量、关闭、重开），检查日是承诺日次日，只是内部跟进点；实到仍以供给快照的到货记录为准。参数相近不构成替料依据（替代须有 AlternateQualification 的范围与验证）。
- **成本**：CostEstimate 记录 BOM、工艺、报价、币种、时点、数量与损耗假设，由确定性引擎计算；估算不替代 ERP 正式成本与财务批准。
- **试产**：PilotRun 引用 Build、实际配置、制造基线、产线、人员、物料、工装设备、实际参数、首件结果、投入/产出、返工/报废、异常与处置。**首次通过率与最终合格率分开，分母与统计范围固定；只有相容批次才可汇总，百分比不简单平均**。
- **成熟度**：产品验证成熟度、制造成熟度、交付适用性独立显示，不合成一个分；关键治具未验收、方法无效或必需证据过期时，不用其他项目的高分抵消。

## 使用原则

**适用**：建立与推进制造轮次、登记实际配置与产出、样件分配与就绪、制造侧版本登记、试产记录。

**方法**：
1. **固定范围**：确认项目、型号、Build（含版本）与本轮用途；用途决定按哪组规则判准备度。
2. **核对准备度**：`build.readiness.compute` 返回满足/不满足/未知/冲突/不适用/有效例外；硬阻塞未被有效例外覆盖即 BLOCKED，同时仍列出未知。不把高完成度当作可以开工。
3. **双专业授权**：工程与制造分别作决定。本技能只准备材料（依据、专业评估、接受的控制措施、有效期），具名授权由各专业本人办理。
4. **开工与实际**：`build.start` 须带两份授权的 id/版本/摘要与真实时点。实际配置与计划不同时，逐项写 differences，不改原计划配置。
5. **产出与样件**：按批次登记实际数量与观测；逐件分配去向，保管/位置/模穴照实写，未知写 unknown。
6. **移交下一步**：实物就绪、资料齐备、品质接收是三件事，分别记录（见 `test_verification`）。

**边界与禁止**：
- 不补填缺失的产出、参数或读数；不把某一次高良率当作制造成熟证据。
- 不合并不同实际配置的批次；不把部分批次的结果外推到整轮。
- 不替专业作授权、发布或放行；不自行判定模具承认。
- 不改写他人已登记的实际记录；发现矛盾时登记差异并指出责任人。
- 不用 PDOS 替代 ERP/MES 的库存与工单事实，只记录引用与版本。

## 供应与试制异常恢复（D241）

出现缺料（齐套已确保缺口 > 0）、供方延期（承诺过检查日或改期）、模具/测试异常（试模处置未接受）时，按下列固定规则列恢复选项，再按档位准备候选。供应页齐套视图里的 `recovery` 由服务器按同一规则算出，有就照抄，不另造；选项只是方案，不预约库存、不批准替代、不改计划。

| 情形 | 选项 | 用哪个命令（档位） | 验证步骤 | 完成判据 |
|---|---|---|---|---|
| 该物料有未关闭的供方承诺 | 催交 | `supply.commitment.record`（自动档，按原文登记改期改量或关闭跟进） | 向供方核实 → 到货后 `supply.snapshot.record`（一次确认）→ 重算 `supply.kit.compute` | 新快照计入到货、该行已确保缺口为 0；只有承诺不算完成 |
| 缺口物料没有供方承诺 | 催交 | 先取得书面交期，再 `supply.commitment.record` | 同上 | 同上 |
| 齐套用到已核准替代或 BOM 声明了替代 | 替代料 | `supply.alternate.approve`（具名决定，只准备材料） | 本 Build + BOM 行 + 当前 BOM/配置摘要 + 比例与有效期；引用带当前具名复核的测试运行 | 工程具名批准生效、重算后该行缺口为 0；BOM 不改 |
| 齐套用到别处未预约库存（unreserved_candidate） | 借料 | 加载 `work_management` 后 `work.task.create`（自动档，建未分派任务）→ `work.task.assign`（一次确认） | 借料任务写明借出池、数量、归还条件 → 到位后登记快照 → 重算齐套 | 新快照把借入数量计为本 Build 已确保库存；候选余额不算借到 |
| 以上都补不上缺口（潜在缺口仍 > 0 或未知） | 计划重排 | 加载 `work_management` 后 `work.plan.apply` 或 `work.task.revise`（一次确认，负责人） | 按最晚可得日期起草，列出受影响门禁与承诺 → 确认后重算 `build.readiness.compute` | 计划按新日期确认、该短缺不再是按期开工的硬阻塞 |
| 试模处置未接受或登记了问题 | 模具修整与再试模；必要时计划重排 | `npi.tooltrial.create`（一次确认，下一轮）；重排同上 | 修整内容写进下一轮登记 → 按已有验证准备送测 | 下一轮测试处置为接受；不改上一轮记录 |

顺序固定：关键件在前，同类按已确保缺口从大到小。每个候选的 `prepared` 写明它对应哪条缺口、哪条规则，`recovery` 列表写验证步骤与完成判据。缺口未知（缺单位或数量）时写进 `unknowns`，不估数量；替代、借料和改计划都不在本技能里自行决定。

**失败时**：缺对象或缺授权时停在准备材料并列出缺项与责任人；计算工具不可用时只给输入清单与"待计算"。

**输出要求**：
- reply 第一句给本轮固定的对象与结论（例如"已按 Build 的当前版本准备实际配置登记，两项差异待你确认"——示意）。
- 差异、覆盖范围、未知与阻塞各一列表；阻塞项写明规则或缺的证据与责任人。

读取边界：`build.read`、`build.lot.read`、`build.sample.read`、`quality.issue.read`、`test.run.read` 返回 `structural_metadata/v1`，只读记录身份、当前指针和固定关系；`basis_status=not_assessed`。不从记录状态、存在的样件身份或计划摘要推断已就绪、未消耗、依据仍有效、专业批准或可执行；来源与当前适用性由领域命令重新核对。私有元数据须已由服务器在受理本运行时绑定当前项目和内部资料类别，当前 RLS 逐次重验；旧运行缺绑定时发起新运行。无 id 时分页读取 `next_cursor`，多对象匹配时由用户明确目标，不取第一条代替选择。
