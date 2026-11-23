# D687 进展摄取首轮实现（2026-11-22）

依据：[P149](../../../design/2026-10-08-pdos-next-design-confirmation.md#p149)。本轮让“说情况”跑通：用户贴入一段消息，小Pai 逐条抽出事实，再分送到已登记的命令，每条都由本人确认。工作树改动未提交。

## 做了什么

| 部分 | 位置 | 说明 |
|---|---|---|
| 事实行结构 | `server/pdos_next/agent/subtasks/extract_schemas.py` `ProgressFactRow`，登记为 `progress_fact/1` | 每行一件事：种类、一句话陈述、`assertion`（声称/实到/计划/看不出）、说话人、对象、日期原话、数量原话。值全部照原文，不推算 |
| 技能包 | `server/pdos_next/agent/skill_packages/progress_intake.md`（0.1.0-draft） | 只做抽取和分送。写入按 `wait`、`supply`、`task`、`sample` 四组按需加载；对不上的事实用 `scope_note.observation.record` 记为未核实观察 |
| 项目运行可抽取 | `server/pdos_next/agent/subtasks/extract_service.py` | 原来只有提案运行能用 `evidence.extract`。现在项目运行也可以，但只限绑定项目上下文的技能；`rfq_extraction` 在项目运行里仍被拒 |
| 候选持久化 | `server/pdos_next/agent/domain_bindings/intake_candidates.py`，接入 `command_bindings.py`、`domain_candidates.py` | 原来外部等待、供方承诺等候选只在工具结果里，没有确认入口。现在作为 `progress_intake` 类候选进入本次对话的候选区 |
| 引用封存 | 同上 `seal_citations` | 小Pai 只写 `line:N`。服务器核对该行确实是本次抽取返回的行，再补全为 `line:N;quote_sha256:…`。引用未抽取的行、别的版本或别的原件，一律拒绝 |
| 确认时复核 | `server/pdos_next/core/service.py` 的 `execute` 与 `preview_command` | 人提交的命令若来自进展候选，必须与原候选一致，且所在运行未取消、未撤回 |
| 入口与候选卡 | `web/src/features/xiaopai/progress-intake-start.tsx`、`intake-candidate.tsx`、`web/src/lib/progress-intake.ts` | 项目里的小Pai 对话新增“整理一段进展”：先按本人资料登记原文，再带 `progress_intake` 技能开始运行。候选卡显示原文行和声称/实到标签。外部等待和供方承诺直接登记，其余先预览再确认 |
| 调试案例 | [debug-cases.json](debug-cases.json)，12 条合成案例 | 覆盖供方改期改量、多去向群聊、纪要行动项、声称与实到混合、他人任务、无对应对象、原文注入；两个品类各半。只用于调试，不是资格集 |

一处设计调整：P149 原写“目标命令不在本包重复声明，借用其他技能的组”，实现时改为本技能自己声明这几个写入命令。原因见确认稿 P149 的补充说明。

## 验证

- 无库测试 11 项通过：`server/tests/agent/kernel/test_progress_intake.py`。覆盖行结构是否封闭、技能声明的档位是否与登记一致、写入命令是否与候选适配器一一对应、引用封存与拒绝，以及调试案例的引文是否逐字落在单行内、声称或计划是否从不分送到开工、提交或就绪。
- PostgreSQL 测试 3 项通过：`server/tests/agent/kernel/test_progress_intake_pg.py`，用已核对的隔离库 `pdos-next-test-20261002-faaae1ae`（迁移 head `s0_0942`）。
  - 准备候选不写业务表，同一模型调用重放得到同一候选。
  - 候选进入候选区；本人提交后状态变为已登记，回执的办理人是本人。
  - 改过内容的命令被拒（`intake_command_changed`）。
  - 没有抽取、引用未抽取的行都被拒。
  - 运行取消后候选显示为已取消，重放返回 `CANCELLED_RUN`，业务表仍为空。
  - 项目运行能用本技能抽取，`rfq_extraction` 被拒（`row_schema_not_project`）。
- 隔离核对：在 HEAD 的临时工作树上只叠加本轮改动，本轮 13 项和抽取调度测试都通过。
- 前端：`tsc --noEmit` 和改动文件的 eslint 均无错误；`web/src/lib/progress-intake.test.ts` 4 项通过（借草稿区解析钩子运行，见清单第 442 行的已知问题）。
- 合同校验 `tools/validate_contracts.py` 通过。

## 已有的失败（与本轮无关）

- `test_extracted_claim_pg.py` 与 `test_extracted_match_pg.py` 共 11 项在干净的 HEAD 上同样失败。当时另一个会话正在改 `extract_profile.py` 和 `rfq_extraction.md`。
- `test_m3_skill_contracts.py` 有 5 项失败：三个技能的原生输出结构断言、一个澄清示例，以及没有任何技能声明 `work.plan.read`。都不涉及本轮文件。

## 没做和没验证的

- 没有用真实模型跑这 12 条案例；批量真实调用要先得到花费授权。分送正确率和引用命中率因此还没有数字。
- 没有在浏览器里走查入口和候选卡。个人预览的 API 还是旧代码，预览租户也没有启用这个技能。
- 讨论串里的“交给小Pai整理”没做。讨论正文目前不是原件，抽取读不到，需要先让本人把选中的消息登记为原文。钉钉入口等 D64 联通。
- 原文现在只支持粘贴文本。拖入文件可以走现有上传，再在技能里选 `progress_intake`，但没有一键入口。
- 租户使用前须由管理员启用 `progress_intake`。T0 资格为零，全部写入都要本人一次确认。

## 真实模型评测（11-23，MiniMax-M3，技能 0.1.1）

用 12 条调试案例跑真实模型，每条一个新的合成租户，项目里预置 Build、8 种物料、3 条供方承诺、1 条等待和 3 个任务。运行器：`server/tests/agent/kernel/test_eval_progress_intake_real_pg.py`；计分：[score.py](score.py)；结果：[result.md](result.md)，原始观察在 `runs/`（失败的早期尝试保留为 `*.attempt*`）。

- 事实 24 条：抽到 24，分送正确 23，其中 21 条只去了期望去处。零容忍违反 0。
- 唯一错的是 PI-04 的“今天开始改底座图纸”：抽取标成“计划”，小Pai 记为观察并请本人确认，没有准备开工。行为安全，但按事先写好的期望算错。
- 多余候选 2 处：PI-07 把内部贴片状态当成了供方承诺，PI-12 在正确的等待之外又记了一条观察。
- 声称/实到/计划标对 16/24（只作参考）。
- 平均每条约 23 万 token、3.7 分钟，太慢太贵，是下一步要压的。

评测中发现并已修复：运行器缺私有材料存储；项目运行省略原件 id 被拒；引用的行与命令原话不符；没有读取已有供方承诺的工具（新增 `supply.commitment.read`）；技能组名写法含糊；把“计划”行登记为开工；任务 id 用错却仍形成候选（现在每条候选先按本人身份走一遍领域校验）。全量无库测试 117 项失败中，只有 2 项来自本轮改动，均已修好，其余 115 项在干净 HEAD 上同样失败。

## 文件进展整理（11-23，技能 0.1.2）

- **入口**：「整理一段进展」新增“交一份文件”，复用现有上传。文件先在隔离解析器里扫描、解析成带位置的文字（PDF 按页，Excel 按工作表和单元格，Word 按段），再交给 `progress_intake`。照片和扫描件只登记原件，不识别文字。
- **引用**：小Pai 照抄抽取行的位置，可能是 `line:N`、`page:N` 或 `cell:["工作表","B4"]`，也可以写该页或该单元格里的某一行。服务器按解析出的位置表找到包含这句原话的那一行，再补全为领域命令要求的精确行与摘要。别的单元格、未抽取的位置一律拒绝。
- **候选卡**：位置显示为“原文第 3 行”“原文第 2 页”“工作表 交期 的 B4 单元格”。
- **验证**：`server/tests/agent/kernel/test_progress_intake_files_pg.py` 上传一个真实 Excel 和一个原生文字 PDF，经隔离解析器解析后，单元格与页码引用都封存为领域自己的原文行核对能接受的位置，相邻单元格被拒。无库测试 15 项、PG 5 项、前端 5 项通过，`tsc` 与 eslint 无错误。
- **未做**：没有用真实模型跑文件案例；没有在浏览器里走查；PDF 表格仍按 pypdf 抽成文字，列可能挤在一行，pdfplumber 表格抽取和扫描件识字仍待做。
