# W22 · D942 前端冷开等待（D903）与读取缓存/轮询治理（D909）验证证据

日期：2026-12-10
工作树：`w22-frontend`（基点 `2a490462`，仅改动 `web/`，未改 `server/`、`web/src/lib/run-process.ts`、`web/tsconfig.json`，无新增依赖、无提交、无推送）。

## 1. 改动摘要

### D909（数据正确性优先）

1. **写后标旧与显式 SWR（Design A，已与协调者确认）**
   - `web/src/lib/browser-api.ts`：
     - 写请求（`POST`）前后改为调用 `markBrowserReadCacheStale()`（保留 `readCache` 中的值并标记 `stale: true`、自增 `cacheEpoch`、清空 `inflightReads` 与 `prefetchedReads`，派发 `pdos:read-cache-stale`），不再删除缓存值。
     - 普通 `browserApi(path)` 命中 `stale: true` 时不返回旧值，而是等待单次去重重读（`inflightReads`）并返回最新值，保证所有既有“保存后刷新”与依赖 `expected_revision` / 幂等输入的调用方拿到最新数据（零 409 / 丢失新建记录风险）。
     - 新增显式 opt-in 辅助函数 `readStaleWhileRevalidate(api, path, onUpdate)`：仅用于首屏挂载 / 导航只读视图，先同步交付旧缓存（`{ stale: true }`）并触发单次去重重读，新值返回后覆盖缓存并回调 `{ stale: false }`。
     - 新增 `prefetchBrowserRead(path)`：普通可缓存 GET 复用 `inflightReads` + `readCache`；`NO_TTL_CACHE` 路径（如 `v1/personal/boards`）提供 5 秒单次消费预取槽，写操作或 401/403 时立即清空。
     - **401 / 403 / 退出登录 / 手动刷新**仍调用 `clearBrowserReadCache()` 做全量清空（派发 `pdos:read-cache-cleared`）。
   - Opt-in SWR 接入范围（仅初始挂载/导航只读路径，绝不用于保存后刷新或提供 `expected_revision` 的数据）：
     - `ProjectList`（`web/src/features/projects/project-list.tsx`，`reload === 0` 读 `v1/personal/projects?page_size=100`）
     - `ProjectCockpit`（`web/src/features/projects/project-cockpit.tsx`，`reload === 0` 读 `v1/personal/projects/{id}`；`ProjectOverviewView` 因向 `<ConceptCost>` 提供 `concept_cost.revision` 保持普通 `browserApi`）与 `ProjectManagerCockpit`（`web/src/features/projects/project-manager-cockpit.tsx`，`reload === 0` 读 `v1/personal/project-cockpit`）
     - `KnowledgeIndex`（`web/src/features/knowledge/knowledge-index.tsx`、`web/src/features/knowledge/lib/knowledge-library.ts`，`attempt === 0` 只读列表；编辑页仍独立挂载并在返回时清缓存）
     - `Inbox`（`web/src/features/my-work/inbox.tsx`，仅对只读的 `waitingRuns` 和 `run-decisions`；`v1/personal/inbox/states` 含 `expected_revision` 及 `execute()` 保存后 `load()` 保持普通 `browserApi`）
     - `MyWork`（`web/src/features/my-work/my-work.tsx`、`web/src/features/my-work/lib/personal-boards.ts`：`pdos:read-cache-stale` 递增 `boardsEpoch` 并保留 `lastResolved` 供 `reload === 0` 首屏 SWR，`pdos:read-cache-cleared` 全量清空；`getting-started.tsx` 与 `quick-status.tsx` 同步监听 `pdos:read-cache-stale` 使 60s 内存缓存失效）。

