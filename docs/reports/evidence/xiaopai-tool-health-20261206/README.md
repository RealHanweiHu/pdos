# 小Pai 工具调用成功率与回复质量：度量底座 · 2026-12-06

目标是提升工具调用成功率和回复质量。动手前先在个人预览库（只读）上取真实运行的数字，结果发现**现有记录回答不了“哪个工具失败了多少、为什么”**。本次先补度量，不改模型可见的任何内容（提示词、工具定义、技能都没动，T0 资格摘要不受影响）。

## 1. 现有记录缺什么

| 想知道的 | 现状 | 原因 |
|---|---|---|
| 每个工具的失败率与失败原因 | 无法统计 | 工具抛错时只留下一个没有配对的 `tool_started`，错误码只在模型看到的消息里；授权、未登记工具名、参数不是 JSON 等在执行前就被拒的调用连 `tool_started` 都没有。`agent_tool_calls` 只记了 118 次失败，几乎全是外部来源不可用。 |
| 失败原因的原文 | 已丢失 | 只在 Temporal 历史里，预览命名空间保留 3 天；11-19 至 12-01 的运行历史均已过期。 |
| 小Pai 准备的候选，人确认了多少 | 无法统计 | 确认产生的回执（`action_receipts.confirmation_id` 非空的 114 条）`agent_run_id` 全为空，`confirmations` 表也不记运行，从回执回不到提出它的运行。记为 D836。 |

## 2. 本次改动（D834）

- `agent/kernel/tool_failures.py` 新增 `failure_event()`；`agent/kernel/nodes_tools.py` 在每批工具结果加注下一步后，为每个失败的调用写一条 `tool_failed` 运行事件；超出工具次数而整批拒绝时也写。事件只含工具名、门面目标工具、错误码、`reason_key`、下一步动作、参数错还是领域检查拒绝（`origin`）、同类连续失败次数，不含错误文案和参数。不进前端过程树（`process_view.KINDS` 未改）。
- `tools/xiaopai_tool_health.py`：只读报告。按工具给出尝试、返回、失败、未启动即拒、被判停、未结、成功率和主要失败原因；按运行和技能给出完成、部分、失败、要求补充、上下文不完整、撤回和候选数。D834 之前的运行没有失败事件，“未结”同时包含失败和未记返回的子任务，成功率按未结计入分母（保守口径）。
- 测试：`tests/agent/kernel/test_graph_tool_failures.py` 新增 3 例（失败带码不带文案、执行前就拒的调用也有记录、参数错与领域拒绝区分）；顺手修了同文件一例因 `run_row` 替身缺 `project_id` 而失败的旧测试。
- 回归：`tests/agent/kernel` 全部无库测试加其他涉及运行事件的 37 个文件，3,107 通过、13 失败（另有 294 个需要测试库的用例因未配 `TEST_DATABASE_URL` 报错，属预期）。13 个失败在干净 HEAD 加本次改动的临时 worktree 里逐个复核，都与本次改动无关：6 个在 HEAD 上通过，失败来自共享检出里其他会话未提交的改动（技能契约、候选棘轮、work 技能）；7 个在 HEAD 上就失败（`test_m3_skill_contracts` 5 个技能档位声明，`test_project_object_reads` 规格投影 1 个，`test_context_process_metrics` 1 个：行替身缺 `facade_kind`，补上后又卡在查询数 5≠4）。内核架构测试通过，ruff 无告警。

## 3. 用现有记录能看到的（[完整报告](preview-since-1119.md)）

11-19 起 160 次运行：完成 26、部分 82、失败 42、取消 8。其中约 103 次是 11-22 至 11-24 的 RFQ 资格批次（MiniMax 换后端后参数截断，已由 rfq_extraction 0.4.5 分批处理，见 D718、D732），不代表日常使用。

- 未结最多的 `evidence.claim.record`（392/778）、`proposal.item.patch`（184/272）集中在 11-23、11-24 两天，即上述批次。
- 11-25 以后 24 次运行：完成 11、部分 8、失败 3。`workspace.inspect` 74 次里 10 次未结（11-29、11-30 业务模拟期间，同期已修门面参数契约）。
- 日常问答“部分完成”的主要两类附注：“项目当前记录有未读取或不可用部分”与“企业资料的引用或覆盖尚未完整核对”。只读核对后确认根因已在 11-30 由 P233（续期扫描不算原件变化）和其后的检索覆盖分类修掉；本次预览上该项目的原件扫描是当日续期的干净结果。这些部分完成都发生在修复之前，不再另改。

## 4. 真实模型基线（D834 之后第一份，用户 12-06 授权）

16 个全业务场景（与 11-29 同一套，`test_eval_business_simulation_real_pg.py`），MiniMax-M3，隔离 walkthrough `pdos_test`（`s0_0975`；`s0_0976` 是其他会话的迁移，只放宽项目负责人直接改派已开始的任务，场景不涉及，未升级）。因电池电量分两批：[前 8 个](biz-sim-short/)（05:47–05:57，用电池，未睡眠）、[后 8 个](biz-sim-long/)（05:58–06:27，接电源，未睡眠）。合计 231 万 token、US$0.49。

