# W22 P0 决定清单 · agy 独立复核意见（只读代码核验）

> **复核基线**：工作树 `/Users/huhanwei/orca/workspaces/ai-native-R&D-platform/dorado`（只读核验，零代码改动、零数据库操作、零提交）。对照 [决定草案](./README.md)、[P0-A](../w22-p0-product-map-20261211/README.md)、[P0-B](../w22-p0-lifecycle-20261211/README.md)、`AGENTS.md` 及设计确认稿 P250/P267/P270–P276。路径中后端均相对 `server/pdos_next/`（迁移相对 `server/migrations/`），前端相对 `web/src/`。

---

## 一、18 项已确认发现的代码交叉核验

| 编号 | 核验结论 | 精确代码实证（`file:line`）与补充发现 |
| --- | --- | --- |
| **B-01** | **正确** | `domain/projects/governance/conditions.py:18,107-148`（`OPEN={"BLOCKED","UNKNOWN"}` 全转遗留项，`:120` 禁末阶段带条件）；`governance/service.py:352-363` + `conditions.py:176-205`（按来源阶段绑定重算）；`service.py:923-927,931-937`（已过阶段不可改绑定）；`service.py:117,271,289-291`（非当前版发布包回落 `UNKNOWN`）；`governance/follow_ups.py:85`（硬比 `assignee_id == item["owner_id"]`，改派/取消即永卡）；`service.py:877-883`（`waive` 仅认框架可豁免成果，无关闭/豁免遗留项命令）。**叠加确认 B-22**：`governance/rules.py:5-29` + `service.py:138-139` 使 `portable_inflator` 的 `tooling`/`tool_trial`/`certification` 全部默认套 `["engineering"]`，试点必撞此墙。 |
| **B-04** | **正确** | `domain/categories/products/definition_update.py:61-66` 拦截已发布父版；但 `definition_inherit.py:71-118`（`inherit_parent`）与 `definitions.py:39-114` 均未检 `parent.status == "published"`；`schemas/change_control/contracts.py:208-216` 与 `domain/change/implementation_owner.py:154-161` 无定义修订意图；`domain/projects/npi/planning.py:45-59`（`current_definition`）仅按 `revision DESC` 取最新版（不区分草稿/已发布），被 `governance/service.py:326-332,750-757`、`npi_outcomes.py:416`、`npi/planning.py:505-508` 消费。 |
| **B-05** | **正确** | `domain/manufacturing/release/material_owner.py:341-363,414-472` 钉住定义/BOM/工程与制造配置修订，但仅对 `PreparationCurrent`(`:462`)、`ManufacturingBaselinePublicationCurrent`(`:498`)、`VerificationRunCurrent`/`QualityIssueCurrent`/`ChangeCurrent`(`:519-527`)、`NativePilotCurrent`(`:576`) 记当前指针，未对 BOM/工程/制造配置记水位（`domain/builds/configurations/models.py:50-88` 无当前指针表，`:25` 锁 `status='draft'`）；`governance/service.py:117`、`npi_outcomes.py:205-244` 持续显示 `READY`；`domain/builds/service.py:37-80` 不查配置是否被取代；`domain/change/build_adoption.py:1-5,24-26` 不推断切换。 |
| **B-06** | **正确** | `domain/manufacturing/release/material_owner.py:528-559` 校验 `test_run` 仅核对快照完整、Build 修订与项目范围，不校验实际配置等于放行 `subject_config`（对比 `build_lot` 在 `:440-454` 有该校验）；`release/policy_rules.py:137-153` 仅查运行生命周期态，不看 `pass/fail`；`governance/metrics.py:80-125` 仅对 `pvt` 切 `NativePilotCurrent`，其余阶段列全项目所有 `TestResultProjection`（不按 Build 类型或配置过滤），且 `governance/service.py:369-390` 未将 `review_metrics` 并入门禁 `aggregate`(`:382`)。 |
| **B-07** | **正确** | `domain/projects/governance/npi_outcomes.py:30-52`（`bom_v1`/`initial_bom_suppliers` 匹配本型号任一有行 BOM，不限项目、不查供应商）；`:54-100`（`dvt_samples` 匹配 `tool_trial` 或 `previous_build_id is not None` 或名称/用途含 `dvt`，且 `:59-76` 有 `BuildLot` 无 `BuildStart` 亦算活跃）；`:246-360`（三大报告在 `:303` 预过滤 `result == "pass"` 并用关键词匹配 `:252-295,341-357`，不限 Build/配置，后续失败被跳过永不撤销）；`:186-203`（`work_instructions` 匹配本项目任一草稿作业指导）。 |
| **B-08** | **正确** | `governance/conditions.py:18,107-148` 对 `BLOCKED` 与 `UNKNOWN` 一视同仁；`governance/schemas.py:19` 理由仅需 `min_length=3`；`npi/rules.py:60-61` 红线不可豁免但仍可带条件续带；`governance/service.py:818` → `projects/service.py:51` 限 `project.owner_id` 办理；`conditions.py:95` 默认负责人为 `project.owner_id` 而 `governance/service.py:1154-1156` 跳过决定人本人通知；`service.py:401-436` 健康逾期只查任务不查遗留项。 |
| **B-09** | **正确** | `domain/quality/issues/handlers.py:356` 归并设 `needs_recheck=True`；`handlers.py:121-122`、`quality/followup/service.py:315-316` 拦截全部正常动作；`quality.issue.recheck` 虽在 `handlers.py:50,509-519` 实现，但 `core/command_handlers.py` 未登记，且 `migrations/schema_s0_0884.py:16-17` 的 `quality_issue_versions_operation_check` 与 `assert_quality_change_receipt()` 均排除了它。 |
| **B-10** | **正确（且库层耦合比草案更深）** | `quality/issues/handlers.py:434-454` 允许无根因完成全部措施并转 `awaiting_verification`；`handlers.py:384-386`、`quality/followup/service.py:782-784,891` 及库函数 `require_quality_followup_atom()`（`migrations/schema_s0_0001.py`）硬限根因前态与后态均为 `actioning`；`capa_effectiveness/service.py:178-185` 要求有根因。**关键补充**：`quality/capa/anchor_storage.py:228-249`（`_complete_shape`）与库函数 `assert_capa_fact_origin()`（`schema_s0_0001.py`）同时硬要求 CAPA 验证原锚必须是 `operation='quality.capa.actions.complete'` 且 `root_cause IS NOT NULL`（Python 还要求 `previous.root_cause is not None`，`:243`）。 |
| **B-13** | **正确** | `schemas/change_control/contracts.py:10` 与 `migrations/schema_s0_0808.py:1764-1769` 仅允许 7 态、终态仅 `closed`；`change/control/handlers.py:41,46` 的 `change.request.revise`/`change.recheck` 未在 `core/command_handlers.py` 登记且被 `schema_s0_0808.py:1771-1776` 排除，`_require_current`(`:239-242`) 漂移后阻断；`:488-497` 允许有未知影响准备变更单、`:533-536` 禁止批准、`:448` 禁止 `review` 重算；`:746-753` 关闭须最后复核 `pass`、`:571` 禁 `verifying` 回实施；`controlled_schemas.py:58` 必填 `valid_until`，`handlers.py:543-544` + `order_store.py:122` 唯一键禁同单同专业重批；`control/rules.py:243-255` 要求全部计划单元生效。 |
| **B-14** | **正确** | `domain/builds/models.py:82` 锁 `status='planned'`，无关闭/中止命令；`builds/start/service.py:1144-1175` 与 `builds/start/current.py:22-60` 实时复核授权 `valid_until` 与 `ProfessionalCurrent`（`retained=False`）；`start/service.py:722-725,767-768` 开工后禁重评/重批；`verification/handoff/service.py:536-544,556-564` 强求 `limited_current` 且 `not stop_required`。 |
| **B-16** | **部分正确** | 窗口过期卡 `planned`（`verification/launch/service.py:981-984,995-998`）、运行中不可作废/`invalid` 无产出口（`verification/handlers.py:645-658`、`results/schemas.py:48-71`、`schemas/verification/contracts.py:185`）、`reported` 后禁新 Run（`launch/service.py:976`）均**正确**。**偏差处**：`verification.handoff.return` 是**实验室收样时拒收/退缺项**（不是草案 D961 所写“样件归还”）；`handlers.py:440-467` 仅排除已接收范围，若**同一原样件修好后再接收**仍可调用 `HandoffAccept` 走完；真正永久卡死的是**退回样件报废/需换新样件或缩小范围**时，因 `HandoffOffer` 在 `:410-411` 仅允许 `draft` 而无法改 `offered_coverage`，导致 `:738` 永不满足。 |
| **B-19** | **正确** | `domain/projects/models.py:91` 锁 `status='active'`，无关闭/取消/暂停/移交命令；`governance/service.py:646` 的 `completed` 仅推导；`governance/rules.py:13` 与 `service.py:231-393` 末门不查在途任务/问题/CAPA/ECN/等待/试制/测试；`release/choices.py:130-153` 遗留项可选；`projects/work/service.py:326-332` 分派硬限 `project.owner_id` 且无改主代码；`automations/templates.py:3-5,27-39` 确定性规则常开；`agent/memory/distillation.py:69-71` 的 `distill_project_closed` 事件元组为空等待项目关闭事件。 |
| **B-20** | **部分正确** | `QualityIssueVersion.project_id`（`quality/execution/models.py:39`）、`ChangeRequestVersion.project_id`（`change/execution/models.py:23`）、`ChangeOrderRecord`（`change/order_store.py:75`）均 NOT NULL；`Project` 全仓仅在 `projects/service.py:452`（G0 实例化）创建；`IssueCreate`（`schemas/quality_issues/contracts.py:162-166`）强制 `run_id/measurement_id/event_id`；`field_feedback/service.py:137-150` 要求后续结果同项目；`npi/planning.py:211-245` 不读 `DesignRule`，`knowledge/models.py:283` 强约束 `product_id IS NOT NULL AND project_id IS NOT NULL`。**精度修正**：`FieldFeedbackVersion` 本身（`quality/field_feedback/models.py:44,88-90`）允许 `project_id IS NULL`（初始售后反馈可挂型号）；卡死的是需要 `project_id` 的下游闭环对象（质量问题/CAPA/ECN）及 `field.feedback.followup.link`。 |
| **A-03** | **正确** | `projects/service.py:51`（`_project(write=True)` 仅 `owner_id`）；`builds/service.py:31,41`；`builds/execution/service.py:60,68-69`；`supply_execution/service.py:92-94,427`；`cost_execution/service.py:325`；`projects/tracking.py:403`（概念成本仅负责人）；`builds/configurations/service.py:345-346`（BOM/配置/工艺续版硬锁 `previous.owner_id != ctx.requester_id`）。 |
| **A-05** | **正确** | `categories/preproject/access.py:53`（G0 评审人硬限 `Grant.product_manager=True`）；`governance/service.py:818` → `projects/service.py:51`（阶段与基线仅 `project.owner_id`）；`core/category_scope.py:126`（授权）与 `core/category_members.py:47`（撤权）双双硬限 `category.owner_id == actor.id`（注：库层 RLS 亦存在 `category_owner(uuid,uuid)` 需同步检查）。 |
| **A-06** | **正确** | `projects/models.py:91`（`status='active'`）；`builds/models.py:82`（`status='planned'`）、`:106`（`build_readiness.status='blocked'`）；`builds/configurations/models.py:25`（`Part/BOM/EngCfg/Process` 均 `status='draft'`）；`projects/models.py:45` 与 `projects/service.py:53-58`（`Project.product_id` NOT NULL + 单 `ProjectProductLink` 假设）。 |
| **A-11** | **正确** | `categories/preproject/category_creation.py:226-248,605`（任一在职成员可建品类并自授 `product_manager=True`）；`projects/sets/api.py:91-185`（任意登录成员可改全租户项目集）；`core/category_capabilities.py:1-33`（仅展示层，后端仅 G0 评审检查 `Grant.product_manager`）。 |
| **A-12** | **正确** | `web/src/app/plan/page.tsx:115-167`（无登录与 `localhost` 守卫，直出内部清单）；`features/shell/workspace.tsx:243-244,276`；`workspace-navigation.ts:25,35`（`planned: true`）；`project-directory-view.tsx:108`（残留“承诺日期”）；3 个死组件零生产引用（`npi-task-picker.tsx`、`project-overview-builds.tsx`、`project-status-summary.tsx`）。`run_reverted_records` 按 P276 约定保留不加迁移。 |

