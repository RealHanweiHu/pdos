# W-I 交付说明：契约快照重导与全站 7 大区域前端自用扫雷（2026-11-24）

- **工作树与分支**：`.claude/worktrees/wt-w2-polish-contracts`（`agy/w2-polish-contracts`，基于已完成 Wave 1 + D749 集成检查点的 `def02252`）
- **冲突边界**：零触碰主工作区（避开在途 D757 的 8 个文件）、零触碰 W-G（`run-candidates*` / `candidate-batch*` / `command_bindings*` / `governance*`）与 W-H（`originals/*` / `domain/my_work/*` / `projects/service.py` / `core/service.py`）。

## 一、契约快照同步
- 执行 `tools/export_contracts.py` 与 `tools/validate_contracts.py`（离线禁止数据库连接模式）：
  - `contracts/openapi.json`、`contracts/payloads.schema.json` 同步至 `def02252`（151 个已实现 payload schema 与全部实际 OpenAPI 路由，含 D42 / M1-M2 / NPI 2.0 / D687-D689 / P175-P190 / D478 / D472 / D484 / D749）。
  - `validate_contracts.py` 通过：87 operations, 105 events, 70 acceptance IDs。

## 二、全站 7 大区域前端静态扫雷与修复
只读扫描 `web/src/`（排除 `ui-lab/` 与单测），核实：
- **零问题确认**：`0` 处空 `href="#"` / 空操作回调、`0` 处生产 `console.log`、`0` 处缺标签图标按钮；BFF 代理 `[...path]/route.ts` 与前端全部 138 个路由模板及 W-B `question_sequence`（`xiaopai.tsx:416`、`personal-xiaopai.tsx:415`）完全对齐；`review_due_at` 按 `answer-knowledge.tsx:130` 以 UTC 日末 `T23:59:59Z` 存储，`.slice(0, 10)` 属有意设计。
- **修复 7 处真实 P1/P2 前端体验与可访问性缺陷**：
  1. `web/src/features/knowledge/verified-answers.tsx`：`monday()` 改用本机日历周一（消除 PST 周日下午 / UTC+8 周一早间默认周报日期偏 1 周的问题）。
  2. `web/src/features/xiaopai/memory-usage.tsx`：新增 `localDateLabel()` 按本机日历 `YYYY-MM-DD` 渲染 `item.as_of`，消除跨零点日期偏移。
  3. `web/src/features/knowledge/answer-knowledge.tsx`：`category.knowledge.promote` 去标识确认预览改用结构化中文 `<dl>`（标题 / 问题 / 去标识内容），不再向用户直接倾倒原始 `JSON.stringify`。
  4. `web/src/features/my-work/due-prompt-reply.tsx`：一句话回复进展 `<textarea>` 补齐 `aria-label`。
  5. `web/src/features/d47/customer-acceptances.tsx`：客户承认表格状态 `<select>` 补齐 `aria-label`（与同列条件/到期输入框对齐）。
  6. `web/src/features/manufacturing/native-pilots.tsx`：逐件观察表首遍结果/最终状态 `<select>` 补齐 `aria-label`。
  7. `web/src/features/projects/project-work.tsx`：高级成果来源 `<textarea>` 补齐 `aria-label`。

## 三、验证结果
- `tools/validate_contracts.py`：通过（87 operations, 105 events, 70 acceptance IDs）。
- `tsc --noEmit`：**0 errors**。
- `eslint --max-warnings 0`（7 个改动前端文件）：**0 errors, 0 warnings**。
- 前端 `.mjs` 回归（`memory-usage`、`answer-knowledge`、`knowledge-index`、`knowledge-library`、`project-work`、`my-work`）：`Asia/Shanghai` **76/76 通过**，`America/Los_Angeles` `memory-usage` **4/4 通过**。
