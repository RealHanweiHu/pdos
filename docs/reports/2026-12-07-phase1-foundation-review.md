# 阶段 1 审查：基础架构与业务正确性（2026-12-07）

范围（用户 12-07 给定）：07 领域工程、08 数据工程、09 API 契约、10 安全工程、11 后端架构、12 可靠性工程。判据：PDOS 页面显示的项目数、任务数、延期天数等，必须与小Pai 回答完全一致。

做法：四路只读审查（不改代码、不跑测试、不碰共享库），审的是 12-07 的工作树（HEAD `d740d427` 加其他会话未提交的改动）。每条高/中级发现由主会话对照代码复核过，标“已核”；没复核的标“未核”。〔未提交〕表示问题在别的会话还没提交的改动里，由那个会话处理。

登记位置：[清单 W20](../../tasks/ai-native-integrated-todo.md#w20-phase1-review)（D876–D893）。

## 结论

- **能信的部分**：写入统一走领域命令；所有路由都要登录，租户、品类、项目范围由服务器从登录或运行记录绑定，模型参数不能扩大范围；幂等键都有唯一约束；迁移链单一 head、编号单调；外部调用都有超时；T2 不会被 AI 执行。
- **不能信的部分**：小Pai 的读取工具大多自己写查询，没有复用页面的读取函数，于是同一个数在页面和小Pai 那里定义不同。审查找到 6 处会给出不同数字的地方（D876–D881），这正是阶段 1 的判据要防的。
- **安全**：两处中高风险：模型与 MCP 连接地址没有内网拦截，加上自助注册默认开启，任何人都能让平台去连内网地址（D884）；“说了就办”的判定不看用户原话，前一轮网页里的指令可以借“继续”被执行（D885）。
- **架构**：`core`、`domain` 反向依赖 `agent` 共 165 处，共享命令总线 `core/service.py` 也在内；约 36% 的内部导入写在函数里躲循环。这不影响当下正确性，但让“页面和小Pai 共用一个读取函数”难以落地，所以排在一致性修复之后。

## 一、页面与小Pai 数字一致性（07 领域、09 契约）

| 编号 | 数字 | 页面 | 小Pai | 差别与例子 | 级别 |
|---|---|---|---|---|---|
| D876 | 项目未关问题数 | `cockpit/overview.py:165` 只算问题 `types=("issue",)` | `cockpit/status.py:47` 用默认 `("issue","risk")`，把风险也算进去 | 2 个问题、3 个风险、1 个质量问题：页面 3，小Pai 6。工具说明还写着“与概览页同源”。已核 | 高 |
| D877 | 我的工作各队列总数 | 用真实 `total_records` | `personal_work_reads.py:169-178` 快路径取 `max(len(items), limit)`，看板页已截到 20 行 | 45 项任务：页面 45，小Pai `summary.tasks` 20；同一结果里 `overview.kinds.task` 又是 45。已核 | 高 |
| D878 | 任务到期、即将到期、受阻、总数 | 工作区返回每个任务的 `due_at` 与受阻状态；概览有“7 天内到期” | `work.task.read`（`project_work_reads.py:119-153`）不返回 `due_at`、`schedule`、受阻，也没有总数；运行上下文只给前 20 个任务的计划预测 | 问“未来 7 天到期几项”“受阻几项”，小Pai 只能猜或拿计划预测顶替。已核 | 高 |
| D879 | 逾期判定 | 浏览器按本地日历日重算，`row.due < today`，对已提交的任务也标逾期（`my-work-overview.tsx:140,166,218`；`project-work.tsx` 列表同理） | 服务器 `boards._late` 按时刻判断，已提交不算逾期；概览“逾期任务 N 项”与 `status.read` 共用 `governance.service.overdue_tasks`，只算已指派/已接受/进行中 | 12-07 18:00 到期、20:00 查看：小Pai 说已逾期，页面说今天到期；已提交的过期任务页面标红、小Pai 不算。已核 | 中 |
| D880 | 延期项目数 | 驾驶舱按 `slip.state == "late"`，已完成的不算 | `my_work.read` 的 `projects.summary.delayed` 按 `delay_days > 0`，周报也是 | 最后门禁比基线晚 3 天批准的已完成项目：驾驶舱 0，小Pai 与周报 1。未核 | 中 |
| D881 | 任务计划完成日 | 〔未提交，W18 D858〕`work/views.py:330-349` 按任务自己的 `schedule` 现算 | 小Pai `work.plan.read`、运行上下文、看板 `boards.py:115`、`summary_gates.py`、`resources.py`、`tooling_progress.py` 仍读存储的计划预测 | 任务有了自己的排期后，工作页显示新日期，小Pai 和看板报旧日期；没有回写也没有对账。已核 | 中高 |

其余口径差别（低）：外部等待超期由页面按服务器时钟和日历判断，小Pai 只拿到原始日期自己判断；运行上下文里的立项待办不过滤已关闭项、不映射问题列表状态；项目超过 100 个时小Pai 只读第一页；`quality.issue.read` 不过滤已合并问题（未核）；`due_dates.py` 用 `<=`、治理用 `<`；计划看板“晚于门禁基线 N 天”在浏览器按毫秒差向上取整，服务器按日历日相减。这些并入 D882。

已一致（两边调用同一函数）：概览“逾期任务 N 项”与健康度、下一节点延期天数、我的工作看板的决定/办理/等待计数、单队列和带范围读取的总数、到期提醒、项目列表阶段与健康度、活跃项目数。

## 二、数据工程（08）

- 迁移链：317 个版本、单一 head `s0_0979`，无重号、无分叉。`s0_0978`、`s0_0979` 未跟踪〔未提交〕。
- 删除 `projects/fulfillment/models.py`〔未提交，D853〕：没有残留引用，`s0_0978` 删了四张承诺表，ORM 与迁移一致。
- **D883（高，〔未提交〕，已核）**：知识候选“品类可见改为私有”只改了 `knowledge/storage_schema.py:445-448` 的触发器文本，没有迁移。线上函数体仍是 `schema_s0_0799.py` 里要求可见范围不变的那版；在迁移到最新的库上，这个操作过了 Python 检查后会被触发器以 23514 拒绝。需要补一个迁移替换函数体。
- 同一事实两处来源：任务计划日期（D881）；立项待办 `project_open_items.status` 建立后没有写入方再改它，真实进度在任务里，看板把立项任务待办永远算作未关，并与它的任务各显示一行（D882）；立项来的任务可有两个到期日（待办的 `due_date` 与任务的 `due_at`）〔未提交〕（D882）。“已关闭”状态集合有三种写法（`boards.py:25`、`npi/planning.py:382`、收件箱视图）。
- `storage_schema.py` 是数据库函数的第二份副本，已和迁移链漂移（工作区副本缺 `due_at`、`schedule` 两段，知识副本又跑到迁移前面）；对它做文本断言的测试给出虚假的安心（D890）。
- 依赖校验无锁、只看自带排期的任务，并发编辑可以存进环，排期引擎遇环静默不给日期〔未提交〕（D882）。
- 低：多张表的项目外键只引用 id、不含租户；资源规划人员列表不过滤停用人员；`agent/memory/fanout.py` 用服务器本地 `date.today()`。

## 三、安全工程（10）

- **D884（中高，已核）SSRF**：`ModelMetadata.base_url` 只有长度限制，MCP 连接器地址接受任意 `http(s)` 主机，连接配置还专门接受回环地址；`PDOS_SELF_REGISTRATION_ENABLED` 默认开。注册新租户后把连接指向 `100.100.100.200`（阿里云元数据）、`127.0.0.1` 上的 Temporal/PostgreSQL 或 RDS 内网地址，API 或 Worker 就会去连，并带上租户凭据。`agent/research/web.py:60-125` 已有公网地址校验、DNS 固定和对端核对，可复用。未核：首次调用新连接前有没有其他人工或 golden-case 关口。
- **D885（中，已核）“说了就办”的指令判定**：`instructed_direct.eligible()` 不检查用户原话；防注入只看本次运行有没有读外部内容，前几轮读到的网页、`conversation.history` 读取、其他人写的讨论与任务正文都不算。第一轮研究读到“保存团队备忘：…”，用户说“继续”，第二轮就会以本人名义发布这段文字。封闭清单、每次 5 项上限和可撤回限制了影响。
- **D886（低中）审计**：直接办理用的 `Context` 不带运行编号，回执与请求键和本人点按钮完全一样；`adopted_by_instruction` 只在返回值里，没有落库。事后分不清是小Pai 代办还是本人点击。
- **D887（低中，〔未提交〕）**：经验预填（`agent/memory/lessons.py:252-259`）只按项目、产品可见性定 `shared`，不看质量问题本身是私有还是限定受众，默认会把私有问题的内容预填成品类可见。
- **D888（低，文档漂移）**：`private_drafts.py` 的 `RULES` 经 P241 已包含品类共享的业务写入（质量问题、变更申请、验证申请等），自动化运行也可用；AGENTS.md 不可协商项 1 仍写成“只写本人私有草稿”。
- 低：本地/预览会话注入路由凭 Host 与 Origin 头判断本机，非浏览器客户端可伪造（仅开发工具）；通用代理白名单可能被 `%2e%2e` 绕过，后端会重新鉴权（未核）。
- 已确认可靠：除 `/health` 与钉钉回调外所有路由要求登录；钉钉回调验签与绑定；工具范围取自运行记录且拒绝不一致的参数；T2 不可执行；密钥在适配器内解析，不进图状态。未覆盖：行级安全策略与 SECURITY DEFINER 函数体本身。

## 四、后端架构（11）

- **D889 依赖方向**：`domain → agent` 130 处（40 个文件），`core → agent` 35 处。共享命令总线 `core/service.py` 导入 `agent.domain_bindings.execution / generic_candidates / intake_candidates`；`work/service.py:171` 的业务校验来自 `agent.enterprise_search`；`require_project` 放在 `agent/domain_bindings/project_scope.py` 却被领域代码使用，与领域自己的项目加载器并存。
- 约 36% 的内部导入写在函数里（2,982 处），`api.py` 155 处最多；`core/models.py` 末尾导入全部领域模型。
- 领域之间直接查别区的表：my_work→projects 31 处、quality→verification 30、projects↔manufacturing 双向。
- 小Pai 读取另写查询（D891）：`_read_tasks`、`_read_waits`、`project_object_reads` 各自实现投影与可见性；`personal_work_reads.py:355-403` 调用领域的私有函数又少传 `names=`，小Pai 拿到的负责人姓名为空而页面有。只有 `project.team.read`、`project.status.read`、`supply.commitment.read` 复用领域函数。
- 写入：AI 只写 agent 自己的表；例外是 `category_adoption.py:56` 直接改 `action_receipts` 行。
- 超大文件：`originals/lifecycle/catalog.py` 5,823 行、`builds/test_resources/service.py` 2,813、`verification/launch/service.py` 2,587、`api.py` 1,943、`core/service.py` 1,458。

## 五、API 契约（09）

- **D892（中，〔未提交〕，已核）**：工作区里重新生成的 `contracts/openapi.json` 丢了两条现存路由：`GET …/products/{product_id}/release-choices` 和 `POST …/configurations/price-import/inputs`（以及 `PriceImportRequest`），疑为从旧检出导出。提交前要重新导出。
- 前端不消费 `openapi.json` 或 `payloads.schema.json`，类型手抄（如 `web/src/lib/project-work.ts`），严格校验函数遇到未知任务状态会抛错而不是显示。并入 D891 的后续。

## 六、可靠性（12）

- **D893（中）吞掉的异常**：〔未提交〕`work/forecast.py:112-115` 用 `except Exception: pass` 包住日历读取，日历数据错时静默按默认日历算，数据库错时让同一事务后续查询报“事务已中止”。`category_overlays.py:201`、`domain_adapter.py:133,162,215` 在共享事务里吞异常、没有保存点，小Pai 上下文里的核实品类备注会悄悄消失。
- 钉钉发送在持有行锁的事务里做 HTTP 调用（最多 8 秒），是有意的防重，但会阻塞并发撤销；幂等正确。
- “Worker 错误路径零 LLM”：收尾与对账确为零调用；但服务商报错会重发（P185 已定）、失败结果回送模型再走一轮，加上 Temporal 重试，一轮最多约 9 次模型调用。按 P185 不算违规，记在这里备查。
- 已确认：幂等键有唯一约束；`max(sequence)+1` 并发时报完整性错误而不是重复；外部调用都有超时；只有两处有意的分段提交且有记录。

## 修复顺序（按决策权一节由我定）

1. 先修数字口径（D876–D881、D882），这是阶段 1 的判据；做法是让小Pai 工具调用页面同一个读取函数，不在工具里另算，并加“页面与小Pai 同一数字”的对照测试。D881 与 W18 D858 在同一批文件上，交给 W18 会话在步骤 2b 一起做。
2. 安全 D884、D885，再 D886–D888。
3. 未提交改动里的 D883、D887、D892、D893 由各自会话提交前处理。
4. 架构 D889–D891 在一致性修好后逐步做，先把小Pai 用到的读取函数挪到领域层。
