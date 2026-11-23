# D692 品质问题关闭后的经验沉淀预填（P160）· 2026-11-22

不调用模型。全部在隔离库 `pdos_test`（本次新建的容器，带 `environment_guard` 标记）上验证，没有读 `.env`，没有碰其他会话的测试容器，没有写 `.local/runtime.json`。

## 做了什么

- 规则 `distill_issue_closed` 改为确定性预填：监听 `capa.effectiveness_decided`（生产上判定有效即同事务关闭）和 `issue.closed`，不经技能包闸门，不起自动化运行（`server/pdos_next/agent/memory/distillation.py`）。
- 系统规则函数 `memory_prefill_issue_lesson(t, event)`（SECURITY DEFINER，属主 `pdos_next_owner`，只授权 `pdos_next_app` 执行）：核对出站事件、问题版本已关闭、有具名根因、有效性已判定、至少一份人上传的原件、问题负责人是在职的人，然后给负责人插入一条只含引用的记忆复核项；按“问题 + 关闭版本”去重（`server/migrations/schema_s0_0943.py`、`versions/s0_0943_memory_issue_lesson.py`）。
- 读时预填（`server/pdos_next/agent/memory/lessons.py`）：现象、已确认根因、措施、有效性结论；适用条件按每个失败锁定型号、Build、工况；证据按原件计一次，非人上传的原件不计；经 `distillation.admit` 判为 `case_record`。预填附一条可直接提交的 `knowledge.candidate.create` 命令（T0，默认仅本人可见）。
- 确认：负责人本人提交该命令后，把复核项标为“已采纳”并附候选编号；服务器核对候选是本人以人的身份写的、型号和项目一致、来源都出自该问题（`corrections.decide` → `lessons.adopt`）。也可“不处理”。
- 前端：“我的工作 · 记忆复核”能解析并显示这一类型，带“确认入库”（`web/src/features/my-work/`）；系统规则页说明这条不调用模型。

## 验证

| 判据 | 证据 |
|---|---|
| 关闭问题后负责人看到带适用条件、未入库的候选 | `test_memory_m3_pg.py::test_closed_issue_prefills_a_knowledge_candidate_its_owner_confirms`：经真实 `quality.capa.effectiveness.decide` 关闭，列表里有 `lesson`，适用条件三项齐全，`knowledge_candidate_versions` 为 0 |
| 确认后才成为知识候选条目 | 同一测试：不带候选编号采纳 → 422；本人提交 `knowledge.candidate.create` 后采纳 → 200，候选写入者 = 请求者 = 所有者 = 问题负责人 |
| 没有判定有效性的问题不产生候选 | 同一测试：先“延长观察”，同一事件类型 `prefilled: 0`，列表为空 |
| 重放不产生重复 | 同一测试：同一事件重放 `prefilled: 0`、台账不新增；同一关闭的 `issue.closed` 也是 0 |
| 别人看不到 | 同一测试：同租户另一人的列表为空 |
| 应用角色不能直接写这类复核项 | `test_nobody_but_the_system_rule_can_write_a_prefill_item`：以人的身份插入 → RLS 拒绝 |
| 规则不调模型、不经技能闸门 | `test_memory_m3_rules.py`：`dispatch` 不读技能目录、不调用派发端口；规则停用时不调用预填函数 |
| T22 / T25 / T26 | `test_memory_m3_rules.py`：单例只为 `case_record`，适用条件缺 Build 或为空时不能入库；同一原件五处引用计一次；非人上传的原件不计，全部为生成内容时 `no_root_source` |
| 迁移可升可降 | `s0_0942 → s0_0943 → s0_0942 → s0_0943`；降级后约束恢复原文，函数属主与授权见上 |
| ORM 与迁移一致 | 三条 CHECK 的 ORM 编译文本与迁移逐字相同；`test_trusted_source_work.py::test_migration_matches_orm_and_test_guard` 通过 |

测试结果见本目录 `results.md`。

## 余项

- 模型起草（`experience_distillation` 技能包）的派发端口仍未接；G0 评审结束、项目关闭两条规则照旧停在技能闸门前。按 P160 第 5 项，等这条确定性的路有真实使用再接。
- “项目关闭”仍没有领域事件。
- 预填只用问题记录里已有的结构化字段；测量记录没写条件和环境时，工况只到“测试项”这一级。
- 前端“确认入库”只有解析测试和类型检查，没有在真实浏览器里点过。

<a id="browser"></a>

## 浏览器走查（11-22 合入主线后）

在 `7be0fe19` 的代码上，用本会话自建的隔离 `pdos_test` 走了一遍，走完已拆除，没有碰个人预览。

- 数据：用 `test_closed_issue_prefills_a_knowledge_candidate_its_owner_confirms` 的同一套夹具，经真实 `quality.capa.effectiveness.decide` 判定有效并关闭问题，再由事件扇出预填，停在本人提交之前。
- 服务：API 从主检出启动，换用测试的合成扫描配置，因为种子原件是它扫的。用正式扫描配置时，点“确认入库”会被 `ORIGINAL_SECURITY_BLOCKED` 拦下，页面在按钮下方如实显示“原件尚无当前有效的安全扫描，或来源已失效”。正式环境用真实扫描器，干净扫描过期后由每小时重扫续上（D215）。前端从 `7be0fe19` 的独立 worktree 以 webpack 模式启动（Turbopack 不接受指向项目外的 node_modules 软链接）。webpack 不接受 `project-work.module.css:247` 的 `:global(.workspace-group-head) > svg`（不含本地类），这一行只在走查 worktree 里注释掉了；正常开发与构建用 Turbopack，不受影响。
- 结果：以问题负责人登录，“我的工作 · 要我复核 · 记忆”显示一条“问题已关闭：经验待你确认入库”，带现象、已确认根因、措施、有效性、单个案例的适用条件（项目 · Build · 测试项、条件、环境）和证据计数（同一原件只计一次）。点“确认入库”后，`POST …/commands`（`knowledge.candidate.create`）与 `POST …/review-items/{id}/decision` 都返回 200，卡片从待处理里消失。库里该租户只有一条知识候选，写入者、请求者、所有者都是问题负责人；复核项的决定为 `adopted`，由负责人本人作出，附回执。
- 没测：深色主题和手机宽度。
