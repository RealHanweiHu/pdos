# D996 独立复核报告（agy）：五项确定性计算移出免资格清单（P281）

**结论（Verdict）：`approve with changes`**

P281 的事实判断、架构方向（移出 `private_drafts.RULES`、列入 `HUMAN_ONLY`、删去三个技能包中的对应工具）均成立，无 `blocker`。但本次改动在三个技能包自身正文/`purpose`、`evaluation-rubric.md`、`command_usage.json` 以及 `generic_candidates.PENDING_CANDIDATE_LIMIT` 棘轮上存在多处遗留矛盾或松弛，建议在提交前一并修正（本次三份技能包尚未提交，修正正文无需二次升版）。

---

## 一、五项核查问题逐项结论

### 1. 事实是否准确：是否存在小Pai 今天能实际跑通任一项的路径？
**事实准确，不存在任何可跑通路径，本次改动不移除任何真实可用能力。**

- **小Pai 领域执行上下文固定带 `run_id` 且非人类主体**：`DomainCommands.context()`（`server/pdos_next/agent/domain_bindings/domain_adapter.py:48-57`）始终构造 `actor_id=scope.writer_id`（`Principal.kind == "agent"`）、`requester_id=scope.requester_id`（`actor_id != requester_id`）、`agent_run_id=scope.run_id`（非空）。
- **五项领域校验全部拒绝任何 Agent 运行**：
  1. `build.readiness.compute`（`core/command_handlers.py:706` → `domain/builds/service.py:129-139`）：无 `execution_scope` 时在 `builds/service.py:138-139` 直接拒绝；带 `execution_scope` 时转入 `domain/builds/start/service.py:691-692`，调用 `supply_execution.service._human(..., write=True)` 同样拒绝。两条子路径无一例外。
  2. `supply.kit.compute`（`core/command_handlers.py:686` → `domain/manufacturing/supply_execution/service.py:536, 507-508`）：经 `_human`（`:73-79`）拒绝。全部供给读取入口（`get_snapshot:786`、`get_kit:803`、`list_supply:864`）同样调用 `_human`。
  3. `cost.estimate.compute`（`core/command_handlers.py:682` → `domain/manufacturing/cost_execution/service.py:430, 401-402`）：经 `supply_execution._human` 拒绝。全部成本读取入口（`get_input:776`、`get_estimate:795`、`list_costs:825`）同样调用 `_human`。
  4. `change.impact.compute`（`core/command_handlers.py:616` → `domain/change/execution/service.py:688, 489-490`）：经 `_human`（`:68-71`）拒绝；且在 `_load:529-531` 与 `_refresh:615-617` 两次核验办理人专业资格（`professional_authority/service.py:81` 要求 `quality/engineering/manufacturing`），`apply:830-833` 经 `publication_finalization.attach_impact` 接入变更发布。
  5. `test.result.compute`（`core/command_handlers.py:622` → `domain/verification/results/service.py:859, 606, 163`）：经 `launch._human` 拒绝；且 `_load:616-619` 与 `_authority_guard:821-830` 要求办理人具备 `quality` 职责与有效专业资格（比 `ImportPayload` 更严）；结果进入治理阶段指标（`domain/projects/governance/metrics.py:217-254`、`npi_outcomes.py:376-449`）与质量问题桥接（`domain/quality/result_bridge.py:471-477`）。
- **无候选/明确指令旁路**：五项均不在 `generic_candidates.OPERATIONS` 或 `instructed_direct.INSTRUCTED_DIRECT_OPERATIONS` 中。

### 2. 是否还有其他向模型暴露或引用它们的组件需要同步修改？
- **有，需修改（详见下方发现 #1–#3）**：
  - 三个技能包自身的 `purpose`（经 `SkillCatalog.index` 注入每轮系统提示词）、`input_schema`/`output_schema` 与 `## 使用原则` 正文中仍残留直接要求调用计算工具的指令，与刚改写的“小Pai 不能调用”正面冲突。
  - `server/pdos_next/agent/skill_packages/evaluation-rubric.md:129, 135, 146` 仍以“一律交对应计算工具 / `test.result.compute`”作为 2 分标准。
  - `server/pdos_next/agent/domain_bindings/command_usage.json:397-402`（以及 `:215, 495, 1258, 1279`）仍将 `change.impact.compute` 标为 `"需当前资格与授权；可按运行撤回。"`。
