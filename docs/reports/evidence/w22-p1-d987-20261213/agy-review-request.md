# D987 / P280 复核请求（给 agy）

按 P276 第 3 项，这是放宽 D957 的规则并改数据库守卫，请独立复核。改动在工作区 `w22-p1`（分支 `w22/p1-figures`）未提交的部分：

- 决策：`docs/design/2026-10-08-pdos-next-design-confirmation.md` 末尾的 P280
- 迁移：`server/migrations/versions/s0_1023_pre_configuration_spec_revision.py`（新增 `definition_change_controlled`，放宽 `require_definition_change_request` 与 `publish_named_definition`）
- 服务端：`server/pdos_next/domain/change/definition_revision.py`（`change_controlled`、`draft_request`、`publication_change`）
- 页面：`web/src/features/categories/product/definition-draft-actions.tsx`
- 测试：`server/tests/projects/npi/test_frozen_definition_changes_pg.py`、`server/tests/change/execution/test_definition_revision_order_pg.py`
- 清单：`tasks/ai-native-integrated-todo.md` 的 D987

要点：同一型号线（型号 + 变体）还没有工程配置用过任何定义时，冻结的规格可直接续版并再次具名冻结，不需要变更请求和变更单；一旦有配置用过，D957 全部照旧。

请对抗性检查：
1. 能否借这条放宽绕过 D957：例如配置在起草后、冻结前出现；变体与主型号的边界；判断函数漏算的消费（试制、BOM、测试、发布包等是否都必然经过工程配置）；私有配置是否都被计入。
2. 并发：配置创建与冻结发布同时发生时会不会漏判。
3. 与 D951/D952（冻结时前移项目关联）、D958（配置钉住版本）、门禁与计划读已发布版本是否冲突。
4. SQL 正确性与降级逐字还原。
5. 决策本身是否合理，有没有更好的判定点。

约束：只读。唯一允许写的文件是同目录下的 `agy-review.md`。不改其他文件、不提交、不写任何数据库。报告给结论（approve / approve with changes / block）和编号发现（文件:行、严重度、具体失败场景、建议修法），用中文。
