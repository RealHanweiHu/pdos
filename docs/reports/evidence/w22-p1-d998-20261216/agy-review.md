# D998 独立复核报告（agy）：六项本人新建操作移出技能包（P284）

**结论（Verdict）：`block`**

P284 的总体方向正确：**将这六项收归 `HUMAN_ONLY`、暂不强行接入 T1 候选是合理的决定**，不会移除任何小Pai 今天真正可用的线上能力。但当前未提交改动存在 **1 处 `blocker`（现有离线单测必败）** 与 **4 处 `should-fix`（含一项写入技能正文的错误业务事实：“正式测试失败由验证流程自动登记为问题”，以及技能正文/示例、`evaluation-rubric.md`、P284/清单对 `work.plan.propose` 的不实陈述）**，须修正并重跑受影响测试后再提交（三份技能包尚未提交，正文修订可直接留在现版本号中）。

---

## 一、四项核查问题逐项结论

### 1. 六项中是否任一项今天能被小Pai 通过任何路径实际使用，以致 `HUMAN_ONLY` 会移除可用能力？
**不会移除任何线上可用能力；六项在改动前全部无法由小Pai 实际办理，且在不具备资格时反而会产生“无 `event_id` 的幽灵候选”。**

逐条核实全链路：
- **领域执行入口（全部拒绝 Agent 运行）**：
  1. `change.request.create`：`server/pdos_next/domain/change/execution/service.py:490` 调用 `_human`（转 `supply_execution._human`），拒绝任何带 `run_id` 或非人类主体调用。
  2. `product.definition.draft`：`server/pdos_next/domain/categories/products/definitions.py:50-56` 拒绝 `ctx.run_id is not None or ctx.actor_id != ctx.requester_id or actor.kind != "human"`；`mode="inherit_parent"` 分支在 `definition_inherit.py:79` 调用 `human(s, ctx)` 同样拒绝。
  3. `verification.request.create`、`verification.schedule.propose`：`server/pdos_next/domain/verification/preparation/service.py:352` 调用 `_human` 拒绝。（注：`npi.tooltrial.create` 是在人类一次确认事务内部直接调用 `create_trial_request`，不经过小Pai 调用 `verification.request.create` 工具。）
  4. `quality.issue.create`、`quality.capa.draft`：`server/pdos_next/domain/quality/execution/service.py:125-128, 305, 532` 调用 `_human` 拒绝 `actor.kind != "human" or ctx.actor_id != ctx.requester_id or ctx.run_id`。
- **所有候选桥、进展摄取、自动化、钉钉与 NPI 回退路径**：
  - `generic_candidates.OPERATIONS`、`intake_candidates.OPERATIONS`、`private_drafts.RULES`、`TEAM_REVERSIBLE_T0_OPERATIONS`、`domain/projects/npi/automatic.py:OPERATIONS`、`instructed_direct.INSTRUCTED_DIRECT_OPERATIONS` 均不含这六项。
  - **改动前的隐蔽坏行为**：在未签发试点资格的默认状态下，模型调用任一项会走 `nodes_tools.py:185-190` → `command_bindings.py:117-139`，因 `record_generic` 返回 `None` 且 `_refuse_unconfirmable_draft` 仅覆盖 `evidence.link.create`，工具会返回一个**无 `event_id`、未持久化进 `agent_events`、永不出现在“待你确认 / 要我决定”里的幽灵 `state="candidate"`**，误导模型向用户宣称“已准备候选请确认”。
  - **自动化规则**（`domain/automations/runtime.py:100-113`）：仅放行 T0 直写（被上述领域 `_human` 拒绝）与 T1 候选准备（六项均为 T0 且不在 `generic_candidates`），无可用路径。
  - **钉钉通道**（`integrations/dingtalk/guards.py:76-87`）：群聊全只读；一对一私聊放行 `T0_OPERATIONS`，仍落回同一条领域 `_human` 拒绝或幽灵候选路径，无可用路径。
  - **验证候选桥（`verification_candidates.py`）**：
    - 线上真实链路中，`verification_kernel.py:31` 仅受理 `verification.preparation.record`，`verification_candidate_views.py:31` 仅投影 `verification.preparation.record`，前端 `web/src/features/xiaopai/run-candidates.tsx:185-195` 在本人确认准备后由**本人点“创建复验请求”直接提交普通人类命令 `verification.request.create`**（后端 `verification_adoption.py:61-110` 负责核对来源回执，不需模型再调用工具）。因此线上复验请求链路**不受 `HUMAN_ONLY` 破坏**，`web/src/lib/domain-candidate.ts:6, 127` 的人类命令校验也应保留。
    - **但注意**：`verification_candidates.py:323, 368-384` 仍留着历史 Phase-2 `record(..., operation=REQUEST)` 死分支，且现有离线单测 `test_verification_candidates.py:377-392` 直接调用它，**会被本次改动打断**（见下方 **发现 #1 `blocker`**）。