---

## 二、逐项决定意见（D950–D963、E 组与 H3）

### A 组

- **D950 — 修订后同意（两处实现机制在现行 schema 下不可行，必须先改设计）**
  1. **不能直接复用现有 `trusted_import` 做品类/型号级授权**：`professional_authority_facts`（`builds/professional_authority/models.py:21-22,70-73`）的 `product_id` 与 `project_id` 均为 NOT NULL 外键指向 `projects`，且 `professional_authority/service.py:1067-1120` 与 `builds/start/current.py:57` 强依赖进程内存 `engine._pdos_professional_issuers`（重启/多进程即失效），同时 `schemas.py:42` 漏了 `OPERATION_ROLES` 里实际使用的 `"test"` 角色。**修订**：新建落库的人工专业职责授权表（挂 `tenant_id + category_id`，可选缩窄到 `product_id`/`project_id`，角色含 `engineering/manufacturing/quality/test/knowledge`，`HUMAN_ONLY`、带有效期/撤销/回执/审计），由 `assess()` 与 `start/current.py` 直接按库内有效记录解析（兼容保留外部签发路径给已有集成测试），不再要求内存签发器或手填逐项 `operations/purposes`。
  2. **6 套政策/操作事实表不能在建品类时直接写入**：经查 schema，其中 3 套政策表（`quality_policy_facts`、`controlled_change_policy_facts`、`release_policy_facts`）均带 `product_id/project_id NOT NULL + purpose`，建品类时尚无型号与项目；另 3 套更是**实例级运行事实**——`build_operational_facts`（FK `build_id`）、`test_resource_facts`（FK `build_id,run_id,accepted_request_id`）、`capa_verification_rule_facts`（FK `issue_id,capa_id`），根本无法在建品类时预写。**修订**：① 建品类时按所选研发流程模板写入**品类默认政策配置**（管理员与品类负责人可改），质量/变更/放行/CAPA 规则评估按“项目覆盖 → 品类默认”回落；② `build_operational_facts` 与 `test_resource_facts`（涉及不可协商项 5 的 ERP/MES 占用）对未接外部系统的租户改为可选或轻量人工就绪确认，否则修完职责与政策后 `build.start` 与 `test.run.plan` 在生产依然 403/409。
  3. **回复 Claude 开放问题**：
     - *谁可授予专业职责*：**租户管理员与品类负责人两者皆可**（品类负责人限本品类内；被授予人须已有该品类有效成员权；`HUMAN_ONLY` 永不给小Pai）。小团队创始/管理员一人兼岗时允许自授，但须记 `self_granted=true`、必填理由、留回执，非管理员的品类负责人自授时通知租户管理员。
     - *政策类是否在建品类时写预设默认*：**是，但写为品类级默认政策模板**（按 P254 同样思路），不往项目外键表硬插行，并同步解开上述 3 套实例级运行事实的强制门禁。

