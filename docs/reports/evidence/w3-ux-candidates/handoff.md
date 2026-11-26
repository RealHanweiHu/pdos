# W3 交付说明：D712 前端接入与第二批、D725②、D670、D671、我的工作三栏（2026-11-26）

- **工作树与分支**：`.claude/worktrees/wt-w3-ux-candidates`（`claude/w3-ux-candidates`，基于 `433670d4`）
- **未触碰**：主工作区、`docs/design/2026-10-08-pdos-next-design-confirmation.md`、`tasks/ai-native-integrated-todo.md`、`contracts/*`；未重启任何预览服务；零 Alembic 迁移（仍为 `s0_0949`）。
- **超出文件白名单的改动（如实列出）**：D670/D671 的验收弹窗和履行核对不在白名单目录里，实际在 `web/src/features/projects/`。为完成这两项，改了 `project-work.tsx`、`commitment-fulfillment.tsx`、`lib/commitment-fulfillment.ts`，新增 `lib/commitment-sync.ts`，同步了 `commitment-fulfillment.test.mjs`，新增 `commitment-sync.test.mjs`。白名单里写的 `server/pdos_next/domain/projects/work/fulfillment*` 不存在，履行核对在 `domain/projects/fulfillment/`；本次后端没有改它。`settings/model-configuration` 只引用 `settings/lib/skill-quality.ts` 的类型和文案函数，没有改那个文件。

---

## 一、D712 前端接入（已完成）

- `web/src/lib/domain-candidate.ts`
  - 新增 `genericCandidateLabels`，是服务器 `generic_candidates.OPERATION_LABELS` 的镜像。测试逐字核对两边一致，新增或删除操作时两边必须同步改。`candidateLabels` 合并了这份标签，所以批量核对（`candidate-batch.ts`）和“要我决定”（`run-decisions.ts`）不用改代码，也会显示正确名称。
  - `boundCandidateCommand(..., kind="generic")`：要求 event_id 是 UUID、操作在通用闭集内、`idempotency_key` 以 `agent:{本运行}:model:` 开头，且不带 `prepared_by_run_id` / `candidate_digest` / `prepared_event_id` / `approval_token`。没有 `kind="generic"` 时，通用命令不会被当成专用候选放行。
  - 新增 `candidateLabel(item)`（优先用服务器给的 `summary.label`）和 `candidateTitle(item)`（`summary.title`，与标签相同时不重复显示）。
- `web/src/features/xiaopai/run-candidates.tsx`：卡片标题、按钮文案（“核对并预览{标签}”）和预览弹窗标题都改用服务器标签；通用卡片正文显示 `summary.title`。之后沿用现有流程：预览 → 一次确认 → 回执读回，过期时重新核对（D715），两项以上可一次核对（D710），也进“要我决定”整包确认（D77）。

## 二、D712 第二批高频写操作（部分完成：+7 项，棘轮 52 → 45）

**做法**：`generic_candidates.py` 新增 `NORMALIZED_OPERATIONS`。这批操作在页面上要先走所属模块的 `inputs()` 补齐必读来源（以及规范化载荷）。记候选时，服务器以提问人本人身份，在回滚的子事务里执行同一个 `inputs()`，再按 `preview_command` 的同样分支（`MINIMAL_CURRENT` / `PHASED` 用 `prepare_preview` + `preview_prepared`）做干跑预览，最后冻结规范化后的命令。所以卡片预览时发出的，就是页面会发出的那条命令。干跑被拒时，原样作为领域拒绝返回模型（与第一批一致），不记事件。

**本批接通，均已在 PG 上验证**：

| 操作 | 标签 | 规范化 |
|---|---|---|
| `work.task.assign` | 分派任务 | payload + reads |
| `work.task.revise` | 修订任务 | payload + reads |
| `work.task.accept` | 承接任务 | payload + reads |
| `work.task.review` | 验收任务成果 | payload + reads |
| `work.commitment.accept` | 确认承诺 | payload + reads |
| `work.commitment.review` | 核对承诺履行 | payload + reads |
| `quality.issue.triage` | 分拣品质问题 | reads |

开工（`work.task.start`）、提交（`work.task.submit`）、样件就绪已由 D687 的进展摄取候选覆盖，`build.sample.allocate` 已在第一批里。

**没做到“≤20”的目标，原因如下**：

