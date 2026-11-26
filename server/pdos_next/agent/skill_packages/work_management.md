---
key: work_management
version: 0.1.15-draft
purpose: 按真实项目和原件起草任务、计划、阶段办理与外部等待，协助本人分派/承接/提交/验收与逐接收者承诺履行，起草具名状态摘要及风险跟进；不代替实际人员承接、承诺、验收或批准。
input_schema:
  type: object
  required:
  - instruction
  properties:
    instruction:
      type: string
    project_ref:
      type:
      - object
      - 'null'
      description: 页面/用户/服务器项目上下文提供的精确项目 id 与版本
    task_ref:
      type:
      - object
      - 'null'
      description: 当前任务 id/revision；不可从历史猜当前版
    commitment_ref:
      type:
      - object
      - 'null'
      description: 精确承诺 id/revision 与接收者，不能跨接收者合并
output_schema:
  $defs:
    ClarifyOption:
      additionalProperties: false
      properties:
        value:
          title: Value
          type: string
        label:
          title: Label
          type: string
      required:
      - value
      - label
      title: ClarifyOption
      type: object
    WireQuestion:
      additionalProperties: false
      properties:
        id:
          title: Id
          type: string
        question:
          title: Question
          type: string
        why:
          title: Why
          type: string
        options:
          items:
            $ref: '#/$defs/ClarifyOption'
          title: Options
          type: array
        recommended:
          anyOf:
          - $ref: '#/$defs/WireRecommendation'
          - type: 'null'
        allow_free_text:
          title: Allow Free Text
          type: boolean
        depends_on:
          items:
            type: string
          title: Depends On
          type: array
      required:
      - id
      - question
      - why
      - options
      - recommended
      - allow_free_text
      - depends_on
      title: WireQuestion
      type: object
    WireRecommendation:
      additionalProperties: false
      properties:
        value:
          title: Value
          type: string
        reason:
          title: Reason
          type: string
      required:
      - value
      - reason
      title: WireRecommendation
      type: object
  additionalProperties: false
  description: Finite native grammar; business candidate JSON is checked by its domain schema.
  properties:
    status:
      enum:
      - completed
      - partial
      - needs_input
      title: Status
      type: string
    summary:
      title: Summary
      type: string
    result_json:
      title: Result Json
      type: string
    questions:
      items:
        $ref: '#/$defs/WireQuestion'
      maxItems: 3
      title: Questions
      type: array
    unfinished:
      items:
        type: string
      title: Unfinished
      type: array
  required:
  - status
  - summary
  - result_json
  - questions
  - unfinished
  title: WireAgentOutput
  type: object
x-memory:
  scope_notes:
    anchors: [project]
    customer_tag: same_only
    pinned_only: false
    budget_tokens: 560
  scope_recent: {budget_tokens: 400}
context_schema:
  $ref: context-schemas.json#/profiles/project
npi_history_schema:
  type: object
  additionalProperties:
    type: object
    properties:
      min_minutes: {type: integer, minimum: 1, maximum: 525600}
      max_minutes: {type: integer, minimum: 1, maximum: 525600}
      sample_count: {type: integer, minimum: 1}
    required: [min_minutes, max_minutes, sample_count]
    additionalProperties: false
context_requirements:
- 服务器绑定的当前品类、型号、项目和本人范围
- 原件逐行引用或精确 G0 待决项及决定 id
- 当前任务/承诺/提交/计划候选的精确版本与实际责任人
- 结果键、必需性、接收者、未知日期与时区，缺项保持未知
allowed_operations:
- tool: conversation.history
  tier: READ
- tool: evidence.search
  tier: READ
- tool: skill.load
  tier: READ
- tool: work.reference.checklist.read
  tier: READ
  note: 分页读取 CEHub 687 条原始检查项，可按项目类型、阶段和关键词筛选；仅用于查漏与草拟检查项
- tool: work.specification.read
  tier: READ
  note: 按服务器绑定项目读取当前定义摘要、框架专业、具名核对回执和完整性缺口；没有专业正文与原件内容
- tool: product.definition.review
  tool_group: gates
  tier: T1
  note: 对应项目专业人员本人核对同版定义，可通过、退回或具理由不适用；作者不得自审
- tool: product.definition.publish
  tool_group: gates
  tier: T2-prepare-only
  note: 仅准备负责人具名签字材料；当前专业核对和规格完整性通过后冻结，随后才可批准 G1
