# P0-B 生命周期、冻结点、阶段门禁与状态机审计（PDOS · 2026-12-11）

> **范围与方法**：只读代码与迁移核查（零代码修改、零数据库操作、零模型调用、零 git 写操作）。工作树：`dorado`，HEAD `2a490462`（含 P270–P274）。工作区另有未提交的性能重构（`projects/governance/service.py`、`categories/products/definitions.py` 等批量读取改写），不改变本报告涉及的业务逻辑，但使部分行号比 HEAD 偏移约 10 行；下文行号以 2026-12-11 工作树为准。路径相对 `server/pdos_next/`，迁移相对 `server/migrations/`。
>
> **对象**：5–30 人硬件团队，试点品类便携充气泵（框架预设 `portable_inflator`：规划 → 设计 → 开模 → 试模 → 认证 → 试产 → 量产）。
>
> **与 P0-A 的分工**：P0-A 已确认并不再在此重复的事实：专业职责与 6 套政策事实在生产无写入入口（P0-A-01/02，含"发布政策缺失 → 放行不可能"）、项目负责人单人写锁（P0-A-03）、规格协审作者回避死锁（P0-A-04）、阶段决定只能由项目负责人本人办理（P0-A-05）、核心对象被 `CHECK` 锁死在单一状态（P0-A-06）。本报告只在生命周期后果处引用它们。注意：P0-A-01/02 修复之前，中后段很多卡点在生产里根本走不到；本报告的中后段发现是"P0-A-01/02 修好后团队会立刻撞上的下一层"。
>
> **协调人已确定、本报告不再论证**：框架冻结点只是描述（`npi/rules.py` `FreezePoint` 不锁任何对象）；`engineering.bom.revise` 追加新修订且不查冻结/放行状态；各预设冻结点位置不同（作为假设权衡见 P0-B-H3）。
>
> **状态口径**：**confirmed** = 有 file:line 证据且主审亲自读过；标"（子代理查证）"的证据由并行子代理读取、主审抽查了其中关键行。**hypothesis** = 机制或影响需运行验证，写明了验证方法。两类分开列，不混写。

---

## 结论摘要

1. **项目在门禁上可能永远走不完**：带条件通过的"放行类"遗留项（工程/制造/交付签核）在下一阶段按"来源阶段当时绑定的发布包"复核，而已过阶段的绑定改不了、发布包一出新版本旧绑定就失效；最后一个阶段又不许带条件通过。充气泵预设的开模/试模/认证三个阶段默认要求"工程放行签核"，很可能以 UNKNOWN 带条件通过 → 量产评审永远批不了（P0-B-01，P0-B-22）。
2. **冻结的规格不是被构建的规格**：项目与定义的链接永远停在 G0 生成的修订 1；G0 修订被封存，规格只能在修订 2+ 完善并冻结；试制、试产、制造准备、现场反馈、经验规则都要求"等于链接修订"。结果是基于冻结规格的配置开不了试制，团队只能拿 G0 的不完整规格建配置（P0-B-02）。
3. **P272 的 ECN 自批只改了预览**：Python 检查删了，数据库触发器、实施记录、完成记录三处仍禁止提出者批准；提出者过完预览和确认后提交时被库拒绝（23514）。P272 宣称解除的死锁仍在（P0-B-03）。
4. **冻结之后改什么都不需要变更单，下游也不报警**：冻结后可另起规格草稿；变更单没有"定义修订"意图；BOM/配置被替代不会让发布包和量产门禁失效；新试制可选任意旧/新修订；放行引用的测试不要求与放行配置一致；门禁关键成果被宽松的自动匹配（任意 BOM、名称含 dvt、测试用途含"功能/环境"）判为 READY（P0-B-04 至 P0-B-07）。
5. **门禁可以一人一句理由带着 BLOCKED 和红线成果通过**，遗留项默认归负责人本人、因此连一次通知都没有（P0-B-08）。
6. **质量与 CAPA 有两条最自然操作就会触发的永久死路**：归并重复问题后保留的问题永不可操作；措施全部完成时还没定根因，问题永远停在待验证（P0-B-09、P0-B-10）。
7. **中后段几乎所有对象都没有作废/撤回/结束**：ECN 只能"关闭"，复核失败、影响未知、过期都会永久卡住；试制开工后没有终态、授权或资质到期后样件再也交不了测；测试窗口过期卡在 planned；交接退回后请求永远完成不了（P0-B-14 至 P0-B-18）。
8. **项目关不掉，售后没有家**：最后的"项目关闭评审"不看在途问题/CAPA/变更；关闭时在途事项无处置；所有售后记录都必须挂项目，而项目只能由 G0 新建（P0-B-19、P0-B-20）。

---

## 发现总表

| ID | 严重度 | 状态 | 标题 |
|---|---|---|---|
| P0-B-01 | blocker | confirmed | 放行类遗留项在后续阶段可能永远无法满足，最后阶段因此无法通过 |
| P0-B-02 | blocker | confirmed | 项目定义链接永远停在 G0 修订 1，冻结后的规格修订无法被试制/试产/现场反馈使用 |
| P0-B-03 | blocker | confirmed | P272 ECN 提出者自批只在预览生效，提交被数据库与实施/完成校验拒绝 |
| P0-B-04 | major | confirmed | 规格冻结后可不走变更单另起草稿；变更单无"定义修订"意图；未评审草稿成为门禁与重排依据 |
| P0-B-05 | major | confirmed | 配置被替代不会让发布包与量产门禁失效；新试制可选任意修订 |
| P0-B-06 | major | confirmed | 测试证据不绑定被放行/被评审的配置 |
| P0-B-07 | major | confirmed | 门禁关键成果"零录入自动匹配"过宽 |
| P0-B-08 | major | confirmed | 门禁可带 BLOCKED 与红线成果通过，无逐项风险接受；遗留项基本没有提醒 |
| P0-B-09 | blocker | confirmed | 归并重复质量问题后，保留的问题永久不可操作 |
| P0-B-10 | blocker | confirmed | CAPA 措施全部完成但根因未定，问题永久停在待验证 |
| P0-B-11 | major | confirmed | CAPA 措施执行人不可更换；没有"误报/无需措施"关闭 |
| P0-B-12 | major | confirmed | 任务引用的原件被撤回后，任务无法取消、改派、开始或提交 |
| P0-B-13 | major | confirmed | ECN 没有撤回/作废；复核失败、影响未知、过期、生效范围缩小都会永久卡住 |
| P0-B-14 | major | confirmed | 试制开工后没有终态；授权或资质到期后样件永远交不了测 |
| P0-B-15 | major | confirmed | 试制准备度三处永久阻断：pilot 类型、实际配置偏差、历史占用不释放 |
| P0-B-16 | major | confirmed | 测试与验证没有作废/重排：窗口过期卡 planned、运行中不可中止、交接退回后无法完成、复测口径不一 |
| P0-B-17 | major | confirmed | 作业指导改版后制造基线系列无法续版；发布包/基线/发布没有撤回或退役 |
| P0-B-18 | minor | confirmed | 被归并的质量问题仍按"未关闭"计数 |
| P0-B-19 | major | confirmed | 项目关不掉的生命周期后果：关闭评审不看在途，关闭无处置，负责人不可转交 |
| P0-B-20 | major | confirmed | 售后闭环没有落脚点；现场投诉进不了质量问题；经验不回流下一项目 |
| P0-B-21 | major | confirmed | 认证没有证书对象；涉及法规/客户签核的变更被直接拒绝 |
| P0-B-22 | minor | confirmed | 充气泵预设的开模/试模/认证阶段没有专属门禁规则，默认套"工程放行签核" |
| P0-B-23 | minor | confirmed | P272 试制授权单步化与开工原文可选：可接受，范围比决定稿宽但无实害 |
| P0-B-24 | minor | confirmed | G0 至量产移交之间仅有任务、没有可跟踪记录的事项（首件/零件承认、签样、供应商 ECN 通知、售后接收） |
| P0-B-H1 | major | hypothesis | 重排计划改变阶段列表时，阶段解锁按位置错位，未到阶段被无决定删除 |
| P0-B-H2 | major | hypothesis | 测试复审使来源变化后，已生成的质量问题永久 needs_recheck |
| P0-B-H3 | minor | hypothesis | 标准/智能家电/法规安全预设把"认证送样配置冻结"放在 EVT 偏早 |
| P0-B-H4 | major | hypothesis | ECN 图中引用的作业指导改版后，ECN 自身被阻断 |