- **D951 — 修订后同意**
  - **两处必须修订**：① `DefinitionSpecRow`（`categories/products/models.py:122-159`）**没有 `role_key` 列**，无法在现有模型下按“本人写过的条目”切分角色回避；改为**按评审角色回避**：该项目内该角色若有其他非作者在职成员，作者仍须回避；若该角色仅此一人且就是作者，允许本人自审，标 `self_reviewed=true`、必填理由、项目负责人可见并收通知。② **必须补数据库迁移**：`migrations/versions/s0_0910_definition_freeze.py:92-100` 的 `assert_definition_signoff()` 在 PostgreSQL 内硬拒绝 `f.actor_id = d.owner_id` 及 `spec.writer_id = f.actor_id`，只改 `freeze.py` 会重演 P272 提交报 23514。

- **D952 — 修订后同意**
  - 方向完全正确；**补充硬要求**：`project_product_links` 挂有不可变触发器 `fixed_snapshot`（`protect_next_snapshot()`，`schema_s0_0001.py`），无法由 Python 直接 `UPDATE`。须通过迁移在 `publish_named_definition()`（`s0_0910_definition_freeze.py:129-139`）内以 `pdos_next_owner` 窄例外（同 `definition_revisions` 的 `NEW_PUBLICATION` 模式，绑定同事务发布回执）原子前移 `project_product_links`，且保留旧版 Build/发布包只读固定版本，配真实 PG 全链路回归用例（G0 v1 → 续版 v2 → 冻结 → 建配置 → `build.create`）。