2. **隐藏标签页与隐藏面板暂停轮询，恢复可见时刷新一次**
   - 新增 `web/src/lib/visibility-poll.ts`（`startVisibilityPoll`）：`document.visibilityState === "hidden"` 时跳过定时回调，返回 `visible` 时经 `visibilitychange` 立即触发一次补刷，卸载时清理定时器和监听。
   - 核查并处理 `web/src/features` 下全部 `setInterval`：
     - `web/src/features/shell/workspace.tsx`（2.5s 轮询 `v1/products/{id}/workspace`）：改用 `startVisibilityPoll`，并由 `ProjectWorkspace` → `ProjectProfessional` 传入 `active`（结合 `embeddedPanel !== ""`），专业页签或抽屉隐藏时直接停表、切回可见时补刷一次。
     - `web/src/features/categories/create/personal-xiaopai.tsx`（3s 轮询运行状态）：改用 `startVisibilityPoll`（保留隐藏暂停并补上恢复可见立即补刷）。
     - `web/src/features/xiaopai/xiaopai.tsx`（3s 轮询运行状态）：改用 `startVisibilityPoll`（同上）。
     - `web/src/features/xiaopai/file-upload.tsx`（2s 轮询上传扫描/解析回执）：改用 `startVisibilityPoll`（同上，保留 15 次上限与就绪即停）。
     - 已满足隐藏暂停 + 恢复可见补刷、无需改动：`web/src/features/settings/lib/quality-holds.ts`（60s）、`web/src/features/my-work/inbox-reminders.tsx`（60s）。
     - 纯本地 1s UI 计时器（无网络请求，无需改动）：`run-candidates.tsx`、`proposal-workspace.tsx`、`work-followup-candidate.tsx`、`run-aside.tsx`、`run-process.tsx`。

3. **外壳快捷键 effect 依赖数组**
   - `web/src/features/shell/app-shell.tsx`：将 `setRailOpen` / `openPai` 用 `useCallback` 稳定化，为 `keydown` 监听 effect 补齐依赖数组 `[location.area, documentMode, paiOpen, openPai, setRailOpen]`，避免侧栏折叠、角标更新等无关渲染反复解绑/重绑全局监听。

### D903（冷开等待与串行读取消除）

4. **导航/冷开按 URL 预取页面首读**
   - 新增 `web/src/features/shell/lib/area-prefetch.ts`（`areaPrefetchPaths`、`prefetchAreaData`），接入 `web/src/features/shell/area-entries.tsx` 的 `prefetchArea(area, { warmData })` 与 `web/src/features/shell/app-shell.tsx` 的 `load()`、`pushAndApply()`、`default_home` 重定向。
   - 悬停/聚焦仍只预热 JS chunk（避免误滑“我的工作”触发高开销 `boards` 查询）；冷开与点击导航以 `warmData: true` 并行启动 JS chunk 与页面首读，组件挂载后直接命中在途/缓存请求（1 次网络请求而非 2 次）：
     - `work`：`v1/personal/boards`
     - `inbox`：`v1/personal/inbox/conversations`、`v1/personal/inbox/states`、`v1/personal/run-activity?page_size=100&waiting=true`、`v1/personal/inbox/reminders?page_size=100`
     - `projects`：`v1/personal/projects?page_size=100`（`tab=cockpit` 时为 `v1/personal/project-cockpit`）
     - `cockpit`：单项目为 `v1/personal/projects/{id}`（已知 `productId` 且视图为 `now` 时并行启动 `overview` 与 `project-work/activity?project_id={id}&page_size=20`）；无项目 ID 为 `v1/personal/project-cockpit`
     - `knowledge`：t = 0 启动 `v1/personal/knowledge-review-reminders`，`v1/categories` 返回后立即按并发上限 4 启动首批品类 `experience` / `products` / `verified-answers`（跳过 `bench=knowledge&product=` 旧工作台）。

5. **项目页立即用点击条目渲染并并行请求动态**
   - `web/src/lib/portfolio-reads.ts` 新增 `rememberPortfolioProject(api, principalId, entry)` / `knownPortfolioProject(api, principalId, projectId)`（按 `(api, principalId, projectId)` 隔离，`pdos:read-cache-cleared` 立即清空）。
   - `ProjectList` 与 `ProjectSets` 在加载及点击项目时登记条目；`ProjectCockpit` 首帧直接用点击条目渲染 `<ProjectWorkspace>`，不再等待 `v1/personal/projects/{id}` 返回才挂载，同时并行发出 `v1/personal/projects/{id}`、`overview` 与 `project-work/activity?project_id={id}&page_size=20`。详情返回后无缝更新，403/404 或不可见时立即切换错误/不可见提示。

6. **项目列表 3 次读取合并为 1 次**
   - `AppShell.load()` 在冷开 `?area=projects`（非驾驶舱页签）或 `?area=programs` 时直接请求 `v1/personal/projects?page_size=100`（侧栏常用项目取前 6 条 `.slice(0, 6)`，其余页面保持轻量 `page_size=6&view=navigation`）。
   - `ProjectList` 移除冗余的 `readProjectIndex(api, "navigation")` 请求，仅发 1 次 `readPortfolio(api)`（`v1/personal/projects?page_size=100`），冷开时直接命中外壳在途请求；应用内切页时复用外壳已加载的 `hintProjects` 展示可点击列表项。

