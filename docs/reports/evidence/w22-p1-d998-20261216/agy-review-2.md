# D998 第二轮独立复核报告（agy）：七项本人新建操作移出技能包（P284）

**结论（Verdict）：`approve with changes`**

首轮（`agy-review.md`）指出的 **1 处 `blocker`、4 处 `should-fix` 与 1 处 `nit` 已全部按位修正**；新纳入的第七项 `work.plan.propose` 也已完成全链路核实，确无可用 Agent 路径，收归 `HUMAN_ONLY` 不会移除任何线上能力。当前无 `blocker`，仅余 **1 处 `should-fix`（`work_management.md:177` 仍把已移出的“计划建议”列在 `plan` 工具组说明中）** 与 **2 处 `nit`**；修复该处一行文字并在全量检查门跑完后同步更新清单测试计数即可直接推进，无需第三轮复核。

---

## 一、首轮发现逐项复核结果

| 首轮编号 | 项 | 复核状态 | 证据位置 |
|---|---|---|---|
| #1 (`blocker`) | `verification_candidates.py` 残留 `REQUEST` 录制分支致离线单测必败 | **已解决** | `verification_candidates.py:6-8, 326-328, 360-368` 已收紧 `record()` 仅接受 `PREPARATION`，保留历史 `read()` 与 `preparation_binding()` / `_request_binding()`，不影响 `verification_adoption.py`；`test_verification_candidates.py:369-385` 已改为断言 `REQUEST` 被拒并验证准备候选撤回后不可读。 |
| #2 (`should-fix`) | “正式测试失败由验证流程自动登记为问题”错误事实 | **已解决** | `quality_issue.md:59, 86`、`command_usage.json:1100`、`docs/design/2026-10-08-pdos-next-design-confirmation.md:4469` 四处已统一改为真实行为（不自动生成，由“我的工作”提醒并在问题页逐项一键登记）。 |
| #3 (`should-fix`) | 三个技能包与 `field_feedback` 残留建单/暂定时段口吻 | **已解决** | `change_control.md:116, 134`、`test_verification.md:109, 114`、`quality_issue.md:108`、`field_feedback/manifest.yaml:2, 44`（升 `0.1.1-draft`）与 `field_feedback/SKILL.md:8` 均已改写一致。 |
| #4 (`should-fix`) | `evaluation-rubric.md` 评分标准未同步 | **已解决** | `evaluation-rubric.md:140, 143`（`quality_issue`）与 `:146, 149`（`change_control`）已改为核对已登记对象、严禁宣称代建问题/CAPA/变更请求。 |
| #5 (`should-fix`) | `work.plan.propose` 事实误判 | **已解决** | P284:4465-4481 与 `todo.md:2200-2205` 已纠正事实并一并收归 `HUMAN_ONLY`（共 7 项）；`work_management.md` 升 `0.1.23-draft`、`test_work_skill_contracts.py:141`（21→20）、`test_scene_recipes_pg.py:16`（`0.1.23-draft`）、`generic_candidates.py:161` 与 `test_h2_dry_run_verifier.py:25-27` 棘轮 `12→5` 全部对齐。 |
| #6 (`nit`) | 技能文本防线扩展 + `command_usage.json` 残留草稿口吻 | **已解决** | `test_h1_exposure_and_rubrics.py:129-153` 已扩至全部 7 项并用 `rglob("*.md")` + `rglob("*.yaml")` 覆盖子目录；`command_usage.json:874, 1049` 已去掉 `ai_draft` 等旧口吻。 |

---

## 二、四项核查问题第二轮确认（含新增第七项 `work.plan.propose`）

1. **七项是否任一项今天能被小Pai 通过任何路径实际使用？**
   - **均不能，收归 `HUMAN_ONLY` 不移除任何现有能力。**
   - 首轮六项已核实；本轮新增的 `work.plan.propose` 亦逐层核实：
     - 领域层 `server/pdos_next/domain/projects/service.py:154` 在 `automated=True` 时调用 `npi.automatic.require_context`，而 `server/pdos_next/domain/projects/npi/automatic.py:13-22` 的 `OPERATIONS` 仅含 6 项，不含 `work.plan.propose`，必抛 `CONFIRMATION_REQUIRED`。
     - 工具层 `server/pdos_next/agent/domain_bindings/tools.py:383-384` 的 `fallback_to_prepare_on_confirmation` 仅覆盖 `npi.automatic.OPERATIONS` 与 `proposal.item.patch`，对 `work.plan.propose` 为 `False`，不会回退到 `ports.prepare`。
     - 候选桥层 `generic_candidates.OPERATIONS`、`intake_candidates.OPERATIONS`、`command_bindings.py:20`（仅处理带 `draft` 的 `work.plan.apply`）、`private_drafts.RULES` 均不含 `work.plan.propose`，且 `PlanProposePayload` 无 `confirmation_token`。
     - NPI 自动起草计划链路（`server/pdos_next/domain/projects/npi/continuation.py:32` 及前端 `web/src/features/projects/project-planning.tsx:283-380`）全部走 `work.plan.apply`（`draft` 路径），不调用 `work.plan.propose`。
   - 同时核对 `PENDING_CANDIDATE_LIMIT = 5` 与 `test_generic_candidates.py:221-238` 精确吻合：移出七项后剩余未接候选的业务 T0/T1 写入恰为 5 项（`evidence.link.create`、`field.feedback.create`、`integration.receipt.record`、`knowledge.candidate.create`、`release.package.assemble`）；`HUMAN_ONLY` 计数 `52 + 1 (D974) + 7 (D998) = 60` 与 `test_h1_exposure_and_rubrics.py:67` 一致；全仓测试中其余涉及七项的用例均以普通人类命令或拒绝断言方式调用，无兼容性破坏。

