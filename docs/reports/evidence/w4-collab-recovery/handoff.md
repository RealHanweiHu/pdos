# W4 协作与恢复轨交接（D394、D395、D241、D401 余项、钉钉离线收口）

分支 `claude/w4-collab-recovery`，基于 `b3aac07b`，只在工作树内本地提交，未推送。没有改主工作区、确认稿、整合清单和 `contracts/*`，没有碰 3038 预览。**没有用迁移占位号 `s0_0991`**：五项都不需要改 schema。

## 一、做了什么

### D394 讨论串内按读者权限的确认卡（P64）

- 新接口 `GET …/discussions/{thread}/agent-requests/{request}/candidates`（`discussions/thread_candidates.py`）。串里每位读者按本人当前权限看到这次运行准备的确认卡：
  - 只有在共享串里发起、且没选“只给我看”的运行才有串内卡片；个人小Pai 会话的候选仍只属于发起人（P64 第 3 项）。
  - 读者看不到这次运行读取的任一来源（按投递时冻结的 manifest，与回复投递同一套 `covered`）时，卡片一张都不给；某张卡的 `source_read_set` 读者读不到时，这张卡隐藏，只计数（P64 第 1 项“候选引用的全部来源须对确认人可见”）。
  - 卡上写明为谁准备：承接/承诺确认是受派人，验收是成果接收人，分派/修订/计划/阶段是项目负责人，其余是有写权限的成员。`can_confirm` 只是显示提示；真正的核对在确认人本人预览和办理时由普通命令路径完成。
  - 已办理的卡同时显示发起人和确认人（P64 第 2 项）；发起人自己的小Pai 候选流也读成“已采用”，不会再出一张待办卡。
  - 运行的 T0 自动回执列给覆盖的读者；只有发起人能在串里撤回（`ai.run.revert`，先预览再确认）。
  - T2 永远不成为串内卡片。
- 读运行本身：读者看不到他人的 `agent_runs` 行（RLS）。做法与串内投递（`agent_delivery.deliver`）相同：先在读者本人会话里核对讨论串可见与来源覆盖，再以运行发起人身份开只读会话读运行和候选事件并复核绑定，只把通过读者本人来源核对的冻结命令给读者；运行行和 run_id 不返回给他人。
- 准备时（`agent/domain_bindings/generic_candidates.py`，共享文件，改动见第三节）：原来候选准备用发起人身份试跑，负责人为受派人准备承接卡时被“只有实际受派人可承接”拒掉，P64 的主场景走不通。现在只对共享串运行、只对点名操作（承接、承诺确认、验收）：
  - 规范化 `inputs()` 若以发起人身份 403，改以被点名的人在回滚事务里只读规范化一次，随后仍以发起人身份核对全部来源，发起人读不到的不会冻进候选；
  - 校验步骤的 403 放行（确认人预览时会以本人身份重核）。
  - 个人运行、只给我看的运行仍按原样拒绝（有用例）。
- 办理时：`check_command` 原来要求确认人就是发起人；现在共享串运行可由他人确认，条件是确认人仍能读该项目讨论、并覆盖这次运行的全部来源（`may_confirm_for_requester`）。
- 前端：`features/projects/thread-cards.tsx`、`features/projects/lib/thread-cards.ts`，运行结束后在运行卡下方显示确认卡；“核对后确认…”先预览冻结命令，再原样提交；发起人可“撤回自动办理…”。

### D395 “交给小Pai 处理”（WorkRequest）

- 新接口 `POST …/comments/work_task/{task}/delegate`（`discussions/delegation.py`），只有任务负责人本人（`WorkTaskVersion.owner_id`）、任务未关闭、`task_revision` 与当前一致时才受理；交接期间不行。
- 委托就是负责人本人在任务评论串发的一条 @小Pai 消息（服务器拼正文“交给小Pai 处理「任务名」：…”），走与任何 @小Pai 相同的唯一路径（Temporal → LangGraph），请求人是负责人、小Pai 是写入人，结果回到任务评论串。
- 服务器从任务行冻结一份 WorkRequest（v1.1 §02.11）放进运行的动态上下文 `discussion_thread.delegation`（前缀之后，不可协商项 4）：subject（任务 id/版本/状态/目标）、outcome_spec（任务结果要求）、accountable_owner、authorization（负责人当前范围 ∩ 小Pai 档位；T0 留回执与撤回，T1 出串内确认卡，T2 只准备）、budget（`max_actions=20`）、stop_condition、visibility（评论串读者只读）。字段全来自任务行，不取模型输出或自由文本。
- 串内运行卡带 `delegation: true` 标记“委托工作”；他人不拿到 run_id。
- 前端：任务详情里的评论区出现“交给小Pai 处理…”（只对负责人、未关闭任务显示），可填补充说明。

