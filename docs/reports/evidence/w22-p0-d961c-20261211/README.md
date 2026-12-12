# D961c · CAPA 改派与误报关闭、任务来源撤回、制造基线续版和退役

范围为 P277 第 6 项与 agy 复核中的 P0-B-11、B-12、B-17。起点为 `2a490462` 加协调器交付的 W22 未提交整合包，原迁移头为 `s0_1010`。本组迁移为 `s0_1013`。

## 业务行为

| 事项 | 办理与历史 |
| --- | --- |
| CAPA 措施改派 | 项目负责人或具备对应质量职责和用途资格的本人，选择未完成的措施、新执行人并填写理由。新问题版本固定原版本、原受众和新执行人，收件箱通知原执行人与新执行人。 |
| 无需措施关闭 | 具备对应质量职责和资格的本人填写关闭理由。历史记录和回执区分这项关闭与整改有效性判定，保留原始失败、措施和已有的判断。 |
| 原件撤回后的任务 | 取消和改派时保留原引用。开工或提交遇到撤回原件时，返回 `TASK_SOURCE_REPLACEMENT_REQUIRED` 和可用操作。用 `work.task.revise` 的 `replace_sources` 提交新原件，保留现行来源、原任务版本和计划等来源关系。 |
| 制造基线续版 | 当前系列头的作业指导书或控制计划改版后，允许从待重核基线续版。新基线逐项核对新提交的文档；旧发布的依据状态随固定文档前进而转为待重核。 |
| 具名撤回和退役 | 发布包、制造基线、制造发布和工程／制造放行决定均以固定 ID、版本、处置方式和理由办理。项目负责人或原具名办理人签署。终止状态由一条与确认、回执绑定的只增记录表示，原签名、正文和历史继续可读。 |

三条新增命令均走真人 T1 确认。任务来源替换沿用任务维护命令。原质量重核、根因判定和 T2 放行签署沿用原有规则。

## 数据库与复现环境

仅使用本工作树的标记隔离 PostgreSQL `127.0.0.1:61078/pdos_test`，标记 `630d5492-844b-4871-bb56-41bb2cb7ce5a`。Docker 命名卷初始化出现空间不足，本次实例使用本工作树私有数据目录的 bind mount。创建环境时的整链升级、降至 base、再次升级已通过。

`s0_1010 → s0_1013 → s0_1010 → s0_1013` 在该库实测通过。用 `pg_get_functiondef` 序列化五个修改过的函数，逐个比较降级前后的 SHA-256，结果一致。两次升级后的六个函数摘要也一致。已有终止处置的库会拒绝丢弃该历史的降级。实测 `pdos_agent` 对 public 业务表的直接写权限为零，处置表启用并强制 RLS，应用角色仅可读取和插入。

## 真实 PostgreSQL 缺陷对照

改前使用独立保存的整合基线应用代码、`s0_1010` 数据库及相同测试输入。HTTP 请求经真实身份、命令总线、数据库权限和事务提交。改后在 `s0_1013` 上验证。

| 测试 | 改前结果 | 改后断言 |
| --- | --- | --- |
| `tests/quality/followup_transactions/test_capa_disposition_pg.py` | 两条真人操作预览均返回 403 | 原任与新任均收到通知。问题版本、签名、理由和回执可追溯，重复提交复用回执。无需措施关闭保留原有效性字段。 |
| `tests/projects/work_pg/test_withdrawn_task_source_pg.py` | 取消与改派返回 409，开始与提交返回通用 `SOURCE_UNAVAILABLE` | 取消和改派成功，开始与提交提示先替换原件；选取新登记的准确原件后两者均成功。 |
| `tests/manufacturing/preparation/test_lifecycle_pg.py` | 基线续版报 `RECHECK_REQUIRED`，基线与发布的处置均返回 403 | 修订作业指导书后旧发布显示待重核，新基线沿原系列前进。具名退役保留基线与发布的固定读页、原正文和签名。重复提交返回原回执。 |
| `tests/manufacturing/release_policy_transactions/test_decisions.py` | 已签署的放行决定与发布包分别预览，均返回 403 | 原签名内容保留，撤回决定和退役发布包各有自己的具名回执。 |

首次改后验证发现，基线固定读页的响应模型仍只接受两个来源状态。已扩展该模型，使历史正文与退役状态能一起返回。

## 迁移函数指纹

表中为 SHA-256 的前 16 位，实际比较使用完整摘要。

| 函数 | 原头与还原头 | 两次升级后的头 |
| --- | --- | --- |
| `assert_quality_change_receipt` | `e59a2c8f0e3819e6` | `3c314e60fd44dbe5` |
| `assert_release_disposition` | 本次新增 | `561a80a2d98cf032` |
| `assert_work_management_write` | `e8c662f99e03b02e` | `24816ee656818956` |
| `assert_work_revision` | `a8ddec7ca0531519` | `541ffb6e52d93d01` |
| `notification_emit` | `211ed5ce6a1246d9` | `34221a854d8ce987` |
| `require_quality_change_atom` | `81f04c16ef9f211d` | `bb186ebb6cde0ed6` |

## 共享文件与集成

