# D966 验证报告：页面不再展示服务端已不再返回的记录 (`w22-d966`)

对应审阅来源：W22 集成审阅 `D947`（`docs/reports/evidence/w22-review-20261210/README.md`）发现表第 1 行（Major，知识列表）、第 4 行（Major，项目目录与详情）及个人看板行（Minor）。施工起点为 `2a490462` 之上套用 `w22-base-latest` 集成基线后的前端代码，UI 外观与交互样式未改。

## 改动摘要

### 1. 知识列表（`web/src/features/knowledge/knowledge-index.tsx`）

- 将 SWR 等待重读时的临时行（`staleCategoryRows`、`staleProductRows`、`staleAnswerRows`）与已核对结果（`categoryRows`、`productRows`、`answerRows`）分开存放。
- 每次读取结算时（成功或失败）立即清空对应槽位的临时行；全部品类结算完成后的最终 `publish(false)` 只汇总已核对行，临时行不会进入最终列表。
- **问答失败/拒绝（503/403 等）**：清空该品类的 `staleAnswerRows` 与 `answerRows` 并立即重发列表，保留已核对的品类与型号规则/经验，同时提示问答暂不可读。
- **品类读取失败/拒绝（403/404/503）**：清空该品类的品类与型号临时/已核对行；遇 403/404 拒绝时标记 `bucket.dropped = true` 并清空该品类全部各类行（含问答）；型号读取失败时清空该型号临时/已核对行，遇 403/404 同样丢弃整品类并清空各类行。
- **详情收敛**：`reconcileSelection()` 在每次发布及 401 时将 `selected` 与当前有效行核对，已被清除或失效行打开的详情侧栏自动关闭（仍存在且已刷新的条目更新为最新对象引用）。

### 2. 项目目录与详情（`web/src/lib/portfolio-reads.ts`、`web/src/lib/browser-api.ts`、`web/src/features/projects/project-list.tsx`、`web/src/features/projects/project-cockpit.tsx`、`web/src/features/shell/app-shell.tsx`）

- 在 `portfolio-reads.ts` 中将 `portfolioEntries` 按 `api -> principalId -> projectId` 分层组织，并为条目增加有效期 `portfolioEntryMaxAgeMs = 15_000`（与 `browser-api.ts` 的 `READ_CACHE_TTL_MS` 一致），超时自动驱逐。
- 新增 `replacePortfolioProjects(api, principalId, entries)`：完整目录读取成功后按 `api` 和本人整体替换快照，驱逐本次响应中消失的项目（含空目录全量驱逐），同步清理对应 `projectProducts` 提示，并在 `api === browserApi` 时通过 `browser-api.ts` 新增的 `evictBrowserReadCache()` 同步清除 `v1/personal/projects/<id>` 单项目缓存。
- 新增 `forgetPortfolioProject(api, principalId, projectId)` 与 `consumePortfolioProject(api, principalId, projectId)`：
  - `ProjectList` 完整目录读取成功时调用 `replacePortfolioProjects()`（`onStale` 不再写入详情过渡缓存；401/403 失败时清空快照）；`AppShell` 在 `needsFullProjects && page.next_cursor === null` 的完整首屏目录读取中也调用 `replacePortfolioProjects()`。
  - `ProjectCockpit` 将列表点击过渡行限制在一次导航内：单项目读取结算或组件清理时调用 `consumePortfolioProject()` 消费过渡条目（不再把单项目读取结果回写进过渡缓存）；单项目读取返回空、品类不匹配或拒绝/失败时调用 `forgetPortfolioProject()` 驱逐对应项目。

### 3. 个人看板（`web/src/features/my-work/lib/personal-boards.ts`）

- 向 `lastResolved` 写入（以及向 `boardsReadEvent` 广播）前，统一核对 `clearEpoch === boardsClearEpoch`、`entry.epoch === boardsEpoch`、`recent.get(api) === people && people.get(principalId) === entry` 以及 `page.principal_id === principalId`。
- 晚到的旧刷新键响应或写入前发出的旧 epoch 响应不再覆盖较新的 `lastResolved`。

## 改前复现与改后通过对照

在修改生产代码前先加入合成 React/异步用例并运行，确认全部 7 项新增断言在未修代码上失败，修改后全部通过（并在修改后补充了型号 SWR 503、单项目 403 驱逐、有效期/单次消费/按 API 与本人隔离、跨 `browserApi` 单项目缓存驱逐用例）：

