# W-F 交付说明：D748 / 技能合同 / 中断引用测试修复与全站前端静态扫雷（2026-11-24）

- **工作树与分支**：`.claude/worktrees/wt-d748-test-health`（`agy/d748-test-health`，基于 `e28f5cd4`）
- **冲突边界**：全程未改动主工作区、未触碰 `docs/design/2026-10-08-pdos-next-design-confirmation.md`、`tasks/ai-native-integrated-todo.md`、`contracts/*` 或任何活跃会话文件，未重启本地预览服务。

---

## 一、D748（22 项内核失败）与既有测试红灯根因及修复

### 1. 工具定义增量精确定位（解答 D748“谁让 32k 窗口爆了 120–181 token”）
逐工具比对干净 `HEAD (e28f5cd4)` 与当前主工作区全部 198 个工具定义 token 估算，精确变化如下（合计 +679 token）：

| 工具名 | HEAD token | 主工作区 token | 净增 | 来源 |
|---|---:|---:|---:|---|
| `proposal.item.patch` | 621 | 877 | **+256** | P190 规格条目 `extraction_ref` 投影 |
| `evidence.claim.record` | 704 | 905 | **+201** | **P175 + P189 抽取引用对象化与说明（直接命中 `public_research` 披露集！）** |
| `work.framework.draft` | 1286 | 1473 | **+187** | P171 `freeze_points` 框架冻结点 |
| `supply.commitment.read` | 163 | 198 | **+35** | D687 全项目供方承诺读取 |

- **根因**：`xiaopai_graph_plugin_harness.py`（17 例）和 `test_public_temporal_domain.py`（2 例）调用 `configured(setup)` 时未设置 `context_window_tokens`，导致合成线路回退至 `context_budget.DEFAULT_WINDOW = 32_000`（可用仅 25,952）。而 `test_assistant_pg.py:132-134` 早已定下约定：*未知生产线路保留保守 32k 准入守卫，测试完整披露面的合成夹具显式设 `context_window_tokens = 200_000`*。
- **修法**：在两处合成夹具按同口径显式设置 `configuration["payload"]["metadata"]["context_window_tokens"] = 200_000`，不放宽生产 32k 守卫，也不影响任何预算溢出测试。

### 2. 全部 8 个修复文件与覆盖问题

| 文件 | 覆盖问题 | 根因与修法 |
|---|---|---|
| `server/tests/agent/kernel/xiaopai_graph_plugin_harness.py` | D748（17 例 PG） | 合成夹具显式设置 `context_window_tokens = 200_000` |
| `server/tests/agent/kernel/test_public_temporal_domain.py` | D748（2 例 PG） | 同上，合成夹具显式设置 `context_window_tokens = 200_000` |
| `server/tests/agent/kernel/test_bound_read_host.py` | D748（3 例 `test_context_runtime.py` `daily_reply` `TypeError`） | `make_host()` 从 `asdict(scope)` 弹出 `daily_reply`（P146 新增，非 `AgentRun` 表列） |
| `server/tests/agent/kernel/test_context_runtime.py` | D748（1 例 `assert [4] == [4, 5]`） | ① 5 轮相同 `category.read` 返回完全相同内容触发 D685 连续无所获早停，改为每轮返回不同 `step`；② `1.5.1`（P147）在 `server_progress` 后追加末尾 `server_instruction`，改为校验末尾两条消息含 `server_progress` |
| `server/tests/agent/kernel/test_graph_final_turn.py` | D748（1 例 `test_plain_text_before_the_last_turn_still_gets_another_turn`） | `1.5.1`（P145/P147）允许零工具调用直接输出正文；改为先执行一次 `category.read` 再返回纯文本，验证业务读取后非末轮纯文本仍获额外轮次要求结构化交付 |
| `server/tests/agent/kernel/test_m3_skill_contracts.py` | 5 项技能合同长期红灯 | ① 按当前激活提示词版本同时验证 `PaiGroundedReplyChannels`（`1.5.1`）与 `WireAgentOutput`（`1.0.0`）；② 澄清示例同时验证原生 `Clarification` 与旧版 `WireAgentOutput` 及 3 题上限；③ `test_project_skills_cover_the_registered_manufacturing_chain` 按其 docstring 仅校验 `requires_loaded_skill=True` 的受控写入/准备命令，不再误报项目范围自动披露的 `work.plan.read`（READ） |
| `server/tests/agent/kernel/test_run_continuation.py` | D742 记述的 `KeyError`（行 333） | `1.5.1` 布局 2 中 `messages[0]` 不再是 `run_envelope`，改为按 `"type": "run_envelope"` 查找信封消息 |
| `server/tests/agent/enterprise_search/test_interrupted_citations_pg.py` | D735/D746 记述的 3 例中断引用 PG 失败 | ① 假模型由 `ConnectionError`（P185 会重发 2 次并以 `partial` 收尾）改为不重发的 `ProviderError("PROVIDER_REFUSED", ...)`；② 适配 `graph_inline.advance` 返回终态字典而非抛 `DomainError`；③ `cancelled` 分支在调用 `cancel_run` 前恢复 `running` 态 |

