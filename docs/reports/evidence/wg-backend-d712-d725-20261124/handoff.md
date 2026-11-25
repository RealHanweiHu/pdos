# W-G 后端交付说明：D725① 免资格私有草稿自动降级、D712 通用确认卡后端与 71 项技能写工具调用须知（2026-11-24）

- **工作树与分支**：`.claude/worktrees/wt-w2-d712-d725`（`agy/w2-d712-d725`，基于 `agy/w2-d675-d767` `06b4b533`）
- **冲突边界**：零触碰主工作区、零触碰 `web/`（主动避开主工作区正在施工的 `web/src/features/xiaopai/run-candidates.tsx` 与 `run-candidate-batch.tsx` 等前端 UI 会话改动）、零触碰 `tasks/ai-native-integrated-todo.md` / `docs/design/2026-10-08-pdos-next-design-confirmation.md` / `contracts/*`、零新增 Alembic 迁移（schema 仍为 `s0_0949`）。

---

## 一、D725①：免资格私有草稿直写（P165）纳入自动质量降级与开放暂停收口

### 问题与改动
- 此前 `private_drafts.exempt()` 只检查 `TenantSkillEnablement.enabled / quality_paused / qualification_revoked`，存在两处缺口：
  1. 无资格记录的 P165 免资格直写未受运行指标自动降级约束（撤回率与人工修改率越线后不会自动退回 T1 确认）。
  2. `kernel_skill_quality_hold` 写入 `agent_skill_quality_holds`（如关键抽检错误或资格越线）时并不改写 `tenant_skill_enablements.quality_paused`，导致带开放 quality hold 的技能仍可能从 `private_drafts.exempt()` 绕行。
- 改动文件：
  - `server/pdos_next/agent/governance/skill_quality.py`：新增 `EXEMPT_GATING = (WITHDRAWAL, MODIFICATION)`、`exempt_breach()`（先查 `open_hold()`，再按 `kernel_skill_quality_counts` 对 `(tenant, skill_key, skill_version, model_version)` 判定撤回率 `> 5%/20` 与人工修改率 `> 30%/50`，版本缺失或读取失败一律 fail-closed）与只读 `exempt_view()`，并在 `skill_quality.view()` 返回新增只读字段 `private_draft_exemption`。
  - `server/pdos_next/agent/governance/skill_qualification.py`：`reading()` 同步附带 `private_draft_exemption`（供后续 D725② 设置页展示）。
  - `server/pdos_next/agent/domain_bindings/private_drafts.py`：`exempt(..., model_version=..., lock=...)` 补齐 `TenantSkillEnablement` 锁（保持与 `policy.qualified` 一致的 `TenantSkillEnablement → Proposal` 锁序）并接入 `exempt_breach()`。
  - `server/pdos_next/agent/domain_bindings/host.py`、`execution.py`：全部 3 处 `private_drafts.exempt()` 闸门传入实际 `model_version`。
- 越线后自动退回 T1 一次确认，且因不再产生新的 `domain_t0` 写入，越线窗口不会自然衰减，直至更换技能/模型版本或管理员完成新审阅并具名批准 `ai.skill.qualify`。零数据库迁移。

---

## 二、D712 第一批：预览自足写工具通用持久确认卡后端 + 交付棘轮

### 设计与改动
- 新增 `server/pdos_next/agent/domain_bindings/generic_candidates.py`：
  - `KIND = "generic"`，登记首批 **35 个预览自足的业务 T1 与可确认 T0 写操作**（`OPERATIONS` 与服务端中文标签 `OPERATION_LABELS`），覆盖：
    - 团队备忘族（3 项：`scope_note.save`、`scope_note.retire`、`scope_note.observation.record`——落地 D503 / D581 后端闭环）；
    - 来源与原件生命周期族（7 项：`evidence.claim.withdraw`、`evidence.original.withdraw`、`evidence.lifecycle.*`）；
    - 型号定义/变体/工程配置族（7 项：`product.definition.update/review`、`product.variant.derive/rebase`、`engineering.bom.revise`、`engineering.configuration.create`、`engineering.interface.update`）；
    - 试制/成本/供应/试模族（10 项：`build.create/start/configuration.actual.record/output.record/sample.allocate/sample.readiness.record`、`npi.process.revise`、`npi.tooltrial.create`、`cost.inputs.record`、`supply.snapshot.record`）；
    - 项目治理/框架/任务变更/既有计划应用族（7 项：`work.framework.draft`、`work.stage.adopt/milestone.bind/review.submit`、`work.task.change.propose/decide`、`work.plan.apply` 无草稿分支）；
    - 验证方法族（1 项：`verification.method.prepare`）。
  - 排除管理治理类（`ai.*`/`embedding.*`/`mcp.*`/`model.*`）、T2 具名决定、`prepare_only`（`proposal.share`）、专用候选流以及需 `inputs()` 规范化的第二批操作。
  - **强绑定与容错**：`record()` 仅在核对实际 `AgentRun`、已完成 `model` 调用和已加载启用技能（`verify_source(..., prepare_only=True)` + `_model_digest`）通过后，才在回滚子事务中以提问人本人身份执行 `_dry_run` 预览校验并写入带防篡改摘要的确定性 `AgentEvent`（`uuid5(command_id, "generic")`）；模型/技能核对不通过则按 D712 规则保持现状（不写未核对事件、不返回 `event_id`）。
  - **执行期守卫**：`check_command()` 接入 `core/service.py` 的 `preview_command()` 与 `execute()`；对非 `agent:` 前缀的手工命令零 SQL 开销，对通用候选严查运行未取消/未撤回、epoch 未变、载荷未被篡改（仅忽略确认令牌）。
  - **共享投影**：`domain_candidates.py` 在 `project_rows()` 中批量按 `RequestKey → Receipt` 投影 `generic` 候选（零 N+1），自动接入 `/v1/categories/{id}/agent-runs/{run_id}/candidates`、`/v1/personal/run-decisions`（要我决定，`package: true`）、`/v1/categories/{id}/agent-runs/{run_id}/candidates/confirm`（整包确认）与 `work_state_candidates`。
  - **交付棘轮（D712 / D714）**：`PENDING_CANDIDATE_LIMIT = 52`（107 项业务 T0/T1 写操作中已有 55 项具备持久候选交付，余 52 项属需 `inputs()` 或非预览 T0 的第二批）；`test_generic_candidates.py` 强制上限只减不增。