### D241 供应与试制异常恢复方案

- `supply_execution/recovery.py`：纯函数，不读不写不调模型。输入固定齐套投影的逐行结果、本 Build 的供方承诺、试模结果，输出固定顺序（关键件在前，已确保缺口大的在前）的恢复菜单，每项写命令、档位、验证步骤、完成判据和来源规则：
  - 催交 → `supply.commitment.record`（T0，只是声称）；完成以新供给快照到货并重算齐套缺口为 0 为准；
  - 替代料 → `supply.alternate.approve`（T2 只准备），须有带当前具名复核的测试运行，BOM 不改；
  - 借料 → `work.task.create`（T0）→ `work.task.assign`（T1），借入数量进新快照才算；
  - 计划重排 → `work.plan.apply` / `work.task.revise`（T1），重算准备度不再是按期开工的硬阻塞；
  - 试模未接受 → `npi.tooltrial.create`（T1，下一轮）+ 计划重排，不改上一轮记录。
- 齐套视图（`get_kit`，供应页 `list_supply`）带 `recovery`；投影需要重算时标 `stale`。
- `build_execution` 技能 `0.1.5-draft` → `0.1.6-draft`：新增“供应与试制异常恢复（D241）”一节和输出字段 `recovery`。注：任务说明写的起点是 0.1.4，实际 HEAD 已是 0.1.5。工具面不变（没加新工具），借料和改计划写明先 `skill.load` `work_management`。

### D401 余项：小Pai 自动化规则例外接入

- 口径：`agent_exceptions` = 两条始终开启的确定性规则模板（承诺到期提醒 `commitment_due`、外部等待升级 `external_wait_overdue`）当前触发的事项数。这就是负责人“要我决定”里已有的那两类，只是改为按**读者本人** RLS 逐项目计数，而不只按负责人本人读。不调模型、不写入。
- `automations/template_attention.py` 两个查询加 `owner_only` 与 `project_ids` 参数（默认不变，负责人“要我决定”原样），新增 `project_exception_counts` / `project_exception_items`。
- 驾驶舱：汇总 `agent_exceptions` 从“未接入”变为真实计数与涉及项目数，每行 `agent_exceptions`，可点开按“小Pai 例外”筛选；项目概览新增 `agent_exceptions` 段与侧栏“小Pai 例外”（列前两项、规则名、逾期标记）。
- 余项：个人项目列表行来自 `my_work/views.py`（不在本轨文件范围），没加例外数；概览与驾驶舱已接，列表与目录按需在集成时补一行。

### 钉钉离线收口（D392 + 单条消息摄取映射）

- `integrations/dingtalk/audience.py`：群内分享带引文前，用与讨论串**同一个** `agent_delivery.audience_check`，核对本次运行读取的全部来源 × 每位已绑定的群成员（P62 第 3 项）；有一位成员没绑定、成员列表不完整或属于别的应用，就不带引文。原有引文足迹逐人复核（哈希、版本、依赖）保留在其上，两者都过才带引文。`runtime.owner_snapshot` 以发起人会话算整次运行的 manifest 传入。
- `integrations/dingtalk/intake.py`：一条已验证的私聊消息，以“进展：/记一下：/整理：”开头时，映射成与讨论串摘录同格式的原文（`[发送时间] 我（名字）：…`）、本人 `evidence.artifact.register` 命令（ids 由应用与钉钉消息 id 派生，回调重投不重复登记）和 `progress_intake` 起始字段。群消息、无触发词、空文本、超长都映射为空。**没有接进 `admission.admit`**：钉钉运行是个人运行，没有项目绑定，项目须由服务器事实绑定，等 D64 联通后再接。
- 全程没有真实外发、没有调用钉钉。

## 二、验证（隔离库）

隔离环境：`tools/local_environment.py create` 在本工作树新建的容器 `pdos-next-test-20261002-492f9acd`（127.0.0.1:55931/pdos_test，自有 marker，建库时迁移 up/down/up 通过）。所有 PG 测试显式用这套 `TEST_DATABASE_URL`，没有读 `.env`。

新增用例：