---

## Part A：已确认发现（confirmed）

### P0-B-01 · blocker · confirmed — 放行类遗留项在后续阶段可能永远无法满足，最后阶段因此无法通过

**证据**
- 带条件通过：BLOCKED 与 UNKNOWN 的检查必须逐条转为下一阶段遗留项（`domain/projects/governance/conditions.py:18,107-148`），最后一个阶段不能带条件通过（`conditions.py:120`）。
- 下一阶段复核遗留项时，重算的是**来源阶段**的门禁，用的是来源阶段当时绑定的发布包：`gate(..., stage=source, reference=body["bindings"][source.id]["release_package"], include_follow_ups=False)`（`governance/service.py:353-358`；`conditions.py:176-205`）。
- 已过阶段的绑定改不了：评审提交只针对当前阶段（`service.py:931-934`），里程碑只能绑当前及以后阶段（`service.py:921-926`）。
- 发布包证据只有在"绑定版本仍是该系列当前版本"时有效（`service.py:117`；`domain/manufacturing/release/service.py:150-159`），否则工程/制造检查回落为 UNKNOWN（`service.py:289-290`）。所以来源阶段没绑包、或包后来出了新版本，这条遗留项就永远是 UNKNOWN。
- 跟进任务遗留项要求由决定时固定的执行人完成（`governance/follow_ups.py:85`）：任务改派或取消后永远是 UNKNOWN。
- 遗留项不能豁免：`work.outcome.waive` 只接受框架里可豁免的条件成果（`service.py:876-882`）；没有关闭遗留项的命令（`core/command_handlers.py` 无相应操作）。

**对真实团队的影响**：典型路径是 EVT/开模时还没有正式发布包，"工程签核"以 UNKNOWN 带条件通过；下一阶段团队装配发布包新版本，旧绑定（或空绑定）永远不会变 READY；遗留项只能一路续带，到量产/项目关闭评审时批不了，只能"退回"。项目在门禁上无法终结，也没有任何人能解开。充气泵预设三个阶段默认要求"工程放行签核"（P0-B-22），会让这条路径成为常态。

**建议改动**：遗留项按 check key 对"当前阶段的当前证据"复核，或允许在遗留项上重新绑定当前发布包版本/新签核；增加具名"关闭/豁免遗留项"（负责人 + 质量或配置的评审角色，写理由）；跟进任务遗留项跟随任务当前执行人；把 tooling/tool_trial/certification 补进门禁规则表（见 P0-B-22）。

---

### P0-B-02 · blocker · confirmed — 项目定义链接永远停在 G0 修订 1，冻结后的规格修订无法被试制/试产/现场反馈使用

**证据**
- G0 立项生成定义修订 1 并封存（`sealed=true`），项目链接固定为 `definition_revision=1`（`domain/categories/preproject/materialize.py:300-312,322-333`；`domain/projects/service.py:469-477`）。全仓没有任何更新 `project_product_links` 的代码或迁移（grep `project_product_links SET`、对 `ProjectProductLink.definition_*` 的写入均为零）。
- 封存修订不能再改条目（`domain/categories/products/definition_items.py:74`），所以 G0 之后完善规格必须生成新修订（`definition_update.py:1-8`）；规格冻结发布的是"最新修订"（`categories/products/freeze.py:39` → `projects/npi/planning.py:45-59`）。
- 试制创建要求工程配置的定义 = 项目链接的定义行，否则 `CONFIGURATION_MISMATCH`（`domain/builds/service.py:57-58`）。试产、制造准备、现场反馈定位、经验规则在数据库或服务层同样要求 `link.definition_id/definition_revision` 精确相等（`domain/manufacturing/trials/native_storage_schema.py:160-162`；`domain/quality/field_feedback/owner.py:145-156`；`domain/knowledge/owner.py:144-149`）。
- 现有测试只覆盖定义修订 1（子代理查证：`tests/builds/test_builds.py:58`）；没有"修订 2 冻结后建试制"的用例。

**对真实团队的影响**：规格冻结（G1 前提，`governance/service.py:751-757`）之后，基于冻结规格建的工程配置开不了试制；团队只能拿 G0 时的不完整规格建配置，系统里被验证、被放行的产品与冻结的规格不是同一份，现场反馈也定位不到项目（进而转不了变更，`change/execution/field_bridge.py:45-52`）。

**建议改动**：规格冻结发布（或 G1 基线批准）在同一事务把项目链接推进到发布修订并留回执；此后链接只随批准的变更前进；所有 `link.definition_*` 精确相等检查改为"等于当前链接修订"。运行复现：G0 → `product.definition.update` → 补齐条目 → review/publish 修订 2 → `engineering.configuration.create`（修订 2）→ `build.create`，预期 `CONFIGURATION_MISMATCH`。

---

### P0-B-03 · blocker · confirmed — P272 ECN 提出者自批只在预览生效，提交被数据库与实施/完成校验拒绝

**证据**
- P272 只删了 Python 里的禁令（`domain/change/control/handlers.py:541-542` 现为注释），未加迁移。
- 库内 `require_change_order_atom()` 仍在 `change.order.approve` 分支拒绝 `requester_id = actor_id`（`migrations/schema_s0_0808.py:1179`，位于 `SCHEMA_SQL`，由 `migrations/versions/s0_0808_native_change_completion.py:23-24` 应用）；该函数挂在 `change_approval_records` 的延迟约束触发器上；此后没有迁移再定义它（grep 只命中 `schema_s0_0001/0717/0808` 与 `versions/s0_0424`）。
- 即使库内放行，后续两步仍会拒绝：实施记录要求所有批准人 ≠ 提出者（`change/implementation_owner.py:514`），完成/履行要求批准原子的 actor ≠ 提出者（`change/controlled_owner.py:996`）。
- P272 的两个测试都只跑 FakeHost/内核，不碰真实 PG（`tests/change/control/test_change_control.py` 的 `test_p272_requester_with_discipline_can_self_approve...`；`tests/change/execution/test_change_order.py`）。

