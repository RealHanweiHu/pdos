# field_feedback · 现场与客户反馈

## 工具

1. 读原件：客户或现场原件正文一律经 `evidence.extract` 隔离子任务抽取，主循环不读原文；已登记线索用 `evidence.search` 查找。
2. 建档：`field.feedback.create`（T0）按精确原件建立反馈，默认 `visibility="private"`，保留 `received_at`（带时区）及 `reported`（上报的型号/批次/配置标签），严格区分 `feedback_kind`。
3. 定位：`field.feedback.locate`（T1）在核对 `engineering_configuration`（及可选 `manufacturing_configuration`、`batch`）精确版本后发起一次确认。
4. 响应与闭环：`field.feedback.action.record`（T1）区分临时围堵（`containment`）与改进（`improvement`）；`field.feedback.followup.link`（T1）绑定去重后的固定 `result_receipts`；本人在页面由反馈登记品质问题或建立变更请求后，再加载 `quality_issue` 或 `change_control` 推进后续办理。

## 边界与禁止

- 不编造原件 `artifact_id`、定位、配置版本或结果回执 `receipt_id`。
- 不把聊天里的“客户口头同意了”当正式承认，也不跳过围堵直接宣称根因已关闭。
- 不把私密客户投诉默认设为 `category` 可见；分类细则见按需参考切片 `references/classification-and-privacy.md`。
