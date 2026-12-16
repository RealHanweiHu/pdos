# 对 agy D974 第三轮复核的处理（Claude，12-16）

结论 approve with changes，已处理：

1. **应改：演练只配合成专业授权时被标成 real**。`start/service._resolved` 从两份已固定批准的 `authority_snapshot.synthetic` 传递合成标记：任一为真，开工结果的 `nature` 就是 `synthetic`。真实租户的专业授权恒为 `synthetic: False`，不会误标。
2. **小问题：签发方类型校验**。不用台账时，遍历签发方补上 `isinstance(issuer, IssuerContext) and issuer._token is _TOKEN`，与台账分支一致。
3. **小问题：撤回扫描的端到端用例**。“小Pai 登记的供方承诺被齐套确认引用后，整次撤回被挡住”的整链用例没有补，留作下一步。函数改动已经过静态复核，空库升级、降级、再升级逐字一致。

在最终代码上重跑了齐套、开工、结束、运行事实、变更完成、供方承诺、品类默认政策这几组库内用例，以及完整检查门（结果见清单 D974）。