**对真实团队的影响**：提出 ECN 的唯一合格工程师按 P272 的说法可以自批，实际是走完预览和两步确认后在提交时失败（23514），P272 要解决的小团队死锁仍在，而且失败点更晚、更难理解。

**P272 第 1 项的业务判断（问题 4）**：P272 想保留的控制是：核心 T2 具名两步确认、专业职责与资格（`handlers.py:88-103`）、批准有效期、完整回执；独立复核人不能是提出/批准/实施/测试执行者且须有质量职责（`handlers.py:330-336`）。会失去的是：变更策略强制工程 + 制造两专业（`handlers.py:124-131`），而批准只防"同专业重复"（`handlers.py:543-544,564`），所以同时有两种职责的人可以一个人提出并批准全部专业；独立复核又必须晚于全部实际生效（`handlers.py:340-346`），第二个人第一次看到它时变更已在 ERP/MES 生效；批准记录没有自批标记，变更领域不发任何通知（`domain/change` 无 notifications 调用；项目动态只显示"批准了变更"，`projects/activity_catalog.py:562,819`）。

**建议改动**（二选一，先拍板）：
- 做完 P272，但用更窄的规则：只有项目内没有其他具备该专业职责的在职成员时，提出者才可自批；提出者最多自批一个专业，另一专业须他人；批准记录写 `self_approved=true` 并强制理由；自批时通知项目负责人（负责人即本人时通知质量）。然后用新迁移重定义 `require_change_order_atom()`，同步改 `implementation_owner.py:514` 与 `controlled_owner.py:996`，加真实 PG 用例。
- 或撤回 P272 第 1 项和它的文案，按上面的"唯一合格者"例外单独设计。

---

### P0-B-04 · major · confirmed — 规格冻结后可不走变更单另起草稿；变更单无"定义修订"意图；未评审草稿成为门禁与重排依据

**证据**
- `product.definition.update` 拒绝已发布父修订，并提示"冻结后的修改须走变更单"（`categories/products/definition_update.py:61-66`）。但 `product.definition.draft` 的 `inherit_parent` 模式（`core/command_handlers.py:232`，T0）只查父修订存在、版本一致、无更新修订，不查是否已发布（`categories/products/definition_inherit.py:71-117`）；完整草稿模式同样不查（`categories/products/definitions.py:39-114`）。
- 变更单的意图只有新工程配置、新制造配置、新试制、新测试、ERP/MES 生效（`schemas/change_control/contracts.py:207-216`），实施产出只认两种配置（`change/implementation_owner.py:154-161`）。提示里的"走变更单"走不通。
- `current_definition` 取最新修订，不分草稿还是已发布（`projects/npi/planning.py:45-59`）。后果：当前阶段的"规格冻结"成果立刻变 UNKNOWN（`governance/npi_outcomes.py:415-431`，这一点可见性是对的）；重排计划用草稿的风险属性重算路径、阶段、成果（`npi/planning.py:505-506`；`npi/rules.py:272-302`）；G1 基线批准被阻（`governance/service.py:751-757`）。

**对真实团队的影响**：任何有写权限的成员都能在冻结后开新草稿，冻结状态被"撤回"而没有人批准。若草稿把电池、压力腔等属性写成"否"，重排后的计划会去掉红线成果（安规 FMEA、认证报告、电池运输认证），还可能切到轻量路径、去掉 DVT。

**建议改动**：从已发布修订继承必须引用一个已批准（至少已登记）的变更请求；变更单增加 `new_definition_revision` 意图；门禁与计划依据改用"最新已发布修订"，草稿单独显示为"冻结后修订进行中"。

---

### P0-B-05 · major · confirmed — 配置被替代不会让发布包与量产门禁失效；新试制可选任意修订

（协调人已确认 BOM 修订不查冻结；本条看下游后果。）

**证据**
- 发布包钉住定义、工程配置、制造配置、BOM 的精确修订（`manufacturing/release/material_owner.py:340-363`），这是对的。但它只给作业指导/控制计划系列（`:462`）、制造基线发布（`:498`）、测试/问题/变更当前指针（`:512-526`）、试产（`:576`）登记了"系列当前性"水位；BOM、工程配置、制造配置系列没有登记（`:414-472`），这三类在库里根本没有当前指针表（`builds/configurations/models.py:51-71`，子代理查证）。所以出现新 BOM/新配置后（不管是否经过变更单），发布包仍为 `applicability=current`，门禁工程/制造检查仍 READY（`governance/service.py:117`），"首批量产放行"成果也仍 READY（`governance/npi_outcomes.py:205-244`）。
- 试制只校验工程配置用了项目链接定义、制造配置挂在该工程配置下（`builds/service.py:37-80`），不查是否为系列最新、是否已被已批准变更替代、是否已放行。BOM/配置状态在库里恒为 `draft`（`builds/configurations/models.py:25`），没有"已放行/已冻结"可查。
- 变更生效对开发试制只登记"在明确的继任 Build 中实际采用"，明确不推断任何切换（`change/build_adoption.py:1-5,23-25`）。

**对真实团队的影响**：ECN 批准实施后，仍可在旧配置上开 PVT/试产；量产门禁对已被替代的旧放行仍显示 READY；系统不会提示"放行的东西已经不是正在做的东西"。

**建议改动**：给 BOM/工程/制造配置系列加当前指针，发布包登记其水位，系列前进即 `needs_recheck`；`build.create` 对"已被已批准变更替代"的修订阻断或要求显式例外理由；冻结点所在阶段通过后（或系列已有放行决定后）的新修订必须引用变更请求。

---

### P0-B-06 · major · confirmed — 测试证据不绑定被放行/被评审的配置

**证据**
- 发布包所选测试只校验快照完整性、Build 修订和项目范围（`manufacturing/release/material_owner.py:528-558`），不校验测试所在 Build 的实际配置是否等于发布包的工程/制造配置；只有批次做了这项校验（`:440-454`）。
- 放行政策只判测试的生命周期状态，不看结果（`manufacturing/release/policy_rules.py:137-153`，注释明写）。
- 阶段指标可绑定本项目任意测试结果，候选不按 Build 类型或配置过滤（`governance/metrics.py:80-125`）；指标也不进入门禁聚合（`governance/service.py:382-388`）。

**对真实团队的影响**：DVT/PVT 放行可以引用 EVT 或旧设计上通过的测试，审批人看不到"这份测试不是这个配置测的"；指标未达标也不影响门禁状态。

**建议改动**：发布包为每条测试给出"测试配置 vs 放行配置"差异，不一致时逐条填写沿用理由（相似性/影响分析）并在审批视图显著标注；指标候选默认只列与当前阶段 Build 类型、当前配置一致的结果；指标 unmet 至少进入门禁 READY_WITH_CONDITIONS。

---

### P0-B-07 · major · confirmed — 门禁关键成果"零录入自动匹配"过宽

**证据**（`domain/projects/governance/npi_outcomes.py`）
- `bom_v1` / `initial_bom_suppliers`：本型号任何一版有行的 BOM 即 READY，不限本项目，也不看供应商信息（`:30-52`）。
- `dvt_samples`：任一已开工 Build 只要是试模类型、或有前轮（`previous_build_id`）、或名称/用途含 "dvt" 即 READY（`:54-100`）。EVT 第二轮也算 DVT 样机。
- `performance_report` / `reliability_report` / `software_test_report`：本项目任一最终通过的测试，只要用途、标题或条目含"功能""环境""app""协议"等关键词即 READY（`:246-361`），不看 Build 阶段与配置；之后的失败也不撤销（子代理查证 `:296-319`）。
- `work_instructions`：本项目有任一作业指导即 READY（`:186-203`）。

