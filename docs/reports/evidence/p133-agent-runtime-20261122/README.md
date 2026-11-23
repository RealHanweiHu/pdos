# P133 执行内核与 Temporal 子工作流验证

本地合成模型、连接器和搜索传输，使用已核对的独立 PostgreSQL `pdos_test`（52576，Alembic `s0_0941`）和本地 Temporal。源码位于含其他并行业务改动的共享工作树。本次未调用真实模型、连接器或外部搜索服务。恢复演练先生成历史，最终调度代码再对同一对父子历史执行发布回放。[关键运行文件摘要](runtime-sha256.txt)

| 范围 | 观察结果 |
| --- | --- |
| 声明式写入、等待和技能指令 | 第一切片 112 项通过。另有 16 项真实数据库回归通过，包括同 Run 品类采用、NPI 自动写入或一次确认、复验准备。拆包后复测服务器见证、重复输入、其他回执类型与执行绑定。[第一切片运行](slice-1-tests.log) · [协议回归](protocols.log) |
| 研究 Worker 恢复 | 一次搜索完成后和一次原文读取完成后分别杀掉 Worker。三个不同进程接回同一个子工作流和同一条父读取账本，最终生成可采用快照，原作业可重放。合成模型调用 7 次，搜索和网页读取各 1 次。收集 Activity 在这次运行用时 5.791 秒。[进程与账本](worker-recovery.log) · [Activity 执行时间](parent-activities.json) |
| 工作流历史 | 发布工具对上述父、子历史回放成功。MCP 独立用例还重放了连接器父子历史，核对两者都没有合成凭据与未核对原文，并验证已封存响应恢复无需重发网络请求。[发布回放](release-replay.json) · [MCP 用例](mcp.xml) |
| 原件、引用及文档比较 | 挂载原件的读取经真实子工作流产生一笔已结算的 `evidence.extract`。认证 HTTP 入口验证引用抽取和双文档比较，比较结果可幂等保存。[原件](evidence.xml) · [助手读取与比较](assistant.xml) · [多原件与子集](mounted-originals.xml) |
| 嵌入批次 | 同一批次提交后丢失应答，更换 Worker 后读取已发布向量。两次 Activity 尝试，一次服务商调用，一条计费账本。该历史通过 Replayer。记忆向量另经后台构建并由真实小Pai运行检索。[企业嵌入](embedding.xml) · [记忆向量原始测试条目](memory-vector-case.xml) |
| 分层 | 内核门禁扫描业务 ORM 表、技能名和导入。17 个 Python 文件共 2,562 行，另有一份校准数据。拆分后重新检查会话读取分类、上下文准入、品类候选、服务器见证与账本绑定。[AST 检查](architecture.log) · [定向单测](affected-unit.log) |

单独一批 13 项原件和中途取消/接续检查中，12 项通过。剩余用例的第二次建数沿用了上一轮原件 ID，且单测驱动跨认领复用了状态。修正测试建数与驱动后单例通过。[首次报告](extract-and-cancel-first.xml) · [修复后复验](mounted-originals.xml)

重复投递同一子工作流 ID 时只能收集已提交的认领。数据库连接失败使用可重试的公开错误，SQL 参数不进入工作流历史。[重复投递](child-idempotency.log) · [Activity 错误与取消](activity-retry.log)

服务端最终收集 13,718 项测试，Python 语法与未定义名称检查通过。范围回显与任意登记类型的候选等待也已复验。[工具与范围协议](tool-scope.log)

### v1.1 合同同步