- **D953 — 修订后同意（选方案 ②，收窄并做实）**
  - **回复 Claude 开放问题**：**赞同选 ②**（不回退 P272 第 1 项）；5–30 人厂单一结构/电子工程师提出 ECN 后由自己批本专业是真实刚需。
  - **收窄条件**：① 仅当项目内无其他具备该专业职责（查 D950 同一来源）的在职成员时允许自批；② **单人最多自批 1 个必需专业**（双专业变更须有第二人批另一专业，避免一人直通 ERP/MES 且独立复核事后才见）；③ `Approval` 快照写 `self_approved=true` + 必填理由，并向项目负责人（本人即负责人时通知品质或租户管理员）发通知；④ 新迁移重定义 `require_change_order_atom()`（`schema_s0_0808.py:1179`），同步放宽 `change/implementation_owner.py:514` 与 `change/controlled_owner.py:996`（仅在 `self_approved=true` 时放行），以真实 PG 跑通 `approve → implementation → effectivity → close` 为判据。

- **D954 — 修订后同意**
  - 同意按当前有效版本复核遗留项 + 增加具名关闭/豁免条件命令。**三处补充**：① **并入 P0-B-22**：在 `governance/rules.py` 为充气泵预设的 `tooling`/`tool_trial`/`certification` 补齐专属门禁规则，不再默认套 `["engineering"]` 发布包签核；② **覆盖 `follow_up:*`**（`follow_ups.py:85`）：跟进任务跟随当前执行人，并允许具名关闭被取消/替代的跟进任务遗留项；③ 关闭/豁免源自**红线成果**的条件须显式风险接受理由（与 D960 对齐），不能借此悄悄绕过红线不可豁免约束。