**对真实团队的影响**：门禁看板显示成果齐备，实际的报告、样机或 BOM 并不存在或不属于本阶段。与 P0-B-08 叠加，负责人可以在"全绿"下推进。

**建议改动**：自动匹配只作为"候选证据"，需成果负责人一次具名确认（可一键）；匹配范围限定本项目、本阶段对应的 Build 类型和当前配置；去掉名称关键词规则，改用显式标签；后续失败撤销已匹配的通过。

---

### P0-B-08 · major · confirmed — 门禁可带 BLOCKED 与红线成果通过，无逐项风险接受；遗留项基本没有提醒

**证据**
- 带条件通过时，BLOCKED 与 UNKNOWN 处理方式相同（`governance/conditions.py:18`），每项填负责人和日期即可（`:107-148`）；决定理由只要不少于 3 个字（`governance/schemas.py:19`）。
- 红线成果（充气泵的 `safety_fmea`、`certification_report`、`battery_transport_certification`）不可豁免（`npi/rules.py:60-61`），却可以作为遗留项一路续带到最后阶段。
- 评审提交与决定都由项目负责人本人办理（`governance/service.py:818` → `projects/service.py:51`；谁来决定见 P0-A-05）。
- 遗留项负责人默认就是项目负责人（`conditions.py:95`），而通知会跳过决定人本人（`governance/service.py:1153-1167`）。所以默认遗留项一条通知都不发；到期不进"我的工作"，健康度的逾期只统计任务（`governance/service.py:401-437`）。

**对真实团队的影响**：已知失败（例如安规测试 BLOCKED）可以由一个人、一句理由带进下一阶段，模具和物料继续投入；遗留项过期也没有人被提醒。

**建议改动**：BLOCKED 项与红线成果带条件通过时，要求逐项写风险接受说明，并由第二位具名人（质量或配置的阶段评审角色）会签；遗留项到期进入负责人"我的工作"并计入健康度。

---

### P0-B-09 · blocker · confirmed — 归并重复质量问题后，保留的问题永久不可操作

**证据**：归并把目标问题置为 `needs_recheck=True`（`domain/quality/issues/handlers.py:356`）。此后所有动作都因 RECHECK_REQUIRED 失败（`handlers.py:120-121`；`quality/followup/service.py:314-315`）。唯一能清除它的 `quality.issue.recheck` 没有登记写入档位（`core/command_handlers.py` 无此操作，`tier_of` 拒绝），库内操作检查也排除了它（子代理查证 `migrations/schema_s0_0884.py:16`）。仓库测试断言归并后没有可用动作（子代理查证 `tests/quality/execution/test_transactions.py:198-231`）。

**对真实团队的影响**：同一现场故障多次上报，合并后反而谁也处理不了：不能分诊、不能立 CAPA、不能关闭，问题永远计为"未关闭"。

**建议改动**：登记 `quality.issue.recheck`（单步 T1，质量职责），或把重核并入分诊；被归并的源问题显示为终态（P0-B-18）。

---

### P0-B-10 · blocker · confirmed — CAPA 措施全部完成但根因未定，问题永久停在待验证

**证据**：完成措施不要求已有根因，全部完成即转为 `awaiting_verification`（`quality/issues/handlers.py:434-454`）；根因只能在 `actioning` 状态决定（`handlers.py:384-386`；库内 followup 函数同样要求前态为 actioning，子代理查证）；有效性判定和验证锚点都要求有根因（`quality/capa_effectiveness/service.py:178-185`；子代理查证 `quality/capa/anchor_storage.py:229-247`）。页面只提示"全部完成后不能补办根因"（`quality/followup/service.py:891`）。

**对真实团队的影响**："措施都做完了，先点完成"是小团队最自然的操作，做了之后这个问题再也关不掉。

**建议改动**：最后一项措施完成前强制已有根因；或允许在 `awaiting_verification` 补办根因。

---

### P0-B-11 · major · confirmed — CAPA 措施执行人不可更换；没有"误报/无需措施"关闭

**证据**：CAPA 草稿续版只能改措施文本（`quality/issues/handlers.py:398-414`）；完成必须由原执行人本人办理（`handlers.py:124-128,441-445`）；关闭只能通过有效性判定，条件是完整 CAPA、观察期结束、一位没有执行过任何措施的质量职责人员，以及独立的适用性复核（`quality/capa_effectiveness/service.py:178-210`）。

**对真实团队的影响**：执行人离职或换岗，问题永远停在处理中；误报的测试失败要编一个 CAPA 才能关；质量只有一个人、而他亲自做过措施时，问题关不掉。

**建议改动**：增加"改派措施执行人"（负责人或质量，T1）与"无效问题/无需措施关闭"（质量 T1 + 理由）；小团队允许负责人或任一非执行人的质量人员判定有效性。

---

### P0-B-12 · major · confirmed — 任务引用的原件被撤回后，任务无法取消、改派、开始或提交

**证据**：除验收外，所有任务操作都重核任务来源（`projects/work/service.py:231-232`），要求原件仍为 active（`projects/work/owner.py:305`）。库内对新任务版本有同样检查（子代理查证 `projects/work/storage_schema.py:129-138`）。而撤回已在用的原件是允许的（子代理查证 `originals/source_withdraw.py:1-9,170`）。

**对真实团队的影响**：上传错文件再撤回，引用它的任务全部锁在看板上，连取消都不行。

**建议改动**：取消与改派跳过来源检查，保留审计注记；或撤回原件时列出受影响任务，允许去掉该来源。

---

### P0-B-13 · major · confirmed — ECN 没有撤回/作废；复核失败、影响未知、过期、生效范围缩小都会永久卡住

**证据**（子代理查证，带 [rv] 的为子代理复读；主审抽查了状态集与 `handlers.py:529-566`）
- 状态只有 draft/analysis/review/approved/implementing/verifying/closed，终态只有 closed（`schemas/change_control/contracts.py:10`；库 CHECK `migrations/schema_s0_0808.py:1764`）。`change.request.revise` 与 `change.recheck` 只存在于处理器映射（`change/control/handlers.py:41,46`），没有在 `core/command_handlers.py` 登记，也被库内操作 CHECK 排除（`schema_s0_0808.py:1771-1776`）；漂移后 `_require_current` 阻断所有步骤（`handlers.py:239-242`）。
- 有未知影响时仍可准备变更单（只要求已知对象有处置，`handlers.py:494-496`），但批准拒绝任何未知（`:533-536`），而影响重算只允许在 draft/analysis（`:448`）。
- 关闭要求最近一次复核为 pass（`handlers.py:748-753`）；复核失败后不能回到实施（`:571`，`:599-610`）。
- 策略 `valid_until` 必填（`change/controlled_schemas.py:58`）；过期后不能重新批准（`APPROVAL_ALREADY_RECORDED`，`handlers.py:543-544`，加 `order_store.py:122` 唯一键）。
- `fully_effective` 要求所有计划批次都生效（`change/control/rules.py:243-255`），报废批次无法从范围中去掉。