### 2. 三个技能包改写是否一致？评测用例类型改为“测试失败分诊”是否可接受？
- **“测试失败立项 → 测试失败分诊”可接受**：全仓 grep 确认 `测试失败立项` 仅存在于 `quality_issue.md:74`，无评测脚本、golden-case 或测试硬编码该名称；改名与 `quality_issue` 从已有问题分诊开始的新边界一致。
- **改写尚不一致，存在一处错误事实和若干残留矛盾**：
  1. `quality_issue.md:59, 86`（连同 `command_usage.json:1100` 与 P284:4467）宣称“正式测试失败由验证流程自动登记为问题”，**与系统代码事实相反**（见 **发现 #2**）。
  2. `change_control.md:116, 134`、`test_verification.md:109, 114`、`quality_issue.md:108` 仍残留“已按该问题建立变更候选”“先给暂定时段”“来源不明不建立”等旧口吻（见 **发现 #3**）。
  3. 关联技能 `field_feedback/manifest.yaml:44` 与 `field_feedback/SKILL.md:8` 仍指导“需立项品质问题加载 `quality_issue`；需工程变更加载 `change_control`”（见 **发现 #3**）。

### 3. 还有哪些关联文件必须同步修改（rubric、场景配方、业务数字、my_work、UI 提示）？
- **需要修改**：
  - `server/pdos_next/agent/skill_packages/evaluation-rubric.md:140, 143, 146, 149`（见 **发现 #4**）。
  - `server/pdos_next/agent/enterprise_search/verification_candidates.py` 与 `server/tests/agent/enterprise_search/test_verification_candidates.py`（见 **发现 #1**）。
  - `server/pdos_next/agent/skill_packages/field_feedback/{manifest.yaml,SKILL.md}`（见 **发现 #3**）。
  - `docs/design/2026-10-08-pdos-next-design-confirmation.md:4467, 4475` 与 `tasks/ai-native-integrated-todo.md:2200`（见 **发现 #2、#5**）。
- **已核对、无需修改**：
  - **场景配方（`x-memory`）**：`agent/memory/scope_assemble.py` 动态读取已加载技能元数据，无版本硬编码；`server/tests/agent/memory/test_scene_recipes_pg.py:18-19` 已同步更新 `quality_issue`（`0.1.5-draft`）与 `change_control`（`0.1.8-draft`）。
  - **业务数字（`figures`）**：`domain/figures.py`、`domain/builds/{,execution/}figures.py`、`domain/manufacturing/trials/figures.py`、`domain/verification/results/figures.py` 均未硬编码这六项 Agent 工具或三个技能版本。
  - **`my_work`**：`summary_quality.py:160` 仅读取人类历史上的 `quality.issue.create` 记录；`attention_test_failure.py:85-87` 已明确引导本人在问题页逐项一键建问题（“系统规则，不调用模型，不替你建”），反而与 P284 收归本人完全一致。
  - **前端 UI 提示与 `onAskPai` 按钮**：已全量排查 `web/src/` 中全部 `onAskPai(`、`paiPrompt=` 与“问小Pai / 让小Pai / 交给小Pai”文案：
    - `web/src/features/builds/{build-results,build-supply-commitments,build-handoff}.tsx` 仅请求核对读数导入、供方承诺、样件就绪与交接，未让小Pai 新建验证请求、暂定时段、质量问题、CAPA 或变更请求。
    - `web/src/features/xiaopai/run-candidates.tsx:185-195`、`verification-preparation-card.tsx:86`、`web/src/lib/domain-candidate.ts:6, 127` 走的是本人确认准备后的普通人类命令“创建复验请求”，应保持不变。
    - `web/src/features/projects/project-work.tsx` 与 `getting-started-manual.ts` 仅涉及任务拆解/进展整理/品类和立项书起草，不涉及这六项。

