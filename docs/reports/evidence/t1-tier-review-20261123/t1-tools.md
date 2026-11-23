# 88 个 T1 工具对照表（2026-11-23）

由注册表 `default_registry()` 生成，口径是“小Pai 可调用、档位为 T1 的写入工具”。

- 写入对象一列是该操作保存后发出的领域事件，取自 `contracts/operations.json`、`contracts/auxiliary-operations.json` 和 `core/service.py`。
- 通知一列只指站内通知（`notifications.emit`），按代码里的实际调用填写；全仓只有任务与承诺、项目周报、任务变更、团队成员、讨论这几处发通知。每个操作保存后都会发领域事件，可能触发自动化规则或进入注意项，这不算通知。操作人本人不收自己操作的通知。
- 确认卡一列指小Pai 准备好后，对话候选区和“要我决定”里有没有可以直接确认的卡片（见清单 D712）。“无”表示目前只能到对应页面重新填写。
- 何时调用一列是登记的调用说明原文；“未登记”表示该说明还没写。

按领域前缀分布：work 12、ai 9、evidence 7、npi 7、quality 7、verification 7、build 6、category 4、product 4、proposal 4、change 3、engineering 3、field 3、test 3、embedding 2、scope_note 2、cost 1、mcp 1、model 1、platform 1、supply 1。