**对真实团队的影响**：放弃的、复核失败的、过期的、影响没查清就提交的 ECN 都永远挂在"进行中"；变更被现场撤回或重做时系统没有办法表达。

**建议改动**：增加终态 `withdrawn`/`superseded`（具名 + 理由）；登记 recheck/revise；复核失败回到 implementing；允许从 review 重算影响；允许具名缩小生效范围；过期后允许同专业重新批准（新批准取代旧批准）。

---

### P0-B-14 · major · confirmed — 试制开工后没有终态；授权或资质到期后样件永远交不了测

**证据**
- `builds.status` 恒为 `planned`（`builds/models.py:82`），没有 close/complete/abort/cancel 操作（`core/command_handlers.py`）。
- 开工后的当前性按实时数据复核：授权 `valid_until`，以及签字人专业事实（必须是同一修订且在有效期内）（`builds/start/service.py:1140-1175`；`builds/start/current.py:36-48`）。任何续期或到期都会转为 needs_recheck/需停止，无法清除：不能二次开工（`BUILD_ALREADY_STARTED`，加唯一键），开工后不能重评或重新授权（子代理查证 `start/service.py:721-724,767-768`）。
- 样件交接与排测要求 `execution_qualification == "limited_current"` 且不需停止（`verification/handoff/service.py:539-540,559-560`）。

**对真实团队的影响**：一次短试制之后往往有几周的 EVT 测试；期间签字人资质续期或授权到期，已经做出来的样件就再也交不了实验室、排不了测试。（专业事实目前在生产无入口，见 P0-A-01；修好后此问题立即出现。）

**建议改动**：下游交接/排测使用开工时固定的资质（`start/current.py:39-42` 已有 `retained` 路径）；增加 `build.close` / `build.abort`（具名 + 理由），关闭后释放占用（见 P0-B-15）。

---

### P0-B-15 · major · confirmed — 试制准备度三处永久阻断：pilot 类型、实际配置偏差、历史占用不释放

**证据**
- `build.create` 接受 `type='pilot'`（`builds/models.py:83`），但只有 prototype/tool_trial 能成为授权候选（`builds/start/rules.py:53`），pilot 还会加一条不可豁免的硬 UNKNOWN 检查"量产试运行的真实制造基线端口未接通"（`rules.py:96-111`）。pilot 轮次能建不能授权、不能开工。
- 实际配置与计划配置有任何偏差，都会永久阻断该轮（子代理查证 `start/service.py:330-345`，开工后 `:1165`），没有"接受偏差"的决定。
- 物料占用汇总累计历史上所有占用，不按时间窗（子代理查证 `migrations/versions/s0_0403_physical_capacity_summary.py:40-47`；`builds/operational_facts/service.py:640-697`），而占用表只追加。

**对真实团队的影响**：充气泵的"试产"若按 pilot 类型建轮次会卡死；EVT 用了替代料，该轮次直接冻结；EVT/DVT/PVT 下来累积"幻影缺料"，后面的轮次显示 BLOCKED。

**建议改动**：在基线接通前，`build.create` 直接拒绝 pilot（或给出替代路径）；增加具名"接受配置偏差"决定；占用随轮次关闭/开工结束释放，汇总只计在途占用。

---

### P0-B-16 · major · confirmed — 测试与验证没有作废/重排：窗口过期卡 planned、运行中不可中止、交接退回后无法完成、复测口径不一

**证据**
- 新测试运行必须计划未来窗口（`verification/launch/service.py:982-983`），开测时当前时间必须在窗口内（`:995-996`）；计划被库触发器冻结，没有取消或重排。窗口错过即永久停在 `planned`。
- 运行中只能通过覆盖全部样件 × 条目的最终导入结束（子代理查证 `verification/results/schemas.py:57`；`verification/handlers.py:641-645`）；`invalid` 结果在代码里声明但无法产生、库内也禁止（子代理查证 `contracts.py:185`）。做坏的测试无法作废，其失败照样计数。
- 交接只能从 draft 发起（`verification/handlers.py:410-411`），退回只追加记录；完成要求已接收覆盖等于发起覆盖（`:737-741`）。一件样品被退回，请求永远完成不了。
- 请求到 reported 后拒绝新运行（子代理查证 `launch/service.py:976`），复测要新开整张请求；在此之前同一组合的重叠运行都计数；门禁成果取任意一次通过、忽略之后的失败（P0-B-07）。

**对真实团队的影响**：实验室排期一变、样品一出问题、测试一做错，相关请求和运行就永久挂着，失败结果还继续污染质量问题与指标。

**建议改动**：测试运行增加取消/重排（未开测）与中止/作废（运行中，具名 + 理由）；交接退回后允许重新发起；每个样件 × 条目保留"当前结果"指针，所有消费方只读它。

---

### P0-B-17 · major · confirmed — 作业指导改版后制造基线系列无法续版；发布包/基线/发布没有撤回或退役

**证据**
- 制造基线在任一子文档不是当前版本时转为 needs_recheck（`manufacturing/baseline/service.py:486-496`）；续版要求前一版仍为 current（`:676`）。所以每次作业指导/控制计划改版都迫使新开一个基线系列，旧系列及其发布一直显示为"当前"（子代理查证 `publication_service.py:571-589`）。
- 发布包、基线系列、制造发布都没有驳回、撤回或退役操作（`core/command_handlers.py` 无相应命令）；行不可变（子代理查证 `manufacturing/release/storage_schema.py:401-405`）；续版只能由系列负责人办理（发布包负责人检查只在 Python，子代理查证 `release/service.py:225-231` 与库 `storage_schema.py:122`）。

**对真实团队的影响**：量产前后的工艺小改会让基线系列越开越多，旧的仍显示有效；批错的发布包只能等负责人重新装配，负责人不在则整个系列冻结。（发布政策缺入口、放行目前不可能，见 P0-A-02。）

**建议改动**：允许从系列当前版本（即使 needs_recheck）续版；增加具名退役/取代；发布包允许质量或项目负责人代为续版。

---

### P0-B-18 · minor · confirmed — 被归并的质量问题仍按"未关闭"计数

**证据**（子代理查证）：归并只给源问题设 `merged_into`，其状态保持 open/triaged；放行遗留项候选不过滤它们（`manufacturing/release/choices.py:129-140`）；周报"新开"计入它们，但它们永远不会被计为关闭（`projects/cockpit/weekly.py:90-118`）。

**对真实团队的影响**：问题数字虚高，放行遗留项候选里混着已合并的问题。

**建议改动**：归并后显示为终态"已合并"，所有计数与候选按 `merged_into` 过滤。

---

### P0-B-19 · major · confirmed — 项目关不掉的生命周期后果：关闭评审不看在途，关闭无处置，负责人不可转交

（项目状态被 `CHECK` 锁死在 active 由 P0-A-06 覆盖，本条只看后果。）