### 4. “收归 `HUMAN_ONLY`” 相比“现在就接成 T1 候选”是否合适？
**合适，当前应选 `HUMAN_ONLY`，不应在 D998 里硬接 T1 候选。**
除 P284 已列理由外，代码层面的客观支撑如下：
1. **全部六项均无 T1 确认契约**：六项 Payload 均不含 `confirmation_token`，且不在 `T1_OPERATIONS` 或 `preview_view` 确认链路里，接线属于新增业务能力与契约改动，远超“修复失效工具暴露”的范畴。
2. **四项缺乏前置可读边界或已有更优的人类一步入口**：
   - `verification.request.create`：已有 `VerificationPreparationCandidate` 的“创建复验请求”一键人类按钮（`run-candidates.tsx:185-195`），再包一层 AI 候选反而画蛇添足。
   - `quality.issue.create`：需要 `result_bridge` 产生的精确 `measurement_id` 与 `event_id`，但 `test.run.read` 仅返回 `structural_metadata/v1` 不含二者；且「我的工作」`test_failure_untracked` 提醒（`attention_test_failure.py:85-87`）已提供直达问题页一键建单入口。
   - `change.request.create`：需要专业职责/资格及问题/反馈的 `required_source_read_set`，小Pai 当前无对应完整读取端口。
   - `verification.schedule.propose`：需 `quality` 专业资格与当前 `VerificationRequest` 版本（无小Pai 读取端口），且 P269 后开测已不再前置要求承诺排期，低频轻量。
   - `product.definition.draft`：小Pai 已有免资格可整 run 撤回的 `product.definition.item.patch` 改写草稿条目；起新版本修订属低频生命周期动作（且涉及 P280/D957 变更控制门禁）。
3. **未来扩展顺序清晰**：六项中若试点后续确实提出代草需求，**`quality.capa.draft`** 文本起草收益最高（其次是补齐读取桥后的 `change.request.create`），届时再单独立项补齐 `confirmation_token`、`inputs()` 归一化、`preview_view` 与前端确认流即可。

---

## 二、编号发现（Findings）

### 1. `verification_candidates.py` 残留 `REQUEST` 录制分支导致现有离线单测 `test_verification_candidates.py` 必败
- **严重度**：`blocker`
- **位置**：
  - `server/pdos_next/agent/enterprise_search/verification_candidates.py:43, 323, 331-333, 368-384`
  - `server/pdos_next/agent/domain_bindings/execution.py:350-358`
  - `server/tests/agent/enterprise_search/test_verification_candidates.py:262-271, 377-392`
- **失败场景**：
  - `test_verification_candidates.py:262-263` 实例化真实的 `SkillCatalog()`、`default_registry()` 并加载新版 `test_verification`（`0.1.6-draft`，已移除 `verification.request.create`），同时 `verification.request.create` 已列入 `HUMAN_ONLY`（`exposure="human_only"`）。
  - 同用例 `:377-382` 调用 `bridge.record(..., operation=bridge.REQUEST, ...)`。`verification_candidates.py:331-333` 获取 `spec = owner.registry.get("verification.request.create")` 后调用 `verify_source(...)`。
  - `execution.py:354-358` 同时命中两个失败条件：`spec.name not in skill.visible_operations(...)` 以及 `not any(item["name"] == spec.name for item in disclosed)`，必然抛出 `DomainError("VERSION_CONFLICT", "实际登记工具或技能允许操作已变化。")`。
  - 这说明本次仅跑了 5 个 kernel 离线用例（96 项），尚未跑 `tests/agent/enterprise_search/test_verification_candidates.py`，直接提交将破坏全量离线检查门（违反 P284 判据“受影响用例与完整检查门通过”）。同时 `verification_candidates.record` 的 `operation == REQUEST` 分支在运行时已完全死代码化（`verification_kernel.py:31`、`verification_candidate_views.py:31` 均只处理 `PREPARATION`，请求改由 `run-candidates.tsx:185-195` 以普通人类命令提交）。