- **D955 — 修订后同意（明确二选一）**
  - **选“注册 `quality.issue.recheck`（T1 人工、品质职责）”，不要选“归并不设复核标记”**——因为 P0-B-H2（`quality/execution/service.py:1001-1024`）在测试复审变更来源时同样会触发 `needs_recheck`，不注册命令仍会永久卡死。须同步迁移更新 `quality_issue_versions_operation_check` 与 `assert_quality_change_receipt()`（`schema_s0_0884.py:16-17`），并**顺带纳入 P0-B-18**（被归并源问题标终态“已合并”，从周报未关数与 `release/choices.py` 过滤）。

- **D956 — 修订后同意（同意“允许在待验证定根因”，但须补齐两处遗漏的库与锚点迁移）**
  - **回复 Claude 开放问题**：**同意允许在 `awaiting_verification` 补定根因**（符合硬件团队“先完成整改、再正式签发根因报告”的实际节奏）。
  - **关键修订**：草案未提到两处致命拦截——除 `handlers.py:385`、`followup/service.py:782-784,891` 与库触发器 `require_quality_followup_atom()`（`schema_s0_0001.py` 要求前后态均为 `actioning`）外，**`assert_capa_fact_origin()`（`schema_s0_0001.py`）与 `quality/capa/anchor_storage.py:228-249`（`_complete_shape`）硬要求 CAPA 验证原锚必须是 `operation='quality.capa.actions.complete'` 且该版与前版 `root_cause` 均非空**。若不一起迁移这两处，待验证态定完根因后仍会在 CAPA 观察/复核/有效性关闭阶段崩溃。须以真实 PG 跑通“先完成全部措施 → 待验证定根因 → 观察/复核 → 有效性关闭”作为必过用例。

