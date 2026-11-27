# W4 客户样品、会话隐私与只读分析交付

分支 `codex/w4-sample-privacy-sandbox`，基线 `b3aac07b`。本次交付覆盖客户样品授权和对账、三项删除守卫、两个分析工具，以及从该基线升级的 Temporal 长等待运行。所有业务验证使用本地合成材料。

## 决策记录草稿

### P97 · 客户样品外发

`customer.sample.send` 进入公共 Command 分派，使用外部移交的 inputs、具名 T2 确认、发送意图、回执登记和当前状态投影。工程职责与资格按操作、用途和当前有效性核对。AI 工具档位为 `T2-prepare-only`。一个样品意图固定一笔分配的批次、完整数量、单位与实际双配置。材料所有者和数据库守卫均读取当前工程、制造两份开工授权。外发对象使用外部收件标签，可附 GoodJob 客户编号。

项目历史接口按操作分页。原页面沿用默认的正式包列表，客户样品调用同一接口并传入 `operation=customer.sample.send`。按 ID 读取详情和回执继续共用原入口。

样品用途的放行包、工程放行和制造放行三对外键为空。正式放行用途继续要求六个外键字段齐全。随样移交文件或外部编号时，核对封存合同中的映射、文件、必需项和来源水位。发送意图落库时固定 `network_send=false`。

`integration.receipt.record` 接收符合 `ReceiptOriginal` 规范序列化的封存回执行，固定原件版本、行号与摘要。客户样品由当前有效的内部具名人登记，签发性质为 `internal_named_manual`。发送、接收、生效三个阶段分别记录。未知结果须引用前次回执对账。正式包继续走既有签发方核验。

### P131 · 会话删除、引用和保留

- D520 在本人删除会话后的每日维护中处理已结束的运行，首次符合条件的维护即可清理，期限为 30 天内。终态、删除凭据、租户、所有者、回执与引用均由数据库判断。已办理动作、有回执或有引用的运行保留正文，等待 D217 明确保留年限。
- 回执判定包括运行撤回回执、领域回执的运行外键、以该运行为对象的回执和工具调用的回执外键。引用包括续接、工作恢复、讨论来源、技能抽样、业务证据与产物、自动化、消息、记忆候选与审阅，以及其他运行已记录的情景或跨会话记忆使用。跨会话仅记到会话级时，保留该会话的运行。精确表名和列见 `s0_0993_memory_retention.py` 的 `REFERENCES` 与 `ELIGIBLE`。
- 清理将 `goal` 替换为固定占位，清空 `result`，将 `versions` 收缩为清除标记及出向引用。运行骨架保留运行、会话、租户、项目与身份标识，权限分类和来源版本，幂等摘要、状态、时间、撤回状态与用量。输入答案、事件正文和模型调用结果副本同步清理。工具计费、业务回执与审计关联继续保留。数据库检查只允许规定的字段变成规定的值。
- 本批保留独立工作状态快照、会话标题和其他会话曾带入的片段。删除后的会话继续从列表和召回中隐藏。Temporal 执行历史沿用已有保留策略。每日任务须在租户 worker 正常运行时执行。
- D551 以同一配置族首个后继版本的创建时刻计算停用或取代时间。满 30 天后，目标情景须已在更新的启用空间，且新版建立时该所有者全部符合资料类别的情景均已覆盖。删除旧向量后仍可按原编号查嵌入调用回执。
- D582 与会话删除共用事务和会话锁。未处理的个人提议卡和团队候选卡同步删除，已有决定的卡清除原话，保留项、决定与采用目标的引用。迁移也处理既有删除凭据，删除后的会话受数据库守卫保护。

### P1-4 · 沙箱的输入与核验

两种工具各接收本次运行绑定的原件版本 ID。服务器核对调用者、品类、原件读取权限、私有范围、版本、解析状态及内容哈希。原件正文只在工具 Activity 和本机容器中交给固定 Python 运算。返回值带原件 ID、版本、SHA-256 和单位。服务器独立复算并再次读取来源，核验通过后才返回。

| 只读工具 | 原件 JSON 示意 | 结果 |
| --- | --- | --- |
| `analysis.bom.compare` | 左右各一份 `{"unit":"ea","rows":[["A",2],["A",3]]}` | 同单位、同料号合计，列出不同料号与左右数量。每份至多 2,000 行 |
| `analysis.readings.stats` | `{"unit":"mV","values":[-4,2,2,8]}` | 样本数、最小值、最大值、总和。整数刻度保留精度，平均值可由总和除以样本数得到。至多 10,000 个读数 |

