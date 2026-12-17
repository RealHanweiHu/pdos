# P292（D1030）独立交叉复核报告（agy）

- 复核分支：`claude/undo-first-issue-submit`（基线 `9782d6ee` + 未提交改动，含最新将 `work.issue.record` 移出 `RULE_DIRECT_OPERATIONS` 的更新）
- 复核依据：逐行核对代码、迁移与策略，并仅运行无库单测与契约校验（未连接测试库）：
  - `server/.venv/bin/python tools/validate_contracts.py`：通过（87 operations, 119 events, 70 acceptance IDs）
  - `cd server && uv run pytest -q tests/core/command_catalog/test_catalog.py tests/core/test_layer_imports.py tests/core/test_payload_matches_command.py tests/agent/kernel/test_run_revert_coverage.py tests/agent/kernel/test_instructed_direct_p271.py tests/agent/kernel/test_h1_skills_and_facades.py tests/agent/kernel/test_m3_skill_contracts.py tests/agent/kernel/test_p0_tool_surface_and_cache.py`：通过
  - `cd web && node --test src/features/xiaopai/candidate-batch.test.mjs`：通过
  - **以下 3 项现有无库测试已失败**：
    1. `web/src/features/xiaopai/run-candidates.test.mjs:289`
    2. `server/tests/agent/kernel/test_command_usage.py:77`
    3. `server/tests/agent/kernel/test_work_skill_contracts.py:141`

---

## A. 撤回是否是 P276 第 2 项要求下的“真反向”？

**结论：需修改（needs change）**

按代码全量排查所有读取 `project_tracking_entries` 与问题计数的路径：

- **已一致的路径（经 `fold_issues` 或已改写 SQL）**：
  - `server/pdos_next/domain/projects/tracking.py:154-267`（`fold_issues`、`issues`、`project_issue_counts`、`open_issue_summaries`、`open_counts`、`cockpit_metrics`）
  - `server/pdos_next/domain/projects/cockpit/overview.py:200,612`、`status.py:63,91,152`、`portfolio.py:44,212`
  - `server/pdos_next/domain/exports/views.py:185`、`domain/projects/lifecycle.py:82,475`、`domain/my_work/views.py:232`、`domain/figures.py:109-125`
  - `server/migrations/versions/s0_1032_issue_withdraw.py:64-70` 修改的 `project_open_close_items(uuid)`
  - `server/pdos_next/domain/my_work/attention_project_risk.py:19-118` 只查 `ProjectOpenItem`（立项 G0 风险），而 `withdraw` 约束不允许指向 G0 风险，不受影响。
- **存在两处绕过 `fold_issues` 的直接读库路径，已撤回问题仍被计数或搜出（必改）**：
  1. **`server/pdos_next/domain/projects/cockpit/weekly.py:65-87`（`_issue_changes`）**：直接对 `project_tracking_entries` 按 `Entry.kind == "issue"` 和 `Entry.kind == "close"` 计数，没有排除已有 `kind == "withdraw"` 后续事件的问题。结果：本周登记后立刻撤回的问题，在项目周报页（`/v1/personal/project-cockpit/weekly`）和小Pai 的 `queue=weekly`（`server/pdos_next/agent/domain_bindings/personal_work_reads.py:280`）里仍计为“新开 +1”（`opened` / `issues_opened`），与同页 `open_issues=0`、`closed=0` 矛盾。
  2. **`server/pdos_next/domain/my_work/search.py:51-72`（`_work_branches` 的 `issue` 分支）**：直接查 `ProjectTrackingEntry.kind == "issue"`，没有过滤已撤回记录（对照相邻的 `task` 分支在 `:47` 过滤 `state != "cancelled"`、`file` 分支在 `:88` 过滤 `status == "active"`）。结果：已撤回问题在全局搜索和小Pai 搜索中仍然出现，点开后项目问题列表里已无该条。
- 另外，`tracking.py:590-609` 登记时发出的 `issue.reported` 通知在撤回后不会撤回（详见 C）。

---

## B. 数据库守卫是否可靠？

**结论：不同意（disagree / 存在严重权限与绕过缺陷，必改）**

### 1. `SECURITY DEFINER` + `FORCE ROW LEVEL SECURITY` 导致非项目负责人撤回全失败、且绕过“撤回后禁追加”守卫（严重必改）