### B / C / D / E 组与遗漏项

- **D957 — 修订后同意**：同意冻结后修订走变更单、变更单加 `new_definition_revision`、门禁与计划读最新已发布版。**修订**：为避免“先有变更单批准还是先有规格草案才能评估影响”的鸡生蛋死锁，允许关联**已登记的 CR** 起草冻结后定义修订，但须**已批准的 ECN** 才能再次发布并前移项目定义链接。
- **D958 — 同意（小补充）**：同意 BOM/工程/制造配置加当前指针、发布包登记水位、旧包标 `needs_recheck` 及阶段指标按配置/Build 过滤；对发布包引用旧配置测试结果建议标“配置差异”并允许填写沿用理由（硬件小改沿用前轮安规/环境测试是常态），不一律硬阻。
- **D959 — 修订后同意**：同意去掉宽松关键词直接判 `READY`；但建议保留自动匹配作为**“待确认候选证据”**（限定本项目/本阶段 Build/当前配置、后续失败撤销），由成果负责人一键具名确认后转 `READY`，避免把零录入退回纯手工填表。
- **D960 — 同意**：同意 `BLOCKED` 与红线成果逐项风险接受（有第二人时需会签）、修复通知跳过条件负责人（`governance/service.py:1154-1156`），并将逾期遗留项接入“我的工作”与项目健康度。
- **D961 — 修订后同意**：① 修正 B-16 描述与需求：`handoff.return` 是实验室收样退缺项（非归还），除补运行取消/重排/中止作废与当前结果指针外，需允许退回后重新发起交接或调整范围；② 补齐 B-14 的关键动作：下游交样/排测改读开工时固定的 `retained` 资质（`builds/start/current.py:39-42`），避免数周测试期内授权/资质到期卡死已产出样件；③ 建议将同模块强相关的已确认项 **P0-B-11**（CAPA 改派执行人/误报关闭）、**P0-B-12**（原件撤回后任务可取消/改派）、**P0-B-15**（`pilot` 阻断/接受实际配置偏差/关轮次释放占用）、**P0-B-17**（基线从 `needs_recheck` 续版与退役）纳入 C 组范围清单，避免遗漏。
- **D962 — 修订后同意**：① 明确顺序：先落地**型号级“持续工程/售后容器”**（无需 G0 的轻量 `Project` 形态，复用既有 30+ `project_id NOT NULL` 外键，避免全库拆外键），再开放 `project.close`，否则关项目会让售后 CAPA/ECN 无处落脚（修正表述：`FieldFeedback` 本身已可不挂项目，要求 `project_id` 的是质量问题/CAPA/ECN 及 `followup.link`）；② 同步放开 `DesignRuleVersion` 的 `project_id IS NOT NULL`（`knowledge/models.py:283`）使设计规则可按品类发布并注入立项/计划；③ 关闭/暂停项目时停止该项目的 `automations/templates.py` 逾期升级并触发 `project.closed` 事件（对接 `distillation.py:69-71`）。
- **D963 — 修订后同意**：① **补回被遗漏的 A-11 反向越权修复**：草案改法漏掉了 A-11——须限制 `category.create`（管理员/产品权限）、限制 `ProjectSet` 写操作、在后端品类资料/规格字典/立项书写入强制校验 `product_manager`；② 租户管理员管理品类成员须同步检查库层 RLS `category_owner()`；规格冻结也应允许品类产品经理或项目负责人办理；③ 提醒补充未编入清单的 **P0-A-07**（开模进度直挂试模入口、客户承认迁出物料齐套抽屉并打通 `send_ref` 503），可在 C/D 组新增 D964；④ `/plan` 守卫（A-12）仅数行代码且涉内部待办外泄，应立即前置修掉，不必等到 D 组。
- **E 组 — 同意**：赞同在 A–D 跑通闭环后再提交面向 5–30 人团队的减法与退役方案交用户拍板；D950 对 `build_operational_facts`/`test_resource_facts` 的解耦已为不可协商项 5 瘦身铺平道路。