| 用例 | 覆盖 |
|---|---|
| `tests/projects/discussions_pg/test_thread_candidates.py`（4） | 负责人在串里为受派人准备承接卡；受派人可确认、负责人看到但不能确认；受派人本人预览办理成功；回执同时显示发起人与确认人；发起人候选流读成已采用；他租户 403；个人运行不能为他人准备、他人不能办理；只给我看的串卡对他人 403 |
| `tests/projects/discussions_pg/test_task_delegation.py`（1） | 非负责人 403、旧版本 409；委托冻结的 WorkRequest 与运行上下文一致；运行绑定负责人与任务项目；受派人只读看到委托卡、拿不到 run_id |
| `tests/projects/cockpit_pg/test_cockpit_agent_exceptions.py`（1） | 承诺 1 小时内到期：负责人与成员的驾驶舱都计 1，他租户 0，概览列出“承诺到期提醒” |
| `tests/manufacturing/test_supply_recovery_options.py`（4，无库） | 顺序固定、承诺只催交不算完成、替代与借料补得上时不重排、缺口未知只给重排、试模未接受给再试模 |
| `tests/integrations/dingtalk/test_audience_and_intake.py`（9，无库） | 成员全绑定才算受众；群核对就是 `audience_check`（逐成员逐来源，发起人跳过，未核实不放行）；引文须同时过两道核对；摄取映射格式、幂等与拒绝情形 |
| `web/src/features/projects/lib/thread-cards.test.mjs`（5） | 路径、解析拒绝越权字段、预览与提交原样、撤回只属发起人、委托只属负责人 |
| `project-cockpit-views.test.mjs` 新增 1 | 例外筛选与概览展示 |
| `route.test.ts` 扩展 | 新的两个 BFF 路径的方法与查询限制 |

修正的旧用例：`test_cockpit.py` 两处断言还写着“资源冲突/状态更新缺失/小Pai 例外都未接入”“更新周期未接入”，前两项在 HEAD 已接（D402、D444），这次改为接入后的真实断言；`test_p0_tool_surface_and_cache.py` 的技能版本钉改为 `0.1.6-draft`。

回归（集中一次，按改动关键词选取受影响套件：通用候选、规则模板、齐套视图、钉钉、讨论、驾驶舱、上下文 schema，再加 `tests/my_work`、`tests/automations`、`tests/projects/work_pg`、`tests/projects/external_wait_pg`、`tests/manufacturing` 全目录）：**2354 通过、13 跳过、13 失败、25 错误**，用时约 60 分钟。38 项失败与错误逐一在同一隔离库上用干净 HEAD（`b3aac07b` 临时工作树）重跑，结果见下一段；它们都不在本轨改动的文件里：

| 文件 | 数 | 现象 |
|---|---|---|
| `agent/enterprise_search/test_assistant_depth_integration.py` | 3 | 测试桩缺 `goal`/`state` 属性 |
| `agent/enterprise_search/test_recovery_pg.py` | 1 | `…under_one_second` 计时断言 |
| `agent/kernel/test_context_projection_pg.py` | 2 | 工具描述快照不一致（`category.competitors.list`） |
| `automations/rules/test_runtime.py`、`test_summary_setup.py` | 2 | 无库用例 |
| `categories/preproject/test_review_fixes.py` | 1 | 图测试桩未准备候选 |
| `manufacturing/preparation/test_definition_closure.py` | 25 | 夹具 `ActualViewNoIOSeam` 缺 `info` |
| `manufacturing/preparation/test_expiry.py`、`test_public_protocol.py`、`manufacturing/release/test_policy_owner.py` | 3 | — |
| `manufacturing/test_supply_commitments.py` | 1 | 提示文案断言过时（“不表示违约”） |

HEAD 对照：同样 38 项在干净 HEAD 上同样失败（13 失败、25 错误，用时约 14 分钟），本轨没有引入新的失败。这些旧失败留给对应模块的会话。

- Ruff：本轨改动与新增的全部 Python 文件通过（仓库里其他文件原有的 import 排序和行长告警没动）。
- 前端：`tsc --noEmit` 通过；`eslint src` 0 错误（5 条警告都在本轨未改的文件）；`.mjs`：驾驶舱 10、确认卡 5、任务工作 30、讨论 6 全过；`route.test.ts` 92 全过。
- `tools/validate_contracts.py` 通过（87 项操作、105 个事件、70 项验收定义）。

**未做**：浏览器整链走查（串内卡片需要一次真实结束的小Pai 运行，本轨没起预览也没跑模型）；真实模型复测 `build_execution 0.1.6-draft`。

## 三、文件范围外的改动（集成时请核对）

| 文件 | 原因 |
|---|---|
| `server/pdos_next/agent/domain_bindings/generic_candidates.py` | P64 必须改这里：`check_command` 放开共享串他人确认；`_dry_run` 对共享串点名操作的 403 放行与按点名人规范化（含先回滚保存点再开第二个只读事务，避免行锁互等）；`item` 读出他人确认的回执 |
| `web/src/lib/project-cockpit.ts`、`web/src/lib/discussions.ts` | 只被 `features/projects` 引用的类型与筛选；只加字段 |
| `web/src/app/api/[...path]/route.ts`（+ `route.test.ts`） | BFF 白名单加 `…/candidates`（GET）与 `comments/work_task/{id}/delegate`（POST） |
| `server/tests/agent/kernel/test_p0_tool_surface_and_cache.py` | 技能版本钉 |