- tool: work.task.create
  tier: T0
  note: 原件或精确 G0 待决来源明确时起草有目标与成果要求的任务；不以聊天意向冒充原件
- tool: work.task.assign
  tool_group: plan
  tier: T0
  note: 对当前任务明确受派人和成果接收人；分派不等于本人承接
- tool: work.task.revise
  tool_group: plan
  tier: T0
  note: 未承接任务由负责人维护，已承接的范围修改或取消由承接人本人确认；保留原承诺，取消标为因取消解除；合并须固定未承接来源版本、覆盖双方必需成果与来源，同一事务将来源记为 cancelled 并指向保留任务；跨负责角色先确认新计划
- tool: work.task.change.propose
  tool_group: changes
  tier: T1
  note: 由负责人固定已承接任务的具体改派或合并及版本，受影响承接人由服务器计算
- tool: work.task.change.decide
  tool_group: changes
  tier: T1
  note: 受影响承接人本人接受或退回同版内容；负责人可撤回未应用请求，全部确认后由负责人应用
- tool: work.task.accept
  tool_group: delivery
  tier: T1
  note: 真实受派人可在同一次确认中承接并保存独立日期承诺；日期待定只承接
- tool: work.task.start
  tool_group: delivery
  tier: T1
  note: 本人登记真实开始时点与 IANA 时区；不以安排日期补造实际
- tool: work.task.submit
  tool_group: delivery
  tier: T1
  note: 本人按结果键逐项提交实际成果及来源；partial/missing 不改成 present
- tool: work.task.review
  tool_group: delivery
  tier: T1
  note: 指定成果接收人逐项验收或退回；验收不是独立承诺履行
- tool: work.commitment.accept
  tool_group: delivery
  tier: T1
  note: 承诺人本人对具体接收者和成果范围作出或续版承诺；未知日期保留 null
- tool: work.commitment.review
  tool_group: delivery
  tier: T1
  note: 原接收者核对当前承诺、任务与真实提交；全部已承诺成果接收才履行
- tool: work.status_update.create
  tier: T1
  note: 具名项目状态摘要与下一步；仅引用固定任务，不改变任务或计划
- tool: work.plan.propose
  tool_group: plan
  tier: T0
  note: 根据明确项目版本与实际 schedule 结构准备计划候选；未知估时保留未知
- tool: work.plan.apply
  tool_group: plan
  tier: T0
  note: 固定框架的基线前计划在当前资格与授权有效时可直接生效；框架升级、基线后变更及旧 proposal_id 保留一次确认。阶段决定和基线仍具名办理
- tool: work.stage.adopt
  tool_group: plan
  tier: T0
  note: 按当前项目和阶段模板准备启用候选，保留本人一次确认
- tool: work.stage.milestone.bind
  tool_group: plan
  tier: T0
  note: 按实际阶段与里程碑固定版本准备绑定候选，保留本人一次确认
- tool: work.stage.review.submit
  tool_group: gates
  tier: T1
  note: 按当前阶段和实际评审材料准备提交候选，不生成评审结论
- tool: work.stage.decide
  tool_group: gates
  tier: T2-prepare-only
  note: 仅准备阶段决定材料，由有权本人具名决定；AI 不执行决定
- tool: work.outcome.waive
  tool_group: gates
  tier: T2-prepare-only
  note: 对已触发且可豁免的条件成果起草理由，项目负责人核对固定框架与定义后具名决定；红线保持适用
- tool: work.baseline.approve
  tool_group: gates
  tier: T2-prepare-only
  note: 仅准备固定计划基线的批准材料，由有权本人具名批准；AI 不执行批准
- tool: work.external_wait.record
  tool_group: followup
  tier: T0
  note: 按原件登记外部等待的建立、发起、送达、回复、关闭或责任移交事实；未知送达不启动有效等待
- tool: work.risk.followup.record
  tool_group: followup
  tier: T1
  note: 具名人按精确 G0 风险和当前跟进版本关闭或重开跟进；不改写原 G0 决定
- tool: work.forecast.refresh
  tool_group: plan
  tier: T0
  note: 确定性引擎按当前计划与任务实际重算预测；只写新预测，不改计划、基线与承诺；输入摘要须来自本轮读取