7. **知识页两轮读取核查（Item 8）**
   - 核对 `server/pdos_next/domain/knowledge/api.py` 与 `views.py`：服务端尚无跨型号聚合读取经验/规则/问答的接口（`preproject/api.py:264` 的 `GET /v1/categories/{id}/knowledge` 是立项前品类市场事实，不是 `KnowledgeIndex` 使用的 `experience` + `verified-answers`）。前端已在冷开/导航时预取提醒与首批品类读取，但每型号第二轮 `GET /v1/categories/{cid}/products/{pid}/experience` 仍需后端后续补聚合接口（见 §4）。

---

## 2. 逐页请求数与顺序对照（基于代码路径核查）

| 页面 | 改前冷开请求数与顺序 | 改后冷开请求数与顺序 | 变化要点 |
| --- | --- | --- | --- |
| **我的工作** (`?area=work`) | Round 1（外壳）：4 GET（`session`, `categories`, `projects?page_size=6&view=navigation`, `preferences`）→ 等外壳与 chunk（+275 ms）→ Round 2：1 GET（`boards`）。合计 **5 GET，2 轮串行**。 | Round 1（外壳 + 预取）：5 GET 并行（4 外壳 + `boards`）→ 组件挂载命中在途/预取槽（0 重复请求）。合计 **5 GET，1 轮并行**。 | 消除 `boards` 启动前的 ~275 ms chunk+session 等待；写后首屏可展示旧快照同时单次重读。 |
| **收件箱** (`?area=inbox`) | Round 1（外壳）：4 GET → 等 chunk（+289 ms）→ Round 2：5 GET（`conversations`, `states`, `run-activity`, `reminders`, `notifications?channel=work`）→ 条件 Round 3：`run-decisions`。合计 **9 (+1) GET，2 (+1) 轮**。 | Round 1（外壳 + 预取）：8 GET 并行（4 外壳 + `conversations`, `states`, `run-activity`, `reminders`）→ 挂载复用 4 项、补 `notifications?channel=work` 及条件 `run-decisions`。合计 **9 (+1) GET，核心首读提前至 t = 0**。 | 4 个主要收件箱读取消除 ~289 ms 冷开等待；`states` 保持强一致非 SWR。 |
| **项目列表** (`?area=projects`) | Round 1（外壳）：4 GET（含 **`projects?page_size=6&view=navigation`**）→ 等 chunk（+301 ms）→ Round 2：2 GET（**`projects?page_size=100&view=navigation`** + **`projects?page_size=100`**）。`/v1/personal/projects` 共 **3 次**，合计 **6 GET，2 轮**。 | Round 1（外壳 + 预取）：4 GET（含 1 次 **`projects?page_size=100`**，侧栏取前 6 条，列表复用同一请求）。`/v1/personal/projects` 共 **1 次**，合计 **4 GET，1 轮**。 | `/v1/personal/projects` 从 **3 → 1**（应用内切页 **2 → 1**），消除 2 次重复项目列表查询与 ~301 ms 冷开等待。 |
| **项目页 / 驾驶舱**（深链 `?area=cockpit&category=…&project=…`） | Round 1（外壳）：4 GET → 等 chunk（+401 ms）→ Round 2：`personal/projects/{id}`（有 `product` 时并行 `overview`）→ 等 `personal/projects/{id}` 返回后挂载 `ProjectWorkspace` → Round 3：`project-work/activity` + 通知设置。**3 轮串行**。 | Round 1（外壳 + 预取）：4 外壳 + `personal/projects/{id}`（若 URL 有 `product` 则同时发 `overview` + `activity`；否则 `projectsReq` 拿到 `productId` 后立即发）→ `ProjectCockpit` 并行发 `detail` + `overview` + `activity`。**活动不再排在详情之后**。 | 消除 ~401 ms 冷开等待；详情、概览、动态并行发出。 |
| **项目页**（从项目列表点击进入） | Round 1：`personal/projects/{id}` + `overview` → 骨架屏等待详情返回（~193 ms）→ Round 2 挂载并请求 `project-work/activity`。**2 轮串行 + 挂载阻塞**。 | 首帧立即用点击的列表条目渲染 `<ProjectWorkspace>`；Round 1 并行发出 `personal/projects/{id}` + `overview` + `project-work/activity`。**1 轮并行、零挂载门槛**。 | 消除详情阻塞工作区挂载与动态串行等待（193 → 195 ms 串行链消失）。 |
| **知识** (`?area=knowledge`) | Round 1（外壳）：4 GET → 等 chunk（+561 ms）→ Round 2：`knowledge-review-reminders` + 每品类 3 GET（`experience`, `products`, `verified-answers`，并发 ≤ 4）→ Round 3：每型号 1 GET（`products/{pid}/experience`）。**3 轮**。 | Round 1（t = 0）：4 外壳 + `knowledge-review-reminders`；`categories` 返回后立即并发预取首批 ≤ 4 个品类首读（组件挂载直接复用）→ Round 2：每型号 `products/{pid}/experience`。 | 提醒与首批品类读取提前至 chunk 下载期间启动；每型号第二轮待后端聚合接口（见 §4）。 |

