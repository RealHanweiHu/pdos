# D680 真实模型复验（2026-11-24）

代码：HEAD `da8163ef` 加 D660，隔离库，MiniMax-M3。品类有 8 个参数和 10 条资料，没有竞品；目标是品类页“准备立项提案”的预填请求。

## 结果

- 3 次运行，19 次模型调用：没有参数被截断（0 次 unparsed），没有重发，没有“结果未知”。最大的几次输出分别是 17,701 token（92 秒）、14,140、11,433，都完整解析。
- 第 1 次调用了 `proposal.create`：一次写入 20 个条目，参数 16,621 字符，被服务器校验拒绝，共 121 处错误，模型没有重试。离线用 `ProposalCreate` 核对：
  - 14 条 spec 都缺 `key`、`parameter`、`value_type`，又多出 `item_key`、`parameter_name`、`direction`、`mapping_status`、`note`；
  - commercial_target 的 `basis` 不在允许值里；
  - `groups` 一层混进了 6 个条目字段。
- 第 2、3 次按“确认后保存”把候选放进回答，等确认，没有写入。
- D660：13 次只追加的调用，准入 / 实际中位数 1.061（1.016–1.196），没有低于实际的；按原规则至少是 1.157–1.212。
- 费用：0.177 美元。另有第一次尝试 0.064 美元，当时夹具没启用 proposal_drafting，见 `setup-gap-skill-off/`。合计 0.242 美元。

## 结论

长参数截断已不再发生（D718、D735 生效）。proposal_drafting 要改，但原因是结构，不是截断：
- 技能正文对规格条目只有散文描述，写着“自由 item_key 并标未映射”，与 SpecItem 的必填字段 `key`、`parameter`、`value_type` 不一致；
- 一次 `proposal.create` 塞进全部条目，错一处整批被拒。

建议：`proposal.create` 只建骨架（标题、入口、摘要、sections、questions），spec 和 commercial_target 改用 `proposal.item.patch` 分批写；正文给出与 DTO 一致的条目形状。

文件：`A/`（各次观察）、`analysis.json`（调用与费用）、`admission.json`（逐次准入）。