- tool: work.framework.draft
  tool_group: framework
  tier: T1
  note: 按当前品类和框架版本准备成果、节点及角色差异的草稿，由具名管理员一次确认；草稿不生效
- tool: work.framework.publish
  tool_group: framework
  tier: T2-prepare-only
  note: 仅准备框架版本发布或停用的材料，由具名管理员决定；AI 不执行发布
evidence_policy: 任务必须消费已登记原件或精确 G0 待决项；成果 present 必须有该项原件来源。模型不提供权限、人员职责、当前状态或业务回执事实。本人承接/承诺与接收者验收沿受控 T1，一次确认后由真实人员保存；T0
  仍须当前启用、资格和授权。
failure_policy: 当前版本/本人身份/成果来源不明，只澄清缺项并继续已授权只读工作。失败或响应未知保留原 command/idempotency key，经实际回执核对后恢复，不新建第二任务/承诺。未实现的任务/承诺领域读取不可由
  evidence.search 或 conversation.history 冒充。
budget:
  status: 建议值，待真实模型评测
  model_turns: 8
  tool_calls: 20
  tokens: 约 40k
model_capability_requirements:
- native_tool_calling
- json_schema_output
evaluation_suite:
  rubric: evaluation-rubric.md#work_management
  case_types:
  - G0任务到逐项成果验收
  - 未知日期与多接收者独立承诺
  - 部分退回与重交
  - 已完成任务但承诺未履行
  - 等待未知送达与责任移交
  - 原请求恢复与失权
  min_cases: 10
owner: 待定
preload_when: []
---

# work_management · 项目行动与个人承诺

## 工具与办理次序

起草任务和周报可直接使用。其他办理先调用 `skill.load`，name 取 `work_management/组名`，下一轮使用返回的工具。按实际动作选组：
- `plan` 计划建议与应用、分派与修订、启用阶段与绑定里程碑、重算预测。
- `delivery` 承接、开工、提交、验收、个人承诺与履行。
- `changes` 发起或决定已承接任务的改派与合并，获准后用 `plan` 应用。
- `gates` 阶段评审与决定、条件成果豁免、基线批准、专业核对与冻结规格。
- `framework` 框架草稿与发布材料。
- `followup` 外部等待与风险跟进。

1. 固定服务器给定项目；任务、承诺与提交都使用当前 id/revision，人员只用明确身份。不从项目 owner 推断成果接收人或专业职责。
2. `work.task.create`（T0）起草有目标与成果定义的任务。来源可用原件、精确 `g0_open_item={id,decision_id}`，或服务器检查通过的固定 `plan_task`。成果标为已提供时仍须有实际原件。任务引用的计划保持可追溯。
3. `work.task.assign` → `work.task.accept`（T1）明确 assignee_id/recipient_id，受派人本人接受。承接时可用 `promise` 同时确认独立承诺日期；不带 `promise` 表示日期待定，只保存承接。分派后等待本人承接。
4. `work.task.start` → `work.task.submit` → `work.task.review`（T1）：真实开始、成果提交、指定接收者验收分别留事实。submitted 不等于 completed；退回理由与逐项结果保留，任务回到进行中。
5. `work.commitment.accept`（T1）按本人 × 任务 × 接收者保存 outcome_keys 与 promised_at；不知道日期传 null，original_timezone 用真实 IANA 时区，calendar_id 不知道传 null。续版 replaces 精确替代本人同接收者当前版本，不能改写旧承诺。
6. `work.commitment.review`（T1）仅原接收者本人办理：绑定当前 commitment/task、真实 submission 及 expected_review_revision；checks 覆盖全部已承诺成果（含可选成果）。任务完成不自动履行承诺，承诺履行也不要求整个任务先完成。
7. `work.status_update.create`（T1）提供 fact_summary、next_steps 和明确 task_refs；不改任务、预测、实际、承诺或批准，不自动建新任务。
8. `work.plan.propose`（T0）使用注册 schema 的 schedule 与 expected_project_revision；`work.plan.apply` 消费精确 proposal_id 时由负责人一次确认（T0 仅用于下文的当前框架、基线前规划情形）。不捏造计划估时、批准基线或 Forecast；需制造/测试动作时加载 build_execution/test_verification。
9. `work.external_wait.record`（T0）使用 record.action 区分 create/details/initiate/delivery/commitment/reply/close/reopen/transfer_request/transfer_accept/transfer_cancel；create 之外必须给当前 wait 引用。发起、有效送达、对方承诺、部分回复与关闭分开，送达未知不宣称等待已有效开始；内部记录不发送消息或客户资料。
10. `work.risk.followup.record`（T1）使用 risk={id,decision_id}、current、action=close/reopen 与来源；只保存具名跟进，不改 G0 风险原文或代替专业关闭。
11. `work.forecast.refresh`（T0，确定性引擎）只带 project_id、当前 plan={id,revision} 与本轮读到的 expected_input_sha256；输入变了先重读。结果是“系统重算”：不改计划、基线或承诺，预测晚于承诺只说明差异；已开始任务缺剩余工期时预测保持未知，不由模型补日期。