2. **五个涉及技能包的改写是否一致？“测试失败分诊”改名是否可接受？**
   - “测试失败分诊”改名已确认无外部引用，可接受。
   - `change_control.md`、`test_verification.md`、`quality_issue.md`、`field_feedback/{manifest.yaml,SKILL.md}` 均已内部一致；仅新增改动的 `work_management.md:177` 残留一处 `plan` 组包含“计划建议”的旧描述（见 **发现 #1**）。

3. **关联文件（rubric、场景配方、业务数字、my_work、UI 提示）是否还有遗漏？**
   - `evaluation-rubric.md`、`test_scene_recipes_pg.py`（已同步 `work_management` `0.1.23-draft`、`quality_issue` `0.1.5-draft`、`change_control` `0.1.8-draft`）、`figures`、`my_work`、以及 `web/src/` 中 `project-planning.tsx`、`project-work.tsx`、`lib/project-governance.ts` 等均已复核无冲突。
   - `tasks/ai-native-integrated-todo.md:2206` 的离线用例计数停在首轮旧数字（96 项），需在全量门禁完成后更新（见 **发现 #2**）。

4. **“收归 `HUMAN_ONLY`” 相比“现在接成 T1 候选”是否合适？**
   - **合适**。包含 `work.plan.propose` 在内的七项均无 `confirmation_token` 与候选预览合同，且 `work.plan.propose` 已有 `work.plan.apply`（`draft`）承担小Pai 计划起草、页面已有普通人类计划编排入口；收归 `HUMAN_ONLY` 消除了全部幽灵候选与必败工具暴露，不阻塞后续按试点真实需求单独立项（如优先考虑 `quality.capa.draft`）。

---

## 三、编号发现（Findings）

### 1. `work_management.md` 的 `plan` 工具组说明仍残留“计划建议”（对应已移出的 `work.plan.propose`）
- **严重度**：`should-fix`
- **位置**：`server/pdos_next/agent/skill_packages/work_management.md:177`（对照同文件 `:191`）
- **失败场景**：
  - `:177` 写着：`- \`plan\` 计划建议与应用、分派与修订、启用阶段与绑定里程碑、重算预测。`
  - 本轮已将 `work.plan.propose` 移入 `HUMAN_ONLY` 并在 `:191` 明确改写为“计划方案由本人在计划页提出（小Pai 不提出）”。当用户要求小Pai“出一份计划建议/提计划方案”时，`:177` 会诱导模型多花一轮加载 `work_management/plan` 组却找不到对应工具，与 `:191` 口径矛盾（同行的“重算预测”也属 P264 已移除的旧说法，可一并清理）。
- **修复建议**：
  - 将 `server/pdos_next/agent/skill_packages/work_management.md:177` 改为：
    `- \`plan\` 计划应用、分派与修订、启用阶段与绑定里程碑。`
  - 因 `work_management.md` 尚未提交且已升至 `0.1.23-draft`，直接原地修正即可，无需再次升版。

### 2. 唯一清单中 D998 的验证计数仍停留在首轮旧数字（96 项）
- **严重度**：`nit`
- **位置**：`tasks/ai-native-integrated-todo.md:2206`
- **失败场景**：
  - `:2206` 仍记录 `受影响离线用例 96 项通过`，与第二轮修改后的实际验证（`claude-response-1.md:16` 报相关离线用例 99 项、工作技能 25 项、验证候选桥 25 项，且库内用例与完整检查门在跑）不一致；提交后若按清单回溯候选证据，会出现口径出入。
- **修复建议**：
  - 待正在运行的受影响库内用例与完整检查门结束后，将 `tasks/ai-native-integrated-todo.md:2206` 更新为第二轮实测的完整结果与门禁状态（并标注第二轮复核完成）。

### 3. `test_h1_exposure_and_rubrics.py` 技能正文防线常量与函数名仍只写 `D996_PAGE_COMPUTES`
- **严重度**：`nit`
- **位置**：`server/tests/agent/kernel/test_h1_exposure_and_rubrics.py:129, 146-148`
- **失败场景**：
  - `D996_PAGE_COMPUTES` 与 `test_d996_no_skill_text_or_rubric_tells_xiaopai_to_run_a_page_compute` 现已同时防守 D996（5 项页面计算）与 D998（7 项页面新建），功能完全正确，但命名和注释仍只提 P281/页面计算，后续维护者快速扫读时容易误判覆盖范围。
- **修复建议**：
  - 可选顺手将常量与注释扩写为涵盖 D996/D998 页面操作（如 `HUMAN_PAGE_OPERATIONS` 或在注释补一句 `and P284/D998`）；不改也不影响门禁效力。