- `server/migrations/versions/s0_0953_project_tracking.py:49-50,54`：`project_tracking_entries` 开启了 `ENABLE ROW LEVEL SECURITY` 和 `FORCE ROW LEVEL SECURITY`，读策略 `tracking_read` 仅面向 `TO pdos_next_app`。
- `server/migrations/versions/s0_1014_project_close.py:418-424`：全库对 `pdos_next_owner` 在 `project_tracking_entries` 上**唯一**的 `SELECT` 策略是 `project_close_inventory`，条件要求 **`p.owner_id=scope_actor() AND scope_actor()=scope_requester()`**（当时仅为项目负责人结项盘点而建）。
- `server/migrations/versions/s0_0778_native_pilot.py:23-28,37`：`ordinary_owner()` 切换到 `pdos_next_owner`，且显式校验 `pdos_next_owner` **不是** superuser、**没有** `BYPASSRLS`。
- `server/migrations/versions/s0_1032_issue_withdraw.py:43,89`：`require_issue_withdraw()` 以 `pdos_next_owner` 身份创建为 `SECURITY DEFINER`，函数内对 `project_tracking_entries` 的所有 `SELECT` 都会以 `pdos_next_owner` 身份受 `FORCE ROW LEVEL SECURITY` 过滤，只命中 `project_close_inventory`。
- **两个直接致命后果**：
  1. **合法撤回被拒**：任何**非项目负责人成员**（`actor_id != project.owner_id`）登记问题后，本人撤回自己刚登记的问题时，`require_issue_withdraw()` 查表返回 0 行，`NOT EXISTS (... i.id=NEW.issue_id ...)` 恒为真，数据库一律抛 `23514: Only the reporter withdraws an issue nobody has followed up`。非负责人成员完全无法撤回自己登记的问题。
  2. **撤回后禁追加守卫被绕过**：项目负责人（或任何人）撤回一条问题后，若任何**非项目负责人成员**（在并发竞态或绕过 Python 直写库时）对已撤回的 `issue_id` 插入 `update`/`close`/`reopen`，触发器里 `EXISTS (... w.kind='withdraw')` 查表返回 0 行（`FALSE`），守卫直接放行！
- 为什么现有测试没抓到：`server/tests/agent/kernel/test_issue_undo_first_pg.py` 里 `work.setup.human` 恰好是项目负责人；对 `peer` 只测了“去撤回 `human` 的问题”（`:244`），从未测过 `peer` 撤回自己的问题，也从未测过 `peer` 往已撤回问题上追加事件。
- **附带迁移降级缺陷（必改）**：`server/migrations/versions/s0_1032_issue_withdraw.py:101-106` 的 `downgrade()` 在 `ordinary_owner()` 下直接执行 `IF EXISTS (SELECT FROM project_tracking_entries WHERE kind='withdraw')`，未像 `s0_0977_one_issue_list.py:127` 那样临时 `NO FORCE ROW LEVEL SECURITY`。迁移时 `pdos.tenant_id` 为空，`EXISTS` 恒为 `FALSE`，导致库里有 `withdraw` 数据时不会触发预期的拒绝降级异常，而是滑到 `:110` 才报原始 CHECK 约束错误。
- **修法建议**：保持 `SECURITY DEFINER` 时，为 `pdos_next_owner` 补齐 `project_tracking_entries` 的内部只读策略（如 `CREATE POLICY owner_internal ON project_tracking_entries TO pdos_next_owner USING (true) WITH CHECK (true)` 或按 `tenant_id` 的 `FOR SELECT TO pdos_next_owner` 策略；同时在 `downgrade()` 的检查前后加 `NO FORCE / FORCE ROW LEVEL SECURITY`）。

### 2. 事务级咨询锁能否防并发 `update` + `withdraw`？

- `s0_1032_issue_withdraw.py:47` 的 `pg_advisory_xact_lock(hashtextextended('project_issue:'||NEW.issue_id::text, 0))` 在本库写事务默认隔离级别 `READ COMMITTED` 下（`server/pdos_next/core/database.py:116-120` 仅只读快照和两个后台任务用 `REPEATABLE READ`）可以串行化同一问题的并发写入，后拿到锁的一方在语句级快照里能看到先提交的写入——**前提是先修好上面 B.1 的 RLS 不可见问题**。
- 边界提醒：如果未来有写事务在 `REPEATABLE READ` 下执行，咨询锁不会刷新事务快照，并发 `update` + `withdraw` 仍可能各自看不到对方。