### 待验证假设 H3

- **同意（带两处精准修订）**：
  1. 代码核对：`npi/starter.py:2140-2188` 中并无单独名为 `standard` 的预设，`_STANDARD_FREEZE_POINTS`（`:38-71`）被 **`smart_appliance`**（`:126`）与 **`regulated_safety`**（`:1478`）共用；同时 **`iot_connected`**（`:826-831`）的 `rf_ota_freeze`（射频匹配与核准送样冻结）也放在 `evt`。
  2. 建议：将 `_STANDARD_FREEZE_POINTS` 中的 `cert_sample_freeze` 与 `iot_connected` 的 `rf_ota_freeze` 一并迁至 **`dvt`**（正式安规/EMC/SRRC/FCC 送检需用量产意图模具与 DVT 样机；仅影响新发布框架），充气泵保持 `tool_trial` 不变；若需覆盖电芯级提前认证，可作为独立可选冻结点 `cell_cert_freeze`（EVT）处理，不拖慢整机送样口径。

---

## 三、执行排序与必须捆绑落地的检查

1. **A 组优先总体正确，两处微调**：
   - 先解 A 组生产硬死锁是对的。但两件事建议提早：① **A-12 的 `/plan` 路由守卫**（5 行改动、零依赖、立刻止损信息外泄）；② 若 A 组完成后即启动多人试点，**A-03（D963 中解除试制/产出/齐套/成本/BOM 的 `owner_id` 单人写锁）**在 P0-A 已定级为 `blocker`，应优先于 B/C 组或紧随 A 组立刻落地，否则多人协作仍卡在项目负责人一人身上。
2. **D950–D956 之间必须捆绑或有强先后关系的组合**：
   - **必须同批同迁移：D951 + D952**
     - 共用 `domain/categories/products/freeze.py` 与 `s0_0910_definition_freeze.py` 定义的 SQL 函数（`assert_definition_signoff()` + `publish_named_definition()` + `project_product_links` 触发器例外）。必须合为一个迁移和一个 PG 端到端用例交付。
   - **必须同批同迁移：D955 + D956（+ P0-B-18）**
     - 共用 `quality_issue_versions` 约束与触发器（`quality_issue_versions_operation_check`、`assert_quality_change_receipt()`、`require_quality_followup_atom()`、`assert_capa_fact_origin()`）及 `quality/issues/handlers.py`、`quality/followup/service.py`、`core/command_handlers.py`、`quality/capa/anchor_storage.py`。合并为一个迁移交付可避免连续改同一张表和同一组触发器。
   - **强前置顺序：D950 必须先于（或同批设计于）D953**
     - D953“项目内无其他具备该专业职责成员”的判定必须复用 D950 落库后的专业职责查询接口，而非旧的 `professional_authority_facts`；且 D950 落地前生产环境无人有 ECN 专业职责。
   - **可独立并行：D954（+ P0-B-22）**
     - 集中在 `domain/projects/governance/*`，与其余 A 组无共享表或迁移，可与 D951+D952 并行，只需给 D960 留出红线风险接受扩展点。
3. **建议 A 组施工波次**：
   - **波次 A1（并行）**：`D951 + D952`（单迁移）、`D954 + P0-B-22`、顺手加 `/plan` 守卫（A-12）。
   - **波次 A2（底座）**：`D950`（落库人工职责表 + 设置页 + 品类默认政策 + `build_operational_facts`/`test_resource_facts` 解耦）。
   - **波次 A3（并行，基于 D950）**：`D953`（单迁移 + 通知 + PG 实测）、`D955 + D956 + P0-B-18`（单迁移 + PG 实测）。
   - 其后：**A-03（D963 写锁部分）** → **B 组** → **C 组（先持续工程容器再 `project.close`）** → **D 组其余项（含 A-11 与 P0-A-07）** → **E 组减法方案交用户拍板**。