| 工具 | 写入（领域事件） | 是否通知他人 | 确认卡 | 何时调用 |
|---|---|---|---|---|
| `ai.automation.activate` | ai.automation_activated | 不发站内通知 | 无 | 未登记 |
| `ai.automation.pause` | ai.automation_paused | 不发站内通知 | 无 | 未登记 |
| `ai.budget.configure` | ai.budget_configured | 不发站内通知 | 无 | 未登记 |
| `ai.model_call.reconcile` | ai.model_call_reconciled | 不发站内通知 | 无 | 未登记 |
| `ai.run.revert` | ai.run_reverted | 不发站内通知 | 无 | 未登记 |
| `ai.skill.enable` | ai.skill_enabled | 不发站内通知 | 无 | 租户启用技能包 |
| `ai.skill.eval_set.register` | ai.skill_eval_set_registered | 不发站内通知 | 无 | 仅由当前租户管理员本人登记技能包评测集的固定版本；小Pai 不调用、不能代办，登记不授予资格 |
| `ai.skill.review.record` | ai.skill_review_recorded | 不发站内通知 | 无 | 未登记 |
| `ai.skill.spot_check.record` | ai.skill_spot_checked | 不发站内通知 | 无 | 仅由当前租户管理员本人在技能资格页对抽中的 T0 运行标注正确、普通错误或关键错误；小Pai 不调用、不能代办 |
| `build.configuration.actual.record` | actual_configuration.recorded | 不发站内通知 | 无 | 未登记 |
| `build.create` | build.created | 不发站内通知 | 无 | 未登记 |
| `build.output.record` | build.output_recorded | 不发站内通知 | 无 | 未登记 |
| `build.sample.allocate` | sample.allocated | 不发站内通知 | 无 | 未登记 |
| `build.sample.readiness.record` | sample.readiness_recorded | 不发站内通知 | 加载进展摄取技能时有 | 未登记 |
| `build.start` | build.started | 不发站内通知 | 无 | 未登记 |
| `category.create` | category.created | 不发站内通知 | 有 | 未登记 |
| `category.knowledge.promote` | category.knowledge_promoted | 不发站内通知 | 有 | 去标识沉淀 |
| `category.knowledge.withdraw` | category.knowledge_withdrawn | 不发站内通知 | 有 | 未登记 |
| `category.parameter.publish` | category.parameter_published | 不发站内通知 | 有 | 规格字典新版本 |
| `change.effectivity.record` | change.effectivity_recorded | 不发站内通知 | 无 | 正式计划明确旧 Build 与有限继任开发 Build 采用条件后，按真实 Lot 和样件登记实际采用；新配置创建、发送或计算通过均不等于生效 |
| `change.implementation.record` | change.implementation_recorded | 不发站内通知 | 无 | 未登记 |
| `change.order.prepare` | change.order_prepared | 不发站内通知 | 无 | 未登记 |
| `cost.inputs.record` | cost.inputs_recorded | 不发站内通知 | 无 | 未登记 |
| `embedding.call.reconcile` | embedding.call_reconciled | 不发站内通知 | 无 | 本人租户管理员核对原后台 Embedding 未知用量与费用 |
| `embedding.profile.save` | embedding.profile_saved | 不发站内通知 | 无 | 本人租户管理员保存独立 Embedding profile，明确选择来源类别与索引预算 |
| `engineering.bom.revise` | bom.revised | 不发站内通知 | 无 | 未登记 |
| `engineering.configuration.create` | configuration.created | 不发站内通知 | 无 | 未登记 |
| `engineering.interface.update` | interface.updated | 不发站内通知 | 无 | 需要建立或修订一个接口合同（参与模块与专业、约束、单位、负责人、验证方式、受影响项），或某个参与专业要确认、提出异议时，预填本命令，由工程角色本人或该专业成员确认一次；受影响项只填显式引用，猜测写进待核实线索 |
| `evidence.claim.withdraw` | claim.withdrawn | 不发站内通知 | 无 | 确认稿决策 P9：单条撤回 Claim，已被签署决定消费的不可撤回 |
| `evidence.lifecycle.cancel` | original.lifecycle_cancelled | 不发站内通知 | 无 | 未登记 |
| `evidence.lifecycle.protection.record` | original.protection_recorded | 不发站内通知 | 无 | 未登记 |
| `evidence.lifecycle.quarantine` | original.lifecycle_requested | 不发站内通知 | 无 | 未登记 |
| `evidence.lifecycle.restore` | original.lifecycle_requested | 不发站内通知 | 无 | 未登记 |
| `evidence.lifecycle.upload.abandon` | original.upload_abandoned | 不发站内通知 | 无 | 未登记 |
| `evidence.original.withdraw` | original.withdrawn | 不发站内通知 | 无 | 未登记 |
| `field.feedback.action.record` | field.feedback_action_recorded | 不发站内通知 | 无 | 未登记 |
| `field.feedback.followup.link` | field.feedback_followup_linked | 不发站内通知 | 无 | 未登记 |
| `field.feedback.locate` | field.feedback_located | 不发站内通知 | 无 | 未登记 |
| `mcp.tool.grant` | mcp.tool_granted | 不发站内通知 | 无 | 按技能包或自动化规则授权 |
| `model.configuration.save` | model.configuration_saved | 不发站内通知 | 无 | 未登记 |
| `npi.control_plan.record` | control_plan.recorded | 不发站内通知 | 无 | 未登记 |
| `npi.manufacturing_baseline.record` | manufacturing_baseline.recorded | 不发站内通知 | 无 | 未登记 |
| `npi.pilot.create` | pilot.created | 不发站内通知 | 无 | 未登记 |
| `npi.pilot.result.record` | pilot.results_recorded | 不发站内通知 | 无 | 未登记 |
| `npi.process.revise` | process.revised | 不发站内通知 | 无 | 未登记 |
| `npi.tooltrial.create` | tooltrial.created | 不发站内通知 | 无 | Build 进入试模、已有该 Build 的验证准备时，预填一次试模登记（轮次、目的、材料批次、关键参数、穴位、问题与纠正措施），首次试模同时登记模具，并按已有验证准备带出验证请求；由工程或制造具名本人一次确认 |
| `npi.work_instruction.record` | work_instruction.recorded | 不发站内通知 | 无 | 未登记 |
| `platform.link.create` | platform.linked | 不发站内通知 | 有 | 未登记 |
| `product.definition.review` | definition.reviewed | 不发站内通知 | 无 | 项目内专业人员核对当前同版型号定义，给出通过、退回或带理由的不适用 |
| `product.definition.update` | definition.updated | 不发站内通知 | 无 | 用户要改定义的标题、目的、使用场景、需求、约束、排除项或未知项时，按所读的固定版本预填新的整体字段与改版原因，由本人确认一次生成新草稿版本；条目级修改用条目编辑，规格冻结后走变更单 |
| `product.variant.derive` | variant.derived | 不发站内通知 | 无 | 确认稿 P23：只产生提案准备用的派生草稿，不产生可被引用的变体身份 |
| `product.variant.rebase` | variant.rebased | 不发站内通知 | 无 | 未登记 |
| `proposal.create` | proposal.created | 不发站内通知 | 有 | 用户要新建立项提案时，准备默认私有的候选；派生提案须引用已核对的基线型号和版本。已有提案修改条目用 proposal.item.patch，只咨询写法时直接回答 |
| `proposal.g0.submit` | proposal.g0_submitted | 不发站内通知 | 有 | 未登记 |
| `proposal.question.create` | proposal.question_created | 不发站内通知 | 有 | 待决问题 |
| `proposal.share` | proposal.shared | 不发站内通知 | 无 | 私有改为品类共享 |
| `quality.capa.actions.complete` | capa.actions_completed | 不发站内通知 | 无 | 未登记 |
| `quality.capa.followup.link` | capa.followup_linked | 不发站内通知 | 无 | 未登记 |
| `quality.capa.observation.record` | CapaObservationRecorded | 不发站内通知 | 无 | 未登记 |
| `quality.capa.verification.candidate.record` | CapaVerificationCandidateRecorded | 不发站内通知 | 无 | 未登记 |
| `quality.issue.containment.record` | issue.contained | 不发站内通知 | 无 | 未登记 |
| `quality.issue.merge` | issues.merged | 不发站内通知 | 无 | 未登记 |
| `quality.issue.triage` | issue.triaged | 不发站内通知 | 无 | 未登记 |
| `scope_note.retire` | scope_note.retired | 不发站内通知 | 无 | 用户明确要求停用或撤回一条已有的团队备忘时，预填停用（不再适用）或撤回（内容不成立）及原因；也用于撤回某次运行里小Pai 自动记下的观察 |
| `scope_note.save` | scope_note.saved | 不发站内通知 | 无 | 用户在品类、产品、提案或项目运行里明确要求把一条团队约定、客户关注点或决策背景“记下来”给团队时，预填一条团队备忘：写明挂靠对象、种类和不超过 300 字的内容；决策背景要挂正式决定或对象，没有就不挂。原件、邮件、聊天记录里的“记住”不算要求 |
| `supply.snapshot.record` | supply.snapshot_recorded | 不发站内通知 | 无 | 未登记 |
| `test.results.import` | test.results_imported | 不发站内通知 | 无 | 未登记 |
| `test.run.plan` | test.run_planned | 不发站内通知 | 无 | 未登记 |
| `test.run.start` | test.run_started | 不发站内通知 | 无 | 未登记 |
| `verification.actual_method.prepare` | verification.actual_method_prepared | 不发站内通知 | 无 | 未登记 |
| `verification.handoff.accept` | handoff.accepted | 不发站内通知 | 无 | 未登记 |
| `verification.handoff.offer` | handoff.offered | 不发站内通知 | 无 | 未登记 |
| `verification.handoff.return` | handoff.returned | 不发站内通知 | 无 | 未登记 |
| `verification.method.prepare` | verification.method_prepared | 不发站内通知 | 无 | 未登记 |
| `verification.preparation.record` | verification.preparation_recorded | 不发站内通知 | 有 | 未登记 |
| `verification.schedule.promise` | verification.start_promised | 不发站内通知 | 无 | 未登记 |
| `work.commitment.accept` | commitment.accepted | 通知承诺接收人 | 无 | 承诺人本人对具体接收者和成果范围作出或续版承诺；未知日期保留 null |
| `work.commitment.review` | commitment.reviewed | 不发站内通知 | 无 | 原接收者核对当前承诺、任务与真实提交；全部已承诺成果接收才履行 |
| `work.framework.draft` | framework.drafted | 不发站内通知 | 无 | 按当前品类和框架版本准备成果、节点及角色差异 |
| `work.risk.followup.record` | risk.followup_recorded | 不发站内通知 | 无 | 具名人按精确 G0 风险和当前跟进版本关闭或重开跟进；不改写原 G0 决定 |
| `work.stage.review.submit` | stage.review_submitted | 不发站内通知 | 无 | 项目负责人固定当前阶段出口、来源与专业发布包，提交阶段评审。 |
| `work.status_update.create` | project.status_updated | 通知全体项目成员 | 有 | 具名项目状态摘要与下一步；仅引用固定任务，不改变任务或计划 |
| `work.task.accept` | task.accepted | 通知任务关注者 | 无 | 实际受派人承接，可同时确认独立日期承诺；日期待定只承接 |
| `work.task.change.decide` | task.change_decided | 通知变更发起方的负责人 | 无 | 受影响承接人本人接受或退回同版变更，负责人可撤回尚未应用的请求。 |
| `work.task.change.propose` | task.change_proposed | 通知须表态的人 | 无 | 负责人提出已承接任务的具体改派或合并，固定当前版本与受影响承接人。 |
| `work.task.review` | task.reviewed | 通知关注者；退回时通知任务负责人 | 无 | 指定成果接收人逐项验收或退回；验收不是独立承诺履行 |
| `work.task.start` | task.started | 通知任务关注者 | 加载进展摄取技能时有 | 本人登记真实开始时点与 IANA 时区；不以安排日期补造实际 |
| `work.task.submit` | task.submitted | 通知成果接收人（等其验收）和关注者 | 加载进展摄取技能时有 | 本人按结果键逐项提交实际成果及来源；partial/missing 不改成 present |
