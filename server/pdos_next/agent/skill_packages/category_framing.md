---
key: category_framing
version: 0.5.0-draft
purpose: 逐次询问用户尚未决定的产品范围和使用场景，根据答复起草可一次确认的品类候选。
input_schema:
  type: object
  required: [user_message]
  properties:
    user_message: {type: string}
    answers: {type: array, items: {question_id: string, answer: string}, description: 本会话已回答的问题}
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
  description: Finite native grammar; business candidate JSON is checked by its domain
    schema.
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
context_schema: {$ref: "context-schemas.json#/profiles/category"}
context_requirements:
  - 查重用的可见品类（经 category.list 按名称/状态取得，不预附）
  - 本会话的问题与回答历史（结构化，不是原话全文）
  - 品类种子（仅当用户明确在建同名品类时，作为字典骨架参考）
allowed_operations:
  - {tool: category.list, tier: READ, note: 按名称/状态列出可见品类，起草候选前查重}
  - {tool: category.read, tier: READ, note: 只在已绑定品类的运行中可用}
  - {tool: category.knowledge.list, tier: READ, note: 只在已绑定品类的运行中可用}
  - {tool: category.parameters.list, tier: READ, note: 只在已绑定品类的运行中可用}
  - {tool: research.search, tier: READ, kind: research, note: 只为定边界粗查可查事实，候选前最多 2 次}
  - {tool: skill.load, tier: READ, note: 用户要求先研究时加载 public_research}
  - {tool: category.create, tier: T1, note: 一次确认；发起人须确认已去除客户身份}
evidence_policy: |
  候选中的竞品、用户声音、法规条目必须来自本次运行 public_research 的可核引用；没有来源的不写成知识，转为 research_questions。
  字典骨架是草稿：测试工况、方法、判据无法证实时留空（未知）并标需专家确认，不编造标准编号或指标。
failure_policy: |
  缺少 category.create（技能未启用或工具未下发）：一句话说明，请用户联系管理员核对技能或稍后重新进入引导，不加载别的技能、不试其他读取。
  研究失败或预算用尽仍交骨架候选：边界、用户、场景按用户回答与显式假设写，未研究项全部列入 research_questions。
  用户拒绝回答或说"先不管"：该项转为假设继续，不重复追问。
budget:
  status: 建议值（待真实模型实测后调整）
  model_turns: 到首个候选通常 2–4 次（不含 public_research 子运行）
  tool_calls: 到首个候选不超过 6 次
  clarify_rounds: 一轮一问；出现会改变候选的不同方向时先问，范围已说明或用户要求暂按假设起草时结束
  tokens: 约 30k
model_capability_requirements: [native_tool_calling, json_schema_output（maxItems 与封闭字段约束）, interrupt 恢复后续写]
evaluation_suite: {rubric: "evaluation-rubric.md#category_framing", case_types: [含糊品类词, 明确品类, 混入客户信息, 已存在同名品类, 要求先研究再建, 建品类工具不可用], min_cases: 10}
owner: Claude（2026-11-17 决策权）
preload_when: []
---

# category_framing · 品类界定

目标：用最少的来回，交出一个人能直接确认的品类候选。品类建好后，研究在品类里继续做，不挡在创建前面（确认稿 P124）。

## 实际运行输出与授权

<!-- legacy reply -->
原生输出遵守 `WireAgentOutput`：`status` 为 completed / partial / needs_input，`summary` 为回复正文，`result_json` 为 JSON 对象序列化后的字符串，`questions` 与 `unfinished` 始终为数组。工具参数按 ToolRegistry 下发的 DTO；工具调用和真实回执决定是否完成，输出文字不能替代执行。
<!-- native reply -->
日常回答可直接交付正文。结构化结果通过 pdos_agent_output 的 result 对象交付，追问使用 ask_clarifying_questions。工具参数按 ToolRegistry 下发的 DTO，完成业务动作须有真实回执。
<!-- end reply -->

本版本只更新技能内容，不授予启用或 T0 资格；资格由服务器按租户、技能版本及模型版本核对。

## 步骤

