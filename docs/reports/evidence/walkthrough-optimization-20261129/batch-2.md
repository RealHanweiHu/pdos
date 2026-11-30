# W12 第 2 批验证记录

2026-11-29。对应 [W12 清单](../../../../tasks/ai-native-integrated-todo.md#walkthrough-20261129) 的 D800–D804、PM2 和 PM3，设计决定见 [P225](../../../design/2026-10-08-pdos-next-design-confirmation.md#p225)。本次验证对象是未提交的工作树。3038 的四项首次复现、P1 的具体问题、答复、运行编号与页面计数见[第一批记录](README.md)。

## 业务口径

| 使用场景 | 本批行为 |
| --- | --- |
| 产品经理准备立项 | 售价、单件成本、模具投入各自携带币种。预计销量用件数，上市时间沿用提案上市窗口。G0 固定版本和来源须对当前读者可读。 |
| 负责人在首次试制前估算成本 | 可沿用 G0 单件目标或单独填项目目标，同时登记估算及其依据。差额为估算减目标。零是有效金额，缺值或币种不同留空，模具投入按总额单独展示。 |
| 工程师记录发现 | 在「问题与变更 → 项目问题」登记并关闭。记录保留具名操作者、来源、时间与处理结果。正式验证问题继续采用已有的轮次、判据和复验流程。 |
| 管理者看驾驶舱 | 汇总可读的未关项目问题与未合并、未关闭的可见验证问题。下一节点日期优先用预测日期，再取基线。延期天数按实际或预测完成日相对基线的日历天数计算，提前完成显示 0。 |
| 空项目开始试制 | 从轮次汇总或需要轮次的记录页进入同一项目的原有创建表单。提交沿用固定工程配置与制造配置的检查。 |
| 提交材料尚缺的 G0 | 缺关键规格或依据时须填写继续提交的理由。少于两个方案另有无替代方案理由。评审页按固定副本的可读权限展示理由。 |

## 已执行检查

| 范围 | 结果 | 覆盖 |
| --- | --- | --- |
| 后端定向无库回归 | 184 通过 | 项目驾驶舱、概念成本、立项成熟度、旧载荷序列化、G0 读取，以及小Pai 个人工作与钉钉读取回归。 |
| 前端业务组件与客户端 | 60 + 121 项通过 | 项目首页一键进入问题、建轮次入口按角色传递同一品类/型号/项目、空状态、商业字段与上市日期、提案文档、候选与个人看板。 |
| BFF | 93 通过 | 同源写入和品类、型号、项目路径约束。 |
| 类型和静态检查 | TypeScript、定向 ESLint/Ruff、`git diff --check` 通过 | 应用前端类型、新组件及受影响模块、服务端领域代码与新增迁移。 |
| 合同与迁移链 | 合同覆盖 87 个操作、105 个事件、70 个验收编号。唯一 head 为 `s0_0953`，前序为 `s0_0952` | 重新导出 OpenAPI 和命令载荷。此处只检查迁移链与合同。 |

可从仓库根目录复跑离线检查。

```sh
(
  cd server
  PYTHONPATH=.:../packages/pdos-agent-runtime/src .venv/bin/python -m pytest -q \
    tests/projects/cockpit \
    tests/categories/preproject/{test_proposal_views,test_proposal_voices,test_evidence_g0_unit,test_personal_g0_reviews}.py \
    tests/agent/kernel/{test_personal_work_reads,test_dingtalk_reads_binding}.py
)
(
  cd web
  node --test src/features/projects/{project-views,project-build-summary,project-build-engineering,project-professional-records,project-cockpit-views}.test.mjs \
    src/features/categories/proposals/proposal-create-form.test.mjs src/features/my-work/lib/personal-boards.test.mjs
  node --test src/features/categories/preproject/*.test.mjs src/lib/domain-candidate.test.mjs
  node 'src/app/api/[...path]/route.test.ts'
  node node_modules/typescript/bin/tsc --noEmit --incremental false
)
PYTHONPATH=server:packages/pdos-agent-runtime/src server/.venv/bin/python tools/validate_contracts.py
```

## 待联验

1. 隔离 PostgreSQL。原隔离环境标记为 `98c51f4f`，检查脚本在 `docker inspect` 阶段受限。另建临时 PG16 实例的初始化在 `shmget` 被拒绝。两个新增联验用例均已成功收集，执行和迁移往返待能核对独立 `pdos_test` 的环境恢复。
   - `server/tests/projects/cockpit_pg/test_cockpit.py::test_concept_stage_issue_and_cost_follow_the_reader_and_survive_retries`。从已批准商业条目继承 39.50 CNY，用 42.20 CNY 估算核对 2.70 CNY 差额，登记及关闭问题，验证重复提交、版本冲突、跨角色权限及两个视图的计数。
   - `server/tests/categories/preproject/test_g0.py::test_empty_concept_needs_named_explanation_visible_in_frozen_review`。检验提交缺项被拒绝、填写说明后可提交，以及评审人能读到两项固定理由。
2. 3038 预览。端口处于监听状态，本次会话的本机 HTTP 连接返回 `Operation not permitted`，浏览器连接超时。预览尚未装入本批迁移和页面。恢复后，使用第二批候选逐步核对概念项目的问题登记、关闭、概念成本、驾驶舱对账及创建轮次。3038 的管理员身份不能替代三角色走查，后者使用独立登录入口。

## 联验结果（2026-11-29，接上文“待联验”）

由 W12 的走查优化会话补做。上文的代码不是这个会话写的；这里只做验收，并改了验收中发现的两处问题。

### 隔离 PostgreSQL

环境是该会话自己的隔离 `pdos_test`（标记 `98c51f4f`）。

| 检查 | 结果 |
| --- | --- |
| 迁移往返 `s0_0952 → s0_0953 → s0_0952 → s0_0953` | 通过 |
| `tests/projects/cockpit_pg/test_cockpit.py`、`tests/projects/cockpit`、`tests/categories/preproject/test_g0.py` | 47 项通过，包含上文两条待执行用例：概念阶段问题与成本（继承 39.50 CNY、估算 42.20 CNY、差额 2.70、重复提交、版本冲突、跨角色权限、两个视图计数）和 G0 缺项说明 |
| 更大范围回归（立项前全部用例、驾驶舱、`tests/my_work`、个人工作读取、候选包；排除真实模型用例 53 项） | 第一次 1,470 项通过、5 项失败，5 项都是原件生命周期目录的用例，原因见下文第 3 处；修复后这组 68 项全过 |
| 其他依赖生命周期目录的用例（14 个文件） | 172 项通过、3 项失败。失败的 3 项在 `tests/knowledge/pg/test_answer_footprint_pg.py`，报“读取须绑定实际运行、模型回复和登记工具”，出自工具宿主的读取绑定检查，与本批无关，登记在清单 D813 |

### 预览（3040 热更新版，同一后端）

预览库先备份（`.local/personal-preview/backups/before-s0_0953-20261129-174936.dump`，317 张表的数据），再升到 `s0_0953`，API 和 Worker 重启。升级前预览后端跑的是带新字段的代码，库还在 `s0_0952`；按代码看，这段时间读取提案提交记录会报缺列，接口日志里没有看到实际报错。

| 项 | 操作 | 结果 |
| --- | --- | --- |
| D804 | 打开 A3 项目 | 一级标签有“产品与工程”“问题与变更”，点一次进入项目问题；选了“试制与验证”后“更多”按钮显示这个名字 |
| D801 | 在 A3 登记一条来源为“试模”的问题，再填处理结果关闭 | 登记后列表“已登记 · 1”，概览“未关闭问题”出现这一条，驾驶舱“未关问题”为 1；关闭后列表显示处理结果，驾驶舱变为 0 |
| D800 | 在 A3 概览填单件目标 39.50、估算 42.20、依据 | 概览显示“单件目标 39.50 CNY · 当前估算 42.20 CNY · 差额 2.70 CNY”和依据；[截图](batch-2-overview-cost.jpg)。新建提案表单有金额币种、目标售价、单件目标成本、模具投入、预计销量、计划上市日期（只看了表单，没有提交） |
| D803 | 项目列表的驾驶舱 | A3：下一节点日期未知、较基线延期待排期、单件成本差额 2.70 CNY、未关问题与概览一致；A2 没有估算，差额为待核对；[截图](batch-2-cockpit.jpg) |
| D802 | A3 的“试制与验证” | 空状态写明由谁建立，并有“新建试制轮次”按钮；点开是原有的“工程配置与试制轮次”表单，所属项目已选中 A3；[截图](batch-2-builds-empty.jpg) |

预览里留下的验收数据：A3 上一条已关闭的问题和一版概念成本，文字都以“[验收]”开头。这张表只能追加，删不掉。

### 验收中发现并已改的三处

1. 驾驶舱每个项目的四个数挤在一行，每格约 60 像素，“2.70 CNY”被截成“2.70 C…”，标签折成两三行。改为两列两行，四个值都完整显示。
2. 问题列表不显示谁登记、谁关闭、何时关闭。P225 要求具名记录，而已关闭的问题只能在这个列表里看。读取接口补上登记人、关闭人和关闭时间，列表显示出来；隔离库用例加了对应断言。
3. 新表 `project_tracking_entries` 和新字段 `proposal_submissions.missing_inputs_reason` 没有登记进原件生命周期目录（`originals/lifecycle/catalog.py`）。目录与库结构对不上时，原件的引用计数和隔离检查一律按未知处理，回归里有 5 项因此失败；预览库升到 `s0_0953` 后到修复前的这段时间，预览上也是这个状态。两者都是不引用任何原件或来源的自由文本，按不消耗来源登记。

### 仍未验的

- 从空项目完整建出一轮试制（BOM、工程配置、制造配置、建轮次，四步各有确认）没有走完，只验了入口和项目绑定。
- 提案批准后商业目标继承到项目，只有隔离库用例覆盖，没有在预览上走一遍立项批准。
- 私有项目隔离、非负责人不能改成本，只有隔离库用例覆盖；预览只用了管理员一个账号。
- 新建试制轮次表单里“计划开始（UTC，未知可空）”仍按 UTC 填写，与 D799 的时间口径不一致，没有改。
- 3038 的打包版前端没有换，新页面只在 3040 上。

