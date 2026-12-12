# D950b · 新品类政策与实例事实的生产入口

本项负责六张表的消费路径，人员专业授权由 D950a 提供。[P277 第 1 项](../../../design/2026-10-08-pdos-next-design-confirmation.md#p277) 和 [agy 对 D950 的修订](../w22-p0-decisions-20261211/agy-review.md) 记录了分工和验收条件。

| 现有事实表 | 类型、读取方与受阻动作 | 小团队填写或采用的内容 |
| --- | --- | --- |
| `quality_policy_facts` | 项目和用途级风险政策。`quality.issue.merge`、`quality.issue.triage`、`quality.issue.containment.record`、`quality.capa.draft` 和后续调查、观察与复核调用 `quality.execution.policy.assess`。 | 一般硬件默认中风险。高安规项目默认高风险并要求独立验证。 |
| `controlled_change_policy_facts` | 项目和用途级变更政策。`change.order.prepare` 和 `change.order.approve` 等受控变更操作用 `change.controlled_owner.policy_callback` 固定并重新核验必签专业。 | 工程、制造必签，高安规增加质量会签。具名专业签署另行办理。 |
| `release_policy_facts` | 项目和用途级放行政策。`release.package.assemble`、`release.engineering.approve` 与 `release.manufacturing.approve` 使用 `ActualReleasePolicyOwner` 生成或复核包内逐项检查。 | 工程资料须有登记原文。纯结构配件默认核对固定的工艺版本，其他模板默认要求受控制造发布。负责人可以在原型和量产交接之间调整这一要求。两项检查均须有当前依据。 |
| `build_operational_facts` | 单次 Build 的库存、物料、资源及占用情况。`build.readiness.compute`、`build.engineering.authorize`、`build.manufacturing.authorize`、`build.start` 与历史开工重核都依赖它。 | 使用外部台账的团队填写该批次真实库存、现有占用和资源窗口。新品类的团队可以在未接台账时按已固定的 BOM 需求和双专业签署开工，回执记录未使用外部占用。 |
| `test_resource_facts` | 单次已接收请求和 Run 的资源事实。`test.run.plan`、`test.run.start`、样件占用及后续执行证明均读取固定版本。 | 本次执行人确认设备编号、设备和校准原文、环境、条件、时段及可用性。服务器从已接收样件、项目、方法和人员授权建立绑定，每人和每台设备各占一份容量。 |
| `capa_verification_rule_facts` | 单个 Issue/CAPA 的验证方案。`quality.capa.observation.record`、适用性核对与 `quality.capa.verification.review` 须读到匹配的方案。 | 品质负责人给完成的纠正措施指定方法、判据、目标、观察时段、样本下限及有效期。一般模板采样下限为一，高安规为三。方案本身不认定措施有效。 |

## 政策版本与办理入口

创建品类时，服务器用 P254 按名称和用途推荐的研发流程预设，或采用创建人指定的 `process_template`。在同一事务写入不可变的品类原文、登记回执与创建回执。项目读取优先使用本项目、用途的政策指针，仅在指针不存在时解析品类版本。已有项目指针的撤回、冲突、过期和原始集成检查沿用既有语义。无权读取现有项目政策的人只能看到缺少可用政策，无法降级到品类规则。每次品类修订新增原文及具名回执，保存上一版的回执和出处。使用旧版本的重核可以发现修改。

- `GET /v1/categories/{category_id}/policy-defaults` 返回预设、当前政策、版本及本人可编辑状态。
- `category.policy_defaults.update` 是共用命令总线上的 `HUMAN_ONLY` T1，支持已有的预览、确认、回执和幂等路径。设置页也可通过同路径的 POST 提交同一命令。有效品类成员中的负责人或租户管理员可办。管理员持只读品类成员资格时，s0_1006 允许写入本次具名确认、对应的政策原文、回执和审计事件。既有品类首次读取推荐值为版本 0，首个人工保存后项目开始使用该版本。
- `POST …/products/{product_id}/verification-launch/confirm-resources` 由当前具备开测资格的本人核对设备和校准原文、维护以及本人和设备的可用窗口。原始输入、真实事实和具名 T1 回执同事务保存，排测、开测继续检查专业资格、设备占用、破坏性样件、实际方法与来源。
- `POST …/products/{product_id}/capa-facts/confirm-rule` 使用已完成 CAPA 的固定来源、质量专业授权和选择的抽样方案。保存具名 T1 回执及底层完整规则发布回执。观察记录和有效性复核仍走各自的办理入口。

## PostgreSQL 证据

独立带标记的 `pdos_test` 由 `tools/local_environment.py create()` 创建。环境、运行日志在本工作树的 `.local/w22-p0-policies/`。主检出的环境、预览库及模型服务均未用于本项。D950b 使用迁移 s0_1006，在 s0_1004 上增加两个函数和六项按操作、来源及事务绑定的 RLS 策略。第一个函数核验具名管理者，第二个仅在当前有权读取的项目内返回是否可以使用默认值。即使私有项目政策对调用者不可见，也不能绕过既有政策。降级只撤销新增对象。s0_1004 建库时的 `upgrade head → downgrade base → upgrade head` 已通过。

| 断言 | 修改前 | 验证 |
| --- | --- | --- |
| 新品类具名政策、编辑与 AI 拒绝 | 新品类的设置读取返回 HTTP 404。 | `tests/categories/preproject/test_category_policy_defaults_pg.py` 检查高安规自动预设、普通成员拒绝、负责人和管理员修改、版本冲突、重放、审计、事件和 AI 身份拒绝。 |
| 项目政策与未接入台账的 Build | 固定需求已完整时，执行评估仍然得到 UNKNOWN。 | 同文件用真实 G0 项目和双配置 Build 检查 READY。纯结构配件的工程资料与固定工艺两项均通过。收紧默认政策后，须新增质量会签及受控制造发布。缺制造发布的包需补证，原检查版本失效。 |
| 只读品类成员中的租户管理员编辑 | s0_1004 下确认行的 RLS 拒绝写入，设置接口无法保存，日志 `readonly-admin-before.log`。 | 同一真实库用 s0_1006 核对管理者、被消费的确认、政策原文和可重放回执。 |
| 从开工到开测 | 创建类别后原先只有 bootstrap 才能登记运行资源，生产流程无法取得本次资源事实。 | `tests/verification/launch/test_named_resources_pg.py` 使用 D950a 的实际具名授权命令、真实 PG、开工、实配、样件、交接、资源确认、排测和开测。无外部或合成业务事实签发器。 |

D950a 集成验证使用本工作树的副本。原联验库（端口 58834）已有具名授权，s0_1005 的降级守卫保护其历史。D950a 在联验期间更新了同一迁移，原库缺少新增的管理者函数。最终联验使用新建标记库（端口 65457），在最新 s0_1005 全链往返后，仅在验证副本将 s0_1006 接至 s0_1005。交付的 s0_1006 仍以 s0_1004 为前置。独立的 D950b 标记库（端口 64542）用于单独回归及降级检查。

同一真实 G0 项目的只读对照保存在 `reader-probe.log`。加载集成基线 s0_1004 的代码时，质量返回 `INTEGRATION_REQUIRED`（503），变更返回 `CHANGE_POLICY_OWNER_REQUIRED`（503），放行返回 `RELEASE_POLICY_MISSING`。在同一数据库、身份、项目和用途中换为 D950b 后，读到已保存的高风险、工程/制造/质量三项会签和无缺失的放行政策。

CAPA 的负向实测使用真实对象存储适配器、规则读取端口与数据库。不存在的完成原件返回 `FACT_EXACT_GROUP_ROW_MISSING`，规则表没有新增记录。AI 身份被拒绝。现有已完成正式变更 CAPA 的测试历史使用合成发布方。该测试验证了原发布协议的兼容性。生产宿主可以从带具名签署的正式变更实施记录读取 CAPA 完成依据。普通调查的完成分类端口默认没有提供方。此次联验中没有从真实已完成动作发布一条新规则，补证需有可追溯的已实施 ECN、关联问题及原始失败记录。

两个实例命令在集成基线的实际 API 路由均返回 404。候选中空输入均返回 422，排测的完整输入由实际排测、开测链覆盖。CAPA 使用结构完整的申请验证了原件缺失时的拒绝。对照使用同一带标记数据库和登录身份，记录在 `route-probe.log`。

独立库的最终迁移往返为 `s0_1006 → s0_1004 → s0_1006`。新增函数数量为 2、0、2，新增 RLS 策略数量为 6、0、6。三个时点的既有 PostgreSQL 函数定义摘要均为 `13dbc4f1f9ae437096b903c42fbe0253`，既有 RLS 定义摘要均为 `c1f32bfe681feae5f52cbb4cc6abd99d`。六张业务事实表及原文、确认、回执、审计、事件表中，`pdos_agent` 具有直接写权的表数均为零。原始输出为 `final-schema-up.log`、`final-schema-down.log` 和 `final-schema-up2.log`。

同一 G0 项目在共享品类政策下完成具名开工、排测、开测和首次放行资料检查。工程负责人随后使用 D950a 核准的 `release.policy.import` 职责与资格提交私有项目政策。最终回归通过（`native-private-verified.log`，70.85 秒）。`private-policy-probe.log` 在这份已提交的实际项目政策上对比了两个版本。加上数据库存在性检查前，另一名项目成员看不见私有指针，会误用类别默认值。修改后该成员得到 `RELEASE_POLICY_MISSING`，项目负责人仍读到自有的 `batch-approval-v1`。这次实测未登记合成业务签发器。[原生排测、开测和项目覆盖测试](../../../../server/tests/verification/launch/test_named_resources_pg.py)

最终 HTTP 用例通过 `POST …/release/inputs` 核对工程和制造均为 `READY`，通过 `release.package.assemble` 实际保存放行包，再用详情 API 确认其 `applicability=current`。负责人收紧政策后，同一详情变为 `needs_recheck`，续版预检得到工程 `READY`、制造 `UNKNOWN`。独立库三项通过，完整联验库从建品类到私有项目政策覆盖的一项通过，分别耗时 19.45 秒和 58.24 秒。放行包检查仅证明本次资料就绪，正式具名放行决定由现有 T2 路径办理。[HTTP 放行包回归](../../../../server/tests/categories/preproject/test_category_policy_defaults_pg.py)

私有项目变更政策也做了独立验证。通过真实质量专业授予和旧有发布端口登记一条工程、制造会签政策后，原候选错误地向另一成员返回品类政策（`change-private-before.log`）。变更领域对用途字符串使用 JSON 摘要。迁移改为按当前指针关联实际事实及用途，同一份项目数据复测结果为成员 `CHANGE_POLICY_OWNER_REQUIRED`、负责人读到私有双专业会签政策（`change-private-after.log`）。

## 回归与交付

最终联验用例在 65.33 秒内完成同一 G0 项目的开工、开测、放行包保存、原包政策重核及两类私有项目政策的优先级检查（`native-fallback-final.log`）。实际 TestRun 的末态为 `running`。

迁移、ORM 与测试库守卫、存储函数漂移、模块分层、相关领域读取和回执的最终集中回归共 304 项通过，用时 51.05 秒（`candidate-focused.log`）。BFF 的 16 项路由回归通过（`bff-routes.log`）。变更的 Python 文件在 `server/` 下通过 Ruff。已重新导出 149 套实现中的命令载荷，契约校验通过，覆盖 87 个目录操作、106 种事件和 70 个验收编号。

创建品类新增一条政策原文登记回执和 `artifact.registered` 事件。相应的收据计数和候选采纳测试现在分别检查品类和原文。Temporal 图重放和采纳事务七项通过（`dispatch-final.log`），候选的来源、签名及幂等回放单项通过（`candidate-count-final.log`）。

按修改的读取函数、操作名、错误码和数据库函数搜索后，分批回归覆盖 52 个文件。35 个逐文件批次均已执行完毕。按 pytest 用例编号合并这些批次、集中回归及修复后的复测，共 **1,146 项通过、1 项跳过**。与 D950a 联验的 65.33 秒用例另计。唯一跳过的是显式启用的 AT-47 全系统备份恢复演练，需要同时备份业务库、运行状态和 Temporal，再恢复到另一个环境。交接投影另以显式开关运行，通过 1 项，已经计入上述统计。单项没有超过 15 分钟的环境挂起。原始记录为 `keyword-completed.log`、`keyword-tests_*.log`、`candidate-focused.log`、`dispatch-final.log`、`candidate-count-final.log` 与 `optin-handoff.log`。

合并使用当前工作树的 37 个变更文件。基于已应用 W22 的差异保存在 `.local/w22-p0-policies/d950b.patch`，文件清单在同目录的 `changed-files`。