同步前，三个清单登记的原稿 SHA-256 为 `297a564b…`，当前原稿为 `82184c48…`。以主线基点 `11feb036` 核对共享改动，原稿细化了任务取消与合并、会话显式关联范围、品类创建和附录 A 的辅助操作。品类创建前研究的顺序按 P132 执行，该决定明确取代 P124 在创建入口的默认顺序。本次保留了共享原稿。附录 A 的 87 个操作逐项核对了档位、AI 权限和事件。附录 B 的 70 个场景与预期结果逐字相符。[P132 决定](../../../design/2026-10-08-pdos-next-design-confirmation.md#p132)

先在同步前工作树的副本上运行正式导出器，再对比现有目录。三个清单只需更新来源摘要。OpenAPI 补入品类成员列表、个人对话品类草案编辑两个现有接口，增加三个模型和两个可选字段。已有 HTTP 操作、已有字段的定义和必填性均已核对，151 个已实现载荷的导出文件与同步前逐字节一致。在仓库根目录再次执行 `tools/export_contracts.py`，全部六份合同 JSON 与已审阅结果逐字节一致。`tools/validate_contracts.py` 通过，覆盖 87 项操作、105 个事件、70 项验收定义。[差异与正式校验输出](followup-contracts.log)

### 嵌入 Worker 重启

在 Temporal Python SDK 1.34.0、LangGraph 1.2.12 上，旧 Worker 停止轮询后仍持有一个等待批次应答的工作流实例。`Pregel.astream` 和 `PregelRunner.atick` 在下一台 Worker 和 Replayer 完成后仍然打开，垃圾回收时原工作流事件循环已经不可用。原用例的业务断言通过，把清理警告作为错误时进程退出码为 1。[首次运行](embedding-recovery.log) · [停机前后缓存和生成器观测](embedding-worker-lifecycle.log)

Worker 现于 SDK 完成停机后，向剩余的本地实例提交 `RemoveFromCache`，由实例自己的工作流事件循环释放任务。显式停机与上下文退出等待同一次清理。该适配使用当前 SDK 的内部实例缓存，升级 SDK 时由重启用例复核。嵌入工作流在沙箱初始化时加载图驱动。严格警告检查还发现了分词词典文件缺少关闭，现由调用方管理其文件句柄。

最终候选在 `pytest -W error` 下通过 44 项定向回归。批次故障用例在第一次提交向量后等待首台 Worker 停止接单，再丢失应答；第二台接手前断言旧图迭代器已关闭。两次 Activity 使用同一批次，首次发布，第二次读取已发布结果。合成服务商调用一次，唯一一条已完成的计费记录与预算实扣一致，预留归零。[严格警告回归](embedding-strict-regression.log)

另外在本地留存的 Temporal 命名空间执行 `tools/workflow_replay_check.py check`，筛选已完成的 `EnterpriseEmbedding`、`EnterpriseEmbeddingProjection`、`MemoryEpisodeVectors`。正式注册的工作流和插件回放 15 条历史，全部通过。[发布回放](embedding-release-replay.json) · [收尾候选文件摘要](followup-sha256.txt)

### 上线前排空、切换与回滚

2026-11-22 12:24 UTC 先做只读盘点。共享本地 Temporal 的 24 个非系统 namespace 中，仅个人预览有开放的小Pai工作流。以下账本按部署配置的租户核对，Temporal 按 namespace 和任务队列 `pdos-next-domain-v1` 核对。个人预览在 13:02 UTC 复查时仍等待同一回执。[只读盘点](drain-inventory.json)

| 本地预览 | 可自然结束的在途 Run | 需人工处理的 Run | 其他观察 |
| --- | ---: | ---: | --- |
| 当前预览 `pdos-current-preview-20261118` | 0 | 0 | 业务库已停机。原卷只读挂载，在断网的临时内存副本中核对了库名与标记。另有 213 条 queued、132 条 running 分属该 Worker 未配置的其他租户。原容器保持停机。 |
| 个人预览 `pdos-personal-preview-20261118` | 0 | 1 | Run `1d28a46e-5e43-402e-83ef-eed52f71eaa8` 停在旧节点 `xiaopai.await_category_adoption`。账本有两条既有输入，采用输入为零，Temporal 没有待执行 Activity。发起人可在原入口确认采用，或按本人意愿取消，再核对终态。 |

两个预览各有两条仍开放的定时维护工作流。盘点过程没有启动预览 Worker，也没有对预览执行发送信号、取消或重置。

演练使用 `pdos_test:52576`（`s0_0941`）、单独的本地 Temporal 服务和同一任务队列。三个独立进程依次运行旧构建 `11feb036`、当前 P133 候选、同一旧构建。演练借助本地客户端拦截新的小Pai启动请求，原 Worker 继续处理工具与确认回执。每一阶段都有一个普通 Run 自然完成，另一个 Run 经合成发起人调用正式品类预览和确认接口后完成。相同回执投递两次，只产生一个采用输入、一条创建回执。[进程、执行历史、回放及账本核对](drain-rehearsal.json)

| 切换方向 | 留有人工等待时 | 原 Worker 结算后 |
| --- | --- | --- |
| 旧版 → 候选 | 候选回放旧版的 34 个事件时，遇到 `xiaopai.await_category_adoption`，返回 `NondeterminismError`。保留旧 Worker 办完确认。 | 开放小Pai Run 归零。候选的发布工具回放剩余的维护定时器成功，候选进程接手同一队列并完成新 Run。 |
| 候选 → 旧版 | 旧构建的原注册插件回放候选历史时，遇到 `xiaopai.await_resolution`，返回 `NondeterminismError`。保留候选 Worker 办完确认。 | 旧版发布工具回放剩余维护历史成功。恢复的旧进程完成两个新 Run，旧版 ORM 也读回了三个阶段共六个已完成的 Run，并核对了每次确认的原生凭据、候选摘要和取消代次。 |

补派发演练复现了 HTTP 已经提交而 Temporal 尚未接单的窗口。直接启动及后台补派发各被阻止一次，业务记录保持 `queued`，Temporal 按同一 ID 返回 `NOT_FOUND`。恢复派发后，原 Run 完成，合成模型调用一次，再扫无待派记录。这一窗口要求值班人员同时核对账本和 Temporal。三个换版用例和一个入队用例通过。换版用例各报告六条 SQLAlchemy `Session.flush(objects)` 弃用提示。[测试日志](drain-tests.log)

首次诊断时，Temporal 的诊断日志混入了回放器的标准输出，导致演练脚本读取 JSON 失败。改为单独写入结果文件后，在新的专用 namespace 完整执行上述三个阶段。首次诊断留下的合成等待样本用于验证另一条出口。按原合成发起人身份调用领域取消与 Temporal 取消后，账本为 `cancelled`，Temporal 为 `CANCELED`，创建回执为零。[取消核对](drain-rehearsal.json)

此次验证范围为本地 Worker 和现有 schema 上的账本兼容性。实际发布仍需在目标部署关闭新请求与后台补派发，重新盘点并执行该队列的回放。[发布与回滚手册](../../../runbooks/release-and-rollback.md)


### 共享工作树回归复核

报告涉及的 12 个文件在修复前有 139 项通过、49 项失败、41 项初始化报错。其中 75 项涉及默认目录、拆包后的测试替身或隔离工具声明，15 项涉及同时整合的业务合同。修复后原 229 项及新增的跨提示词版本用例全部通过。[逐文件前后对照、目录摘要与只读盘点](review-regression.json)

默认构造的内核从已安装的技能包解析目录及所选提示词版本的上下文合同。宿主继续校验记忆配方、预载条件与抽取行声明。分别以现行提示词和 `1.1.0` 对比默认构造与宿主注册路径，两组的系统前缀逐字相同，各 18 个技能摘要一致。隔离读取夹具显式登记所在子任务，查找与抽取桩提供可核对的数量与覆盖范围。旧启动请求的幂等测试按原始六个字段重建摘要，复用请求和变更请求分别核对。

扩大验证首次运行 564 项时还发现两项测试依赖运行环境或顺序。资格测试现以已登记的旧提示词授予合成资格，再切换到历史回忆版本并验证失效，切回旧版后再次验证有效。提案引用测试曾替换全局来源读取函数，在领域模块首次导入时留下桩的引用，导致后续客户原件校验读到前一用例的正文。现仅替换数据库行和事务，直接执行真实来源与逐字引用校验。按原顺序复跑了受影响的用例。

逐项核对全部技能后，六类 NPI 自动操作的 T0 声明已与注册表一致。`work_management@0.1.13-draft` 修正了 `product.definition.publish` 的 AI 档位为 `T2-prepare-only`，注册工具没有执行操作键。该技能的新摘要仍按现行资格规则办理。

除上述 230 项外，另有 404 项主图、架构、资格、品类采用及 NPI 等关联回归通过。嵌入 Worker 重启在严格警告模式下单独通过 1 项，按用例名去重共 635 项。嵌入演练使用留存的本地 Temporal SQLite 副本，已提交批次在两台 Worker 上结算一次，回放工具核对三类工作流的 16 条已完成历史。Ruff 对五个 Agent 分层目录、workflows 及本次修改的 13 个测试文件执行仓库配置规则后通过，全仓 v1.1 合同校验通过。普通数据库回归仍有 SQLAlchemy 弃用提示，涉及 `Session.flush(objects)` 和 `DISTINCT ON`。[验证输出](review-tests.txt)

13:45 UTC 再次以只读事务和 Temporal 描述及历史核对个人预览。已配置租户仍有 1 个主图等待人工输入，Run `1d28a46e-5e43-402e-83ef-eed52f71eaa8` 最后调度的 Activity 是 `xiaopai.await_category_adoption`。采用输入为 0，待执行 Activity 为 0。须由发起人在原入口确认采用或取消，核对账本和 Temporal 终态后再切换 Worker。