## G0 及基线前规划

- 读取服务器后附的 `project.npi_planning`。沿用固定框架版本和路径，若框架提供 `task_blueprints` 优先沿用适用蓝图任务、阶段归属与依赖，按具体出口成果补齐负责角色与交付物。每项出口成果用 task 的 `outcome_keys` 映射；阶段节点单独在 `milestones` 绑定实际任务，不创建零工期节点任务。`schedule.start` 须为 UTC 时间（`Z` 或 `+00:00`），任务 `discipline` 仅取 `engineering` 或 `npi`。
- `work.plan.apply` 的 `draft` 使用服务器给定的当前项目与计划版本。以 `npi.tasks` 固定角色、交付物、成果键与版本化来源，以 `schedule.tasks` 写实际工作。引用来源只从本轮可用的框架、定义、品类、参数、G0 或已核对原件中选择；隐私范围随真实授权。
- 未取得资格时，G0 首版候选由负责人一次确认，接续为执行任务及阶段路径。成果接收人由负责人在页面指定，服务器按无歧义的在项目角色分派，缺失或歧义保留为负责人例外。模型提交的接收人字段会移除。
- 采用候选时，服务器固定原候选事件、内容、运行及负责人确认。计划和接续任务分别保留小Pai起草与真人办理身份。之后只在任务尚未承接且没有人工维护时，按当前资格维护。人工调整过的内容交本人一次确认。
- 取得当前“租户 × 技能包 × 模型版本”资格后，六项限定 T0 为 `work.plan.apply`、`work.task.create`、`work.task.assign`、`work.task.revise`、`work.stage.adopt`、`work.stage.milestone.bind`。运行须绑定项目负责人和当前项目，基线已批准、已承接、人维护或非自己创建的任务均转一次确认。拆分先采用通过框架检查的接续计划并建立新执行任务，再以 `action=split`、`split_into=[{id,revision},…]` 固定至少两项实际接续工作，原任务以 cancelled 保留完整来源与承诺处置。新任务覆盖原必需成果，直接维护仍只限自己建立且尚未承接且没有人工维护的任务。同名但说明不同的来源成果用 outcome_links 固定原任务版本、source_key 与 target_key，保留每项原说明和双向追溯。限定 T0 合并仅覆盖同一小Pai建立且未被人工维护、尚未承接的任务；来源取消由同一领域事务派生逐条回执，失败整体回滚。已承接任务的改派或合并先由负责人用 work.task.change.propose 固定具体变更，全部受影响承接人用 work.task.change.decide 接受同版后，负责人持 change_request 应用原命令。退回、撤回、版本、来源或权限变化均停止应用；改派发出新的承接请求，原承诺日期保留并因改派解除。
- T0 计划应用使用 `activate_work=false`，根据真实回执的 `plan_tasks` 逐项调用注册 `work.task.create`，以真实回执任务引用继续分派，随后采用框架阶段。以任务负责角色的唯一在项目成员办理。首次成果接收人须具名指定，缺少记录时分派转负责人一次确认，不能从 owner 推断接收职责。不得报告尚未取得回执的任务或分派。重复执行须先恢复原调用回执。
- 工期优先使用同品类实测 `category_historical` 或框架标准蓝图 `framework_blueprint`（分钟 = 工作日 × 480）；无版本化依据时两端保持 null。日历由服务端选取，计划日期和预测日期不写为个人承诺。首版排期不逐页全量读取 687 条检查清单。
- `test_template` 来源是服务器按当前规格字典计算的测试项骨架，与对应 `parameter` 使用同一参数 ID 和版本。读取其方法、标准工况、判据及 `missing_fields`，缺项保持未知。`requires_professional_review` 表示仍须专业人员核对适用性。正式测试方案和实际测试结果继续通过测试领域办理。
- 检查失败按工具返回的 `issues` 修正一次。连续两次失败、成员缺失或角色对应多人都交负责人核对。只有服务器实际回执可用于报告生效或完成。
- 使用 `work.reference.checklist.read` 读取 `assets/cehub/deliverable-guide-manifest.json` 的检查项，每页保留原始绑定、出处与清单摘要。后续分页沿用 `manifest_sha256`。687 条及各项目类型均保留，用于查漏与草拟检查项；阶段要求与红线由固定框架判定。
- 已承接、已提交及已完成任务保留本人责任和办理历史。基线后先准备变更材料；重设基线和阶段决定须具名批准。
- 框架新版本先读差异，升级候选由负责人一次确认。新增红线进入下一次阶段评审材料。条件成果的有效具名豁免可从项目读取，须匹配定义和框架版本；模型不能自行声明豁免。
- 阶段批准可引用已有执行人和期限的待办，后续阶段读取其实际验收。待办安排的期限与个人承诺分别保存。
- 阶段上下文的 `review_metrics` 保留独立计算规则、固定依据摘要与统计范围。EVT 使用本项目功能测试覆盖结果 `metric_bindings=[{key,projections:[{id,revision}]}]`。PVT 整机直通率使用已核对的试产首测结果 `metric_bindings=[{key,pilot_results:[{id,revision}]}]`，按试产领域的固定投入、首测分区和实际成员口径计算；返工后最终合格率另有事实。未知和失效依据保持未知，推进仍由阶段决定办理。