- 场景：14/16 通过（11-29 为 16/16）。BIZ-05 提案确认时 409 `knowledge_unreadable`；BIZ-09 周报候选没生成（工具名写错）。运行结局：完成 11、部分 4、取消 1。
- 工具调用：115 次尝试，27 次失败，**成功率 76.5%**。失败全部是参数或领域校验，没有一次是外部服务不可用：

| 次数 | 工具 | 原因 | 处理 |
|---|---|---|---|
| 5 | `calc.opportunity_score` | 权重写成 JSON 数字 0.25，`Number` 只收字符串或整数；连败 5 次被判停，BIZ-03 部分完成 | D860 已修 |
| 3 | `workspace.inspect` → `assistant.citations.read` | 把本轮附带资料的 id 当 `reference_id`，`assistant_citation_not_in_lineage` | D838 提示已改 |
| 3+1+2 | `proposal.item.patch` | `commercial_target` 的 content 写平（`amount`/`currency` 直接放 content 顶层），报错路径丢了 `content.`，看着像条目字段多余；另有 `source_refs.locator` 多余字段、2 次来源未绑定 | D841 报错已改；其余记余项 |
| 2 | `assistant.extract` | 只有公开调研时拿调研引用去抽企业资料，`assistant_citation_not_issued`；两次拒绝把一个正确回答降成部分完成 | D838 提示已改 |
| 2 | `evidence.extract` | `focus` 须为字符串 | 余项 |
| 1 | `proposal.create`（确认时） | 知识引用填了 `lineage_id` 而非条目 `id`；候选生成时没查，确认时才 409 | D839 已修 |
| 1 | `work.status__update.create` | 线上名转义 `_1`（下划线）被模型写错，成了未登记工具 | D840 已修 |
| 各 1 | `calc.spec_compare`、`scope_note.observation.record`、`supply.commitment.record`、`product.baseline.read`×2、`analysis.readings.stats`、`field.feedback.create` | 参数或领域校验 | 余项（多数在 D834 记字段之前，下一轮看字段） |

## 5. 本轮修复（都不改冻结前缀；工具说明只改了计算器数值字段一处，当前没有任何 T0 资格受影响）

- **D860** 计算器数值：JSON 数字按其最短十进制写法转成精确 `Decimal`（`0.25` → `"0.25"`），运算仍是十进制定点（v1.1 §08）；超过 15 位有效数字的仍须写成字符串，因为浮点解析已可能丢位。`m3_calculators.py`。
- **D838** 两条引用拒绝的提示：`assistant_citation_not_issued` 指向 `research.fanout` 结果与企业检索；`assistant_citation_not_in_lineage` 说明 `reference_id` 只填先前回答的 `citation_id`，附带资料用 `assistant_materials`。`tool_recovery.py`。
- **D839** 知识引用在准备候选时就核对条目与版本；填了 `lineage_id`、版本不符或自造编号，当轮退回模型并说明改哪个字段，不再等到本人确认时 409。`domain_adapter.py`。
- **D840** 返回的工具名在本轮下发的工具里找不到、但去掉 `_` 和 `.` 后恰好对应一个下发工具时，按那个工具记录；歧义或不在下发范围内的不改。续接回放同时接受原名与解析名，旧运行照常续接。`agent_wire.py`、`agent_client.py`。
- **D841** 条目 content 校验失败时，报错落在条目上并写明 `content.` 路径、错误类型与该类条目的可用字段（只含字段名，不含提交值）。HTTP 接口的同类报错也随之更清楚。`domain/categories/preproject/schemas.py`。
- 度量补充：失败事件记字段路径与类型（`fields`）、领域服务的 `detail.reason`；隔离子任务的失败也保留原因与 `call_id`；健康报告计入子任务、可按租户过滤。

## 6. 第二轮修复（余项）

- **D842** `evidence.extract` 的 `focus` 收到非空字符串列表时合成一段关注文本（`额定电压、最大压力`）；其他形状照旧报错。工具定义不变。`subtasks/extract_schemas.py`。
- **D843** 引用里抄来的 `locator: "line:N"` 记作 `line: N`；其他定位串（页、表、单元格）报错并说明引用用 `line` + `quote` 定位。`Reference` 的 JSON 定义不变，存储数据不含 `locator` 不受影响。
- **D844** `calc.spec_compare` 重复的对象或参数保留第一个，不再整次拒绝。
- **D845** `source_read_not_bound` 报出不在本运行已绑定资料里的那几条引用（类型、编号、版本）。
- **D846** `assistant_citations` 收到的 `reference_id` 正是本运行绑定的资料时，以 `assistant_citation_is_bound_material` 拒绝并给出改调 `assistant_materials` 的确切写法；读取权限不变。
- 度量：失败事件另记 `provider_reason`（模型服务侧原因）；联合类型分支的字段路径不再被丢弃。
- 已看过、不改的：`scope_note.observation.record` 的 `subject.kind` 与 `supply.commitment.record` 的 `intake_projection_invalid`，报错本身已写明可选值或该填哪个编号，模型下一轮即改对，运行完成。

