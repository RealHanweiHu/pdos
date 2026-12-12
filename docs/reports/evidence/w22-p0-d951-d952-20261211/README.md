# D951、D952 · 规格冻结与项目定义版本

本地合成项目在 G0 立项，创建 v1 配置及 Build，再从 v1 续出 v2。测试工程师录入已确认的压力规格，以项目内唯一测试工程师身份具名自审。项目负责人看到自审标记、理由及站内通知后签署冻结。发布回执记录了项目定义从 v1 到 v2 的变化。对应决策见 [P277](../../../design/2026-10-08-pdos-next-design-confirmation.md#p277)。

## 原因与修改

- **D951** 原先把定义负责人及全部当前规格作者从每个评审角色移除。现在逐个角色读取有效项目成员。角色中的非作者可以核对，作者只能在本人是该角色唯一有效成员时签署。服务器把 `self_reviewed` 写入确认快照及不可变签核，沿用必填并去除首尾空白的签核理由。实现同时核对当前成员、角色、账号状态及品类写入授权。自审后到发布前若有第二名合资格成员加入，该角色恢复待核对。独立评审的旧记录按普通核对展示。[冻结服务](../../../../server/pdos_next/domain/categories/products/freeze.py) · [负责人界面](../../../../web/src/features/projects/specification-freeze.tsx)
- **D952** G0 固定 v1，原来的具名发布只改定义本身。现在 `publish_named_definition` 在同一事务内锁定本项目关联、核对品类、型号、变体和具名回执，并更新定义 ID 和版本。发布回执列出原值和新值。项目关联的专用快照触发器仅允许具名发布者在发布事务中向前移动这两个字段，提交时还会核对关联、已发布定义和签核。直接发布已经固定的 G0 v1 仍可完成。[迁移 s0_1002](../../../../server/migrations/versions/s0_1002_definition_freeze_link.py)
- **历史读取** 项目 Build 列表按每轮已固定的工程配置读取其定义和来源。新建试制仍逐项核对当前项目关联。既有发布包的列表读取使用包自身存储的项目和配置。[Build 服务](../../../../server/pdos_next/domain/builds/service.py) · [发布包读取](../../../../server/pdos_next/domain/manufacturing/release/service.py)

## PostgreSQL 复现与验收

| 缺陷 | 集成基线 s0_1001 | s0_1002 |
| --- | --- | --- |
| D951 | 唯一工程师写入规格后，签核预览返回 HTTP 403，原因为 `FORBIDDEN_SCOPE` | 工程师签核成功，负责人可见自审理由；空白理由返回 422。两名有效工程师时，作者不能独自通过该角色 |
| D952 | 改用独立评审人后 v2 可以正式冻结，提交后数据库关联仍为 v1 | 项目关联、具名发布回执均为 v2；用 v2 新建工程配置、制造配置及 Build 均成功。对旧配置发起新试制返回 409，原因为 `CONFIGURATION_MISMATCH` |
| 原子性与历史 | 同一 G0 项目在冻结前已建立 v1 Build | 在发布末尾中断后，关联仍为 v1，v2 仍是草稿且没有成功回执。原确认重试成功；再次提交返回同一回执。历史列表同时返回 v1、v2 各自的 Build 和固定配置 |

两条用例均通过公开命令发起 G0、续版、条目录入、专业签核、冻结及试制。另用隔离库的普通 schema owner 直接尝试前移关联，缺少同事务回执时数据库拒绝。[原基线失败记录](before.txt) · [端到端测试](../../../../server/tests/projects/npi/test_definition_freeze_link_pg.py) · [原 G0 v1、双成员回避及旧确认失效用例](../../../../server/tests/projects/npi/test_definition_freeze_pg.py)

## 验证环境与范围

使用此工作树带 marker 的 PostgreSQL 16 `pdos_test`，本机回环端口为 63204。初始集成基线为 `2a490462` 加 W22 补丁，Alembic head 已核对为 `s0_1001`。迁移至 `s0_1002`，降回 `s0_1001`，再升级；降级后逐字比较涉及的旧函数以及原关联触发器绑定，重新升级得到相同的函数及绑定。[迁移往返记录](migration-roundtrip.txt)

当前验证仅覆盖本地合成数据。升级前已经发布、关联仍停留在旧版的项目，本次迁移保留原关联；后续具名发布可以前移。本次没有发起存量回填或生产操作。

## 回归结果

- 按 `product.definition.review/publish`、`definition_signoffs`、`assert_definition_signoff`、`publish_named_definition`、`protect_next_snapshot`、`ProjectProductLink`、`CONFIGURATION_MISMATCH`、`build.create` 等检索测试，合并指定核心检查，共 38 个文件，500 条用例。**496 通过，4 失败，0 跳过**。其中两个 v2 端到端用例、G0 v1 兼容、迁移与 ORM、存储函数漂移及分层导入均通过。v1 配置的新预览和冻结前已取得的 v1 确认在冻结后均被拒绝。Temporal 用例使用工作树自己的回环开发服务与合成模型。[完整候选回归](regression.txt)
- 将隔离库降至 `s0_1001`，从同一 W22 集成补丁还原修改前的服务及测试，复跑四项均在相同断言处失败。三项实际配置、产出和样件录入预期另出确认时返回 409，实际返回 200。第四项试制创建在成功回执中取错误码而报 `KeyError`。原基线已有 P241 的本人直办确认逻辑。已把测试库重新升回 `s0_1002`。四条旧断言留待独立维护。[基线复跑](regression-base.txt) · [本人直办入口](../../../../server/pdos_next/core/service.py)
- 负责人页面测试 8/8，通过 Next.js 路由类型生成、TypeScript 和改动文件 ESLint。后端改动文件 Ruff 通过。合同覆盖校验为 87 个操作、105 个事件、70 个验收编号。签核理由沿用原命令字段，客户端不能传自审标记。隔离库权限实查显示 `pdos_agent` 对定义、签核、项目、项目关联、Build 五张表的 INSERT、UPDATE、DELETE 均无授权。[核心与前端验证](verification.txt)
