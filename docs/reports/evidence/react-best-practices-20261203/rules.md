# React 最佳实践逐条核对

基线为 f6519bec，使用 0.54.1 版规则目录中的 70 个条目。检索范围为 web/src 的 635 个生产 TypeScript、TSX 和 CSS 文件，排除测试与 UI Lab。全量编译与 ESLint 的范围更广。每项给出检查范围内的结论，检索位置仅供定位。命中数、未使用某个 Hook、未命中特定写法都不能单独证明性能好坏。实测方法和结果见[验证报告](README.md)。

## 请求瀑布

| 规则 | 核对结果 | 代表位置或检索范围 |
|---|---|---|
| `async-cheap-condition-before-await` | 缺少项目 ID 时跳过项目详情请求；另核对列表在轻索引为空前就已发起全量读取。 | [project-cockpit.tsx L44](../../../../web/src/features/projects/project-cockpit.tsx#L44) |
| `async-defer-await` | 索引和详情已并发启动，但只有取得全部索引页才向组件提交首批行；101 项探针重现。 | [project-list.tsx L45](../../../../web/src/features/projects/project-list.tsx#L45) |
| `async-parallel` | 会话、品类、常用项目和偏好并发开始；在实际预览逐个验证接口可读。 | [app-shell.tsx L92](../../../../web/src/features/shell/app-shell.tsx#L92) |
| `async-dependencies` | 从列表进入概览时 URL 缺产品 ID，详情返回后才启动通常路径上的概览读取。 | [project-cockpit.tsx L50](../../../../web/src/features/projects/project-cockpit.tsx#L50) |
| `async-api-routes` | 抽查 BFF 的路由参数、会话和范围依赖。接口慢的归因还需要分层计时。 | [route.ts L224](../../../../web/src/app/api/[...path]/route.ts#L224) |
| `async-suspense-boundaries` | 主工作台由客户端挂载和分区骨架渐进显示。比较三栏数字出现的时间，避免把外壳计为业务就绪。 | 生产源码范围内未匹配该写法 |

## 打包与按需加载

| 规则 | 核对结果 | 代表位置或检索范围 |
|---|---|---|
| `bundle-barrel-imports` | 图标采用命名导入，Next 配置对 Phosphor 和 Radix 启用包导入优化；实际入口重量另见构建实测。 | [app-shell.tsx L6](../../../../web/src/features/shell/app-shell.tsx#L6) |
| `bundle-analyzable-paths` | 外壳分区动态导入使用固定模块路径，可在构建清单逐一核对。 | [area-entries.tsx L11](../../../../web/src/features/shell/area-entries.tsx#L11) |
| `bundle-dynamic-imports` | 概览静态导入专业页；独立生产构建验证单一变更的体积差异。 | [project-workspace.tsx L18](../../../../web/src/features/projects/project-workspace.tsx#L18) |
| `bundle-defer-third-party` | 检查根布局及生产源码的 Next Script 接入；本轮未发现外部分析脚本是首屏阻塞来源。 | 生产源码范围内未匹配该写法 |
| `bundle-conditional` | 专业区首次访问才挂载，但静态依赖仍随概览下载。设置隐藏偏好区也在首次显示前挂载。 | [project-workspace.tsx L109](../../../../web/src/features/projects/project-workspace.tsx#L109) |
| `bundle-preload` | 已有概览数据预取受产品 ID 限制；模块 hover/focus 预载收益仍待按网络和设备分组测量。 | [project-cockpit.tsx L50](../../../../web/src/features/projects/project-cockpit.tsx#L50) |

## 服务端性能

| 规则 | 核对结果 | 代表位置或检索范围 |
|---|---|---|
| `server-auth-actions` | 通过匿名会话 401、本地受控会话 200 和 BFF 回归检查当前入口；业务写入采用 HTTP 领域命令。 | [sign-in-proxy.ts L86](../../../../web/src/lib/server/sign-in-proxy.ts#L86) |
| `server-cache-react` | 首页 RSC 主要给客户端外壳传标志。同请求 RSC 重复读取未在这条路径观察到。 | 生产源码范围内未匹配该写法 |
| `server-cache-lru` | 检查服务端读取和缓存范围。高频看板含个人范围，跨请求复用需结合身份、版本与实测。 | 重点位置 local-preview-server.ts，同语法全树命中 175 行 |
| `server-dedup-props` | 首页 RSC 边界传递两个开关，未见大型业务对象在这条边界重复序列化。 | [page.tsx L14](../../../../web/src/app/page.tsx#L14) |
| `server-hoist-static-io` | 字体在模块级声明；对照构建使用同一批本地字体输入。 | [layout.tsx L6](../../../../web/src/app/layout.tsx#L6) |
| `server-no-shared-module-state` | 抽查服务端模块全局状态；代理用常量白名单，入口未见共享可变的当前用户变量。 | [accounts-proxy.ts L7](../../../../web/src/lib/server/accounts-proxy.ts#L7) |
| `server-serialization` | 区分 RSC 和 JSON 传输。记录我的工作、项目详情和概览 HTTP 实际响应体。 | [page.tsx L14](../../../../web/src/app/page.tsx#L14) |
| `server-parallel-fetching` | 计划页文件内容与元数据并发读取。我的工作汇总另有并行后端分组，接口实测仍接近 3 秒。 | [plan-source.ts L10](../../../../web/src/lib/server/plan-source.ts#L10) |
| `server-parallel-nested-fetching` | 后续页依赖游标，需按序读取。优化点是第一批结果尽早交给界面。 | [portfolio-reads.ts L105](../../../../web/src/lib/portfolio-reads.ts#L105) |
| `server-after-nonblocking` | 检查 after 的调用场景。未识别可在响应发出后执行且与身份、收据、事务无关的已证实热点。 | 生产源码范围内未匹配该写法 |

## 客户端取数

| 规则 | 核对结果 | 代表位置或检索范围 |
|---|---|---|
| `client-swr-dedup` | 相同并发 GET 去重通过。503 探针发现清理分支额外产生未处理拒绝；看板乱序可落旧数字。 | [browser-api.ts L10](../../../../web/src/lib/browser-api.ts#L10) |
| `client-event-listeners` | 线程监听卸载时清理。小Pai 的 SSE 回调与轮询会分别触发同一快照读取。 | [pai-conversation.tsx L37](../../../../web/src/features/xiaopai/pai-conversation.tsx#L37) |
| `client-passive-event-listeners` | 对话滚动监听明确 passive，并在卸载时解除。 | [pai-conversation.tsx L36](../../../../web/src/features/xiaopai/pai-conversation.tsx#L36) |
| `client-localstorage-schema` | 抽查启动恢复记录验证、个人草稿作用域、浏览器界面偏好；重放路径运行现有回归。 | [xiaopai.tsx L24](../../../../web/src/features/xiaopai/xiaopai.tsx#L24) |

## 重复渲染

| 规则 | 核对结果 | 代表位置或检索范围 |
|---|---|---|
| `rerender-defer-reads` | 事件处理器通过 ref 读取当前草稿键；浏览器实测没有覆盖逐组件订阅成本。 | [use-session-draft.ts L35](../../../../web/src/features/xiaopai/use-session-draft.ts#L35) |
| `rerender-memo` | 增量文本每次变更都重新编译全文。同一长文的不同更新频率已做函数对照。 | [reply-text.tsx L84](../../../../web/src/features/xiaopai/reply-text.tsx#L84) |
| `rerender-memo-with-default-value` | 部分入口为缺省 sources 构造新数组。需确认是否传给依赖引用稳定的昂贵子树。 | [pai-rail.tsx L49](../../../../web/src/features/xiaopai/pai-rail.tsx#L49) |
| `rerender-dependencies` | 流连接由范围、模式、run 三个值决定；回调变化单独更新。 | [daily-reply-stream.tsx L145](../../../../web/src/features/xiaopai/daily-reply-stream.tsx#L145) |
| `rerender-derived-state` | 滚动只将超过阈值的布尔状态提交给 React，连续位置留在 DOM 和 ref。 | [pai-conversation.tsx L26](../../../../web/src/features/xiaopai/pai-conversation.tsx#L26) |
| `rerender-derived-state-no-effect` | 驾驶舱直接按读集标识计算当前结果，刷新时保留可用页面。 | [project-cockpit.tsx L33](../../../../web/src/features/projects/project-cockpit.tsx#L33) |
| `rerender-functional-setstate` | 抽查刷新计数采用函数式更新，避免事件闭包中的旧计数。 | [project-cockpit.tsx L57](../../../../web/src/features/projects/project-cockpit.tsx#L57) |
| `rerender-lazy-state-init` | 我的工作使用惰性初始化读取布局偏好；保留服务端无 window 的路径。 | [my-work.tsx L105](../../../../web/src/features/my-work/my-work.tsx#L105) |
| `rerender-simple-expression-in-memo` | 抽查 transport 的引用稳定性。未用 memo 数量作为改动依据。 | [pai-rail.tsx L38](../../../../web/src/features/xiaopai/pai-rail.tsx#L38) |
| `rerender-split-combined-hooks` | 连接生命周期与回调更新分属不同 effect。两种对话入口都实测事件读序列。 | [daily-reply-stream.tsx L41](../../../../web/src/features/xiaopai/daily-reply-stream.tsx#L41) |
| `rerender-move-effect-to-event` | 主导航在点击处理器更新地址，浏览器已验证项目和全局入口切换。 | [app-shell.tsx L256](../../../../web/src/features/shell/app-shell.tsx#L256) |
| `rerender-transitions` | 项目索引 101 项和长文本值得采集交互时延；缺少 transition 本身不能说明丢帧。 | 生产源码范围内未匹配该写法 |
| `rerender-use-deferred-value` | 现有样本未量出输入阻塞。应先以真实筛选输入测延迟再决定是否延迟渲染。 | 生产源码范围内未匹配该写法 |
| `rerender-use-ref-transient-values` | 每个文本增量都更新状态，可能重复编译；已量化编译调用次数，浏览器提交次数仍待测。 | [daily-reply-stream.tsx L90](../../../../web/src/features/xiaopai/daily-reply-stream.tsx#L90) |
| `rerender-no-inline-components` | 抽查概览子组件是否在父渲染时重新定义。静态子组件在模块级声明。 | [project-overview.tsx L46](../../../../web/src/features/projects/project-overview.tsx#L46) |

## 绘制与水合

| 规则 | 核对结果 | 代表位置或检索范围 |
|---|---|---|
| `rendering-animate-svg-wrapper` | 仅盘点动画 SVG 候选，未取得动画帧率或耗电数据。 | 重点位置 app-shell.tsx，同语法全树命中 1 行 |
| `rendering-content-visibility` | 项目列表按全部条目生成行。已验证 101 项的数据交付行为，绘制成本须独立采样。 | [project-directory-view.tsx L106](../../../../web/src/features/projects/project-directory-view.tsx#L106) |
| `rendering-hoist-jsx` | 概览存在模块级常量图标；未观察到这些图标是业务就绪瓶颈。 | [project-overview.tsx L33](../../../../web/src/features/projects/project-overview.tsx#L33) |
| `rendering-svg-precision` | 检查自绘图表及图标来源；当前构建未单独量化压缩 SVG 路径的收益。 | [viz.tsx L177](../../../../web/src/components/ui/viz.tsx#L177) |
| `rendering-hydration-no-flicker` | 根布局的主题由 next-themes 负责。本地浏览器验证页面能水合；首帧主题闪烁须用 filmstrip 判定。 | [providers.tsx L2](../../../../web/src/features/shell/providers.tsx#L2) |
| `rendering-hydration-suppress-warning` | 根 html/body 有显式处理；不能据此判定没有子树水合差异。 | [layout.tsx L11](../../../../web/src/app/layout.tsx#L11) |
| `rendering-activity` | 概览动态、讨论和备忘按首次访问保留。计划里程碑隐藏区仍挂载任务组件。 | [project-overview.tsx L256](../../../../web/src/features/projects/project-overview.tsx#L256) |
| `rendering-conditional-render` | 侧栏用显式布尔条件显示提醒；预览看板和侧栏显示已实查，乱序路径单独复现。 | [app-shell.tsx L77](../../../../web/src/features/shell/app-shell.tsx#L77) |
| `rendering-usetransition-loading` | 项目详情有读取中和错误反馈。用“项目状态”可见作为导航的业务结束点。 | [project-cockpit.tsx L61](../../../../web/src/features/projects/project-cockpit.tsx#L61) |
| `rendering-resource-hints` | 根布局使用 Next 字体加载。优先实测专业区拆包；未单测资源提示的独立收益。 | [layout.tsx L2](../../../../web/src/app/layout.tsx#L2) |
| `rendering-script-defer-async` | 检查应用源码中手写脚本。Next 自动输出的框架脚本由两次生产构建覆盖。 | 生产源码范围内未匹配该写法 |

## JavaScript 执行

| 规则 | 核对结果 | 代表位置或检索范围 |
|---|---|---|
| `js-batch-dom-css` | 线程 DOM 变化时读取 scrollHeight 再跟进滚动；强制布局耗时仍待浏览器性能轨迹。 | [pai-conversation.tsx L28](../../../../web/src/features/xiaopai/pai-conversation.tsx#L28) |
| `js-cache-function-results` | 流式前缀次次变化；已比较不同批量更新的总编译工作。 | [reply-text.tsx L84](../../../../web/src/features/xiaopai/reply-text.tsx#L84) |
| `js-cache-property-access` | 已抽查滚动回调重复读取；未取得 layout/CPU 热点归因。 | [pai-conversation.tsx L22](../../../../web/src/features/xiaopai/pai-conversation.tsx#L22) |
| `js-cache-storage` | 草稿随键变化从存储恢复，组件通过本地状态显示。 | [use-session-draft.ts L41](../../../../web/src/features/xiaopai/use-session-draft.ts#L41) |
| `js-combine-iterations` | 查到取最早到期时间使用 map、filter、sort。其影响需与约 3 秒看板读取分开评估。 | [my-work-overview.tsx L135](../../../../web/src/features/my-work/my-work-overview.tsx#L135) |
| `js-early-exit` | 未选项目时提前结束详情读取，进入项目列表。 | [project-cockpit.tsx L44](../../../../web/src/features/projects/project-cockpit.tsx#L44) |
| `js-flatmap-filter` | 全局搜索生成命令分组时使用 flatMap；未测得这段占据用户等待时间。 | [object-search.tsx L55](../../../../web/src/features/shell/object-search.tsx#L55) |
| `js-hoist-regexp` | 时间戳正则在模块级声明。 | [reply-text.tsx L78](../../../../web/src/features/xiaopai/reply-text.tsx#L78) |
| `js-index-maps` | 分页条目用 Map 按项目去重；看板分组仍有每阶段 filter。 | [portfolio-reads.ts L97](../../../../web/src/lib/portfolio-reads.ts#L97) |
| `js-length-check-first` | 空索引分支存在，但详情请求在判空之前已启动。 | [project-list.tsx L47](../../../../web/src/features/projects/project-list.tsx#L47) |
| `js-min-max-loop` | 仅求最早日期却排序全部候选；可改为单次扫描，优先级低于网络等待。 | [my-work-overview.tsx L135](../../../../web/src/features/my-work/my-work-overview.tsx#L135) |
| `js-request-idle-callback` | 未为业务计数或鉴权引入空闲回调；后台非关键工作是否值得推迟须先定量。 | 生产源码范围内未匹配该写法 |
| `js-set-map-lookups` | 游标去重和循环保护使用 Set。测试覆盖游标不推进。 | [portfolio-reads.ts L99](../../../../web/src/lib/portfolio-reads.ts#L99) |
| `js-tosorted-immutable` | 抽查排序对象，个人任务使用函数内创建的数组；未将全部 sort 标为缺陷。 | [portfolio-reads.ts L151](../../../../web/src/lib/portfolio-reads.ts#L151) |

## 高级事件模式

| 规则 | 核对结果 | 代表位置或检索范围 |
|---|---|---|
| `advanced-effect-event-deps` | 核对新 API 的适用性，当前流使用回调 ref。 | 生产源码范围内未匹配该写法 |
| `advanced-event-handler-refs` | 处理流事件时从 ref 获取当前回调，已安装的监听无需因渲染重建。 | [daily-reply-stream.tsx L52](../../../../web/src/features/xiaopai/daily-reply-stream.tsx#L52) |
| `advanced-init-once` | 本地预览入口对单次挂载有重复进入守卫，跨身份和工作区仍由服务端校验。 | [product-preview-entry.tsx L19](../../../../web/src/features/shell/product-preview-entry.tsx#L19) |
| `advanced-use-latest` | 最新结束与过程回调写入 ref；这处理闭包新鲜度，运行快照仍须防止并发或重复读取。 | [daily-reply-stream.tsx L147](../../../../web/src/features/xiaopai/daily-reply-stream.tsx#L147) |