## 7. 复验（同 6 个场景，第一轮修复后，[biz-sim-verify](biz-sim-verify/)，06:38–06:54，电池供电未睡眠，US$0.25）

| 场景 | 通过 | 运行结局 | 工具失败/尝试 | token |
|---|---|---|---|---|
| BIZ-03 机会评分 | ✅→✅ | 部分→完成 | 5/9→0/4 | 189k→64k |
| BIZ-04 公开调研 | ✅→✅ | 部分→部分 | 2/10→2/9 | 195k→215k |
| BIZ-05 提案起草 | ❌→✅ | 部分→部分 | 1/8→1/8 | 247k→232k |
| BIZ-06 RFQ 抽取 | ✅→✅ | 完成→完成 | 11/33→3/23 | 486k→303k |
| BIZ-08 任务候选 | ✅→✅ | 完成→部分 | 1/6→1/8 | 116k→234k |
| BIZ-09 周报候选 | ❌→✅ | 部分→完成 | 2/8→1/10 | 318k→128k |
| 合计 | 4/6→6/6 | | **70.3%→87.1%**（22→8） | 155 万→118 万（−24%） |

单次样本，模型输出有波动，只说明方向。复验里剩下的：BIZ-04 两次 `research.fanout` 因子任务最终结果未被接受而不可用（子任务内读取都成功，原因此前未记，已补 `provider_reason`）；BIZ-05 自造 `human` 引用（已有专门提示，模型未重试）；BIZ-08 的部分完成来自最终结构核对，与本轮修复无关；`assistant_citations` 误用仍各出现一次，D846 在复验之后才加。

## 8. 补跑缺字段的 5 个场景（[biz-sim-gaps](biz-sim-gaps/)，07:14–07:21，接电源，带断电守护，US$0.08）

BIZ-04、07、12、13、14 全部通过；工具 23 次尝试 2 次失败（91.3%）。

- BIZ-04 本次没有工具失败，`research.fanout` 正常返回；“研究仍有未读取来源”来自调研覆盖规则（搜索命中有未打开的页面），不是失败。上轮两次不可用没有复现。
- BIZ-07 的 `product.baseline.read` 参数错、BIZ-14 的 `field.feedback.create` 参数错本次未复现，留待后续流量的失败字段。
- BIZ-12：先对一份 CPK 材料调了读数统计，报“分析材料须符合定量 JSON 格式且单位一致”，没说该用哪种分析。**D861** 改为报出这份材料符合哪种分析的格式（如 `kind=analysis_cpk_compute`），并带 `analysis_material_shape`。`subtasks/analysis_sandbox_reads.py`。
- BIZ-13：提取子任务的 `assistant.passage.read` 游标超出本段范围（`INVALID_PAYLOAD`）。**D861** 报错写明本段字数、cursor 从 0 起按本段计、`next_cursor` 为空即读完，并带 `passage_cursor_out_of_range`。`enterprise_search/assistant_adapter.py`。

## 9. 候选采纳率（D836）

原想法是让确认回执记下提出它的运行。查下来不需要新列：候选的确认走好几条路（提案类按 `prepared_candidate_id`，通用候选按回执的 `agent_run_id`，G0、周报、任务新建各按自己的结果字段），运行页的候选投影 `domain_candidates.read` / `project_rows` 已经把它们统一成每条候选的状态（已采纳、待处理、已取消、不可用）。另起一套 SQL 对照只会和页面算出不同的数，改回执表则要动全部确认路径。

所以 `tools/xiaopai_tool_health.py --candidates` 按运行发起人身份、在行级安全下调用同一个投影；本人在收件箱把运行忽略（`InboxState.archived`）的待处理候选记为“已忽略”；品类候选按 `category_adopted` 事件算采纳；证据断言候选另有流程，只计提出数。采纳率 = 已采纳 /（已采纳 + 待处理 + 已忽略 + 已取消），“不可用”（命令已失效或运行失败）不进分母。

- 对照：模拟租户上测试框架记录确认成功的 4 条（BIZ-08 第二批，BIZ-05、08、09 复验），报告给出已采纳 4，一致；第二批 BIZ-05 确认 409 的那条记为未采纳。
- 预览（11-19 起）：可评 12 条，采纳 2（17%）；另有 212 条不可用，基本是 11-22 至 11-24 RFQ 资格批次里随运行失败而失效的候选。
- 测试：`tools/tests/test_xiaopai_tool_health.py`（成功率口径、采纳率口径与渲染）。

## 10. 下一步

1. 预览 Worker 下次重启后 `tool_failed` 才开始写入（本次没有重启预览：其他会话有未升级的迁移 `s0_0970`–`s0_0976`）。之后用 `tools/xiaopai_tool_health.py --runtime .local/personal-preview/runtime.json --since <日期>` 看真实使用中的失败分布。
2. 改工具定义和技能文案会让 T0 资格失效；目前没有任何资格，试点资格审阅开始前应把这类改动做完（P219）。