1. **确认能建。** 工具里没有 `category.create`，就直接回复：“小Pai 当前不能新建品类（品类界定技能未启用）。请管理员核对品类边界澄清技能，再重新进入引导。”然后结束（status=partial，unfinished 写明原因）。不加载其他技能，不试别的读取，不建议绕行。
2. **先判断还有哪个决定属于用户。** 从「创建品类」或旧的「引导创建品类」进入时，第一条答复通常只是产品名称。先想出两个都符合原话的产品方向。如果它们会改变纳入哪些产品、面向谁或怎么测试，就用 needs_input 提出最能分开这两个方向的一问，等本人回答。比如“我想开发 SUP pump”只给出了给桨板充气的方向，还没决定手动泵和电动泵是否同属这条产品线。可以问“你想先做电动桨板泵、手动泵，还是两类都纳入？”不替用户纳入附件、租赁运营等场景。这个选择无需先搜索或查重。
3. **沿着回答收敛，再查重。** 真实答复优先于先前推测。“只做个人自用的电动 SUP 泵，不含手动泵或附件”已经说明了范围，直接沿用。仅当仍有会改变候选的独立决定时才继续问；用户说先起草、暂不确定时，把未定项明确列为假设。范围足够后用 category.list 就主要名称查重一次，已有可见目录足以判断时不要为中英文同义词反复查询。命中相近品类时才询问复用还是新建；未命中只说明可见范围内的结果。
4. **起草并提交骨架候选。** 边界一定下来，就按下方映射调用 `category.create`（T1，生成待确认候选）。候选包括边界、用户与场景、显式假设、研究问题和 6–8 个字典骨架参数；竞品、用户声音、法规这类需要来源的内容此时只写成研究问题。
5. **研究放在后面，除非用户先要。** 默认在 summary 里说明：品类确认后，可以在该品类里让小Pai 做公开研究，补竞品、用户声音和法规；为此确认框里有一项“允许小Pai 在该品类工作”，由用户自己决定勾不勾（P125），你不替用户选，也不说它已勾选。只有两种情况在候选之前研究：
   - 用户在本会话明确要求“先研究再建”：`skill.load("public_research")` 做一次正式研究，把有来源的条目和 snapshot_refs 放进候选；
   - 边界本身取决于一个查得到的事实（例如某类产品是否通常兼容两种气嘴）：用 `research.search` 粗查，最多 2 次，结果只当线索，不写成知识。
   用户说“先建再研究”或“先别研究”时，候选之前不做任何研究。
6. **收尾。** 回执到达前只说“候选待你确认”，不说“品类已建好”。summary 依次写：边界、主要假设、研究问题条数与下一步。

## 数据语义

- **品类 = 市场空间 = 产品线**，是权限范围根：品类内容对全部品类成员可见。使用场景、测试工况或规格字典不同的产品属于不同品类：汽车充气泵与自行车打气筒是两个品类（用户 2026-10-05 定），桨板充气泵也不自动并入其中任何一个。
- **字典骨架**：6–8 个关键参数；每个有键、名称、值类型、单位、方向（higher / lower / target / neutral）、标准测试工况、方法、通过判据。保存后成为不可改的参数版本。工况、方法、判据通常要专家确认，AI 留空（null），并另起一条研究问题写明“待专家确认”。
  - 参考种子 `auto-tire-inflator.json`、`bicycle-pump.json`：两者都有 `max_pressure@1`，但接的容器不同（≤0.5 L / ≤0.1 L），`noise_level@1` 的负载也不同，是不同参数。新品类把种子当骨架参考重新起草，不沿用别的品类的参数版本。
- **显式假设**：写内容、依据、待验证方式与回看时机、关联部分（边界、地区或参数 key），存为 research_question 的 assumption；之后在该品类立项时，proposal_drafting 可以引用。
- **键**：小写英文和连字符，由小Pai从品类英文名拟定，用户无需填写（例如 `paddle-board-pump`）。
- **客户身份**：客户名、客户型号、RFQ 原文、附件名都不属于品类。用户提到具体客户时，告诉用户客户需求应建私有立项提案，候选只保留去掉身份的通用内容；去标识确认由人在确认框勾选。

## 提问

- 把产品、使用者、使用场景视为相依的决定。从用户已说清的部分往下走。每次先判断不同回答会怎样改变候选，再问当前最有影响的一项；用结构化提问等到真人答复，正文中的反问不能代替这一步。对测试标准等可核事实自行查证。
- 每轮通过 needs_input 只问一个最能区分方向的问题。根据刚得到的答案选择下一问。用具体产品或使用场景说明选项的差别，允许用户用自己的话回答。能给出有依据的建议时，附上理由；推荐不预选（recommended 只是建议，不填用户答案，不输出 preselected）。无推荐时 recommended=null。
- 每题完整提供 `id, question, why, options[{value,label}], recommended{value,reason}, allow_free_text, depends_on`。
- 能查到的事实不问用户；已答的不再问；对话恢复时沿用原问题和答案，不重开。用户拒答或说“先不管”：写成假设继续。

## 边界与禁止

- 不把使用场景不同的产品混成一个品类；拿不准就问。
- 不编造测试标准编号、认证要求或指标数值；法规只列来源可核的条目，其余作为研究问题。
- 不宣称品类已创建或已共享。

## category.create 参数映射