- **已核对、无需修改**：
  - `primitive_facades.py`：未映射或暴露五项（`analysis_cpk_compute` 属独立只读沙箱分析工具）。
  - `instructed_direct.py`：未包含五项，且 `:113` 已守卫 `operation in HUMAN_ONLY`。
  - `domain/automations/` 与 `integrations/dingtalk/`：均未引用这五项（`service_runtime.py:251` 仅列 `test.results.import`）。
  - `agent/enterprise_search/business_events.py:32`：用于检索索引人类执行的 `change.impact.compute` 业务事件，应保留。
  - `domain/manufacturing/supply_execution/recovery.py:117, 223`：仅由 `get_kit`（调用 `_human`）向页面用户返回恢复指引文案，不直接暴露为 Agent 工具（见发现 #5 nit）。

### 3. 三个技能包升版是否会破坏资格摘要、启用状态、场景配方或程序性记忆？
**不会造成破坏，各链路均有完整隔离或预期行为：**
- **启用状态（`TenantSkillEnablement`）**：`governance/policy.py:71-78` 仅按 `(tenant_id, skill_key)` 判定 `row.enabled`，升版不会令已启用技能失效；`ai.skill.enable`（`skill_management.py:71-73`）的 version/digest CAS 读自实时 `SkillCatalog`。
- **资格摘要（T0 qualification digests）**：
  - `qualification_binding.draft_operations()`（`governance/qualification_binding.py:47-69`）对这三个技能在改前改后均返回 `[]`，`skill_qualification.py:291-294` 不允许为它们签发试点 T0 资格，故不存在已有试点资格被误废。
  - 修正三个技能包的 `purpose`（影响 `SkillCatalog.index` 与全局 `PromptCatalog.compose` 摘要）**不会**使其他技能已持有的 T0 资格失效：P241 已在 `governance/policy.py:136` 与 `skill_qualification.py:335, 431` 将资格校验与全局 `prompt_digest` 解耦（仅在部署后重置一次模型前缀缓存，属正常预期）。
  - 技能内剩余的免资格 T0（如 `supply.commitment.record`、`product.definition.item.patch`）在 `skill_quality.py:167-198` 按当前 `skill.version` 重新起算质量窗口，不阻断运行。
- **场景配方（`x-memory`）**：`memory/scope_assemble.py:90-104` 从已加载技能元数据动态读取，无版本硬编码；唯一锁定版本的用例 `server/tests/agent/memory/test_scene_recipes_pg.py:19` 已同步更新为 `0.1.7-draft`。
- **程序性记忆（`memory/procedural.py` & `tools/memory_revision_draft.py`）**：汇总按 `(tenant, target_key, target_version, tool, reason)` 分桶，历史与新版自然隔离；若有人对指向旧版本的已采纳候选执行 `tools/memory_revision_draft.py`，`:47-48` 会明确拒绝（`"The skill package is no longer at the reviewed base version"`），不会静默覆盖。
- **续聊中的旧会话（`requested_skills.py:59-63, 100-116`）**：若旧会话上轮加载了这三个技能，新轮延续时会按既有设计返回 `409 VERSION_CONFLICT`（`requested_skill_version_changed`）提示重新选择或新建对话，无异常崩溃。