1. **样件交接（`verification.handoff.offer/accept/return`）、品质围堵（`quality.issue.containment.record`）、合并（`quality.issue.merge`）、风险跟进（`work.risk.followup.record`）已写好但撤下，没有交付。** 交接和围堵引用的依据是型号级原件；共享的运行测试夹具只能在插入时绑定品类级读取，运行的读取账本插入后就不能改（`kernel_read_set_guard`，这是正确的守卫）。所以我没法在 PG 上证明这几项能走通，按“未验证不上线”先撤下。恢复条件：做一个支持型号级 `read_sources` 的运行夹具，再按族补 PG 用例。规范化代码保留了 `reads` 模式；交接用的 `_load(require_reads=False)` 读集推导需要随交接 PG 用例一起加回。
2. **剩余 45 项里，有 19 项是没有确认令牌的 T0 操作**（如 `build.readiness.compute`、`cost.estimate.compute`、`quality.issue.create`、`work.plan.propose`、`verification.schedule.propose` 等派生计算和创建）。预览卡片装不下这类操作，需要单独设计：一种是“本人直接保存卡”，另一种是给模块加 `supports_confirmation`。不是本通用路径能解决的。另外 26 项是 T1：测试运行/结果、现场反馈、CAPA、变更单、NPI 分阶段材料、排程承诺，以及上面撤下的几项，按族推进，每族配 PG 用例。
3. 棘轮注释里已写明这两类的构成；`test_d712_candidate_delivery_ratchet_only_decreases` 保持只减不增。

## 三、D725② 设置页展示私有草稿免资格状态（已完成）

- 新增 `web/src/features/settings/model-configuration/private-draft-exemption.tsx`，展示后端 `private_draft_exemption`（`skill_quality.exempt_view`）的内容：适用操作（目前是“提案条目修订”）、当前状态（生效中 / 已降回一次确认 + 原因 / 无可用模型 / 技能未启用、资格撤销或质量暂停）、技能与模型版本、计数起点，以及撤回率（>5%，最近 20 次）和人工修改率（>30%，最近 50 次）两条阈值，各自的当前值和判定。
- 质量面板（`skill-quality.tsx` 的 `SkillQualityBody`）显示完整内容；资格摘要（`skill-qualification.tsx`）对管理员只显示一行状态（阈值看下方质量面板），对非管理员也显示状态。值不完整或该技能没有免资格操作时不显示。前端只排版，不做判断。

## 四、日常 PM 协同减负

- **D670（已完成）**：任务验收的“本次决定”和履行核对的“结论”都不再默认“退回”，首项是禁用的“请选择（不设默认）”。没选就点“下一步”，任务验收提示“请先选择本次决定：验收通过或退回修改。”，履行核对提示“请逐项填写结论和说明。”，都不会发出请求。履行草稿允许 `decision: ""`，只在草稿态允许，命令里必须有结论。
- **D671（已实现，决策记录待写入确认稿）**：验收预览里，如果有本任务上对我的当前承诺，且这次验收把每项承诺成果都判为“满足并接收”，就出现勾选项“同时确认对我的 N 项承诺已履行（承诺履行另存一条回执）”，默认勾选。确认后先保存 `work.task.review`，拿到回执后，再对每条承诺各走一遍 `work.commitment.review` 的 inputs → 预览 → 保存，各自留回执，服务器端不合并。某条同步失败时，任务验收照常保存，提示里写明哪条没同步、为什么，并引导去“承诺履行”单独核对。页面刷新后不会自动续做同步，这是有意的，避免在本人看不到的情况下补写。
- **“我的工作”首屏三栏（已完成）**：总览首屏是三栏：「要我拍板」（待决定、待接收成果、小Pai 等我）、「要我干活」（我的任务、要我验证、风险、我答应的、开测承诺）、「等别人」（等外部回复、别人答应我的）。每栏按期限排序，逾期标红，最多列 5 项，超出时有“全部”入口。原来的四项计数、本周七日、继续提案、承诺卡片完整保留，折叠在默认收起的“更多：分类计数、本周安排、继续提案与承诺”里，功能没有删。“待我处理 / 承诺 / 已完成”三个视图不变。

## 五、验证

- **隔离 PG**：本工作树自建的容器 `pdos-next-test-20261002-57d1fd8e`（`127.0.0.1:59403/pdos_test`，marker `57d1fd8e-…`，每次运行前由 `verify_test_target` 核对），建库时迁移 up/down/up 通过（s0_0949）。
  - 新增 `test_generic_candidates_batch2_pg.py`（2 项：分派 → 修订 → 承接 → 承诺确认全链；验收 + 承诺履行核对各为独立候选和独立回执，陈旧版本在起草时被拒且零事件）和 `test_generic_candidates_batch2_quality_pg.py`（1 项：品质分拣）：**3/3 通过**（[日志](pg-batch2.txt)）。每项都核对了三件事：冻结命令与页面 `inputs()` 的读集和载荷完全一致；同一模型调用重放得到同一事件、不重复；候选流显示服务器标签，预览后一次确认保存，读回为“已采用”并带回执。
  - 开发中有一次首跑失败，原因是我测试里的重放逻辑按 `created_at` 取模型调用，同一运行有两条调用时可能时间戳相同。已改成复用原键，修正后连续 3 次运行全绿（修正前另有 4 次通过）。
  - **宽口径 PG 回归（11-26 复跑，通过）**：第一次合跑时 Docker Desktop 虚拟机磁盘被占满（59 GB 用到 100%，同时还有另外 3 个会话的 `pdos-next-test-*` 容器在跑），出现 51 个 `DiskFull` 错误，都是环境原因。你释放空间后，在同一隔离库（marker 核对一致）上重跑了第一批 `test_generic_candidates_pg`、本批两份、`domain_candidates_pg`、`candidate_package_pg`、`work_state_candidates_pg`、`progress_intake*_pg`（4 份）、`private_drafts_quality_pg`、`projects/work_pg`、`projects/fulfillment`、`projects/fulfillment_pg`：**76 项通过，1 项跳过，0 失败**，用时 8 分钟（[摘要](pg-regression.txt)）。跳过的是 `fulfillment_pg/test_browser_seed.py`，它是浏览器种子工具，只在设置了 `PDOS_FULFILLMENT_BROWSER_STATE` 时才跑，属于预期跳过。复跑时虚拟机磁盘余量仍只有约 4 GB（93%），后续并行跑 PG 前要先看余量。
