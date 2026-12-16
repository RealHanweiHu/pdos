# 对 agy D998 复核（block）的处理（Claude，12-16）

全部采纳（未提交）：

1. **阻塞：验证候选桥的请求分支**：`verification_candidates.record` 只接受 `verification.preparation.record`，删去从未被调用的请求候选录制分支，模块说明同步。历史事件的读取与核对函数保留。`test_verification_candidates.py` 改为断言请求候选被拒，并验证准备候选在来源撤回后读不到。25 项通过。
2. **错误事实**：`quality_issue.md` 两处、`command_usage.json`、P284 都改为：“正式测试失败不会自动生成问题：系统在‘我的工作’提醒测试负责人，并在问题页列出失败来源，由本人逐项一键登记。”
3. **残留说法**：
   - `change_control`：定根与来源改为“变更请求由本人在变更页建立……来源不明时建议不要建立”，输出示例改为核对已有变更请求。
   - `test_verification`：“适用”与方法 3 改为暂定时段由本人提出。
   - `quality_issue`：查重改为提醒本人不要重复登记。
   - `field_feedback`：`manifest.yaml` 与 `SKILL.md` 改为本人登记后再加载，升为 0.1.1-draft。
4. **评分标准**：`quality_issue` 与 `change_control` 两节改为“核对已登记对象、不宣称代建”。
5. **`work.plan.propose`**：事实已纠正；它同样走不通，一并列入 `HUMAN_ONLY`。`work_management` 删去它，步骤 8 改为本人提出方案、`work.plan.apply` 按 draft 或消费本人方案。升为 0.1.23-draft，计划组工具数用例 21 → 20，候选棘轮 6 → 5。P284 与清单已改为七项。
6. **小问题**：技能文本防线扩到七项，改用 `rglob` 扫 `*.md` 与 `*.yaml`（含子目录）；`command_usage.json` 两处 `when` 去掉草稿口吻。

验证：相关离线用例 99 项通过（另外工作技能 25 项）；受影响库内用例与完整检查门在跑。