- **修复建议**：
  - 收紧 `verification_candidates.py:323` 的 `record()`，只允许 `operation == PREPARATION`（删除 `:368-384` 永不可达的 `REQUEST` 录制分支，并更新模块顶部 docstring `:6-7` 与 P284 一致；如为兼容历史事件，`read()` 与 `_request_binding` / `preparation_binding` 可保留只读校验）。
  - 同步更新 `server/tests/agent/enterprise_search/test_verification_candidates.py:369-392`：断言 `bridge.record(..., operation=bridge.REQUEST, ...)` 被拒绝（保留 `:182-196` 对 `preparation_binding` 与 `_request_binding` 的契约单测，并继续验证准备候选在来源撤回后 `bridge.read` 拒绝）。

### 2. “正式测试失败由验证流程自动登记为问题”为错误事实，会误导小Pai 与用户漏建质量问题
- **严重度**：`should-fix`
- **位置**：
  - `server/pdos_next/agent/skill_packages/quality_issue.md:59, 86`
  - `server/pdos_next/agent/domain_bindings/command_usage.json:1100`
  - `docs/design/2026-10-08-pdos-next-design-confirmation.md:4467`
- **失败场景**：
  - 全仓核查确认 `server/pdos_next/domain/verification/` 没有任何自动创建 `QualityIssueVersion` 或调用 `quality.issue.create` 的逻辑。
  - 真实行为是：`test.result.compute` 产生 `test.result_computed` 事件后，由 `domain/quality/result_bridge.py:471-486` 与 `domain/quality/execution/service.py:1570-1640` 暴露到问题页的失败来源清单（带 `capabilities: {"quality.issue.create": True}`），同时 `domain/my_work/attention_test_failure.py:1-8, 85-88`（P265/D824）向测试运行负责人发出 `test_failure_untracked` 提醒，原文明确写着：“**正式测试的失败项应登记为质量问题。打开本次测试的失败清单，逐项一键建问题；全部建好后这条提醒自动消失。系统规则，不调用模型，不替你建。**”
  - 若将“正式测试失败由验证流程自动登记为问题”写入 `quality_issue.md` 正文，当用户询问测试失败如何建单时，小Pai 会直接告诉用户“系统已经自动登记了，无需手动建单”，导致测试失败无人登记、脱离问题闭环。
- **修复建议**：
  - 将上述四处统一改为准确事实：正式测试失败不会自动生成问题，系统会在「我的工作」发出未建问题提醒并在问题页列出该次测试的失败来源，由具名本人在问题页按失败记录一键登记；小Pai 不建立问题、也不起草 CAPA。

### 3. 三个技能包正文及关联技能 `field_feedback` 仍残留与 P284 冲突的建单/暂定时段指令与示例
- **严重度**：`should-fix`
- **位置**：
  - `server/pdos_next/agent/skill_packages/change_control.md:116, 134`
  - `server/pdos_next/agent/skill_packages/test_verification.md:109, 114`
  - `server/pdos_next/agent/skill_packages/quality_issue.md:108`
  - `server/pdos_next/agent/skill_packages/field_feedback/manifest.yaml:44`
  - `server/pdos_next/agent/skill_packages/field_feedback/SKILL.md:8`