## 事实与人员边界

- 项目、品类、成员和 Run 范围由服务器绑定；payload 中的 project_id 不是授权事实。
- T0 工具声明不授予启用或资格；技能包变更后按原政策重新审阅。自动化运行不因此取得业务写权限。
- T1 只预填供实际本人确认。AI 不冒充受派人、承诺人、成果接收者或风险办理人；其他人尚未确认时如实说明等待本人。
- 工具返回的当前回执才是已保存依据。一个任务对不同接收者的承诺与履行分别保留，不按任务 completed 推定 fulfilled。
- 当前任务与承诺分别用 `work.task.read` 和 `work.commitment.read` 核对；`conversation.history` 仅供续接，`evidence.search` 仅找来源。页面未提供当前对象或工具返回版本已变化时，不猜版本或连续盲写。
- 外部等待的 source_claim 与实际送达事实分开；模型不会把聊天转述升格为实际送达、承诺或回复。
- 此包不授予具名基线批准、变更关闭、CAPA有效性、正式发布或真实外发。

## 可执行参数示例

下例 ID 仅为参数结构示意；调用前必须替换成当前 Run 可访问的真实项目与逐字原件引用。工具只收领域 payload，不手写 confirmation_token/approval_token 或权限字段。原件 position 必须为 `line:行号;quote_sha256:整行UTF-8的SHA-256`，不能省略哈希或用片段哈希。下例原件第1行为“请整理噪声复验原件并交付可核对报告。”，实际调用必须使用真实整行的哈希。

```json work.task.create
{"project_id":"11111111-1111-4111-8111-111111111111","title":"整理噪声复验原件","goal":"为接收者提供可核对的实际原件","outcomes":[{"key":"report","text":"实际噪声复验报告及定位","required":true}],"sources":[{"id":"22222222-2222-4222-8222-222222222222","revision":1,"kind":"artifact","position":"line:1;quote_sha256:0c602a12abe12fdfc2c1e4f2bd5a3bee85b78b02c6748d922d5a3cd04a471d17"}],"reason":"按已登记原件起草具体行动","plan_task":null,"g0_open_item":null}
```

<!-- legacy reply -->
输出使用原生 status/summary/result_json/questions。result_json 可包含 bound_objects、prepared、saved_receipts、unknowns 与 blocking；saved_receipts 只列实际工具回执。缺信息用 needs_input 且每轮最多三问，推荐答案不预选；已有回答不重复问。
<!-- native reply -->
结构化回答使用 pdos_agent_output。result 可包含 bound_objects、prepared、saved_receipts、unknowns 与 blocking；saved_receipts 只列实际工具回执。缺信息用 ask_clarifying_questions，每轮最多三问，推荐答案不预选；已有回答不重复问。
<!-- end reply -->