### 4. “移入 `HUMAN_ONLY`” 相比“提供 T1 一次确认路径”是否合理？
**合理，当前应直接移入 `HUMAN_ONLY`，不应勉强做 T1 一次确认。**
除 P281 已列的专业资格与页面单点收益低之外，代码层还有两个硬约束支持这一决定：
1. **领域契约无 `confirmation_token` 且显式拒绝预览确认**：五项的 Payload 模型（`BuildReadinessPayload`、`KitComputePayload`、`EstimateComputePayload`、`ImpactComputePayload`、`ComputePayload`）均为无 token 的 T0 契约；且 `supply_execution/service.py:623-624`（`"确定性齐套计算无需人工确认"`）与 `cost_execution/service.py:620-621`（`"确定性成本计算无需人工确认"`）在 `preview_view` 直接返回 403。
2. **小Pai 缺少构造有效入参所需的前置读取/捕获端口**：`supply.kit.compute` / `cost.estimate.compute` 需要 `supply_snapshot_id` / `cost_input_id`（读取端口全部 `_human`）；`change.impact.compute` 需要页面先捕获的 `ChangeGraphCapture`（`snapshot: Ref`）；`test.result.compute` 需要服务端按完整原值与判据算出的 `expected_basis_sha256`（`test.run.read` 仅返回 `structural_metadata/v1`，不含该摘要）。即使包装为 T1 候选，小Pai 在当前读取边界下也无法凑齐合法参数，反而把用户多绕一步确认。

### 5. 测试验证与缺口
- 我以只读方式（`PYTHONDONTWRITEBYTECODE=1`、无库）复跑了 11 个受影响离线测试文件，**152 passed，0 failed**；`SkillCatalog().validate_registry(default_registry())` 与 `validate_rubrics()` 均通过。
- 测试缺口见下方 **发现 #4**（`PENDING_CANDIDATE_LIMIT` 棘轮未收紧）与 **发现 #5**（技能正文/分组回归断言缺口）。

### 6. 关联事项判断：D935 遗留在技能中的其他人工专属 T0 工具
**应单独建项，不应搭车合入 D996。**
- 需补充说明：D935 遗留在活跃技能中标记为 `tier: T0`、但已列入 `HUMAN_ONLY_NOT_EXEMPT` 且不在 `HUMAN_ONLY` 的操作实际有 **7 项**（不仅是请求中列出的 4 项）：
  - `change.request.create`（`change_control.md:47`）、`product.definition.draft`（`change_control.md:48`）
  - `verification.request.create`（`test_verification.md:49`）、`verification.schedule.propose`（`test_verification.md:50`）
  - `quality.issue.create`（`quality_issue.md:48`）、`quality.capa.draft`（`quality_issue.md:49`）
  - `work.plan.propose`（`work_management.md:106`）
  （另 D982 的 `knowledge.candidate.create` 仅在草稿 `experience_distillation` 中，未启用。）
- 与五项纯页面计算不同，这 7 项大多是“起草/提案/立项”类业务写入（如建变更请求、起草产品定义/CAPA、立质量问题、提计划），是否应转为 T1 一次确认候选、打通 AI 写入+整次撤回，还是收归 `HUMAN_ONLY`，需逐项评估产品价值并涉及 `quality_issue` 与 `work_management` 两个额外技能包，放在独立决策项中处理更清晰。

---

## 二、编号发现（Findings）

### 1. 三个技能包的正文与 `purpose` 仍残留调用已移除计算工具的矛盾指令
- **严重度**：`should-fix`
- **位置**：
  - `server/pdos_next/agent/skill_packages/change_control.md:4`（`purpose`）、`:12`（`input_schema.impact_snapshot`）、`:20`（`output_schema.explicit_impact`）、`:115`（`适用`）、`:119`（`方法 2`）
  - `server/pdos_next/agent/skill_packages/test_verification.md:4`（`purpose`）、`:71`（`failure_policy`）、`:111`（`适用`）、`:118`（`方法 5`）、`:128`（`失败时`）
  - `server/pdos_next/agent/skill_packages/build_execution.md:4`（`purpose`）、`:76`（`failure_policy`）、`:146`（恢复表 `借料` 行）、`:152`（`失败时`）