### 3. 已关闭项目续办路径不一致（必改）

- **`issue_commands.validate()` 漏查已关闭项目**：`server/pdos_next/domain/projects/issue_commands.py:57-102` 不检查 `project.status == "closed"`。在已关闭项目上调用 `work.issue.record` 时，预览（`preview`）和候选准备会成功并签发确认令牌，直到确认执行调用 `tracking.record()`（`tracking.py:453-456`）才报 `409 INVALID_STATE`。同样，在已关闭项目上调用 `work.issue.withdraw` 时，`issue_commands.py:64` 核对的是原已关闭项目的 `_member`，而 `tracking.py:464` 核对的是 `sustaining` 项目成员或 `follow_up_owner`，两层口径不一致。
- **已结项保留的问题不应允许 `withdraw`**：项目关闭（`project.close`）是具名 T2 决定，已把未关问题固化进不可变回执的 `dispositions`（`action='follow_up'` 或 `'sustaining'`）。当前 `project_closed_work_guard`（`s0_1014_project_close.py:293-302`）对 `kind='withdraw'` 取 `identity = NEW.issue_id`，发现处置不是 `'cancel'` 就**放行**；`tracking.py:453-458` 和 `require_issue_withdraw()` 也没有拦截已关闭项目。结果登记人可以在结项后把 T2 结项回执里明确指派跟进的问题直接撤回，让它在持续工程清单（`lifecycle.py:227`）里凭空消失而非走关闭。应在 Python 层和数据库守卫（`require_issue_withdraw` / `project_closed_work_guard`）同时禁止在 `project.status = 'closed'` 时执行 `withdraw`。

---

## C. 把 `work.issue.record` 放入直接办理清单是否合适？规则与对话拆开是否赞成？

**结论：赞成当前把规则拆出的做法；对话内直办在修完 A、B、D 后可接受，但须明示两处边界（agree with split, with caveats）**

- **完全赞成将 `work.issue.record` 移出 `RULE_DIRECT_OPERATIONS`**（当前代码 `server/pdos_next/agent/domain_bindings/instructed_direct.py:64` 为 `INSTRUCTED_DIRECT_OPERATIONS - {"work.issue.record"}`）：
  - 自动化规则会按周期或事件反复无人值守运行，没有按对象去重，单次最多直写 5 条，且直接向项目负责人与处理人发通知；无人盯屏时若其他成员先碰了误建的问题，撤回窗口永久关闭；同时 `instructed_direct` 走的是本人回执，不在 `ai.run.revert` 整 run 撤回覆盖内。规则运行保留确认卡进“要我决定”明显更稳妥。
  - 顺带修正一处注释漂移：`server/pdos_next/agent/domain_bindings/instructed_direct.py:18-20` 文件头仍写 `the same closed list (RULE_DIRECT_OPERATIONS)`，需同步改成已拆出 `work.issue.record`。
- **实时个人对话（`INSTRUCTED_DIRECT_OPERATIONS`）**：
  - 现有防线到位：`trigger == "conversation"`、排除钉钉与跟进动作与共享讨论串（`_shared_thread` `:274`）、单轮上限 `LIMIT = 5`（`:276`）、技能质量闸（`:286`）、P271 分级污点（`:135-170`，外部 `research.*`/`mcp.*`/`dingtalk.*` 全会话阻断，内部抽取本轮阻断且后续短续句阻断）。在修好 A、B、D 后，本人对话说“记个问题”直接办理并附“撤回这一项”是合理的。
- **须正视的两处固有边界（与原有 3 项不同）**：
  1. **第三方通知不可撤回**：`tracking.py:590-609` 会在登记时向 `project.owner_id` 和 `assignee_id` 发出 `category="assigned"`、`important=True` 的通知（“登记了问题或风险，请你跟进”），撤回不会收回该通知；对方点“查看问题”（`notifications/service.py:282-298`）会跳到已消失的 `subject_id`，而且若对方在登记人点击撤回前先跟进编辑，撤回会被 409 拒绝。
  2. **`LOW_RISK_INTERNAL_OPERATIONS` 范围**：`instructed_direct.py:69` 仍直接别名 `INSTRUCTED_DIRECT_OPERATIONS`。`work.issue.record` 是清单里首个可指定第三方 `assignee_id` 并触发他人分派通知的操作，后续若扩大清单，建议让 `LOW_RISK_INTERNAL_OPERATIONS` 独立评估。