---

## 三、`command_usage.json` 补齐全部 71 项技能写工具 `when` 指引

- 为全部 **71 项**被现行技能包披露但 `when` 仍为 `null` 的写工具补齐基于技能包 `allowed_operations` 说明、Pydantic 载荷结构与 v1.1 附录 A 的简洁调用须知（不改动任何 `source`/`produces`/`tier`/`limit`）。
- `command_usage.py` 将 `PENDING_LIMIT` 棘轮从 **`114` 压降至 `42`**；`test_command_usage.py` 新增 `test_every_skill_disclosed_write_tool_has_calling_note()`，永久保证 **0 项技能披露写工具缺失 `when` 说明**。

---

## 四、验证结果

- **非数据库内核与契约测试**（`test_command_usage`、`test_disclosure`、`test_tool_scope_disclosure`、`test_tool_parameter_definitions`、`test_m3_skill_contracts`、`test_work_skill_contracts`、`test_generic_candidates`、`test_private_drafts`、`test_status_update_candidate`、`test_work_state_candidates`）：**181/181 通过**（含 `test_module_imports_cleanly_from_every_entry_point`）。
- **隔离 Docker PostgreSQL（`127.0.0.1:55698/pdos_test`，`s0_0949`，marker `e67e9731-1f8a-4d43-8460-632db1bffe18`）11 个测试套件**：**70/70 通过**（0 失败）：
  - 新增 `test_private_drafts_quality_pg.py`（3/3：撤回率 >5% 自动降级 + 新版本新窗口 + 管理视图暴露；人工修改率 >30% 自动降级；开放 `critical_spot_check` hold 堵住私有草稿绕行）
  - 新增 `test_generic_candidates_pg.py`（3/3：`evidence.claim.withdraw` 全链含候选流/要我决定/整包确认；`product.definition.update` 含未核对回退/篡改 403/取消 409/新运行成功保存；`scope_note.save` 保留 `generated_by="xiaopai_drafted"` 与 `run_id`）
  - 既有回归全绿：`test_skill_quality_pg.py`、`test_skill_quality_records_pg.py`、`test_skill_qualification.py`、`test_proposal_context_admission_pg.py`、`test_domain_candidates_pg.py`、`test_candidate_package_pg.py`、`test_work_state_candidates_pg.py`、`test_progress_intake_pg.py`、`test_progress_intake_task_start_pg.py`（64/64 通过）。
- `ruff check`（全部 15 个改动/新增 Python 文件）：**0 errors**。
- `tools/validate_contracts.py`：**通过**（87 operations, 105 events, 70 acceptance IDs）。
- `git diff --check`：**clean**。

---

## 五、总集成时待办与决策记录草稿

1. **建议写入确认稿的决策记录（拟编号 P200）**：
   - **标题**：`P200 预览自足写工具通用确认卡第一批（D712）与免资格私有草稿自动质量降级（D725①）`
   - **决定**：① 35 项预览自足业务写操作在核对运行绑定、已完成模型调用与已加载启用技能并经提问人干跑预览通过后，写入 `type="domain_candidate", kind="generic"` 事件，按 `RequestKey → Receipt` 投影进候选流、要我决定与整包确认，并以 `PENDING_CANDIDATE_LIMIT = 52` 做只减不增棘轮；② P165 免资格私有草稿直写纳入自动质量降级，按 `(租户 × 技能包 × 技能版本 × 模型版本)` 以撤回率 `>5%/20` 与人工修改率 `>30%/50` 及开放 `SkillQualityHold` 自动退回 T1 确认。
2. **唯一清单待同步**：
   - **D725**：余项① 已闭环；余项② 后端已就绪 `private_draft_exemption` 字段，待前端设置页展示。
   - **D712**：第一批后端（35 项预览自足操作 + 交付棘轮 52）与 71 项技能写工具 `command_usage.when`（`PENDING_LIMIT` 114→42）已落地；待主工作区前端 UI 会话提交后，在 `web/src/lib/domain-candidate.ts` 与 `web/src/features/xiaopai/run-candidates.tsx` 补 ~15 行放行 `kind === "generic"` 并展示 `summary.label` / `summary.title` 即可完成前端接入，随后按族推进第二批（需 `inputs()` 的 52 项）。