| 缺陷项 | 用例文件与测试名 | 改前结果 | 改后结果 |
| --- | --- | --- | --- |
| 1. 知识列表（问答 SWR + 503/403） | `web/src/features/knowledge/knowledge-index.test.mjs`：`D966: stale Q&A rows are cleared and open detail closes when re-read fails with 503` / `403` | 失败：结算后 HTML 仍包含 `旧缓存问答` 与 `问答详情` | 通过 |
| 1. 知识列表（品类 SWR + 403/503） | `web/src/features/knowledge/knowledge-index.test.mjs`：`D966: stale category rows are cleared and open detail closes when category re-read fails with 403` / `503` | 失败：结算后 HTML 仍包含 `旧品类经验` 与 `经验详情` | 通过 |
| 1. 知识列表（型号 SWR + 503） | `web/src/features/knowledge/knowledge-index.test.mjs`：`D966: stale product rule rows are cleared and open detail closes when product re-read fails with 503` | —（改后补充覆盖） | 通过 |
| 2. 项目目录空读后打开旧 URL | `web/src/features/projects/project-views.test.mjs`：`D966: an empty complete catalog read evicts old projects so opening the URL does not show stale project details` | 失败：`ProjectCockpit` 首帧直接渲染 `已移除合成项目`（含旧范围/负责人/定义）而非加载态 | 通过 |
| 2. 单项目空/403 驱逐与单次导航 | `web/src/features/projects/project-views.test.mjs`：`D966: single-project refusal/empty evicts cached entry and click transition is limited to one navigation` | 失败：单项目返回空后重开 URL 仍直接渲染 `点击过渡项目` | 通过 |
| 2. 目录快照替换、有效期、单次消费与驱逐 | `web/src/lib/portfolio-reads.test.ts`：`D966: 完整目录替换按 API 与本人驱逐消失项目，详情缓存具备有效期、单次消费与单项驱逐`；`web/src/features/shell/lib/area-prefetch.test.mjs`：`D966: replacing catalog with empty or forgetting a project also evicts browserApi single-project read cache` | —（新增导出单测与联动验证） | 通过 |
| 3. 个人看板乱序响应覆盖 `lastResolved` | `web/src/features/my-work/lib/personal-boards.test.mjs`：`D966: an older boards response arriving after a newer refresh key or stale epoch never overwrites lastResolved` | 失败：晚到的旧响应将 `peekStalePersonalBoards(api, me).counts.decide` 从 `2` 覆盖为 `1` | 通过 |

## 已运行的检查

1. 类型生成与 TypeScript 检查：
   - `(cd web && ./node_modules/.bin/next typegen && ./node_modules/.bin/tsc --noEmit)` -> **退出码 0**。
2. ESLint（全部变更文件）：
   - `(cd web && ./node_modules/.bin/eslint src/features/knowledge/knowledge-index.tsx src/features/knowledge/knowledge-index.test.mjs src/lib/browser-api.ts src/lib/portfolio-reads.ts src/lib/portfolio-reads.test.ts src/features/projects/project-list.tsx src/features/projects/project-cockpit.tsx src/features/projects/project-views.test.mjs src/features/shell/app-shell.tsx src/features/shell/lib/area-prefetch.test.mjs src/features/my-work/lib/personal-boards.ts src/features/my-work/lib/personal-boards.test.mjs)` -> **退出码 0（0 错误，0 警告）**。
3. 受影响 `.test.mjs`（`node --test`）：
   - `knowledge-index.test.mjs`、`knowledge-library.test.mjs`、`lib/knowledge-library.test.mjs`、`project-views.test.mjs`、`project-personal-integration.test.mjs`、`project-cockpit-views.test.mjs`、`personal-boards.test.mjs`、`my-work.test.mjs`、`my-work-overview.test.mjs`、`area-prefetch.test.mjs`、`app-shell-knowledge.test.mjs`、`browser-api.test.mjs` -> **169/169 通过**。
4. 受影响 `.test.ts`（`node tools/web_ts_test.mjs "$PWD/web" src/lib/portfolio-reads.test.ts`）：
   - **11/11 通过**。
5. 补丁空白检查：
   - `git diff --check`（全部修改文件）-> **0 问题**。

## 变更文件清单

- `web/src/features/knowledge/knowledge-index.tsx`
- `web/src/features/knowledge/knowledge-index.test.mjs`
- `web/src/lib/browser-api.ts`
- `web/src/lib/portfolio-reads.ts`
- `web/src/lib/portfolio-reads.test.ts`
- `web/src/features/projects/project-list.tsx`
- `web/src/features/projects/project-cockpit.tsx`
- `web/src/features/projects/project-views.test.mjs`
- `web/src/features/shell/app-shell.tsx`
- `web/src/features/shell/lib/area-prefetch.test.mjs`
- `web/src/features/my-work/lib/personal-boards.ts`
- `web/src/features/my-work/lib/personal-boards.test.mjs`
- `docs/reports/evidence/w22-d966-20261211/README.md`
