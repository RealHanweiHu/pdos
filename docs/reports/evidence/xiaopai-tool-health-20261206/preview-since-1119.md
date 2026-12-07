# 小Pai 工具健康 · pdos_test:5432 · 自 2026-11-19

运行 160：cancelled 8、completed 26、failed 42、partial 82、waiting_input 2；要求补充 8，上下文不完整 16，撤回 0；候选 610
运行错误码：EXTERNAL_OUTCOME_UNKNOWN 25、VERSION_CONFLICT 9、SOURCE_UNAVAILABLE 4、INTERNAL_ERROR 2、VALIDATION_FAILED 1、FORBIDDEN_SCOPE 1、SOURCE_STALE 1
注意：这段时间没有 tool_failed 事件（D834 之前），“未结”含失败与未记返回的子任务。

| 工具 | 尝试 | 返回 | 失败 | 未启动即拒 | 判停 | 未结 | 成功率 | 主要原因 |
|---|---|---|---|---|---|---|---|---|
| evidence.claim.record | 778 | 386 | 0 | 0 | 0 | 392 | 50% |  |
| proposal.item.patch | 272 | 88 | 0 | 0 | 0 | 184 | 32% |  |
| evidence.extract | 190 | 159 | 0 | 0 | 0 | 31 | 84% |  |
| evidence.link.create | 118 | 99 | 0 | 0 | 0 | 19 | 84% |  |
| category.parameter.publish | 91 | 81 | 0 | 0 | 0 | 10 | 89% |  |
| workspace.inspect | 74 | 64 | 0 | 0 | 0 | 10 | 86% |  |
| research.fanout | 11 | 1 | 0 | 0 | 0 | 10 | 9% |  |
| product.baseline.read | 7 | 0 | 0 | 0 | 0 | 7 | 0% |  |
| calc.spec_compare | 7 | 0 | 0 | 0 | 0 | 7 | 0% |  |
| work.plan.apply | 6 | 0 | 0 | 0 | 0 | 6 | 0% |  |
| work.plan.propose | 3 | 0 | 0 | 0 | 0 | 3 | 0% |  |
| assistant.search | 14 | 12 | 0 | 0 | 0 | 2 | 86% |  |
| platform.read | 138 | 137 | 0 | 0 | 0 | 1 | 99% |  |
| category.parameters.list | 110 | 109 | 0 | 0 | 0 | 1 | 99% |  |
| research.search | 7 | 6 | 0 | 0 | 0 | 1 | 86% |  |
| workspace.search | 5 | 4 | 0 | 0 | 0 | 1 | 80% |  |
| category.create | 4 | 3 | 0 | 0 | 0 | 1 | 75% |  |
| dingtalk.calendar.read | 1 | 0 | 0 | 0 | 0 | 1 | 0% |  |
| dingtalk.todos.read | 1 | 0 | 0 | 0 | 0 | 1 | 0% |  |
| proposal.question.create | 136 | 136 | 0 | 0 | 0 | 0 | 100% |  |
| proposal.items.read | 120 | 120 | 0 | 0 | 0 | 0 | 100% |  |
| assistant.materials.read | 102 | 102 | 0 | 0 | 0 | 0 | 100% |  |
| proposal.read | 74 | 74 | 0 | 0 | 0 | 0 | 100% |  |
| result.read | 32 | 32 | 0 | 0 | 0 | 0 | 100% |  |
| evidence.search | 30 | 30 | 0 | 0 | 0 | 0 | 100% |  |
| assistant.extract | 21 | 21 | 0 | 0 | 0 | 0 | 100% |  |
| category.list | 14 | 14 | 0 | 0 | 0 | 0 | 100% |  |
| category.knowledge.list | 12 | 12 | 0 | 0 | 0 | 0 | 100% |  |
| category.read | 10 | 10 | 0 | 0 | 0 | 0 | 100% |  |
| category.competitors.list | 8 | 8 | 0 | 0 | 0 | 0 | 100% |  |
| work.reference.checklist.read | 5 | 5 | 0 | 0 | 0 | 0 | 100% |  |
| conversation.history | 5 | 5 | 0 | 0 | 0 | 0 | 100% |  |
| mcp.tools.list | 4 | 4 | 0 | 0 | 0 | 0 | 100% |  |
| memory.search | 2 | 2 | 0 | 0 | 0 | 0 | 100% |  |
| work.specification.read | 1 | 1 | 0 | 0 | 0 | 0 | 100% |  |
| assistant.citations.read | 1 | 1 | 0 | 0 | 0 | 0 | 100% |  |
| project.team.read | 1 | 1 | 0 | 0 | 0 | 0 | 100% |  |

| 技能 | 运行 | 完成 | 部分 | 失败 | 要求补充 | 候选 |
|---|---|---|---|---|---|---|
| proposal_drafting | 107 | 10 | 62 | 31 | 1 | 607 |
| gap_check | 103 | 10 | 60 | 29 | 0 | 607 |
| rfq_extraction | 103 | 10 | 60 | 29 | 0 | 607 |
| (no skill) | 32 | 12 | 13 | 5 | 0 | 0 |
| work_management | 12 | 3 | 5 | 4 | 0 | 0 |
| category_framing | 8 | 1 | 2 | 2 | 7 | 3 |
| public_research | 5 | 0 | 2 | 1 | 3 | 0 |
| option_comparison | 2 | 0 | 2 | 0 | 1 | 0 |
| jtbd | 2 | 0 | 2 | 0 | 1 | 0 |
| dingtalk_workspace | 1 | 0 | 0 | 1 | 0 | 0 |