---

## D. 命令接线核查

**结论：需修改（needs change）**

1. **确认处理（`issue_commands.py:155-160`、`core/service.py:1077-1095,1352-1373`）**：**基本正确**。两项操作均在 `T1_OPERATIONS`，人工直调与 `instructed_direct.adopt()` 经 `_auto_confirm_direct_human` 签发并消费一次确认，由 `core/service.py:1372-1373` 把 `confirmation_id` 写入 `validated_write`，再进 `apply_validated` 检查非空并写入 `Receipt.confirmation_id`。AI 身份无法绕过 T1 资格及 `tracking._scope` 的 `human()` 检查。
2. **语义意图复放（`issue_commands.py:30-31`、`core/service.py:1154-1211`）**：**`work.issue.record` 存在严重缺陷（必改）**。
   - `work.issue.withdraw` 相同参数复放返回第一次撤回回执（`service.py:1200-1211`）是合理的，能让页面刷新后重复点击“撤回这一项”幂等成功。
   - **但对 `work.issue.record` 会出大问题**：`semantic(payload)` 只对 `project_id / type / source / description / ...` 做摘要。如果用户通过小Pai 登记一条问题，随后点“撤回这一项”把它撤回了，之后又让小Pai 用同样描述重新登记（或者某条已关闭问题复发、描述相同），`core/service.py:1200-1211` 会命中**原已撤回（或已关闭）问题的 `Receipt.intent_digest`**，直接返回 200 和那条**已被 `fold_issues` 丢弃的旧 `subject_id`**，什么都不写！小Pai 回复“已登记”，问题列表里却完全没有，且因为 `prior.command_id != command.command_id`，`generic_candidates.py:679` 还会把这条候选标成 `unavailable`。对 `work.issue.record` 不应把已撤回（乃至已关闭）的旧回执当成有效复放命中（或在已撤回时拒绝/跳过旧 `intent_digest` 复放，页面 `tracking.record` 本身是按 `request_key` 幂等，不会踩这个坑）。
3. **`expected_revision` 不核对 `product.revision`**：**可接受**。与 `scope_note.save` / `scope_note.retire` 一致（`candidate-undo.tsx:57`），问题自身由 `payload.issue.revision`（`issue_commands.py:106`）保护版本，避免无关型号改动导致对话里“撤回这一项”（`candidate-undo.tsx:46` 固定传 `expected_revision: 1`）失效。
4. **处理人须是在职项目成员（`issue_commands.py:76-89`）**：**不完整（必改）**。代码只检查了 `payload.assignee_id == project.owner_id` 或 `ProjectMember.left_at.is_(None)`，**没有关联 `Principal` 检查 `Principal.active.is_(True)` 和 `Principal.kind == "human"`**（对比 `domain/projects/governance/conditions.py:41-48` 与 `domain/projects/team/daily_work.py:33-42`）。账号已停用但 `left_at` 仍为空（或交接前仍是 `project.owner_id`）的人会被错误放行，与报错文案“处理人须是这个项目的在职成员”不符。
5. **`type: "risk"` 路径**：写入、折叠、`open_counts["risk"]`、`open_issue_summaries(types=("risk",))`、`project_open_close_items` 与撤回逻辑贯通，但 `test_issue_undo_first_pg.py` **完全没有覆盖 `type="risk"`**；且 A 中指出的 `weekly.py:76` 同样会把 `type="risk"`（含已撤回的）误算进 `opened`。
6. **`subject_type = "project_issue"` 回执**：长度 13 符合 `String(32)`（`core/models.py:587`），与概念成本的 `project_tracking_entry` 区分清晰，`visibility = plan.project.visibility` 符合项目可见范围，`result` 字段与 `candidate-undo.tsx:41-47` 对齐。小问题：`issue_schemas.py:20` 的 `Text` 仅 `min_length=1` 未拦截纯空白字符串，传 `"   "` 作为 `reason` 时 `preview` 会通过，执行落库才触发数据库 `23514`（`btrim(...) = 0`），建议在 schema 或 `validate()` 拦截纯空白 `description` / `reason`。

---

## E. 其他遗漏项（注册表、契约、技能包文案与测试）

**结论：需修改（发现 5 处明确漏改/矛盾，其中 3 处已导致现有测试红灯）**