### 3. 本轮验证结果
- **无库回归**：`test_context_runtime.py` + `test_graph_final_turn.py` + `test_m3_skill_contracts.py` + `test_bound_read_host.py` 共 **123 项全过（0 失败）**（修复前 10 失败）。
- **工具测试**：`tools/tests/` 共 **128 通过、4 跳过、1 失败**（唯一失败是 HEAD 尚未包含主工作区已修的 D779 `43 == 42` 断言；D470 4 项已在 HEAD 通过）。
- **代码风格**：本次新增改动行 Ruff 零新增错误（原文件存量未排序导入/超长行未顺手扩大 diff）。
- **待隔离 PG 检查点复验**：`test_xiaopai_graph_plugin_pg.py`、`test_public_temporal_domain.py`、`test_run_continuation.py`、`test_interrupted_citations_pg.py` 的改动已在代码层核对完备，随主树合入后的统一隔离库（`TEST_DATABASE_URL`）检查点一并跑通 PG 实测。

---

## 二、全站前端静态扫雷报告（紧扣 A6：本人自用流畅顺手、零报错）

只读扫描当前 `web/src/`，排除已修复或设计如此的假阳性后，筛出以下 **6 项真实影响自用体验的高优先级前端缺陷**，建议在 Wave 2 UI 扫雷集中清零：

| 优先级 | 问题 | 精确代码位置 | 现象与影响 | 状态 / 建议修法 |
|---|---|---|---|---|
| **P0** | **任务一键承接承诺时间偏移 8 小时（UTC 误填本地输入框）** | `web/src/features/projects/project-work.tsx:173,196` | `quickDraft.promisedAt = new Date(finish).toISOString().slice(0, 16)` 把 UTC 时间塞进 `datetime-local`，提交时 `localInstant()` 又按本机时区转回 UTC，导致洛杉矶/上海用户一键承接承诺时间平白偏移 8 小时甚至跨天 | **已在本次工作树修复**（见 §三） |
| **P0** | **全站缺少 Next.js 错误边界** | `web/src/app/`（原无 `error.tsx` / `global-error.tsx` / `not-found.tsx`） | 任意组件渲染异常即直接白屏崩溃，无中文恢复或回退按钮 | **已在本次工作树修复**（见 §三） |
| **P1** | **知识首页串行 N×M 瀑布流读取** | `web/src/features/knowledge/knowledge-index.tsx:30-45` | `for (scope)` 套 `for (product) { await readKnowledgeLibrary(...) }` 全串行请求，品类与型号一多即明显卡顿 | **已在本次工作树修复**（见 §三） |
| **P1** | **项目驾驶舱 `today` 按 UTC 截断** | `web/src/features/projects/project-cockpit.tsx:37` | `new Date().toISOString().slice(0, 10)` 在 PST 16:00 后或 UTC+8 早 8:00 前把“今天”算偏 1 天 | **已在本次工作树修复**（见 §三） |
| **P2** | **知识/记忆局部日期截断 UTC** | `web/src/features/xiaopai/memory-usage.tsx:34`、`web/src/features/knowledge/knowledge-library.tsx:644,700` | 直接 `.slice(0, 10)` 截取 ISO 串而非 `zh-CN` 本地日期 | 留待后续低风险清理（避开 `xiaopai/` 预约区间） |
| **P2** | **到期提示回复框缺可访问标签（D649 同类）** | `web/src/features/my-work/due-prompt-reply.tsx:75`（`<textarea>`） | 屏幕阅读器/自动化定位无名称 | 留待主树 `my-work/` 会话并入后补 `aria-label`（另复核确认 `fact-workflow.tsx:346` 已被 `<label>` 包裹，无此问题） |