- 命令登记、事件名、确认回执与恢复错误位于 `server/pdos_next/core/{contracts,command_handlers,service,error_catalog}.py`。领域办理仍由相应领域服务拥有。
- `server/pdos_next/agent/domain_bindings/{tools.py,command_usage.json}`、`contracts/{auxiliary-operations.json,payloads.schema.json}` 以及 `server/tests/agent/kernel/test_h1_exposure_and_rubrics.py` 登记三条真人专用命令。合并各工作树时需汇总真人专用操作总数。
- `server/pdos_next/domain/builds/professional_authority/service.py` 和 `web/src/features/settings/lib/professional-grants{,.test}.ts` 仅补两项质量职责；`server/pdos_next/domain/my_work/notifications/service.py` 补改派通知的可读文字。
- `quality/execution/models.py` 的历史操作约束增加两项。任务所有权、制造准备、发布、放行和对应页面的改动限于本组入口及其固定读页。
- `server/pdos_next/originals/lifecycle/catalog.py` 仅登记本组新增 `release_dispositions` 表。该表保存固定对象与回执编号，没有可撤回的原件正文。
- 发布读取的内存单测补齐真实查询会返回的当前文档指针；B-17 的缺陷对照使用独立 PostgreSQL。

## 整合基线的已知差异

- 在保存的改前整合代码中比较实际 ORM 与只读生命周期目录，五张表已有模型但缺少目录登记，分别为 `bom_revision_currents`、`engineering_configuration_currents`、`process_revision_currents`、`professional_grant_current`、`professional_grants`。本组登记了新增的处置表，其他五张由其所属模块补齐。
- 将 `s0_0781` 冻结语句依次与发布政策生成器比较，改前与改后得到完全相同的差异。第 8 条语句使用后续的 `professional_scope_*` 表与 `professional_purpose_matches`，旧快照使用 `professional_authority_*` 表与固定用途比对。历史迁移保留原样。

## 本工作树复查命令

以下入口先核验工作树自己的测试库标记。完整 HTTP 断言保存在上表各测试文件中。

```sh
.local/w22-p0c-capa/pytest.sh -q -o faulthandler_timeout=600 \
  tests/quality/followup_transactions/test_capa_disposition_pg.py \
  tests/projects/work_pg/test_withdrawn_task_source_pg.py \
  tests/manufacturing/preparation/test_lifecycle_pg.py \
  tests/manufacturing/release_policy_transactions/test_decisions.py
.local/w22-p0c-capa/pytest.sh -q -o faulthandler_timeout=600 \
  tests/core/test_trusted_source_work.py::test_migration_matches_orm_and_test_guard \
  tests/core/test_storage_schema_drift_pg.py tests/core/test_layer_imports.py
```

`.local/w22-p0c-capa/` 保留改前、改后、迁移函数摘要和分批回归的原始日志。新增命令已经导出合同，校验覆盖 87 项正式操作、110 种事件、70 项验收编号。前端 271 项通过，TypeScript、ESLint 与修改过的 Python 文件的 Ruff 检查通过。

## 回归结果

- 缺陷文件共 11 例，含 10 例本组新增回归与原有放行控制链 1 例，最终全部通过。迁移与 ORM 一致性、库函数漂移、两条层依赖检查共 4 例通过。
- 11 批关键词初跑共 1,369 例，1,344 通过、13 失败、12 跳过。补上发布读取单测的当前文档指针并更新真人命令清单后，两处全部复跑通过。源代码的重核、根因、有效性和回滚测试均通过。
- 额外开启隔离的合成移交链，固定发布读页、回执核对与未知结果保留测试通过。另用本组临时 Temporal 服务跑原本跳过的 4 例跟进工作流。6 例固定测试端口为 53502，本库端口为 61078；1 例需要单独备份恢复演练的 opt-in。

下列断言的整合基线归属可从保存的改前代码与运行结果核对。

| 模块 | 未通过的断言 |
| --- | --- |
| `categories/preproject/test_m3_lifecycle_catalog.py` | `test_frozen_catalog_matches_actual_columns_without_consuming_transport` 的模型集合与目录相差上述五表。真实 PostgreSQL 的 `test_pg_actual_coverage_and_private_helpers_have_no_runtime_execute` 因同一缺口在 `schema_covered` 处中止。 |
| `change/execution/test_combined_registries.py` | `test_actual_models_have_complete_lifecycle_and_exact_fk_parent_keys` 的目录全集与模型全集不同。 |
| `manufacturing/preparation/test_public_protocol.py` | `test_full_lifecycle_catalog_matches_actual_isolated_model_namespace` 出现相同的目录缺口。 |
| `manufacturing/release/test_policy_migration.py` | `test_policy_frozen_sql_matches_reviewed_generator` 报前述历史政策 SQL 差异。 |
| `agent/enterprise_search/test_work_followup_temporal_pg.py` | 四个显式 Temporal 用例在保存的改前整合代码与改后代码均为 1 通过、3 失败。`test_task_follows_real_answer_clarification_native_create_assign_and_fresh_work_state` 与 `test_native_original_withdrawal_blocks_the_already_prepared_human_create` 在候选列表为空处中止，`test_explicit_child_read_of_new_private_b_cannot_enter_a_shared_task_candidate` 取不到模型调用参数。 |

最终按测试节点去重，并按最后一次执行计数，103 个文件共 1,475 例，**1,460 通过、8 失败、7 跳过**。8 处失败分别是上表的 4 个目录断言、1 个历史政策 SQL 断言和 3 个跟进工作流断言。NPI 的带资格 T0 工作流有两次超过测试内 90 秒的等待上限，保存的改前整合代码与最终候选分别在 86.44 秒和 47.31 秒通过；未调整超时或降低断言。所有 pytest 进程串行运行，`faulthandler_timeout=600`。

本组待协调器重新串接迁移并合并共享命令登记。上述整合基线缺口需由相应模块跟进。
