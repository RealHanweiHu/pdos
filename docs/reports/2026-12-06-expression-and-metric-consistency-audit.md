# 全项目表达与口径一致性审核（2026-12-06）

起因：用户问“立项提案是不是有更好的表达方式、相关业务能不能优化”，随后要求“重新审核整个项目，看看其他地方是否有类似的问题”。

立项书本身已按 [P256](../design/2026-10-08-pdos-next-design-confirmation.md#p256) 改完（见第 1 节）。全项目审核由四个只读子代理分区完成，审核期间代码有其他会话的未提交改动，行号以 12-06 晚的工作区为准，可能略有偏移。每条都在代码里核对过；“登记”一栏是在[唯一清单](../../tasks/ai-native-integrated-todo.md)里按关键词查的结果。登记入清单的是 [W17](../../tasks/ai-native-integrated-todo.md#w17-expression)。

## 1. 立项书这次改了什么（P256）

- **名称**：“立项提案 / 提案”统一为“立项书”，界面上不再出现“G0”，评审与决定统一叫“立项评审 / 立项决定 / 批准立项”。状态为：草稿、评审中、已立项、退回修改、不立项、已撤回。版本写“第 N 版”。工程变更里的“变更提案”不受影响。
- **立项摘要**：立项书正文最上方由系统直接算出（不经模型）单台毛利与毛利率、模具回收台数、预计总毛利、离上市还有几周，列出最先要看的三件未定的事，并说明规格里有几项人工确认、几项 AI 草稿、几项待确认，以及多少条内容有出处。
- **价格口径**：新增“到手净价（不含税）”。零售价含渠道分成和税，不能直接和出厂成本相减，所以毛利和回收只按净价算；没填净价、币种不同或净价不高于成本时，写明原因而不是给出错误数字。
- **按来源分模板**：客户需求问“接不接这单”（为什么接这单 / 客户要什么 / 客户目标价 / 我方报价），自主新品问“值不值得做”，派生迭代问“改得值不值”。
- **去干扰**：规格卡片不再逐行挂“未关联规格字典”，只在展开详情里显示。
- **没动的**：对象名、表名、命令名、接口路径与小Pai 的技能包和工具说明。技能包里的“提案”随下一次修订一起改，单为改词升版会让按“租户 × 技能包 × 模型版本”记录的 T0 资格重审（同 P255 的做法）。

## 2. 全项目同类问题：五个根因

四个区共报 92 条（产品 22、项目 23、我的工作与小Pai 25、制造与质量 22），绝大多数未登记。它们可以归到五个根因，按根因去修比逐条修省事，也不会修好又复发。

| 根因 | 典型表现 | 涉及条目 |
|---|---|---|
| A. 每个组件各写一份中文映射 | “谁能看”有 9 种写法；定义定稿状态 5 种叫法；运行状态、门禁状态各 3 套；“候选 / 草案 / 提议 / 待确认内容”6 种名词；变更令 / 变更单 / 变更记录 | P-1、P-2、P-5、P-7、P-8、P-21、J-9、J-10、J-12、J-21、J-22、W-2、W-14、W-16、W-18、M-7、M-10、M-13、M-14、M-18、M-21 |
| B. 内部机制露给用户 | UUID、64 位摘要、JSON 原文、英文枚举兜底、ISO 时间与 IANA 时区要手敲、操作码 `work.task.create`、T0/T1、“资料合同”“白名单”“租户”“token” | P-3、P-18、P-19、P-20、J-8、J-14、J-15、J-19、J-20、J-23、W-3、W-4、W-11、W-12、W-13、W-17、W-19、W-21–W-24、M-4、M-6、M-15、M-16、M-22 |
| C. 同一个数各处各算 | 成本差额只核对币种（含税、范围、一次性费用都不管），驾驶舱和本周一页的“成本超目标”建立在它上面；“已滑期”与“延期 0 天”同行出现；“需要我处理”三处三个数；周报缺失管理者看到 0、负责人却在被催；150 美元和 150 元落在同一价格带 | J-1、J-2、J-4、J-5、J-7、W-1、W-15、W-20、W-22、P-9–P-13、M-1–M-3、M-9、M-11、M-19 |
| D. 要人拍板的地方没有结论 | 阶段评审决定藏在默认折叠区；基线批准看不到完工日期和差异；确认卡把服务器预览字段全列出来；放行、ECN、试制开工的确认框是整份内容；标准品匹配没有“X 款全部满足”这一行 | J-3、J-6、J-13、J-18、W-5、W-9、P-14、P-15、M-5、M-8、M-17 |
| E. 一套模板套所有类型 | 法规页沿用竞品的空状态；三种派生共用一张表；试模轮次默认排除模具费；概念成本到量产仍叫“概念成本”；所有项目通知都叫“项目动态” | P-16、P-17、J-16、J-17、W-6–W-8、W-10、W-25、M-12、M-20 |

## 3. 建议的收口顺序

1. **先修会算错的数（根因 C）**。M-1 / J-4 成本差额：目标与估算都带口径（含税、范围、是否含一次性费用），口径不同就显示“口径不同，无法比较”，不算差额；估算优先取试制轮次的成本估算。同时把延期、周报缺失、问题数、门禁与健康度标签收到 `projects/cockpit/rules.py` 一处产出“数值 + 中文标签 + 一句定义”（J-1、J-2、J-5、J-7、J-9），“需要我处理”链只读服务端同一个计数（W-1、W-2、W-15）。这些是正确性问题，管理者据此判断项目。
2. **共享显示层，加一条检查（根因 A、B）**。在 `web/src/lib/` 收拢可见范围、定义状态、运行状态、草案名词、规格字段、价格类型、派生类型、轮次与放行用语几张表，各页只从这里取；加一个前端测试扫界面源码：不允许 `JSON.stringify` 进正文、`?? 原始值` 兜底、`v{revision}`、UUID 和摘要直出，技术信息只进默认收起的“技术详情”。日期时间输入统一用本地控件加时区选择，显示统一 `formatMoment`。
3. **决策摘要骨架推广（根因 D）**。立项摘要的做法（结论 / 关键数字 / 最先要看的未定事项 / 依据可信度，确认卡再加“能否撤回”）做成一个通用骨架，依次用到：对话确认卡与“要我决定”（W-5、W-9）、阶段评审决定卡与基线批准（J-3、J-13，和 W15 D820、W16 D823 一起做）、放行与外部交接（M-4、M-5，同时把 JSON 文本框换成逐字段表单）、ECN 批准（M-8）、试制开工（M-17）、标准品匹配（P-14）。
4. **按类型分模板（根因 E）**，零散，随各区下一次改动带上。

## 4. 完整清单

路径前缀：`web/` = `web/src/`，`cat/` = `web/src/features/categories/`，`srv/` = `server/pdos_next/domain/`。

### 4.1 产品区（品类、型号、定义、对标、原件）

| 编号 | 类 | 位置 | 现象 | 建议 | 登记 |
|---|---|---|---|---|---|
| P-1 | 1 | `cat/model-workspace.tsx:41,126,152,156`；对照 `cat/product/product-definition.tsx:21-23` | 型号概览把私有立项定版写成“仅本人”，定义页对同一版本写“本人、评审人与项目团队可读” | 概览复用定义页的 `definitionState`、`definitionAudience` | 未登记（PM11 只修了定义页） |
| P-2 | 1 | `cat/product/product-definition.tsx:22,237`；`web/features/d47/definition-header-update.tsx:26`；`cat/lib/variant-view.ts:39,53`；`srv/categories/products/definition_items.py:77,79`、`freeze.py:182` | 定稿状态 5 种叫法：已发布、规格已冻结、立项定版、已封存、固定；定义页写“正式发布尚未开放”，但发布已存在 | 定一套：草稿 → 立项定版 → 已发布；“基于 vN”不再叫“固定” | 部分 |
| P-3 | 1 | `cat/preproject/category-matrix.tsx:53`；`competitor-segments.tsx:127,144`；`cat/category-material-editor.tsx:997`；`cat/product/definition-draft-actions.tsx:233,248,260`；`cat/create/category-create-form.tsx:239-242`；`cat/product/model-accounting.tsx:49`；`srv/categories/preproject/market_import.py:675` | 原始 UUID、64 位摘要、JSON 版本历史、`call_id`、“参数 {UUID} 不属于…” | 显示名称、日期、链接；编号只进悬停 | 本区未登记 |
| P-4 | 1 | `cat/category-home.tsx:93-95`；`cat/product/product-definition.tsx:254`；`product-variants.tsx:190`；`category-matrix.tsx:67` | 参数字典升版后每条竞品规格挂“未映射参数 · v2”；每条规格写死“· 待专业确认”；矩阵每行“固定 v3 · 未撤回” | 按 id 匹配；状态只在异常时显示 | 未登记 |
| P-5 | 1 | `cat/model-workspace.tsx:41`、`product-variants.tsx:190,203,210`、`original-files.tsx:93,97`、`web/features/shell/workspace.tsx:264,271`、`product-platforms.tsx:174,192`、`market-import-sheet.tsx:775,978` | “谁能看”9 种写法 | 一张公共映射，三档统一 | 未登记 |
| P-6 | 1 | `cat/model-workspace.tsx:22` 对照 `web/lib/project-workspace-navigation.ts:14`；`original-files.tsx:24` | 同一面板型号页和项目页叫法不同；提示指向不存在的标签；“原始资料”与原件混用 | 共用标签表；提示写成链接 | 未登记 |
| P-7 | 1 | `product-variants.tsx:186,206`；`cat/lib/variant-view.ts:20`；`product-platforms.tsx:174,193,203`；`web/lib/domain-candidate.ts:24` | 派生 / 派生型号 / 变体 / 客户范围混用；“变基”“旧父 / 新父”等 git 用语 | 统一“变体”；“重核”改“跟进新版定义” | 未登记 |
| P-8 | 1 | `product-definition.tsx:222-226`；`product-variants.tsx:200`；`definition-draft-actions.tsx:247-254`；`category-material-editor.tsx:539,590`；`web/lib/product-view.ts:63` | 4 个规格编辑器同一字段叫法不同（判定 / 核对 / 验证方法等），露出“稳定参数键”“确定性计算” | 抽共享规格字段标签模块 | 未登记 |
| P-9 | 4 | `cat/category-home.tsx:304-305`；`material-charts.tsx:24,69-79` | 批发价、目标价显示为“价格类型未知”；价格分布把含税与不含税、批发与零售画在同一轴 | 按“类型 + 含税”分组 | 未登记 |
| P-10 | 4 | `category-matrix.tsx:90-107`；`srv/categories/preproject/category_matrix.py:206-211` | 同一组价格带分界套到每个币种；“未放入”计数和列表条数口径不同 | 分界按币种设置；计数统一用对象 | 未登记 |
| P-11 | 4 | `cat/product/model-accounting.tsx:44-60` | “费用记录”显示的是 token 数，无单位，和产品成本并排 | 改名“AI 用量”，标单位 | 未登记 |
| P-12 | 4 | `material-charts.tsx:136-150`；`market_import.py:572` | “样本合计”把评论行数与问卷人数相加 | 按来源分列 | 未登记 |
| P-13 | 4 | `product-definition.tsx:246`；`shell/workspace.tsx:264`；`original-files.tsx:86`；`original-lifecycle.tsx:140`；`category-home.tsx:247-253` | “来源”有 4 种计数单位；首页大数字和小字口径不同 | 统一“X 份原件 · Y 处引用” | 本区未登记 |
| P-14 | 2 | `cat/preproject/standard-match.tsx:169-184` | 决定“走报价还是立项”的页面没有结论行，且只认已发布定义 | 顶部写“N 款中 X 款全部满足、最接近的是…”与依据状态 | 未登记 |
| P-15 | 2 | `product-variants.tsx:210`；`competitor-segments.tsx:139-144` | 派生保存确认框并排列出全部字段；续版确认靠 JSON | 顶部写改动数量、可见范围变化 | 未登记 |
| P-16 | 3 | `cat/category-home.tsx:234,290,301` | 法规页沿用“点上方新增”的空状态，但没有新增入口 | 按资料类型写提示或补入口 | 未登记 |
| P-17 | 3 | `product-variants.tsx:186,195-197` | 客户、地区、配置三种派生共用一张表，不问哪个客户、哪个地区 | 按类型给必填字段 | 未登记 |
| P-18 | 1 | `original-lifecycle.tsx:116,150` | “保留至（必须包含时区）”要手写 ISO 时间 | 日期时间选择器 | 输入侧未登记 |
| P-19 | 1 | `original-files.tsx:91,97` | 提示按“第几份”区分，列表却没有这个编号 | 列表补“第 N 份”与上传时间 | 未登记 |
| P-20 | 1 | `product-platforms.tsx:185-197` | “已关联 · v3”与“平台版本”两个版本并列；露出“租户” | 去掉记录版本号 | 未登记 |
| P-21 | 1 | `category-matrix.tsx:37-113`；`category-home.tsx:300,305`；`market-import-sheet.tsx:978`；`definition-draft-actions.tsx:225` | 翻译表缺项时显示英文枚举；价格带写成“[150, 300)” | 缺项显示“其他 / 待核对”；写“150–300 元” | 未登记 |
| P-22 | 1 | `standard-match.tsx:156-199`；`category-material-editor.tsx:1074` | 同一功能三种叫法；参数下拉露出版本号 | 统一叫法 | 未登记 |

### 4.2 项目区（驾驶舱、计划、阶段评审、任务、周报）

已排除 P251、P253 已决定要改的内容。

| 编号 | 类 | 位置 | 现象 | 建议 | 登记 |
|---|---|---|---|---|---|
| J-1 | 4 | `web/features/projects/project-manager-cockpit.tsx:69,104-110`；`srv/projects/cockpit/portfolio.py:182-246`；`web/lib/project-cockpit.ts:166-169` | 汇总条“资源冲突 N”数格子、点开按项目过滤；汇总数不随筛选变，图表却随筛选变 | 汇总数等于点开后的行数，随筛选重算 | 未登记 |
| J-2 | 4 | `srv/projects/cockpit/rules.py:146-185`；`cockpit/weekly.py:200-203`；`weekly-brief.tsx:53` | 驾驶舱“已滑期”与本周一页“延期”两套口径，同一行可同时出现“已滑期”和“延期 0 天”；没有预测时把基线当下一节点日期 | 一个规则函数、一个词“延期 N 天” | 未登记 |
| J-3 | 2 | `web/features/projects/project-governance.tsx:134-150` | 阶段评审决定藏在默认折叠区，只有两个按钮 | 页顶决定卡：结论、出口条件 x/y、最严重阻塞、依据是否最新 | 部分（D820、D823） |
| J-4 | 4 | `srv/projects/tracking.py:311-318`；`project-tracking.tsx:109-121`；`weekly.py:237,290-294` | 成本差额只核对币种，忽略含税与口径；概览混放单件与总额；本周一页丢了“单件” | 口径一致才算差额；文案“单件成本比目标高 ¥2.70（不含税）” | 部分 |
| J-5 | 4 | `srv/my_work/views.py:401`；`srv/projects/work/status_prompt.py`；`project-overview.tsx:122`；`weekly-brief.tsx:57` | 负责人按 5 个工作日被催周报，管理者看到“缺失 0” | 缺失统一按默认规则判断 | 未登记 |
| J-6 | 2 | `srv/projects/work/status_draft.py:118-127`；`cockpit/rules.py:207` | “最近进展”取周报第一句，而第一句是日期和任务清单 | 草稿第一句生成结论 | 未登记 |
| J-7 | 4 | `tracking.py:398-417`；`project-tracking.tsx:85` | “未关问题”与问题页“已登记 N”口径不同 | “未关闭 N · 已关闭 M” | 未登记 |
| J-8 | 1 | `web/lib/project-governance.ts:56-66`；`project-work.tsx:504`；`project-cockpit.tsx:71` | 预填进输入框、以本人名义发出的小Pai 提示里有 `stage_id=…`、`work.task.read`、“候选（T0/T1）” | 提示只写人话，ID 作隐藏上下文 | 未登记 |
| J-9 | 1 | `web/lib/project-governance.ts:21`；`project-overview.tsx:37`；`cockpit/rules.py:77-82` | 门禁状态三套中文 | 只用后端 `state_label` | 部分 |
| J-10 | 1 | `project-workspace-navigation.ts:6-7`；`project-governance.tsx`；`project-manager-cockpit.tsx`；`weekly.py:272` | 阶段与门禁 / 评审与交付 / 提交评审 / 提请门禁评审 / 阶段决定 / 下一门禁 / 下一节点混用 | 对象“阶段评审”，动作“提交评审 / 批准进入下一阶段 / 退回”，界面去掉“门禁”“G1” | 未登记 |
| J-11 | 1 | `weekly-brief.tsx:43`；`weekly.py:245`；`web/features/projects/lib/weekly-brief.ts:67` | 页面叫“本周一页”，复制与打印叫“项目周报”，与 P253 的“项目周报”撞名 | 另起名“本周项目一览” | 未登记 |
| J-12 | 1/4 | `weekly-brief.tsx:64`；`weekly.py:183,283`；`project-planning.tsx:292` | 阶段模板 / 阶段框架 / 阶段路径混用；已完成全部阶段的项目显示“未采用阶段框架” | 统一“研发流程”；完成的显示“阶段已完成” | 部分（D828） |
| J-13 | 2 | `project-governance.tsx:134,150` | 基线批准只有“当前计划 v3 · 未批准为基线”和一个按钮 | 一行摘要：完工预测、关键节点、相比上版基线的变化 | 部分 |
| J-14 | 1 | `project-governance.tsx:21,133-149`；`project-work.tsx:522,646` | 办理人 ID、run_id 前 8 位、决定 ID、内部位置串直出 | 姓名、标题、日期 | 部分 |
| J-15 | 1/4 | `project-planning.tsx:29,387-388`；`web/lib/project-plan-view.ts:120` | “计划起点（UTC）”“例如 Asia/Shanghai”“manual-v1”；默认 UTC 使 09:00 按 UTC 排期 | 默认读者或工厂时区，隐藏日历版本 | 未登记 |
| J-16 | 3 | `project-overview.tsx:109`；`tracking.py:332-342` | 到量产阶段仍叫“概念成本”，客户定制项目也用目标售价 / 预计销量 | 按阶段与项目类型选标题和字段 | 未登记 |
| J-17 | 3 | `project-governance.tsx:24,132`；`srv/projects/governance/service.py:359` | 概念阶段也显示“制造 待核对”“交付适用性 待核对” | 只显示当前阶段涉及的成熟度 | 未登记 |
| J-18 | 1/2 | `governance/service.py:243-301`；`governance/rules.py:32` | 检查项说明是写死的技术描述，“待核对”时不说缺什么 | 按状态写出缺口 | 部分 |
| J-19 | 1 | `project-release-packages.tsx:86-115`；`project-build-readiness.tsx:24`；`project-manufacturing-preparation.tsx:84-106`；`project-pilots.tsx:70` | “校验值（SHA-256）”“系列指针”“固定来源现读标记 true” | 收进“技术详情” | 部分 |
| J-20 | 1 | `project-overview.tsx:87`；`srv/projects/npi/spine.py:163` | “负责角色 project_manager” | 映射成中文角色名 | 未登记 |
| J-21 | 1 | `npi-task-picker.tsx:131-136`；`governance/rules.py:17` | “衍生开发 · DRV / 工程变更 · ECO / IDR / OBT”，未知类型 toUpperCase | 与流程模板共用类型名表 | 未登记 |
| J-22 | 1 | `project-work.tsx:354,646,679,704`；`project-overview.tsx:246` | 立项留下的事项有 4 种叫法 | 统一“立项遗留事项” | 未登记 |
| J-23 | 1 | `srv/projects/cockpit/overview.py:313`；`project-overview.tsx:183` | 未登记的操作直接显示操作码（潜在） | 归入“其他操作” | 未登记 |

### 4.3 我的工作、收件箱、小Pai、设置

| 编号 | 类 | 位置 | 现象 | 建议 | 登记 |
|---|---|---|---|---|---|
| W-1 | 4 | `web/features/shell/app-shell.tsx:424`；`srv/my_work/boards.py:36`；`web/features/my-work/inbox.tsx:507-559` | 三处都叫“需要我处理”，算法各不相同，数字对不上 | 读同一个服务端计数，或改名 | 部分（D809 U10） |
| W-2 | 1 | `my-work-overview.tsx:37,184`；`my-work.tsx:321,421`；`lib/my-work-items.ts:26,29`；`notifications/service.py:34-35` | 要我拍板 / 要我决定 / 待决定 / 待确认 / 小Pai 需要我 混用 | 定一个名字，前后端一起换 | 部分（D809 U8） |
| W-3 | 1 | `web/features/xiaopai/run-process.tsx:131` | “work.task.create · 第 1 版”加记录 UUID | 用中文操作名 | 未登记 |
| W-4 | 1 | `xiaopai.tsx:485-491`；`run-reconciliation.tsx:96`；`pai-conversation.tsx:180` | “错误代码：EXTERNAL_OUTCOME_UNKNOWN”、运行编号、原样 JSON | 显示原因与下一步，编号折叠 | 未登记 |
| W-5 | 2 | `xiaopai/candidate-review.tsx:47`；`run-candidates.tsx:230,233` | 确认弹窗列出全部字段（含英文 key 和编号），影响说明只是其中一行 | 统一三行开头：会改什么 / 影响谁 / 能否撤回 | 未登记 |
| W-6 | 3 | `srv/my_work/notifications/service.py:294` 等 | 立项批准、加入团队、周报等通知标题一律“项目动态” | 按类型写标题 | 未登记 |
| W-7 | 3 | `web/lib/domain-candidate.ts:4`；`my-work/lib/run-decisions.ts:15` | 普通新建任务的草案也叫“资料跟进任务” | 默认“新建任务” | 未登记 |
| W-8 | 3 | `inbox.tsx:480,484` | 每条小Pai 行都写“等你回复或确认草案” | 按实际分开写 | 未登记 |
| W-9 | 2 | `inbox.tsx:477-486`；`agent/domain_bindings/generic_candidates.py:194` | 卡片标题取提问首行或模型理由句 | “对象名 · N 项待确认” | 部分（D797） |
| W-10 | 3 | `inbox.tsx:504` | 所有提醒都写“任务提前一个工作日提醒” | 按提醒类型写 | 未登记 |
| W-11 | 1/4 | `lib/my-work-items.ts:191,229` | “2026-12-08T18:00:00+08:00 · Asia/Shanghai”“任务版本 v3” | `formatMoment`，去掉版本号 | 未登记 |
| W-12 | 1 | `settings/automation-rules.tsx:22,223,224` | “首次计划时点（含时区 ISO）”“实际项目 UUID”、JSON 规则内容 | 选择器替代手填，状态用中文 | 部分（D447） |
| W-13 | 1 | `web/lib/run-process.ts:57-80`；`xiaopai/run-process.tsx:113,125` | “所需资料合同不匹配”“同档位白名单切换备用模型” | 改成结果句，计量类步骤不展示 | 未登记 |
| W-14 | 1 | `run-candidates.tsx`；`intake-candidate.tsx`；`run-decisions.tsx`；`candidate-batch.ts` 等 | 候选 / 草案 / 提议等 6 种名词，按钮动词 6 种 | 名词“草案”，主按钮“确认保存” | 未登记 |
| W-15 | 4 | `my-work-overview.tsx:36-39,162` | 看板“全部”跳到的分组与看板内容和数字对不上 | 每块看板对应自己的筛选 | 未登记 |
| W-16 | 1 | `inbox.tsx:52-59`；`xiaopai/session-history.tsx:25`；`run-process.ts:70,249-257` | 运行状态三套叫法 | 共享运行状态表 | 未登记 |
| W-17 | 1 | `agent/session/run_failure.py:48`；`agent/kernel/tool_failures.py:89`；`web/lib/getting-started-manual.ts:55,77` | 提示里的设置路径与实际菜单名不一致 | 路径从设置分区定义生成 | 未登记 |
| W-18 | 1 | `run-decisions.tsx:89-186`；`inbox.tsx:386` | “忽略”与“归档”指同一状态 | 统一一个词 | 未登记 |
| W-19 | 1 | `run-decisions.tsx:104` | 按 T1 / 其他分成“待确认”“小Pai 起草”两种标签 | 写成后果，如“确认后直接保存” | 未登记 |
| W-20 | 4 | `my-work/inbox-reminders.tsx:24-33` | 列表写“12月8日 截止”，详情写原始日期与写死的“北京时间” | 统一 `formatDay` / `formatMoment` | 部分（D799） |
| W-21 | 1 | `srv/my_work/attention_due_prompts.py:44-49`；`attention_decisions.py:156-171` | “确定性到期追问，未经模型”“阶段回执”“授权意图” | 按术语表改写 | D809 U6 余项 |
| W-22 | 4 | `settings/personal-memory.tsx:22`；`xiaopai/memory-usage.tsx:16-21` | 截原始时间串前 10 位，取到 UTC 日期，早 8 点前显示成前一天 | 用 `formatDay` | 未登记 |
| W-23 | 1 | `agent/session/run_failure.py:27-153`；`settings/platform-settings.tsx:174` | 给普通用户的失败说明里有“租户管理员”“token 额度”和 UUID | “工作区”“用量”，编号放进复制按钮 | 未登记 |
| W-24 | 1 | `my-work/handover-items.tsx:49`；`xiaopai/file-upload.tsx:36`；`source-picker.tsx:120` | “服务器已核对本次…的材料”“固定绑定记录” | 只写结果与下一步 | 部分 |
| W-25 | 3 | `lib/my-work-items.ts:263` | 所有开测承诺写死“我 → 接收人未记录” | 有接收人就显示 | 未登记 |

### 4.4 制造、供应、成本、质量、外发

| 编号 | 类 | 位置 | 现象 | 建议 | 登记 |
|---|---|---|---|---|---|
| M-1 | 4 | `srv/projects/tracking.py:316-318`；`project-tracking.tsx:109` | 立项目标成本与当前估算只核对币种就算差额；试制轮次的成本估算有“不含税·材料”口径但没打通；驾驶舱和本周一页据此统计“成本超目标” | 两边都带口径，不一致不算差额；估算优先取试制轮次 | 未登记 |
| M-2 | 4 | `srv/projects/tooling_progress.py:288-289`；`tool_trials/schemas.py:35-39`；`tooling-progress.tsx:54` | “模具版本改过 N 次”按记录版本算，改件号也计一次；与“修模 N 次”并排 | 只在模具版本字段变化时计数 | 口径未登记 |
| M-3 | 4 | `web/features/builds/build-supply.tsx:155` | 固定显示“供给数据不完整”，同页历史却显示“完整” | 按 `scope_complete` 显示 | 未登记 |
| M-4 | 1/3 | `web/features/manufacturing/release-packages.tsx:34,123`；`external-handoffs.tsx:28,109,114`；`release-exceptions.tsx:25-32,99`；`native-pilots.tsx:122` | 发布包、放行决定、外发授权、例外共用“高级材料 JSON”文本框，说明写字段名；读取侧 `<pre>{JSON}</pre>` | 每种操作逐字段表单，JSON 只留开发者入口 | 部分（D809） |
| M-5 | 2 | `release-packages.tsx:41,128` | 放行页与签署弹窗没有结论、未通过项数、最大风险 | 决策摘要卡 | 未登记 |
| M-6 | 1 | `srv/manufacturing/supply_cost/engine/costs.py:210-455`；`builds/lib/build-cost-view.ts:27` | 多个问题代码没有中文映射，界面显示英文句子 | 补齐映射，缺项显示通用中文 | 未登记 |
| M-7 | 1 | `release-packages.tsx`；`release-exceptions.tsx:19`；`field-feedback.tsx:104`；`customer-acceptances.tsx:42` | 发布包 / 工程决定 / 签署决定 / 制造发布版本 / 例外放行混用 | 发布包、放行决定、放行例外 | 未登记 |
| M-8 | 2 | `builds/build-change-approvals.tsx:131-138` | ECN 批准页没有影响件数、库存处置、成本影响、生效点汇总 | 顶部影响摘要 | 未登记 |
| M-9 | 4 | `supply-cost/cost-breakdown.tsx:27-36`；`costs.py:239,459-466` | “本轮成本估算”不含一次性费用但没写明；部分和与总额并排；一次性费用行写“未知” | 标题写明口径；部分和标“仅已知项”；写“不适用” | 未登记 |
| M-10 | 1/4 | `build-cost.tsx:24,109` 对照 `cost-breakdown.tsx:10,25` | 同一页“不含税”与“未税”、“材料”与“仅物料”并用 | 共享映射 | 未登记 |
| M-11 | 4 | `supply-cost/coverage-shortages.tsx:34` | 库存数量没有单位 | 补单位 | 未登记 |
| M-12 | 3 | `build-cost-view.ts:20,97`；`web/lib/build-preparation-view.ts:85` | 试模轮次默认排除模具一次性费用，填了还报错 | 按轮次类型给默认值 | 未登记 |
| M-13 | 1 | `build-execution.tsx:140`；`supply-cost/display.tsx:20`；`project-build-summary.tsx:81` | 术语表规定 Build 改“试制轮次”，仍有残留；下拉框名称各不相同 | 统一“试制轮次” | D809 余项 |
| M-14 | 1 | `shell/lib/workspace-navigation.ts:43`；`build-handoff.tsx:153`；`external-handoffs.tsx:58-109` | 外发对象四种叫法 | 统一“外部交接与回执” | D809 余项 |
| M-15 | 1 | `release-packages.tsx:34,37`；`external-handoffs.tsx:20,24`；`tool-trials.tsx:79`；`cost-breakdown.tsx:35-38` 等 | UUID 片段、哈希、内部行标识直出 | 显示名称 | 部分 |
| M-16 | 1 | `build-handoff.tsx:34`；`build-start.tsx:27`；`field-feedback.tsx:108-112` 等 | 要手敲 ISO 时间和 IANA 时区，读取显示原始 ISO 串 | 本地日期时间控件 + 时区下拉；`formatMoment` | 未登记 |
| M-17 | 2 | `builds/build-start.tsx:116` | 试制开工确认把整个 `review.after` 递归展开 | 结论行在上，内容折叠 | 未登记 |
| M-18 | 1/4 | `build-change-orders.tsx:56` 等 | 变更令 / 变更单 / 变更记录；编号按列表位置生成会变；“N 项”与“N/M”两种计数 | 统一叫法与稳定编号 | 未登记 |
| M-19 | 1 | `native-pilots.tsx:36` 对照 `srv/projects/npi/starter.py:271` | 同一指标叫“首遍良率”和“整机直通率” | 同名并注明分母 | 未登记 |
| M-20 | 1 | `field-feedback.tsx:20` 对照 `customer-acceptances.tsx:41` | 客户承认有两个登记入口，没说以哪个为准 | 反馈里的只作线索 | 未登记 |
| M-21 | 1 | `build-cost.tsx:24`、`build-supply.tsx:28`、`bom-review.tsx:171` 等 | 可见范围五种写法 | 共用映射（同 P-5） | 未登记 |
| M-22 | 1 | `srv/exports/views.py:570-678` | BOM 差异导出“版本”“版次”两列相邻；“运行编号”列放 UUID | 合并为“版次”；编号移到追溯列 | 未登记 |