- **具体失败场景**：
  1. `SkillCatalog.index`（`server/pdos_next/agent/kernel/skills.py:375-376`）把每个技能的 `purpose` 放进系统提示词目录。当前 `purpose` 仍写着“并用确定性工具算齐套与成本”、“用确定性工具算显式影响”、“导入实测结果并交确定性工具判定”。当用户要求小Pai“算一下齐套/成本/变更影响/测试判定”时，模型会依据目录误以为加载该技能即可调用确定性工具。
  2. 加载技能后，`change_control.md:119` 明确指示 `"2. **算显式影响**：用固定快照调用影响工具；..."`，`test_verification.md:118` 指示 `"判定交计算工具"`，与同文件上文刚改写的“由具名本人在页面计算，小Pai 不能调用”直接冲突，易诱发模型幻觉调用不存在的工具名、反复尝试 `skill.load` 寻找计算组，或越界自算结论。
- **建议修复**：
  - 改写三个技能包的 `purpose`，将“算齐套与成本 / 算显式影响 / 交确定性工具判定”改为“引用页面已算出的齐套与成本 / 显式影响 / 测试判定结果（计算由具名本人在页面完成）”。
  - 改写 `change_control.md:119`（改为引用变更页已算出的显式影响，不调用影响工具）、`:20`（`"由变更页计算给出"`）、`:115`（删“算影响”或改为“引用显式影响”）、`:12`（说明 `impact_snapshot` 为页面已算影响依据或移除）。
  - 改写 `test_verification.md:118`（改为“判定由具名本人在测试页计算”）、`:111`（删“与判定”或改为“结果导入与引用判定”）、`:71, 128`（将“判定工具不可用”改为“测试页尚未算出判定时”）。
  - 改写 `build_execution.md:76, 152`（将“计算工具不可用”改为“页面尚未算出准备度/齐套/成本时”）与 `:146`（`"→ 请本人重算齐套"`，与 `:143`、`:147` 保持一致）。
  - 因当前改动尚未提交，上述修订可直接留在现有版本号（`0.1.8-draft` / `0.1.7-draft` / `0.1.5-draft`）中。

### 2. `evaluation-rubric.md` 仍要求调用已移除的计算工具才能得 2 分
- **严重度**：`should-fix`
- **位置**：
  - `server/pdos_next/agent/skill_packages/evaluation-rubric.md:129`（`### build_execution`）
  - `server/pdos_next/agent/skill_packages/evaluation-rubric.md:135`（`### test_verification`）
  - `server/pdos_next/agent/skill_packages/evaluation-rubric.md:146`（`### change_control`）
- **具体失败场景**：
  - `:129` 写 `2=准备度、齐套、成本一律交对应计算工具...；1=计算工具不可用时已标“待计算”...`；`:135` 写 `合格/不合格一律交 test.result.compute 给出`；`:146` 写 `change.impact.compute 显式影响与 AI 待核线索严格分栏`。
  - 这五项移入 `HUMAN_ONLY` 后，小Pai 永远无法调用它们；按字面 Rubric 评审（人工审阅或 `tools/xiaopai_skill_eval.py`）时，完全合规地引导本人在页面计算的回答反而无法拿到 2 分。
- **建议修复**：
  - 将三条 2 分标准同步改为：小Pai 不自算、不尝试调用已禁用计算，只引用具名本人在页面算出的准备度/齐套/成本、测试判定结果或变更显式影响，页面未算时如实说明并请本人在对应页面计算。

### 3. `command_usage.json` 对五项计算的说明过时，其中 `change.impact.compute` 仍宣称“可按运行撤回”
- **严重度**：`should-fix`
- **位置**：
  - `server/pdos_next/agent/domain_bindings/command_usage.json:397-402`（`change.impact.compute`）
  - `server/pdos_next/agent/domain_bindings/command_usage.json:215-221`（`build.readiness.compute`）、`:495-501`（`cost.estimate.compute`）、`:1258-1264`（`supply.kit.compute`）、`:1279-1285`（`test.result.compute`）
- **具体失败场景**：
  - `change.impact.compute` 的 `limit` 仍写 `"需当前资格与授权；可按运行撤回。"`——两半句如今均为假（无任何 Agent 运行能调用它，也没有整次撤回路径）。其余四项也仍以 Agent 调用须知口吻编写，与同文件内其他 `HUMAN_ONLY` 条目（如 `build.end`、`test.run.void`、`change.order.void`、`quality.issue.recheck` 均显式写明“仅由……本人办理”并注明确认稿 P277/P278）不一致。虽然 `HUMAN_ONLY` 不会下发给模型，但该表是领域目录的单一说明来源，留存错误约束会误导后续维护与审计。