说明：本次在隔离工作树中未启动后端 API / 数据库，以上对照基于代码路径与单测断言（`browser-api.test.mjs`、`area-prefetch.test.mjs`、`project-views.test.mjs`、`app-shell-knowledge.test.mjs`），未新安装 Playwright 或浏览器工具。

---

## 3. 测试与构建结果

环境：`web/node_modules` 符号链接至主检出只读复用；因 pnpm 11 会校验并提示重建软链目录，类型检查、lint、构建直接调用 `web/node_modules/.bin/*` 对应 `package.json` 脚本命令（无改动主检出）。

| 检查项 | 命令 / 套件 | 结果 |
| --- | --- | --- |
| 类型检查（`typecheck`） | `./node_modules/.bin/next typegen && ./node_modules/.bin/tsc --noEmit` | **通过（0 错误）** |
| 代码规范（`lint`） | `./node_modules/.bin/eslint src` | **通过（0 错误，1 既有无关警告 `personal-preferences.test.mjs:108`）** |
| 生产构建（`build`） | `./node_modules/.bin/next build --webpack` | **通过（30.0s 编译、26.5s TS 检查、32/32 静态页生成）** |
| 新增：缓存 SWR / 401 清空 / 预取复用 | `node --test src/lib/browser-api.test.mjs` | **4 / 4 通过** |
| 新增：隐藏标签页暂停与回显补刷 | `node --test src/lib/visibility-poll.test.mjs` | **1 / 1 通过** |
| 新增：5 区预取复用、项目页首帧+并行动态、`personal-boards` SWR | `node --test src/features/shell/lib/area-prefetch.test.mjs` | **4 / 4 通过** |
| 受影响 `.test.mjs` 回归（15 个文件合计，含上面 3 个新增文件） | `browser-api`, `visibility-poll`, `area-prefetch`, `app-shell-knowledge`（含 3 条新增）, `shell-preferences`, `project-views`, `project-cockpit-views`, `project-personal-integration`, `knowledge-index`, `my-work`, `inbox`, `answer-resume`, `file-upload`, `quick-status`, `categories/create/components` | **173 / 173 通过** |
| 扩展受影响 `.test.mjs` 回归（7 个文件） | `personal-boards`, `getting-started`, `my-work-overview`, `knowledge-library`, `lib/knowledge-library`, `project-activity`, `lib/project-activity` | **93 / 93 通过** |
| 受影响 `.test.ts` 回归（5 个文件） | `portfolio-reads.test.ts`, `request-log.test.ts`, `workspace-api.test.ts`, `global-navigation.test.ts`, `knowledge-experience.test.ts` | **58 / 58 通过** |
| **全部已跑单元测试合计** | 27 个测试文件 | **324 / 324 通过，0 失败** |

---

## 4. 遗留项与后端跟进

1. **知识页服务端聚合接口（D903 item 8 / D909）**：当前服务端没有跨型号一次性返回经验候选、设计规则与核实问答的接口（`server/pdos_next/domain/knowledge/api.py` 仅有按品类 `GET /v1/categories/{id}/experience`、`GET /v1/categories/{id}/experience/verified-answers` 与逐型号 `GET /v1/categories/{id}/products/{pid}/experience`）。建议后端在后续波次新增按品类或个人聚合读取接口（遵守 RLS 与每品类边界），将知识页的 `1 + 3*C + sum(P_c)` 次请求收敛为 1 次（或每品类 1 次）。
2. **外壳整页 memo 化（D909 item 4 其余部分）**：已修复无依赖数组的快捷键 `useEffect`（局部且可测）；`AppShell` 内联回调与整页组件 memo 涉及跨所有页面入口改造且收益有限，按任务要求（仅做局部可测修改）未强行扩大改动面。
3. **浏览器实测资源计时**：需协调者集成合入并在连接真实预览 API 的构建版 Web 上复测浏览器 `Server-Timing` / 资源计时表，对比 12-08 基线数据。