**证据**
- 没有项目关闭/取消/暂停/转交负责人的命令（`core/command_handlers.py`）；"已完成"只是全部阶段通过后推导出的显示标记（`governance/service.py:646`）。
- 最后阶段（`mp`，"项目关闭评审"）门禁只看工程/制造/交付签核与成果（`governance/rules.py:13`；`service.py:231-393`），不查本项目未关闭的任务、质量问题、CAPA、ECN、外部等待、试制、测试；发布包遗留项是可选的（子代理查证 `manufacturing/release/choices.py:130-153`）。
- 没有代码在创建后写 `Project.owner_id`（子代理查证），而分派、修订任务都要求项目负责人（子代理查证 `projects/work/service.py:324-330`）。
- 逾期任务升级规则对所有项目常开，不能按项目关闭（子代理查证 `domain/automations/templates.py:3-5`）。

**对真实团队的影响**：已移交或被砍的项目永远在"在办"里，逾期提醒和自动化持续触发；带着未关的 CAPA/ECN 也能通过最后评审，而且没人看见；PM 离职后没人能分派或取消任务。

**建议改动**：`project.close`（完成/取消/暂停，T2 + 理由）与 `project.reopen`；关闭前列出全部在途项，逐项选择取消、转交或移入售后容器（P0-B-20）；最后阶段门禁增加"在途问题/CAPA/ECN/等待"检查；增加负责人转交；关闭时暂停项目的自动化，并发出 `project.closed` 事件（经验提炼规则正在等这个事件，子代理查证 `agent/memory/distillation.py:69-71`）。

---

### P0-B-20 · major · confirmed — 售后闭环没有落脚点；现场投诉进不了质量问题；经验不回流下一项目

**证据**
- 质量问题、ECN、试制、验证、放行都必须挂 `project_id`（子代理查证 `quality/execution/models.py:39`；`change/execution/models.py:21`；`change/order_store.py:75`）。项目只能由 G0 产生，而 G0 总是新建型号或变体（`projects/service.py:440-466`；子代理查证 `categories/preproject/materialize.py:159-181`）。
- 创建质量问题必须来自测试运行的测量和失败事件（`schemas/quality_issues/contracts.py:162-166`），CAPA 必须挂在问题上。现场反馈的后续结果必须属于同一项目（`quality/field_feedback/service.py:137-148`）。
- NPI 计划只读品类知识（`projects/npi/planning.py:211-227`）；设计规则必须挂项目（`knowledge/models.py:283-286`），不进入下一个立项或计划的上下文（子代理 grep）。

**对真实团队的影响**：量产后的退货、投诉和运行中变更只能塞回旧 NPI 项目（现在之所以可行，恰恰是因为项目关不掉，与 P0-B-19 的修复冲突）；为一台退回的充气泵做 CAPA，得先编一个试制和测试；下一代立项看不到上一代的现场问题和设计规则。

**建议改动**：为型号/变体增加"持续工程"容器（无需 G0 的轻量项目类型），问题、CAPA、ECN 挂在那里；允许已定位配置的现场反馈直接建质量问题；派生立项指定父型号时，把父型号的设计规则和未关闭的现场问题带入立项与计划上下文。修 P0-B-19 之前先定这里，否则关项目会让售后无处可去。

---

### P0-B-21 · major · confirmed — 认证没有证书对象；涉及法规/客户签核的变更被直接拒绝

**证据**：认证只以任务和附件存在（充气泵预设 `inf_cert_submit`、`inf_cert_battery`，子代理查证 `npi/starter.py:2059-2131`），没有记录证书号、标准（UN38.3、IEC 62133、CE、FCC）、市场、覆盖配置、实验室或有效期的对象。需要法规或客户专业签核的变更策略会被直接拒绝（`change/disciplines.py:11-25`），因为专业签核角色只有工程/质量/制造/知识（子代理查证 `builds/professional_authority/schemas.py:42`）。认证阶段门禁默认只看"工程放行签核"（P0-B-22）。

**对真实团队的影响**：换电芯会让电池运输和安规认证失效，但系统既不知道有哪些证书，也无法为这类变更建单。

**建议改动**：增加证书记录（挂型号/变体，含标准、市场、实验室、有效期、覆盖配置）和法规签核角色；变更影响分析把"影响证书覆盖的配置"列为已知影响；认证阶段门禁检查证书。

---

### P0-B-22 · minor · confirmed — 充气泵预设的开模/试模/认证阶段没有专属门禁规则，默认套"工程放行签核"

**证据**：门禁规则表只有 concept/planning/design/evt/dvt/prototype_validation/pvt/mp（`governance/rules.py:5-29`）；未知阶段的规则和进入规则都默认为 `["engineering"]`（`governance/service.py:138-139`）；充气泵阶段为 planning/design/tooling/tool_trial/certification/pvt/mp（`npi/starter.py:1816-1822`）。

**对真实团队的影响**：开模（T0）评审要求一个经工程放行签核的发布包，认证评审不看证书；这三个阶段几乎必然带 UNKNOWN 通过，从而触发 P0-B-01。

**建议改动**：为 tooling（T0 首样、DFM 关闭）、tool_trial（T1 签样、外观限度样）、certification（证书/报告）定义专属检查，或允许框架自带阶段规则。

---

### P0-B-23 · minor · confirmed — P272 试制授权单步化与开工原文可选：可接受，范围比决定稿宽但无实害

**证据与判断（问题 4 的第 2、3 项）**
- 授权：`build.engineering.authorize` / `build.manufacturing.authorize` 按操作整体并入简化 T2（`core/command_handlers.py:111-114`），对 Build 类型不加区分，而 P272 文案只说"内部原型/试模"。核心 T2 与简化的区别只是**同一人**多一次确认（`core/service.py:1043-1065`），本来就不是第二人。保留的控制：具名本人、用途限定的专业职责和有效资格（`builds/start/service.py:242-265,621-660`）、两项批准绑定同一当前评估（`:500-530`）、有效期覆盖执行窗口。pilot 类型本来就不能授权（P0-B-15），所以"范围更宽"目前没有实际后果。
- 开工：仍要求具名、制造职责、在窗口内、不早于两项批准、不在未来、必填理由（`builds/start/rules.py:240-252`；`builds/start/schemas.py:132-133`）。失去的只是一行本人自写的 5 键 JSON，证据价值本来就很低。

**建议改动**：保持现状；P0-B-15 修好 pilot 后，可只对 pilot 或面向客户用途的轮次恢复两步确认；开工允许附任意照片或产线记录（可选），视图上标"无原文依据"。

---

### P0-B-24 · minor · confirmed — G0 至量产移交之间仅有任务、没有可跟踪记录的事项

**证据**（子代理逐项 grep `core/command_handlers.py` 与领域目录）
- 首件检验与零件承认：试产准备度要求 `first_article` 引用（子代理查证 `schemas/manufacturing_trials/contracts.py:120`），但没有任何操作或表能产生它；`supply.alternate.approve` 只对单一 Build 批准替代料，没有合格供应商或零件承认记录。
- 模具 T0/T1 与签样/限度样：试模记录有了（`manufacturing/tool_trials/schemas.py:23-77`，子代理查证），样件有保管人与位置，但不能把样件标为签样/限度样，模具验收只是任务结果。
- 供应商 ECN 通知：变更实施意图里没有"通知供应商并取得确认"（`schemas/change_control/contracts.py:207-216`），只能用外部等待代替。
- 售后接收与备件：grep 售后、备件、保修、退货（中英文）为零；"移交"只有制造放行和 ERP/MES 回执。