- **后端无库**：`test_generic_candidates.py` 6/6；按关键词筛出的候选相关无库套件 262 项通过，2 项失败（`automations/rules/test_runtime.py::test_common_store_rejects_changed_scope_trigger_before_authority_or_callback`、`categories/preproject/test_review_fixes.py::test_registered_graph_protected_t0_becomes_t1_candidate`），在干净 HEAD 临时检出上同样失败，**确认是原有失败**；其余是需要 `TEST_DATABASE_URL` 的库测试，没有在无库模式下运行。`ruff check` 改动的 Python 文件 0 问题；`tools/validate_contracts.py` 通过（87/105/70）；`git diff --check` 无问题。
- **前端**：`tsc --noEmit` 0 错误；`eslint --max-warnings 0`（改动及新增的全部 ts/tsx/mjs）0 错误 0 警告。`node --test`：xiaopai、my-work、settings/model-configuration、projects 四目录共 626 项，624 项通过；失败 2 项中，1 项是我的镜像测试阈值，已修正后复跑通过，另 1 项 `project-personal-integration.test.mjs` 在干净 HEAD 上同样失败，**是原有失败**。新增用例：通用候选绑定与标签镜像、通用卡片预览后一次确认、通用候选进批量核对（run-candidates 4 项）；三栏分组、折叠与读取中状态（my-work-overview 3 项）；免资格状态与阈值（skill-quality-render 2 项）；D670 不设默认（commitment-fulfillment 1 项）；D671 资格判断、独立 inputs → 预览 → 保存、失败不写（commitment-sync 3 项）。
- **未做**：浏览器整链和亮暗/窄屏复看（按要求没有重启预览服务）；真实模型调用（没有调用）。

## 六、合流时待办

1. **确认稿决策记录（我拟的草稿，编号合流时按真实序号分配；当前有 `wt-w3-harness-p1`、`codex/w3-intake-speed`、`codex/w3-search-perf-hygiene` 并行，先查它们占用的编号）**
   - **D712 第二批（扩展 P200）**：需要 `inputs()` 的写操作，记候选时以提问人身份在回滚子事务里执行同一 `inputs()` 并按 `preview_command` 分支干跑，冻结规范化命令。首批 7 项见第二节表格。没有确认令牌的 T0 操作不走此路径，另行设计。棘轮 52 → 45。
   - **D671 验收时一并确认承诺履行**：原因是同一人既是验收人又是承诺接收人时，要对同一成果核对两次。改法是验收预览提供默认勾选的“同时确认承诺履行”，本人一次点击后依次保存任务验收和每条承诺的履行核对，两个领域事实、两条回执、两次服务器核对都保留，服务器不合并、不新增操作。只在每项承诺成果都被判为满足时提供。影响范围：前端 `project-work.tsx` 和 `lib/commitment-sync.ts`，后端零改动；T1 分级不变，AI 不参与这一步。
2. **唯一清单原位更新（草稿）**：D712 改为“前端已接入；第二批 7 项（任务分派/修订/承接/验收、承诺确认/履行核对、品质分拣）已接并经 PG 验证，棘轮 45；余项：交接/围堵/合并/风险跟进（待型号级读取的运行夹具），其余 T1 按族推进，19 项无令牌 T0 另行设计”。D725② ✅。D670 ✅。D671 ✅（待确认稿记录）。“我的工作”三栏 ✅。
3. **合流风险**：`codex/w3-intake-speed` 若改了 `command_bindings.py` 或 `intake_candidates.py`，要与本分支的 `generic_candidates.py` 对照；`domain-candidate.ts` 的 `genericCandidateLabels` 必须与服务器闭集逐字一致（有测试守着）。
4. **合流检查点**要在合流后的候选上重跑第五节的 PG 套件（本分支已通过），并在浏览器复看：通用卡片、验收弹窗勾选项、我的工作三栏（亮暗、窄屏）。