- **另核实已消除的旧债**：
  - **D434（原生 `<dialog>` 贴左上角）**：`web/src/app/globals.css` 已在 `@layer base` 加入 `dialog { margin: auto; }`（D271），可随集成一并关闭。
  - **D470（`tools/tests/test_local_host_profiles.py` 4 项失败）**：在 HEAD 上已全过，可随集成一并关闭。
  - **`proposal-document.module.css` 375px 宽度**：第 454 行已有 `@media (max-width: 1000px) { .assistant { width: 100%; } }`，无窄屏溢出。
  - **`knowledge-library.tsx:844,889` 展示 UUID**：位于折叠 `<details>`「固定身份与记录属主 / 固定版本历史」内，属有意保留的技术溯源明细，不需改动。

---

## 三、前端 P0 / P1 自用体验修复（2026-11-24 增补，同工作树 `agy/d748-test-health`）

在确认主工作区及全部并行工作树对目标文件零冲突后，于同一隔离工作树直接清零上述全部 **4 项 P0 / P1 缺陷**：

| 文件 | 修复内容 |
|---|---|
| `web/src/app/error.tsx`（新增） | Next.js 路由级中文错误边界，复用现有视觉基线与 `Button` / Phosphor 图标，不泄露内部堆栈，仅可选展示 `error.digest`，提供“重试”与“返回工作台” |
| `web/src/app/global-error.tsx`（新增） | Next.js 根布局崩溃兜底（独立 `<html lang="zh-CN">` + 明暗双主题内联 token），支持重试与整页恢复返回工作台 |
| `web/src/app/not-found.tsx`（新增） | 中文 404 Server Component（使用 `@phosphor-icons/react/ssr` + `buttonVariants`），提供“返回工作台”与“查看项目列表”入口 |
| `web/src/features/projects/project-work.tsx` | 抽出 `localDateTimeInput(d: Date)` 与 `toLocalDateTimeInput(value: string)`（兼容 ISO 时间戳、纯日期串并防护非法日期），替换 `quickAct` 与 `select` 中的 `toISOString().slice(0, 16)`，消除 ±8 小时承诺时间双重偏移 |
| `web/src/features/projects/project-work.test.mjs` | 新增回归用例，验证 `forecast_finish` 表单预填与 `一键承接` 均保持精确同一时刻（`Asia/Shanghai` 与 `America/Los_Angeles` 双时区实测通过） |
| `web/src/features/projects/project-cockpit.tsx` | `today` 改为按本机 `getFullYear()/getMonth()/getDate()` 格式化，消除跨 UTC 零点日期偏移 |
| `web/src/features/knowledge/knowledge-index.tsx` | 替换串行嵌套 `for..await` 为有界并发信号量（上限 4），保留确定性输出顺序、401 立即中止清零、403/404 仅丢弃该品类并跳过该品类排队请求、卸载取消保护（且在释放并发槽位前记录失败状态，避免排队请求抢跑） |
| `web/src/features/knowledge/knowledge-index.test.mjs`（新增） | 新增 3 项单元测试，验证并发峰值 `<= 4` 且逆序响应仍保序、403 仅丢弃单品类并跳过排队型号、401 立即中止后续品类请求 |

### 前端校验结果
- **TypeScript**：`tsc --noEmit` **0 errors**（全仓 `web/` 类型检查通过）。
- **ESLint**：本次新增/修改的全部 8 个前端文件 **0 errors, 0 warnings**。
- **单元测试**：
  - `project-work.test.mjs`：在 `TZ=Asia/Shanghai` 与 `TZ=America/Los_Angeles` 两个时区均 **30/30 通过**。
  - 关联套件合跑（`project-work.test.mjs` + `project-cockpit-views.test.mjs` + `project-views.test.mjs` + `knowledge-index.test.mjs` + `knowledge-library.test.mjs` + `app-shell-knowledge.test.mjs`）：**94/94 通过（0 失败）**。