**对真实团队的影响**：这些是小厂天天在 Excel 和微信里追的事，系统里只有勾选任务，门禁看不到。

**建议改动**：按价值排序补轻量记录：签样/限度样标记（挂样件）> 供应商 ECN 确认（复用外部等待，加 ECN 引用）> 首件/零件承认 > 售后接收清单。都不需要替代 ERP/MES（不可协商项 6）。

---

## Part B：待验证假设（hypothesis）

### P0-B-H1 · major · hypothesis — 重排计划改变阶段列表时，阶段解锁按位置错位，未到阶段被无决定删除

**已确认的机制**：计划变化时，`effective_state` 保留已过阶段和当前阶段，未到阶段换成新计划的阶段；新计划里没有的未到阶段直接消失（`governance/service.py:160-228`，`:201-216`）。轻量路径会去掉 DVT、把 EVT 换成样机验证（`npi/rules.py:279-292`）。而任务能否开始由 `stage_closed` 按"新计划阶段列表的前 position+1 个"判断（`npi/execution.py:91-99,451-463`；`projects/work/service.py:466-473`）。

**假设的影响**：项目在 EVT 时重排并切到轻量路径（或框架升级改变阶段顺序），新列表第 position 个是 `prototype_validation`；EVT 任务会被判为"属于后面的阶段"而不能开始，`prototype_validation` 任务被提前解锁，DVT 门禁在没有任何 T2 决定的情况下消失。

**如何确认**：用 stage_gated 激活的完整路径项目，在 EVT 阶段通过定义草稿把 PATH_FIELDS 全部写成"否"并重排计划，然后检查 EVT 任务的 `work.task.start` 和阶段列表。

**建议**：重排删除未到阶段时，要求负责人在计划差异里显式确认并留痕；`stage_closed` 按阶段 key 和 `effective_state` 计算，不按位置。

### P0-B-H2 · major · hypothesis — 测试复审使来源变化后，已生成的质量问题永久 needs_recheck

**依据**（子代理查证）：失败测量的来源变化时，问题视图转为 needs_recheck 并关闭所有动作（`quality/execution/service.py:1001-1024`），而能清除它的重核命令不存在（同 P0-B-09）。

**如何确认**：对一个已生成问题的测试运行办理 `test.run.review`，再读该问题的可用动作。

### P0-B-H3 · minor · hypothesis — 标准/智能家电/法规安全预设把"认证送样配置冻结"放在 EVT 偏早

**依据**：标准冻结点 `cert_sample_freeze` 在 EVT（`npi/starter.py:52-58`），充气泵预设放在试模（`:1834-1840`）。常见 NPI 做法是安规、EMC、射频的正式送样使用量产意图模具和 DVT 样机，EVT 只做预测试；但电芯级认证（UN38.3、IEC 62133）只依赖电芯和保护板，可以更早冻结。充气泵预设（T1 签样件之后冻结送样配置，紧接认证阶段）与这一做法一致。冻结点目前只是描述，影响限于 AI 上下文和团队预期。

**如何确认**：与试点团队核对实际送检时间点和实验室对样机来源的要求；核对智能家电（射频）类是否在 DVT 才送 FCC/CE RED。

**建议**：标准预设拆为 `cert_precompliance`（EVT）与 `cert_sample_freeze`（DVT）；电池类单列 `cell_cert_freeze`（可在 EVT）。

### P0-B-H4 · major · hypothesis — ECN 图中引用的作业指导改版后，ECN 自身被阻断

**依据**（子代理）：ECN 图按当前指针复核所引用对象（`change/order_service.py:540-541`），作业指导出新版本后当前性校验失败，而 ECN 没有 recheck（P0-B-13）。

**如何确认**：把作业指导 r1 放进 ECN 图，登记 r2，再办理 `change.effectivity.record`。

---

## 附录 A：按问题作答

### 问题 1：冻结的端到端执行
- **规格冻结之后**：`product.definition.draft` 的继承模式可以从已发布修订直接开新草稿，不需要变更单（P0-B-04）；变更单本身不能产出定义修订（P0-B-04）；项目链接从不跟随冻结修订，所以冻结规格也无法被构建（P0-B-02）。
- **设计/3D、DVT 设计、PVT BOM 与 SOP 冻结之后**：`engineering.bom.revise`、`engineering.configuration.create`、`npi.process.revise`、`npi.work_instruction.record`、`npi.control_plan.record`、`npi.manufacturing_baseline.record` 都是 T1 追加修订（`core/command_handlers.py:119-214` 的 T1 集合），不查冻结点、阶段、放行状态，也不要求变更单；只有 `npi.manufacturing_baseline.publish` 与 `release.*.approve` 是核心 T2。变更单流程是可选的。
- **下游会不会悄悄受影响**：没有发现"引用当前/最新"的旁路。Build、测试、验证请求、发布包、制造基线都钉 id + 修订（`builds/models.py:27-85`；`release/material_owner.py:340-363`；制造基线 `baseline/models.py:177-191`，子代理查证），已发布定义行在库内不可变（`migrations/versions/s0_0910_definition_freeze.py:19-29`），变更实施产出必须是批准之后、由实施人创建的直接后继（`change/implementation_owner.py:426-488`）。问题在另一个方向：
  - 新 Build 可选任意旧/新修订（P0-B-05）；
  - 配置被替代不会让发布包和门禁失效（P0-B-05）；作业指导/控制计划改版则会让基线和发布包转为 needs_recheck（正确，但基线随后无法续版，P0-B-17）；
  - 放行和指标引用的测试不要求与配置一致（P0-B-06）；
  - 门禁关键成果被宽松匹配判为 READY（P0-B-07）。

### 问题 2：阶段门禁
- **跳过阶段**：决定只能让 position 加 1（`governance/service.py:1094-1101`），不能直接跳；但重排计划可以在没有决定的情况下删除未到阶段（P0-B-H1）。
- **倒退**：没有倒退。"退回"只清空评审（`service.py:1094-1101`），撤回仅限 AI 起草、基线前的阶段设置（`npi/withdrawal.py:160-177`）。硬件常见的"回到 EVT2"可以用同阶段多轮 Build 表达，不构成问题。
- **在 UNKNOWN 下通过**：可以，这是 P251/D820 的设计；BLOCKED 和红线成果也可以，没有逐项风险接受（P0-B-08）。
- **卡在非终态**：会。放行类遗留项不可满足，最后阶段批不了（P0-B-01）；走完全部阶段后项目也没有终态（P0-B-19）。
- **遗留项是否在下一阶段复核**：复核了，但对象错了：复核的是来源阶段、用的是来源阶段冻结的绑定，所以对放行类检查实际上无法满足（P0-B-01）。条件到期没有提醒（P0-B-08）。
- **评审依据变化**：提交后依据有变时，决定人必须看过差异、按当前依据决定（`service.py:972-984`），这一点设计得当。

### 问题 3：状态机速查（详表见附录 B）
需要拍板的是 P0-B-09/10/11（质量与 CAPA）、P0-B-13（ECN）、P0-B-14/15（Build）、P0-B-16（测试与验证）、P0-B-17（发布与基线）和 P0-B-19（项目）。共性是：除任务外，没有一个对象有作废/撤回/取代的路径，取代只体现为修订链加当前指针。