1. **【必改 / 前端单测已失败 / 阻断卡片确认】`web/src/lib/domain-candidate.ts:18-50`（`genericCandidateLabels`）漏登两项操作**：
   - 未镜像 `generic_candidates.OPERATION_LABELS` 新增的 `"work.issue.record": "登记项目问题"` 与 `"work.issue.withdraw": "撤回项目问题"`。
   - 导致 `web/src/features/xiaopai/run-candidates.test.mjs:289` 失败；且运行时 `boundCandidateCommand`（`web/src/lib/domain-candidate.ts:98`）会拒绝一切 `work.issue.record`（页面触发/规则/退卡）和 `work.issue.withdraw` 候选卡，前端根本点不动预览和确认。
2. **【必改 / 服务端单测已失败】`server/pdos_next/agent/domain_bindings/command_usage.json:1403,1410`**：
   - `source` 写为 `"设计确认稿 P258 第 5 项、P292"` 和 `"设计确认稿 P292"`，违反 `server/tests/agent/kernel/test_command_usage.py:77` 的正则校验（`^确认稿 P\d+(?:、P\d+)*$`），单测已失败；应改为 `"确认稿 P258、P292"` 与 `"确认稿 P292"`。
3. **【必改 / 服务端单测已失败】`server/tests/agent/kernel/test_work_skill_contracts.py:121,141`**：
   - `groups` 未加入 `"issues"`，分组工具总数仍断言 `== 20`（现为 `22`），单测已失败。
4. **【必改 / 技能包正文自相矛盾】`server/pdos_next/agent/skill_packages/work_management.md:202`**：
   - 第 10 条正文仍写“问题与风险……在项目的‘问题’列表里由人登记、修改、关闭和重开（P258），**没有对应的写入工具**”，与同文件第 138–145、191 行刚开放的 `issues` 组（`work.issue.record` / `work.issue.withdraw`）直接冲突，会误导模型在真实对话中拒绝调用登记工具。应改为说明登记/撤回走 `issues` 组工具，修改/关闭/重开仍在问题页由人办理。
5. **【必改 / 既有 PG 测试版本硬编码】`server/tests/agent/memory/test_scene_recipes_pg.py:16`**：
   - 仍硬编码 `("work_management", "0.1.23-draft", ...)`，随技能包升至 `0.1.25-draft` 须同步更新。
6. **【必改 / P250 撤回率度量漏记】`tools/xiaopai_p250_metrics.py:84-105`**：
   - `work.issue.record` 会自动进入 `instructed` 分母，但 `stepped_back` 只查了 `work_task_versions` 和 `scope_note_versions`，未查 `project_tracking_entries` 的 `kind='withdraw'`（或 `work.issue.withdraw` 回执），会导致新操作的撤回率永远统计为 0%，违背 P250 / P292 用撤回率（≤5%）度量的要求。
7. **应补齐的测试（`server/tests/agent/kernel/test_issue_undo_first_pg.py` 等）**：
   - **非项目负责人成员**（`peer`）自己登记问题并撤回成功，以及问题被撤回后 `peer` 绕过 Python 直写库追加 `update`/`close` 被 DB 守卫拒绝；
   - `type="risk"` 登记与撤回，同时核对 `open_counts["risk"]`、`open_risks`、`project_open_close_items`；
   - 撤回后验证 `cockpit/weekly.py`（`opened` 不计数）与 `my_work/search.py`（搜不到已撤回问题）；
   - 撤回后再用相同描述调用 `work.issue.record` 能正确新建而非复放已撤回回执；
   - 已停用账号（`Principal.active=False`）作为 `assignee_id` 被拒绝；
   - 已关闭项目上 `work.issue.record` 预览即拒绝，且结项保留的未关问题不允许 `withdraw`；
   - 自动化规则运行调用 `work.issue.record` 保持确认卡的端到端 PG 用例；
   - `s0_1030 ↔ s0_1032` 迁移往返，以及库内已有 `withdraw` 记录时 `downgrade()` 触发预期 `Issue withdrawals recorded after s0_1032; downgrade refused`。
8. 附注（非阻断）：`web/src/features/shell/workspace.tsx:75` 的 `operationNames` 未登记两项中文名；`instructed_direct.py:18-20` 文件头注释待同步。

---

## 总结论

**修改后提交**