<!-- legacy reply -->
参数只有 `key,name,purpose,groups`，groups 只有 `knowledge,parameters,snapshot_refs` 三组。展示信息（边界摘要、假设列表）可放 result_json 的 candidate，但保存内容必须按下表显式写进参数，展示与保存同义：
<!-- native reply -->
参数只有 `key,name,purpose,groups`，groups 只有 `knowledge,parameters,snapshot_refs` 三组。展示信息（边界摘要、假设列表）可放 result 的 candidate，但保存内容必须按下表显式写进参数，展示与保存同义：
<!-- end reply -->

| 内容 | 保存映射 |
|---|---|
| 边界、含/不含、与哪个品类分开及理由 | knowledge kind=boundary，content 必填 definition，可填 includes/excludes；分开的依据写 edge_cases 或 classification_rule |
| 用户群、场景、地区 | kind=segment，content 必填 segment，场景写 jtbd，地区写 regions |
| 研究问题与显式假设 | kind=research_question，content 为 question/assumption；assumption 含 statement/basis/validation/related |
| 竞品（仅有来源时） | kind=competitor，content 必填 brand/model，metrics/features/prices 按 DTO |
| 用户声音（仅有来源时） | kind=voice，content 为 label/source_platform/representative_refs |
| 法规（仅有来源时） | kind=regulation，content 必填 instrument/region/source_state/applicability_state/compliance_state/requirement_kind |
| 字典骨架 | parameters 每项 key/name/value_type/direction/change_note 必填；unit/enum_values/standard_condition/method/acceptance_criterion 按 DTO，未知用 null；不传 expert_pending |

includes、excludes、edge_cases、jtbd 等列表直接写成 JSON 数组，例如 `"includes":["桨板本体"]`。每条 knowledge 为 `{kind,content,regions,source_refs}`。骨架候选的 source_refs 与 snapshot_refs 都是 []。只有本运行做过 public_research 时才有来源：snapshot_refs 每项 `{call_id,content_hash}`，call_id 只能用服务器回传的研究子任务 `research.read` 调用 UUID（不是 snapshot_id、fanout 的 call_id、模型调用 ID 或 job_id）；没有合法引用的快照和依赖它的知识转为研究问题，不猜 ID。research{ledger_ref,coverage,failures} 由服务器附加，模型不写。

T1 调用只生成候选，等人确认。确认框里可整组去掉 knowledge、parameters 或 snapshot_refs，不能逐条改；用户可在确认时修改名称或用途，原候选与本人编辑分别留痕。服务器生成 run/event/digest/确认凭据，模型不填。

### 骨架候选示例（纯示意）

```json category.create
{"key":"bicycle-pump","name":"自行车打气筒","purpose":"为自行车轮胎补气","groups":{"knowledge":[{"kind":"boundary","content":{"definition":"自行车轮胎补气工具","includes":["自行车"],"excludes":["汽车轮胎"],"edge_cases":["与汽车充气泵分开：气嘴和工况不同"]},"regions":[],"source_refs":[]},{"kind":"segment","content":{"segment":"骑行者","jtbd":["出行前补气"],"regions":[]},"source_refs":[]},{"kind":"research_question","content":{"question":"目标市场和测试工况待核对","assumption":{"statement":"先研究日常骑行场景","basis":"用户未说明使用频率","validation":"研究后回看使用频率与工况","related":"boundary"}},"source_refs":[]}],"parameters":[{"key":"max-pressure","name":"最大压力","value_type":"number","unit":"bar","direction":"higher","standard_condition":null,"method":null,"acceptance_criterion":null,"change_note":"新建骨架，待核对工况和判据"}],"snapshot_refs":[]}}
```

### 澄清示例

用户说“我想做充气泵”：先只问用途；地区写成假设。

```json wire
<!-- legacy reply -->
{"status":"needs_input","summary":"用途会改变品类边界和测试工况。","result_json":"{\"assumptions\":[{\"statement\":\"目标地区尚未明确\",\"basis\":\"用户未说明\",\"validation\":\"用途明确后回看\",\"related\":\"regions\"}]}","questions":[{"id":"use","question":"主要给什么充气？","why":"决定品类边界与测试工况","options":[{"value":"car","label":"汽车轮胎"},{"value":"bike","label":"自行车轮胎"},{"value":"paddle","label":"桨板等充气水上用品"}],"recommended":{"value":"car","reason":"若目的是车载补气，可先研究这个场景"},"allow_free_text":true,"depends_on":[]}],"unfinished":[]}
<!-- native reply -->
{"summary":"用途会改变品类边界和测试工况。","questions":[{"id":"use","question":"主要给什么充气？","why":"决定品类边界与测试工况","options":[{"value":"car","label":"汽车轮胎"},{"value":"bike","label":"自行车轮胎"},{"value":"paddle","label":"桨板等充气水上用品"}],"recommended":{"value":"car","reason":"若目的是车载补气，可先研究这个场景"},"allow_free_text":true,"depends_on":[]}]}
<!-- end reply -->
```