### 问题 4：12-10 规则放宽（P270–P272）
- **ECN 提出者自批**：没有生效，提交被库拒绝（P0-B-03）；若要做完，用"唯一合格者"的更窄规则，加自批标记、理由与通知。
- **`build.start` 原文可选**：可接受（P0-B-23）。
- **试制授权单步化**：可接受，失去的只是同一人的二次确认（P0-B-23）。
- **P270 相关**：`work.outcome.waive` 降为单步 T1 后，红线成果仍不可豁免（`npi/rules.py:60-61`），风险可控；红线可以带条件延后的问题见 P0-B-08。

### 问题 5：生命周期完整性
项目不能关闭或归档，在途事项没有处置（P0-B-19）；售后没有落脚点，经验不回流（P0-B-20）；认证和法规缺对象（P0-B-21）；其余没有记录的事项见 P0-B-24。

---

## 附录 B：状态机详表（代码与库内守卫）

> 子代理按代码与最新迁移整理，主审抽查了带"✓"的行。"库守卫：无"表示状态只由 Python 检查。

**项目**：状态只有 `active`（`projects/models.py:91` ✓）；"已完成"仅为推导（`governance/service.py:646` ✓）；没有关闭/取消/归档/转交命令。

**任务（`work_task_versions`）**：proposed、assigned、accepted、in_progress、submitted、completed、cancelled（`work/schemas.py:27`；库 `work/models.py:219,242`）；终态为 completed、cancelled。没有存储的"受阻"状态，受阻在读取时由未关闭的外部等待推导（`work/views.py:207-289`）。代码与库内守卫逐条一致；`accepted` 可以跳过（assigned 可直接开始）。问题见 P0-B-12。

| 操作 | 前态 → 后态 | 代码 | 库守卫 |
|---|---|---|---|
| create | – → proposed | `work/rules.py:64-78` | `work/storage_schema.py:177-183` |
| assign | proposed/assigned（负责人可从 accepted/in_progress） → assigned | `rules.py:87-99` | `s0_0976` |
| accept | assigned → accepted | `rules.py:170-175` | `storage_schema.py:192` |
| start | assigned/accepted → in_progress（受 `stage_closed` 约束 ✓） | `rules.py:176-184`；`work/service.py:466-473` ✓ | `s0_0967` |
| submit | in_progress → submitted；接收人即执行人时 → completed | `rules.py:185-223` | `s0_0972` |
| review | submitted → completed / in_progress | `rules.py:224-266` | `s0_0988` |
| revise cancel/split | proposed…in_progress → cancelled | `rules.py:132-142` | `s0_0906`、`s0_0929` |
| revise step_back | accepted/in_progress → 前一状态 | `rules.py:105-119` | `s0_0970` |

**质量问题**：open、triaged、actioning、awaiting_verification、closed（`schemas/quality_issues/contracts.py:22`；库 `schema_s0_0884.py:14`）；终态只有 closed，唯一写入者是有效性判定。"已合并"只是 `merged_into` 标记。

| 操作 | 前态 → 后态 | 代码 | 库守卫 |
|---|---|---|---|
| create | – → open（须有测试失败） | `issues/handlers.py:279-288` | 仅形状 |
| merge | open/triaged → 不变，目标 `needs_recheck` ✓ | `handlers.py:315-366` | 仅形状 |
| triage | open → triaged ✓ | `handlers.py:370-373` | 无 |
| containment | triaged/actioning → actioning ✓ | `handlers.py:374-383` | 无 |
| capa.draft | triaged/actioning → actioning | `handlers.py:397-428` | 无 |
| root_cause.decide | actioning（无根因）→ actioning ✓ | `handlers.py:384-396` | followup 函数要求前态 actioning |
| capa.actions.complete | actioning → actioning / awaiting_verification ✓ | `handlers.py:434-454` | 同上 |
| effectiveness.decide | awaiting_verification（有根因、全部完成）→ closed / actioning / 延长 ✓ | `capa_effectiveness/service.py:178-210` | 仅回执 |
| issue.recheck / issue.close | 未登记、库内排除 | `handlers.py:50-51,478-518` | `schema_s0_0884.py:16` |

**CAPA**：没有独立状态，生命周期从所属问题的状态读出；不能取消或撤回。问题见 P0-B-10、P0-B-11。

**ECN（变更请求 + 内嵌变更单）**：draft、analysis、review、approved、implementing、verifying、closed；终态只有 closed（`schemas/change_control/contracts.py:10`；库 `schema_s0_0808.py:1764`）。

| 操作 | 前态 → 后态 | 代码 | 库守卫 |
|---|---|---|---|
| change.request.create | – → draft | `control/handlers.py:373-403` | 仅修订号 |
| change.impact.compute | draft/analysis → analysis | `handlers.py:448` | 无 |
| change.order.prepare | analysis/review → review | `handlers.py:488` | `schema_s0_0808.py:1162-1171` |
| change.order.approve | review → review/approved ✓ | `handlers.py:529-566` | `:1172-1191`（仍禁止提出者自批 ✓，见 P0-B-03） |
| change.implementation.record | approved/implementing → implementing | `handlers.py:571` | `:1282` |
| change.effectivity.record | implementing/verifying → 不变 | `handlers.py:626` | `:1203` |
| change.verification.record | verifying → verifying | `handlers.py:725` | `:1233-1255` |
| change.close | verifying → closed | `handlers.py:746-765` | `:1257-1268` |

**Build**：`status` 恒为 `planned` ✓；生命周期由子记录推导：评估（代码只写 BLOCKED/UNKNOWN，库还允许 READY/READY_WITH_CONDITIONS，是不可达值）、授权（approve/revoke）、开工（executing，每轮唯一）、资质（`limited_current` / `needs_recheck` + 需停止）。没有终态。钉 `engineering_configuration_id`（它再钉定义和 BOM 修订）和 `manufacturing_configuration_id` ✓。问题见 P0-B-14、P0-B-15。

**测试运行**：planned、running、results_pending、reviewed、disposed；终态为 disposed。test.run.plan（只能计划未来窗口 ✓）→ test.run.start（当前时间须在窗口内 ✓）→ results.import → test.run.review → test.disposition.decide；review 与 disposition 没有库守卫。问题见 P0-B-16。

**验证请求**：draft、offered、accepted、scheduled（P269 后不可达）、executing、reported、disposed；终态为 disposed，没有撤回。handoff.offer 只能从 draft 发起 ✓；return 只追加记录 ✓；完成要求已接收覆盖等于发起覆盖 ✓。钉 Build id + 修订、两种配置 id + 修订，以及每个条目的图纸、方法、判据原件修订。

**发布包**：只有 `assembled`；决定只有 approved（每个修订每个专业唯一）；取代只靠修订链和 `release_package_currents` 指针；例外为 approved → withdrawn。没有驳回或撤回包的路径。钉精确修订 ✓，但不给配置系列登记当前性水位 ✓（P0-B-05）。

**制造基线 / 作业指导 / 控制计划**：版本只有 `draft`，发布只有 `published`（`qualification` 恒为 unknown）；当前性只是推导（`is_current`、`source_status`）；没有作废或取代状态。续版要求前一版为 current、且由同一负责人办理 ✓（P0-B-17）。