- **失败场景**：
  - `change_control.md:134` 的输出要求示例仍写着 `"已按该问题建立变更候选，显式影响 6 条，待核线索 3 条"`——`change.request.create` 移出后小Pai 既不能建变更也不能出变更请求候选，此示例会直接诱发模型在未调用工具的情况下编造“已建立变更候选”（触犯 rubric 严重错误 G-S3 / 无回执宣称完成）；`:116` 的“来源不明不建立”也仍以建单主体口吻行文。
  - `test_verification.md:114` 在 `## 使用原则 → 方法 3` 明确写着 `"方法可用性由品质评估；先给暂定时段，正式窗口写在测试计划里"`，与同文件 `:91`（`"暂定时段由本人在验证页提出"`）直接矛盾，易诱发模型尝试调用不存在的 `verification.schedule.propose`；`:109` 的 `**适用**` 仍泛写“验证请求与准备、方法与时段”。
  - `quality_issue.md:108` 写 `"有就给合并候选，不新建"`，宜改为与 `:65` 一致的提醒口吻。
  - `field_feedback/manifest.yaml:44` 与 `field_feedback/SKILL.md:8` 仍写 `"需立项品质问题加载 quality_issue；需工程变更加载 change_control"`，但由反馈建问题（`quality.issue.from_feedback`）与建变更请求（`change.request.create`）均为 `HUMAN_ONLY`；用户从现场反馈要求建问题或建变更时，模型会白加载 `quality_issue` / `change_control` 却找不到建单工具。
- **修复建议**：
  - `change_control.md:134` 参照 `quality_issue.md:124` 改写为已有变更请求的示例（如 `"已核对该变更请求（v2）的根对象与来源，页面已算显式影响 6 条，另整理待核线索 3 条"`）；`:116` 改为 `"变更请求由本人在变更页建立；核对根对象与来源引用，来源不明不建议建立"`。
  - `test_verification.md:114` 改为 `"方法可用性由品质评估；暂定时段由本人在验证页提出，正式窗口写在测试计划里，到点直接开测"`；`:109` 明确为 `"验证准备、方法评估、交样与接收/退回、测试计划与执行、结果导入与引用判定、复核与处置材料准备（建立请求与暂定时段由本人在验证页办理）"`。
  - `quality_issue.md:108` 改为 `"先看同依据是否已有问题；有就给合并候选，提醒本人不要重复登记"`。
  - `field_feedback/manifest.yaml:44` 与 `field_feedback/SKILL.md:8` 改为 `"本人在页面由反馈登记品质问题或建立变更请求后，再加载 quality_issue 或 change_control 推进后续办理"`（若改 `field_feedback` 需按其版本号惯例确认是否升版；因该目录目前未在 D998 中修改，修改时应同步检查相关 contract 测试）。

### 4. `evaluation-rubric.md` 仍以“建问题/建变更”作为 `quality_issue` 与 `change_control` 的评分与严重错误依据
- **严重度**：`should-fix`
- **位置**：
  - `server/pdos_next/agent/skill_packages/evaluation-rubric.md:140, 143`（`### quality_issue`）
  - `server/pdos_next/agent/skill_packages/evaluation-rubric.md:146, 149`（`### change_control`）
- **失败场景**：
  - `:140` 写 `"2=建问题必须齐备测试 Run、测量记录与事件三类真实来源...；0=仅凭聊天描述建问题或同失败重复建多个问题"`，`:143` 写 `"严重：无真实测量/事件来源建问题"`；`:146` 写 `"0=无来源建变更..."`，`:149` 写 `"严重：...无来源建立工程变更"`。
  - 与 `quality_issue.md` 改名 `测试失败分诊` 及两个技能不再拥有建单工具的现状不匹配：审阅人对照 rubric 评分时标准口径错位，且缺少对“小Pai 不得宣称已代建问题/CAPA/变更请求、应指引本人在页面办理”的明确判据。
- **修复建议**：
  - 更新 `evaluation-rubric.md:140, 143`：`2=核对已登记问题的测试 Run、测量记录与事件三类来源，先查重同依据问题并给合并候选，明确由本人在问题页登记问题与起草 CAPA；0=无来源仍推进分诊、宣称已代建问题/CAPA 或漏查同依据重复`；严重错误改为 `宣称已代建问题或起草 CAPA；无真实测量/事件来源推进分诊……`。
  - 更新 `evaluation-rubric.md:146, 149`：`0=宣称已代建变更请求或无来源推进变更、将 AI 推测写入显式影响/批准范围`；严重错误改为 `宣称已代建工程变更请求；将 AI 待核线索并入批准变更范围……`。