离线构建命令为 `python3 containers/analysis-sandbox/build.py`。它复用 evidence-parser 的本机 Python 基础镜像内容 ID，只传入 Dockerfile 和标准库 worker。将最后一行的镜像 ID 配入 worker 环境变量 `PDOS_ANALYSIS_SANDBOX_IMAGE_ID`。本次实测镜像为 `sha256:c1fb26450847fc34dc2bb5d1c6ab94f53068222a428b061181d429a3f4491a43`。

容器使用本机 Unix socket、空 Docker CLI 配置、独立网络命名空间且网络模式为 none、只读根文件系统、非 root 用户、空能力集及资源限制。工具无凭据、挂载、业务库连接或任意代码参数。缺少镜像、输入不合规、输出与复算不一致时，工具返回受控错误。

### Temporal · 长等待 Run 的升级边界

工作流入口通过 `workflow.patched("xiaopai-graph-protocol-v2")` 选择协议。未带标记的旧历史按 v1 回放。新运行按 v2 公示等待模型配置的状态。工作流按协议选择已注册图，worker 启动和发布回放共用注册表。缺少仍受支持的历史图会在注册时被发现。Continue-As-New 携带协议，旧的无版本载荷继续使用 v1。遇到未知协议时让 Workflow Task 重试，保留 Run 等待相容 worker。

回放夹具来自归档的 `b3aac07b` 工作流类和本地 Temporal 开发服务器，内容为合成编号、等待、恢复与结束事件。回归使用正式 worker 的工作流和插件注册表读取夹具，并实际替换正在等待的 worker 后向原 Run 发恢复信号。今后会改变历史命令序列的改动须保留相应旧分支，并用目标队列历史执行既有发布回放检查。此次验证的起点是 `b3aac07b`。

## 验证证据

- 验收容器 `pdos-next-test-20261002-94d35078`，`127.0.0.1:63593/pdos_test`。测试进程通过容器 ID、标签、端口、库名及库内 marker 核对目标，显式设置 `TEST_DATABASE_URL` 及 app/auth/dispatch 角色连接。两次开发复现使用同类独立容器，端口 54952 和 59838。三者均保留在本机。
- 迁移链为 `s0_0950 → s0_0992 → s0_0993`。空库执行 head → base → head，随后按新迁移再次执行 0993 → 0950 → 0993，并从 `alembic_version` 逐步核实版本。已有客户样品确认时，0992 降级会拒绝撤去对应保护。隐私数据清除是终态，迁移降级只恢复 schema 和守卫。
- 联合回归 **342 passed，0 failed，0 skipped**，耗时 356.66 秒。覆盖公共命令目录、现有外部移交与样品事务、工程角色、删除会话、向量、原有工具副本守卫迁移往返、实际 Docker 工具和 Temporal 工作流。验证了授权撤销、缺少分配、重复提交、未知结果对账、30 天阈值、新空间未完整、按运行编号读取、真实计费账本中的合成模型响应、已采纳卡引用和费用保留。运行记录为本工作树 `.local/delivery-regression.log`。材料水位入参的额外兼容检查完成后，相关用例另行复跑 **16 passed**，见 `.local/final-owner.log`。
- 本次 33 个变动或新增 Python 文件按项目 Ruff 规则全部通过，`git diff --check` 通过。全仓 Ruff 从基线 5,620 项降到 5,618 项，余项位于本次文件范围外。前端未改动。
- 仅在隔离工作树中本地交付。真实外发、生产发布与试点资格均不在本次验收范围。客户承认一侧的 `send_ref` 在基线的 delivery 模块中返回 `INTEGRATION_REQUIRED`。该模块超出本次文件白名单，P97 第 7 条的承认关联仍待接入。

### 本工作树复跑

在工作树根目录用下列命令复核重点场景。这里的运行器从本地权限为 0600 的候选容器状态文件取连接，在启动 pytest 前核对容器与库内 marker。迁移往返记录在 `.local/candidate-round.log`，整链记录在 `.local/pdos-next-bootstrap-94d35078/migration-roundtrip.log`。

```sh
export W4_STATE_FILE=candidate-runtime.json
export PDOS_ANALYSIS_SANDBOX_IMAGE_ID=sha256:c1fb26450847fc34dc2bb5d1c6ab94f53068222a428b061181d429a3f4491a43
../../../server/.venv/bin/python .local/run -m pytest -q \
  tests/manufacturing/external_handoff/test_customer_sample_pg.py \
  tests/agent/memory/test_privacy_retention_pg.py \
  tests/agent/subtasks/test_analysis_sandbox.py \
  tests/workflows/test_xiaopai_upgrade.py
```
