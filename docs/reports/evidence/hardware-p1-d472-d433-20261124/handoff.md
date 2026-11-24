# D472 P1 与 D433 交付说明

2026-11-24，分支 `codex/hardware-p1-d472-d433`，起点 `e28f5cd4`。

## D472 · 试模样件与模具验收

`npi.tooltrial.create` 的可选字段 `trial.output_lot_ids` 用来确认本轮试模实际产出的 BuildLot。服务器核对批次所属的 Build、可见范围与既有试模归属，同一产出批次只能归属一次。字段随试模、请求和 T1 回执一起保存。既有命令可以继续省略此字段。

| 测试实际使用的样件 | 具名处置要求 | 对本轮模具验收的影响 |
| --- | --- | --- |
| 全部来自本次试模确认的产出批次 | 必填接受或拒绝 | 最近一条可归属处置决定验收状态，跨验证请求也适用 |
| 部分来自本次试模 | 必填接受或拒绝 | 混样的整组处置不能证明本轮模具的验收结果 |
| 全部来自其他非试模批次 | 接受或拒绝可选 | 即使由本轮试模生成请求，处置也不能作为本轮验收依据 |

结果守卫读取固定 Run 的样件身份和实际 `SampleUnit.lot_id`。准备度按模具的最近试模，读取具名处置引用的确切 Run 版本，逐件核对身份、版本和产出批次。没有符合条件的处置时显示“未知”。历史试模只记录投入材料的批次文字，无法据此追溯产出；这类记录保留，验收状态为“未知”。现有页面未提供产出批次选择器；命令调用方可传入上述字段。

旧 `manufacturing/trials/handlers.py` 位于允许修改的路径之外。已在注册的 `manufacturing/tool_trials/service.py` 模块说明中标注旧内核的状态。命令注册表将试模指向当前模块，旧内核继续供其专属测试使用。

## D433 · BOM 规则卡第 5 条

已保存 BOM 的规则卡按版本 ID 与修订号筛选读者可见的 Build。资格由 D47 按当前批准指针、有效期、BOM 与工程配置摘要核对，再用批准版本还原对应行标识。两行声明相同替代料时，各自独立判定。另一版 BOM、不可见 Build、到期或撤销的批准均不计入。尚未保存的导入候选沿用原有提示。

## 验证

在本 worktree 单独创建 PostgreSQL 16.14 测试库，以显式 `TEST_DATABASE_URL` 连接 `127.0.0.1:55305/pdos_test`。测试前核对容器身份、端口、数据库名和隔离标记，数据库迁移到 `s0_0945`。测试使用合成材料和项目原有的应用数据库角色。

| 检查 | 覆盖范围 |
| --- | --- |
| `tests/verification/results/test_disposition_outcome_pg.py` | 已确认试模带出请求，经样件交接、开测、结果导入、复核与 T2 处置，再从含受控模具资源的 Build 读取准备度。覆盖混样、全换样、仅有历史材料字段、跨请求接受和同批拒绝 |
| `tests/builds/test_bom_alternate_approvals_pg.py` | 从 BOM 审阅接口读取规则卡。覆盖无批准、只批准一行、两行均批准、其他读者看不到私有 Build、到期边界、撤销、BOM 续版 |
| 试模登记与邻近回归 | `tests/manufacturing/test_tool_trials_{pg,rules}.py`、`tests/builds/test_bom_import_rules.py`、`tests/verification/results/test_pure.py`。含跨 Build 批次、重复批次、重复归属与确认重放 |

分组运行后，按用例去重共 **75 项通过**，其中试模端到端 5 项、BOM 规则卡 1 项、邻近回归 69 项。跨请求接受用例最初把成功预期写成空集合；实测接口返回明确的 `acceptance_valid = READY`。按准备度合同修正断言后，该用例和同批拒绝用例分别通过。测试输出另含既有 SQLAlchemy 弃用提示。

8 个改动的 Python 文件均通过 `ruff check` 和 `ruff format --check`，暂存差异通过 `git diff --cached --check`。原始测试输出保存在本 worktree 的 `.local/` 下，分别为 `mixed.log`、`trial-cases.log`、`other_request.log`、`same_trial.log`、`bom.log` 和 `adjacent.log`。本任务的临时数据库容器 `pdos-next-test-20261002-5a2604ce` 已停机，保留合成数据供复核。