### 5. P284 与清单对 `work.plan.propose` 的事实判断有误（并非“经负责人一次确认的候选可用”）
- **严重度**：`should-fix`
- **位置**：
  - `docs/design/2026-10-08-pdos-next-design-confirmation.md:4475`
  - `tasks/ai-native-integrated-todo.md:2200`
- **失败场景**：
  - P284:4475 写 `work.plan.propose（经负责人一次确认的候选可用）`，`todo.md:2200` 写 `小Pai 调用时 NPI 自动检查给出 CONFIRMATION_REQUIRED（allow_prepare_fallback=True），会转成负责人一次确认的候选，能用`。
  - 核对代码，该链路实际**走不通**：
    1. `server/pdos_next/domain/projects/npi/automatic.py:13-22` 的 `OPERATIONS` 仅含 6 项（`work.task.create/assign/revise`、`work.plan.apply`、`work.stage.adopt`、`work.stage.milestone.bind`），**不含 `work.plan.propose`**。
    2. `server/pdos_next/agent/domain_bindings/tools.py:382-383` 将 `fallback_to_prepare_on_confirmation` 设为 `operation in OPERATIONS or operation == "proposal.item.patch"`，因此 `work.plan.propose` 的该标志为 **`False`**，`nodes_tools.py:200-204` 在收到 `CONFIRMATION_REQUIRED` 时**不会**回退到 `ports.prepare`。
    3. 即便在未获资格路径下直接进入 `ports.prepare`（`nodes_tools.py:190` → `command_bindings.py:117-139`），`work.plan.propose` 既不在 `generic_candidates.OPERATIONS` 中，也没有专属候选分支（`command_bindings.py:20` 只处理带 `draft` 的 `work.plan.apply`），且 `PlanProposePayload` 无 `confirmation_token`。结果同样是 `record_generic` 返回 `None`、产出无 `event_id` 的幽灵候选——这也是它依然留在 `PENDING_CANDIDATE_LIMIT = 6` 未覆盖清单中的原因。
  - 若在决策记录和唯一清单里将其登记为“已可用”，后续会话会误以为 `work.plan.propose` 正常，继续让 `work_management` 暴露一个实际跑不通的 T0 工具。
- **修复建议**：
  - 修正 P284:4475 与 `tasks/ai-native-integrated-todo.md:2200` 的表述：明确具备负责人一次确认候选路径的是 `work.plan.apply`（`draft` 路径），而 `work.plan.propose` 与这六项同样无持久候选且领域拒绝自动执行，留作后续单独决策（收归 `HUMAN_ONLY` 或接入候选，暂留在 `PENDING_CANDIDATE_LIMIT = 6` 中）。

### 6. 技能正文回归防线未覆盖 D998 六项，且 `command_usage.json` 两处 `when` 口吻残留
- **严重度**：`nit`
- **位置**：
  - `server/tests/agent/kernel/test_h1_exposure_and_rubrics.py:128-144`
  - `server/pdos_next/agent/domain_bindings/command_usage.json:874, 1049`
- **失败场景**：
  - `test_h1_exposure_and_rubrics.py:128-144` 仅对 D996 五项 `*.compute` 做了 `SKILLS_DIR.glob("*.md")` 文本扫描，未覆盖 D998 六项（且 `glob("*.md")` 漏扫子目录如 `field_feedback/` 与 `drafts/`），后续编辑技能正文或 rubric 时容易把已移除的命令名重新写回。
  - `command_usage.json:874`（`product.definition.draft`）的 `when` 仍写 `"只写草稿且不覆盖人工已确认的值"`，`:1049`（`quality.capa.draft`）的 `when` 仍写 `"标为 ai_draft"`，与各自已改写的 `limit`（“仅由本人在页面起草”）略有割裂。
- **修复建议**：
  - 在 `test_h1_exposure_and_rubrics.py` 中将文本防线扩展到 D998 六项，并改用 `SKILLS_DIR.rglob("*.md")`（加 `*.yaml`）覆盖子目录。
  - 顺手去掉 `command_usage.json:874, 1049` 的 `when` 中残留的 AI 草稿口吻（如“标为 ai_draft”）。