`contracts/openapi.json` 未重导（按要求不改 `contracts/*`），新的两个接口集成时按真实 head 再导。

## 四、决策记录草稿（编号待集成时按真实 head 分配，先查 agy 分支占用）

### P2xx（草稿）P64 落地：共享串内确认卡按读者权限展示，候选可为点名的他人准备（D394）

- 起因：P64 已定“可由请求人以外的有权者确认”，但代码在准备、读取、办理三处都要求“确认人 = 请求人”，负责人为受派人准备的承接卡在准备时就被试跑拒掉。
- 决定：
  1. 串内卡片只属于共享串、非“只给我看”的运行；读者须能读讨论串并覆盖本次运行全部来源，单张卡的来源读者读不到则隐藏，只计数。
  2. 准备时，仅共享串、仅点名操作（承接、承诺确认、验收），发起人身份规范化被拒时改以被点名者在回滚事务里只读规范化，之后仍以发起人身份核对全部来源；领域校验的 403 放行，交给确认人本人的预览。
  3. 办理走普通命令路径、以确认人身份重核；回执记确认人，串内与发起人候选流同时显示发起人与确认人。
  4. 他人永远拿不到运行行与 run_id；运行数据由服务器以发起人身份只读读取（与串内投递相同）。
- 不改变：T1 原子性与固定载荷；T2 只准备；个人会话候选只属本人；DC-11 双字段。
- 遗留：确认人看不到他人运行的候选事件时，`check_command` 找不到事件，按原有逻辑当作普通命令（领域规则照常以确认人身份核对，但不做“与冻结候选一致”的比对）。要补上须一个 SECURITY DEFINER 的“候选 → 运行发起人”查找函数（需要迁移），建议下一轮做。

### P2xx（草稿）任务委托以负责人本人的 @小Pai 加冻结 WorkRequest 实现，不新建表（D395）

- 起因：设计稿 §7.3 第 7 项、v1.1 §02.11；现存 `work_requests` 表是 G0 时代按原件绑定的结构（`artifact_id` 必填），不适合任务。
- 决定：委托 = 负责人本人在任务评论串的一条 @小Pai，服务器从任务行冻结 WorkRequest 放进运行动态上下文；状态即运行状态，结果回评论串；不新建表、不加命令、不改 `contracts`。只有负责人、未关闭任务、版本一致才受理。
- 不改变：唯一执行路径（Temporal → LangGraph）；档位；AI 只经受控命令写入。
- 何时改为持久 WorkRequest 表：需要跨运行的委托列表、暂停/继续或到期复查时，届时用新迁移。

### P2xx（草稿）驾驶舱“小Pai 例外”口径（D401）

- `agent_exceptions` = 承诺到期提醒与外部等待升级两条确定性模板当前触发的事项数，按读者本人可见范围逐项目计数；只读、零模型。自动化服务调度被抑制（`automation_service_attempts.state='suppressed'`）不计入，它属于运维告警。

### P2xx（草稿）钉钉群内引文与讨论串共用全量受众核对（D392，收口 P62 第 3 项）

- 钉钉群带引文前先过 `agent_delivery.audience_check`（全部来源 × 每位已绑定成员），再过原有引文足迹逐人复核；任一不过只发正文与本地链接。D570 选项 A（放开团队备忘）以此为前提，本轨未放开，留给“上下文工程和记忆工程跟进”。

## 五、余项与下一步

1. 浏览器走查：串内确认卡（负责人发起 → 受派人确认 → 双方看到回执）、任务“交给小Pai 处理”、驾驶舱例外筛选、概览例外段。
2. 确认人侧冻结候选比对（见 P64 草稿遗留），需要迁移，可用 `s0_0991` 起。
3. 个人项目列表、项目目录加例外数（`my_work/views.py`）。
4. 供应页渲染 `recovery` 菜单（`web/src/features/builds`，不在本轨范围）；试模页接 `trial_options`（`tool_trials` 读模型）。
5. 钉钉：D64 联通后把 `intake.mapping` 接进 `admission.admit`（需要先定项目绑定方式），并按 D570 选 A 放开团队备忘。
6. `build_execution 0.1.6-draft` 真实模型复测（须另批）。
7. 集成时重导 `contracts/openapi.json`。