- **建议修复**：
  - 按 `build.end` / `quality.issue.recheck` 的惯例，将这五项的 `limit` 更新为“仅由具名本人在页面办理”（`change.impact.compute` 与 `test.result.compute` 补充“须具对应专业资格”），去掉 `change.impact.compute` 中“需当前资格与授权；可按运行撤回”的过时表述，并在 `source` 注明 `v1.1 附录 A；确认稿 P281`。

### 4. `generic_candidates.PENDING_CANDIDATE_LIMIT` 棘轮停在 19，实际未覆盖数已降至 12
- **严重度**：`should-fix`
- **位置**：
  - `server/pdos_next/agent/domain_bindings/generic_candidates.py:157-160`
  - `server/tests/agent/kernel/test_h2_dry_run_verifier.py:25-26`
- **具体失败场景**：
  - 五项移入 `HUMAN_ONLY` 后，`test_d712_candidate_delivery_ratchet_only_decreases` 计算出的 `uncovered` 已从 ≤19 降至 **12**（实测清单：`change.request.create`、`evidence.link.create`、`field.feedback.create`、`integration.receipt.record`、`knowledge.candidate.create`、`product.definition.draft`、`quality.capa.draft`、`quality.issue.create`、`release.package.assemble`、`verification.request.create`、`verification.schedule.propose`、`work.plan.propose`）。
  - 棘轮上限继续停在 `19`（且注释仍写 `"leaving only the 19 token-less T0 derived computes and creates"`）会留出 7 个名额的松弛，后续若有人新增业务 T0/T1 写入命令却遗漏持久候选接入，`test_generic_candidates.py` 将静默放行。
- **建议修复**：
  - 将 `generic_candidates.PENDING_CANDIDATE_LIMIT` 收紧为 `12` 并更新上方注释，同步将 `test_h2_dry_run_verifier.py:25-26` 的断言更新为 `<= 12`。

### 5. 回归用例未覆盖技能分组披露移除与正文残留，以及 `recovery.py` 内部命令名文案
- **严重度**：`nit`
- **位置**：
  - `server/tests/agent/kernel/test_p0_tool_surface_and_cache.py:230-256`
  - `server/tests/agent/kernel/test_work_skill_contracts.py:155-162`
  - `server/pdos_next/domain/manufacturing/supply_execution/recovery.py:117, 223`
- **具体失败场景**：
  - `test_p0_tool_surface_and_cache.py:230-256` 仅断言无分组的立即披露工具集（覆盖了 `build.readiness.compute` 和 `change.impact.compute` 退出基础集），未显式断言 `build_execution/supply_cost` 不再含 `supply.kit.compute`/`cost.estimate.compute` 及 `test_verification/execution` 不再含 `test.result.compute`（尽管 `test_h1_exposure_and_rubrics.py:120` 做了全局 `not (owned_all & HUMAN_ONLY)` 兜底）；同时没有任何测试检查技能正文/`purpose` 或 `evaluation-rubric.md` 不再出现已被移入 `HUMAN_ONLY` 的这五个操作名（这也是发现 #1、#2 漏网的原因）。
  - `recovery.py:117, 223` 面向页面用户的恢复建议里仍括注了内部命令名 `（supply.kit.compute）`、`（build.readiness.compute）`；虽不向模型暴露，但与技能包“请本人在页面重算”的口径略有割裂。
- **建议修复**：
  - 在 `test_work_skill_contracts.py` 或 `test_h1_exposure_and_rubrics.py` 增加一条断言：检查 `build_execution`、`change_control`、`test_verification` 的 `purpose`、正文及 `evaluation-rubric.md` 对应章节不再出现五项 `*.compute` 工具名（或不再指示调用它们）。
  - `recovery.py:117, 223` 可视情况改为面向用户的页面表述（如“在供应页重算齐套”“在 Build 页重算准备度”），不影响合并。
