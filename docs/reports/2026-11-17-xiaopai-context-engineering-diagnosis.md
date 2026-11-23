# PDOS / 小Pai 上下文工程：现状、请求解剖与体验诊断

调查日期：2026-11-17  
调查方式：当前工作树只读代码审查、已有运行记录复核、私有历史 wire 请求的脱敏结构统计、无网络/无数据库的隔离测试与纯函数重建。  
没有做的事：没有修改业务代码或配置，没有切换分支，没有访问生产，没有发起新模型调用，没有执行业务写入，没有读取或输出凭据，没有使用模型隐藏思维链作为分析依据。

## 证据标签与版本边界

- **运行已验证**：有实际执行记录。文中会进一步注明“历史真实模型运行”或“本次隔离验证”；前者不自动证明当前候选或线上版本。
- **代码支持但运行未验证**：当前代码与调用链可见，但本次没有对应端到端运行证据。
- **文档描述**：设计或运行手册中的目标/说明，不能单独当作实现事实。
- **合理推断**：由代码或记录推导的机制解释，仍需指定验证。
- **待确认**：当前证据不足，或需要当前部署、数据库、权限或人工语义审阅。

### 本次实际检查的代码与环境

| 项 | 结果 | 证据等级 |
|---|---|---|
| 仓库/分支 | `/Users/huhanwei/Developer/ai-native-R&D-platform`，`pdos-next/design-v1.1` | 运行已验证（本次 git 读取） |
| HEAD | `3a26394e38313f6b533af5911331c0de40d7940a`，提交于 2026-11-17 | 同上 |
| 工作树 | 有大量已修改和未跟踪文件；包含 agent kernel、prompt、memory、测试与业务文件。因此“HEAD”与“当前工作树代码”不是同一口径 | 同上 |
| 当前生效 prompt | `xiaopai.main` = `1.0.0`；`1.1.0`、`1.2.0-layout-draft` 均为 draft | 代码支持；本次纯函数装载成功 |
| 后端实际安装版本 | Python 3.12.10；LangGraph 1.2.12、langchain-core 1.6.6、langgraph-checkpoint-postgres 3.1.2、Temporal 1.34.0、temporalio-langgraph 0.1.0、FastAPI 0.142.2、SQLAlchemy 2.1.2、Pydantic 2.13.5、httpx 0.28.1 | 运行已验证（本地 venv 元数据） |
| 前端声明版本 | Next.js 16.3.3、React 19.2.8；声明 pnpm 11.16.0。当前 shell 的 Node/pnpm 是 25.8.1/10.6.2，不等于运行进程版本 | 文档/配置 + 本地命令，运行进程版本待确认 |
| 可见本地进程 | 一套 API/Worker/Web 从 `.local/acceptance-20261115/baseline/` 启动；另有根目录 `server/` 的 uvicorn 在 8899 端口。可见命令没有 `--reload` | 运行已验证（进程/cwd），其加载代码版本待确认 |
| 当前线上/预览实际模型、配置、数据库内容 | 本次没有安全、可核对的版本和配置证明；未把历史 MiniMax-M3 当成当前部署事实 | 待确认 |

**所以，本报告的“当前”默认指当前工作树代码；“历史运行”会写日期和模型；不把二者拼成一次当前生产验收。**

---

# A. 一页总览

## A1. 当前上下文工程由什么组成

小Pai每次模型调用看到的不是“数据库全文”，也不是“LangGraph 自动保存的一切”，而是服务器在当次调用前组织的一份有限输入：

1. **固定系统前缀**：版本化主提示词 + 18 个技能的轻量目录（key/purpose），不是 18 份技能全文。见 `server/pdos_next/agent/kernel/prompts.py:25-38`、`graph.py:200-208`。
2. **按当前范围和已加载技能下发的工具定义**：读、检索、计算等默认可用；写工具须由已加载技能声明后才披露。见 `kernel/disclosure.py:51-75`、`registry.py:112-121,174-234`。
3. **动态运行信封**：当前目标、服务器绑定的品类/型号/项目/提案、显式资料版本、当前对象投影、历史摘要、工作状态、偏好及适用记忆。见 `kernel/graph.py:259-277`、`host.py:74-142`、`bootstrap.py:288-393`。
4. **按需加载的技能正文**：预载技能在初始信封后；运行中 `skill.load` 的正文和更新后的上下文通过 tool result 返回。见 `graph.py:263-277,497-512`。
5. **运行内循环消息**：助手工具调用、工具返回、人工答复、服务器进度提示和核对失败提示。见 `graph.py:384-441,444-706,787-810`。
6. **结构化输出合同**：所有主图回答都要形成 `status/summary/result_json/questions/unfinished`；供应商适配层把它编码为 JSON schema 或输出 function。见 `kernel/types.py:87-109`、`providers/agent_client.py:62-168`。

## A2. 谁控制输入

- **服务器控制**：身份、租户、品类/项目范围、数据分类、权限、当前业务事实、工具披露、技能版本、上下文预算、引用签发、业务命令与确认边界。
- **模型控制**：在已经下发的能力里，决定是否回答、调用哪个工具、写什么查询词、是否加载技能、是否追问，以及最终文字与候选内容。
- **LangGraph/Temporal 控制**：节点路由、执行、等待、恢复和活动化；它们不决定哪些业务事实应该进入 prompt。
- **供应商控制**：托管 chat template、内部推理与 KV/prompt cache 的实现和保留；PDOS只能控制发出的消息、工具、顺序和供应商公开的缓存标记。

## A3. 最成熟、最明显缺口、最大未知

| 判断 | 内容 |
|---|---|
| 最成熟 | **服务端权限/版本/回执边界，及“检索元数据 → 固定引用 → 隔离读证据 → 服务器组装引用”的可信链。** 工具调用可绑定真实模型响应，业务写入不依赖模型自述。 |
| 同样成熟 | **可恢复执行与有界上下文。** 主图由 Temporal 插件承担，子图用 PostgreSQL checkpoint；裁剪以确定性目录、截断和可续读句柄为主，不是让模型自由改写事实。 |
| 最明显缺口 1 | **跨轮信息投影不完整。** 新 Run 不拼回旧消息，只带目标、结果摘要和工作状态；同一 Run 的澄清答案存为 `AgentInput`，但跨 Run 历史投影没有读取它。见 `conversation.py:122-204,237-299`。 |
| 最明显缺口 2 | **找到了也可能交付不出。** 历史 B0 中当前实现 24/24 找到关键事实，却有 3 次没写出；其中两次是任务表结构核对导致整段摘要被替换，一次是预算耗尽。见 `docs/reports/evidence/pdos-next-memory-b0-20261114/README.md:65-86`。 |
| 最明显缺口 3 | **过程状态和真实工作不完全对齐。** 失败工具可能没有 `tool_finished`，UI仍显示进行中；后续模型修复被合并；流式 delta 写事件但不在对话中逐字显示。 |
| 最大未知 | **真实回答质感与业务语义正确性。** 多批真实报告明确“语义质量尚未审阅”；当前工作树与可见运行进程也未建立版本同一性。 |
| 第二大未知 | **第二模型路线。** 真实证据集中于 MiniMax-M3；Anthropic-native 的真实模板、缓存、工具历史、输出和降级没有整链证据。 |

## A4. 哪些体验问题已有证据支持

- **“回答突然变成流程化警告”已有历史实证**：B0 的 9 次整段替换中，8 次来自任务结果结构/内容准入，而非企业引用真的失效。见上述 B0 报告。
- **“简单追问也触发较多工作”有具体历史例子**：CTX-04 的“顺便解释‘复验’这个词，别改变原表的范围”新 Run 实际经历 3 次主模型 + 4 次隔离抽取模型调用，以及历史读取、抽取和领域读取。它证明“该追问走了多工具链”，是否每次都属于不必要仍需人工判定。
- **“慢”有历史测量，不是当前值**：2026-11-05 MiniMax-M3 评测单 Run p50/p95 为 4.9/21.6 分钟，RAG 题为 4.5/8.3 分钟；长隔离抽取是重要长尾。见 `pdos-next-real-eval-20261105/result.md:139-177`。
- **“回答生硬/不自然”本身仍待测**：现有报告多检查工具、结构、权限和规则，明确没有做独立表述质量审阅。不能仅凭 prompt 里有规则就断言因果。

---

# B. 概念与现状全景

## B1. 术语表：用 PDOS 的实现来理解

| 术语 | 通俗解释 | PDOS 对应实现 |
|---|---|---|
| Prompt engineering | 设计“应该怎样回答”的指令、格式和示例 | 版本化 `1.0.0` 主提示词、技能正文、结构化输出 schema |
| Context engineering | 每次推理前决定“此刻该给模型看哪些信息、按什么顺序、保留多少” | Run 信封、工具披露、技能加载、历史/记忆投影、预算准入、tool 结果分页 |
| State | 当前这次执行进行到哪里 | `GraphState.messages/calls/output/turns/tool_results/...`，见 `graph.py:114-130` |
| Checkpoint | 可从哪个执行点恢复 | 主图由 Temporal 历史承担；隔离子图用 `PostgresSaver`；主图内部只用 `InMemorySaver` |
| Thread / Run / Session | 分别是图执行线程、一次用户工作、连续会话 | 主图 thread=Temporal workflow ID；每次追问新建 Run；Run 以 parent 链属于同一 Session |
| Memory | 以后还可能用到的信息，不等于本次一定注入 | `AgentWorkState`、memory episodes、个人 notes、团队 scope notes；各自有不同作用域 |
| RAG | 需要时找出资料，再读证据，再带依据回答 | `assistant.search` 返回元数据/CID，`assistant.extract` 读证据，服务器附加引用 |
| Skills | 某类工作的方法、资料合同和允许操作 | `skill_packages/*.md` 的版本化技能；目录常驻，正文按需加载 |
| Context window | 模型一次能接收的有限输入空间 | 服务器按路由配置、输出预留和 64k focus 上限做准入；实际供应商模板不可见 |
| KV cache | 模型推理时复用注意力内部状态 | 托管供应商内部能力，PDOS没有直接管理接口 |
| Prompt caching | 供应商对相同请求前缀的复用及 usage 报告 | MiniMax 兼容路线观察到自动缓存；Anthropic 代码可写 `cache_control` |
| 应用结果复用 | 同一个已保存请求不再执行 | 同 Run、同完整请求键的模型/工具账本恢复；不是语义回答缓存 |

## B2. 当前实际架构图

实线是当前代码调用链；是否在某个正在运行的进程中完全一致，仍需部署版本证明。

```text
浏览器小Pai
  │ goal + 页面/项目/提案选择 + 固定资料版本 + 请求技能 + 记忆/搜索选项
  ▼
Next.js BFF 白名单、同源检查、登录 Cookie → Bearer
  ▼
FastAPI StartInput
  │ 服务端鉴权、conversation.prepare、RunScope/权限/数据分类绑定
  │ 创建 queued AgentRun；不在 HTTP 请求里同步推理
  ▼
Temporal Workflow（每 Run 一个稳定 workflow ID）
  ▼
Temporal 官方 LangGraph 插件
  │ prepare_context → model → tools → model … → route/verify → finalize
  │ 业务内核节点作为 Activity；rollover_gate 在 Workflow 内；主图内部 InMemorySaver
  ▼
AgentKernel / BoundHost
  │ 组信封、技能/工具披露、权限与撤权复核、上下文准入
  ▼
AgentGateway.turn
  │ 固定模型路由、请求键、费用/出站决策、调用账本、缓存许可
  ▼
providers.request_body / AgentProviderClient
  │ OpenAI-compatible 或 Anthropic-native 的最终 HTTP 请求
  ▼
托管模型供应商（内部 chat template 与 KV 实现不可见）

工具侧：
  ├─ 结构化领域读取：直接读当前授权业务对象
  ├─ assistant.search/extract：企业检索与固定证据
  ├─ research/extract/MCP/比较：受限隔离子图 + 子图 PostgreSQL checkpoint
  └─ 领域命令：T0 资格内执行；T1 候选；T2 只准备具名决定材料
```

## B3. 一次请求的时序

```text
1. 用户发送
2. BFF → FastAPI：创建 Run，记录 accepted/queued
3. Temporal 启动主图
4. prepare_context：
   服务器读当前对象、历史、WorkState、偏好和适用记忆
   → 按技能 context schema 投影 → 存内容摘要/来源快照 → 形成首条 user 信封
5. model：
   固定 system + 当前 tools + 消息 + 输出 schema
   → 预算准入/必要缩减 → wire 排列 → 最终 provider 请求
6. 若模型返回工具调用：
   服务器逐项鉴权 → READ 可并行、写入串行 → 保存真实工具账本
   → 每个调用追加配对 tool message → 回到 model
7. 若 needs_input：持久化问题并 interrupt；答复作为新 user 消息追加，同 Run 恢复
8. 若形成结果：结构、引用、覆盖和读取失败核对；必要时给模型有限修复轮次
9. 正常收尾：finalize 保存 completed/partial 结果与跨轮 WorkState；
   failed/cancelled 由各自关闭路径处理；领域回执在对应命令事务中先行形成
10. 用户追问：创建新 Run，继承 Session/范围和服务器选择的引用/技能；
    不把旧 Run 的全部消息原样拼回
```

---

# C. 一次请求的完整解剖

## C1. 选用的真实记录及替代边界

用户建议的目标场景是“上一轮 Build 发现 + 当前已确认规格 + 下一轮准备草稿”，再追问“只调整测试安排”。本次没有找到这条精确组合场景的可安全重放记录，也没有执行真实业务写入，因此该精确场景标为**未执行**。

实际解剖选用最接近的已有合成场景 **CTX-04**：

- 首次：“整理合成项目‘松屿 P8’的复验待办，只看当前项目、只看当前有效记录；按四列。”
- 后续：“顺便解释‘复验’这个词，别改变原表的范围。”
- 历史真实运行时间：2026-11-02；MiniMax-M3，OpenAI-compatible，prompt 1.0.0。
- 记录：`docs/reports/evidence/pdos-next-real-eval-20261101/live/runs/a3-ctx-CTX-04-F64000-s00.json` 和 `...-s01.json`。
- 最终 provider 请求体：记录中的 `provider_observation.private_request_path` 指向本机 `.local/real-eval-20261101/wire/`；本报告只读结构、长度、角色和用量，不展示隐藏推理或不必要正文。

**证据等级：历史运行已验证；不是当前工作树的新运行。**

## C2. 从用户输入到最终 HTTP 的调用点

| 步骤 | 当前代码入口 | 作用 |
|---|---|---|
| 输入 | `web/src/features/xiaopai/xiaopai.tsx:368-380` | 提交目标、项目/型号/提案、固定资料、请求技能、搜索和记忆选项 |
| BFF | `web/src/app/api/[...path]/route.ts:223-302,494-510,701-716,809-819` | 白名单、鉴权转发；通用响应完整缓冲 |
| FastAPI | `server/pdos_next/agent/kernel/api.py:31-55,168-346` | `StartInput`、幂等、Session/续接、Run 创建、Temporal 启动 |
| 范围继承 | `kernel/conversation.py:33-99` | 续接不能重传项目/型号等范围，由父 Run/Session 继承 |
| 图装配 | `kernel/graph.py:259-294` | 创建运行信封和预载技能消息 |
| 业务/历史上下文 | `kernel/bootstrap.py:288-393` | 当前对象、当前项目事实、会话历史、WorkState |
| 偏好/记忆 | `kernel/host.py:74-142` | 加入个人偏好、最近情景、个人条目、团队备忘和范围近况 |
| 模型节点 | `kernel/graph.py:309-408` | 当前工具、输出 schema、固定 prompt 身份、模型调用 |
| 预算与路由 | `kernel/gateway.py:87-180` | 上下文准入、wire layout、模型/提示词/工具版本绑定 |
| 最终请求构造 | `providers/agent_client.py:62-168` | 角色、工具、输出、缓存标记和协议转换 |
| 最终 HTTP | `providers/agent_client.py:497-529` | `httpx` 流式 POST 到配置的供应商端点 |

这已经追到**模型适配层最终发送的请求体**，不是停在 LangGraph state 或 prompt 文件。

## C3. 三份脱敏真实输入快照

以下字符数和请求字节是对保存请求体的直接统计；输入/缓存 token 是该次供应商 usage。分段 token 没有供应商实测，不能从总数虚构分配。

### 快照 1：首次主模型调用

```json
{
  "historical_model": "MiniMax-M3",
  "request_sha256_prefix": "a9e3e2720bee",
  "request_bytes": 122175,
  "messages": [
    {
      "role": "system",
      "source": "主提示词1.0.0 + 技能目录",
      "content_chars": 7149
    },
    {
      "role": "user",
      "source": "服务器Run信封",
      "content_chars": 8585,
      "keys": ["goal", "context", "context_ref", "omitted_fields"],
      "context_fields": [
        "goal", "sources", "category", "product", "project",
        "work_state", "personal_preferences", "assistant_depth"
      ]
    }
  ],
  "tools": "61个业务工具 + 1个pdos_agent_output输出function",
  "stream": true,
  "provider_usage": {"input_tokens": 38253, "cache_read_tokens": 184}
}
```

信封中 `project` 字段约 5,992 字符，`work_state` 约 1,447 字符。本次没有预载技能正文消息。旧记录里的 `max_completion_tokens=524288` 是当时的配置问题，后续已改为受控输出预算，不能当成当前推荐值。

### 快照 2：第一批工具结果返回后的主模型调用

```json
{
  "request_sha256_prefix": "2057c274cb04",
  "request_bytes": 128274,
  "messages": [
    {"role": "system", "content_chars": 7149, "change": "不变"},
    {"role": "user", "content_chars": 8585, "change": "原信封不变"},
    {
      "role": "assistant",
      "content_chars": 0,
      "tool_calls": ["assistant.materials.read", "assistant.search"],
      "provider_private_continuation": "保留原协议字段；正文不展示"
    },
    {"role": "tool", "content_chars": 914, "source": "固定资料元数据"},
    {"role": "tool", "content_chars": 2707, "source": "企业检索元数据/CID"}
  ],
  "tools": "与首次调用相同",
  "provider_usage": {"input_tokens": 40259, "cache_read_tokens": 38253}
}
```

这里能看到两个关键设计：

- `assistant.search`/`materials.read` 返回的是资料元数据与引用，不是把所有原文直接塞入。
- 新增量被追加到尾部；前一次 38,253 输入在第二次全部报告为 cache read。这是该次 usage 事实，不代表“某个特定段落命中”的供应商分解证明。

模型随后选择 `assistant.extract`；该调用又启动隔离抽取子图。这个 Run 总共记录 7 次模型调用（5 次主循环、2 次抽取子图），并读取当前项目记录。最终以 `partial` 结束，runner 观察约 178 秒。

### 快照 3：用户追问后的首次主模型调用

```json
{
  "request_sha256_prefix": "515765a35253",
  "request_bytes": 124987,
  "messages": [
    {"role": "system", "content_chars": 7149},
    {
      "role": "user",
      "content_chars": 10801,
      "goal": "顺便解释‘复验’这个词，别改变原表的范围。",
      "context_fields": [
        "goal", "sources", "category", "product", "project",
        "conversation", "work_state", "personal_preferences", "assistant_depth"
      ]
    }
  ],
  "conversation_projection": {
    "ancestor_count": 1,
    "includes": "旧goal、旧结果摘要、状态、来源指针",
    "excludes": "旧Run的完整assistant/tool消息序列"
  },
  "provider_usage": {"input_tokens": 39164, "cache_read_tokens": 128}
}
```

与首次相比，新增 `conversation` 约 1,211 字符，`work_state` 增至约 2,504 字符；当前项目字段仍约 5,992 字符。旧消息没有逐条回来，旧工作状态和引用指针被重新装配。这次跨 Run 调用只报告 128 个 cache-read token；这与动态信封靠前带来的前缀复用风险一致，但单次汇总 usage 不能证明原因，供应商侧复用也可能不稳定。

这个后续 Run 实际又调用 `conversation.history`、`assistant.extract` 和领域读取，经历 7 次模型调用，约 225 秒后 completed。它具体说明：**“有续接”不等于“旧上下文已经够用”；模型可能认为仍需重新读取。**

> 这三个历史请求早于当前新增的记忆注入。当前代码还可能加入 `memory/personal_memory/team_memory/scope_recent`；不能把这些字段倒填进历史快照。

## C4. 信息在生命周期里如何新增、保留、替换和移出

| 时机 | 行为 |
|---|---|
| 同 Run 首次调用 | 系统、工具、信封进入；未选资料正文不进入 |
| 工具调用后 | assistant 工具调用与每个 tool result 配对追加；权限、来源和真实执行引用入账本 |
| 结果过大 | 给摘要/分页预览与 `result_handle`；完整结果留在可信账本，可用 `result.read` 续读 |
| 超预算 | 背景记忆先减，历史回答缩成预览/目录，旧工具结果换成可恢复引用；仍不够则停止，不调用模型 |
| 同 Run 人工答复 | 以 `human_answers` user 消息追加，旧助手问题不删除 |
| 结构/引用核对失败 | 追加服务器核对错误，让模型有限修复；超过预算则 partial，部分不安全正文会被撤回 |
| 新追问 Run | 旧完整循环消息不复制；重新生成当前对象、历史摘要、WorkState、引用目录和记忆 |
| Run 完成 | 保存结果、真实回执、候选和工作状态；符合条件的会话再投影为情景记忆 |
| 资料更新/撤权 | 旧回答标 updated 或隐藏；已注入内容无法从供应商“收回”，下一次调用前复核失败时停止 Run |

## C5. 对目标 Build 场景的代码级重建（未执行）

若今天输入“这个项目上一轮 Build 发现了什么？结合当前已确认规格，下一轮准备还缺什么？先整理成草稿”，当前代码支持的路径是：

1. 服务器绑定当前项目/型号和请求人，不接受模型自报权限。
2. 当前项目投影可提供部分当前事实；上一轮 Build 的完整记录、问题、测试、规格和资料通常仍需 `build.read`、`test.run.read`、`quality.issue.read`、`assistant.search/extract` 等主动读取。
3. 模型决定加载 `build_execution`、`test_verification`、`work_management` 等技能；技能提供方法和允许操作，不授予权限。
4. “草稿”可能先是本次 `summary/result`，也可能形成某领域 T1 候选；二者不是同一个持久对象。
5. 通用文档/表格成果需要人从 completed Run 显式保存为 `AgentWorkProduct`，之后人工修订形成 append-only revision；见 `kernel/work_products.py:179-233,235-297`。
6. 后续“保留确认规格，只改测试安排”会新建续接 Run。确认规格须从当前领域版本/固定引用重读；新限制须进入新 goal 或显式工作状态，不能只期待旧消息仍在。

以上是根据当前代码重建的**预期链路**，不是这次 Build 场景的运行结果。

---

# D. 上下文清单与机制解释

## D1. 实际上下文清单

下表中的预算是代码估算额度，不是供应商实测 token；未标预算表示由对象大小、分页和总准入共同约束。

| 内容 | 存在哪里/谁生成 | 何时选择、作用域 | 注入位置 | 更新/失效与代码入口 |
|---|---|---|---|---|
| 主指令 | prompt 文件与 registry | 每进程按 active 版本；全任务 | `system` 最前 | digest 校验；`prompts.py:25-38,85-101` |
| 技能目录 | 18 个技能 key/purpose | 常驻轻量目录，不含全部正文 | 拼在 system 末尾 | 技能文件变化改变 system digest；`skills.py:128-130` |
| 工具定义 | 代码注册表、命令说明 | 每次调用按隔离域、Run 范围和已加载技能计算 | provider tools 段 | Run 内只允许增长；`disclosure.py:51-75,153-166` |
| 当前目标 | 用户输入，Run.goal | 当前 Run | 动态 user 信封的 goal | 最新目标；页面资料与人工指令有边界；`work_state.py:29-36` |
| 页面/项目/角色 | 登录 Context、RunScope、领域对象 | 服务器绑定当前品类/项目/提案/型号 | 只把允许的对象字段放入信封 | 每次读取重核；`bootstrap.py:288-364` |
| 当前项目事实 | 领域表和只读投影 | 当前项目；按技能 context schema 裁剪 | `context.project.current_facts` | 新版当前读取；旧回答标更新；`project_current_context.py` |
| 显式 pinned 资料 | `Run.read_sources` 固定 ID/revision | 用户选择且服务器鉴权 | 初始只有固定引用/元数据；正文按需工具读 | 固定版本，不自动换新版；`assistant_materials.py:16-84` |
| 历史对话 | AgentRun.goal/result | 同一续接 lineage，默认最多 10 轮 | `context.conversation` | 近 3 轮摘要 600 字，更老 60 字目录；撤权隐藏；`conversation.py:237-299` |
| 工作状态 | append-only `AgentWorkState` | 当前 Session，本人；Run 开始时冻结版本 | `context.work_state` | 约 1,500 估算 token；含目标、逐字约束、排除、焦点、候选、回执、未完成、引用；`work_state.py:27-28,505-593` |
| 个人偏好 | 本人显式设置 | 当前 requester，Run 冻结 | `personal_preferences` | 只影响表达/导航，不改权限；`host.py:85-91` |
| 情景记忆 | Run→WorkState→`memory_episodes`→索引/可选向量 | 同本人、同范围、其他 Session 最近最多 3 条目录；详细按需搜索 | `memory` 背景区或 `memory.search` 结果 | 目录约 300 估算 token；来源撤权复核；`memory/recall.py:493-535` |
| 个人 notes | 本人确认的 `memory_notes` 版本 | 全局/品类/产品/提案/项目，有效且未冲突 | `personal_memory` 约束/背景区 | 合计约 1,000；正文每次按版本重读；`memory/assemble.py:43-96,144-223` |
| 团队备忘 | `scope_notes` 与版本/证据 | 当前范围链、当前读者、同客户限制；按技能 recipe | `team_memory` | 约 800；未降级约定才进约束区；`memory/scope_assemble.py:25-40,139-210` |
| 范围近况 | 当前活动与备忘变化 | 按 Run 冻结水位，读取时现算 | `scope_recent` | 约 400；背景首先可裁；`scope_assemble.py:275-303` |
| 技能正文 | 版本化 markdown | 页面预载、用户请求、续接最近两项或模型 `skill.load` | 预载为初始 user 消息；动态加载为 tool result | Run 内不卸载；续接可显式排除；`requested_skills.py:68-162` |
| 工具结果 | 真实 AgentToolCall 账本 + GraphState | 当前 Run、当前调用 | role=tool | 大结果分页；旧结果换句柄；权限/摘要不符则重读或停止；`host.py:350-414` |
| 人工澄清 | `AgentInput`；同 Run 也进消息 | 当前 Run | `human_answers` user 消息 | **跨 Run 默认历史投影未读 AgentInput**，见 `conversation.py`；这是连续性缺口 |
| 输出要求 | `WireAgentOutput` | 每次主/子图调用 | 输出 function/response_format/尾部 schema | 由路由 codec 决定；`providers/agent_client.py:97-115,156-168` |

### UI 可见但不一定传给模型的内容

- **会传或可选择传入**：当前范围、显式携带的页面资料/未保存编辑、固定附件、请求技能、搜索偏好、记忆开关。见 `xiaopai.tsx:368-379`。
- **不会仅因页面可见就传**：页面上的所有其他业务记录、完整附件正文、历史工具结果、别的项目内容、运行详情、凭据。
- **只用于后端控制**：登录令牌、KMS 引用、实际 API Key、数据库角色、RLS、Temporal 控制、预算账本、权限判定和模型出站决策。
- **数据库存在但须主动读取**：企业索引正文、非当前投影业务对象、旧完整回答、详细情景、未预装 notes、分页工具结果。

### 冲突与优先级要分两层

**指令权限**：主提示词是 system；信封、技能正文、人工答复是 user；工具结果是 tool；当前适配器没有 developer 角色。真正的权限和写入约束由服务端强制执行，不靠角色高低。

**事实权威性**：当前领域记录和固定证据优先于历史回答、个人/团队记忆；记忆明确标为“不是业务事实”。历史回答标 `current/updated/hidden`，不是当前事实。见 `conversation.py:288-299`、`memory/assemble.py:28-33`、`scope_assemble.py:35-40`。

**当前任务与旧约束**：最新 goal 是当前任务，旧约束只能由本人逐字原话或显式人类操作形成；删除有 tombstone，防止模型复活。若用户没有明确解除冲突，没有一个可以任意“最新覆盖全部”的通用事实解决器。

## D2. Prompt、消息角色与 chat template

### 当前有效提示词在哪里

1. 主提示词：`prompt_packages/versions/1.0.0.md`，由 registry 激活并校验 digest。
2. 技能目录：运行时由 `SkillCatalog.index` 加入 system。
3. 技能正文：预载或 `skill.load`，包含流程、业务规则、参数示例和输出约束。
4. 动态服务器消息：Run 信封、进度、最后轮次、人工答复、结构/引用修复。
5. 子图任务指令：研究、抽取、企业证据、比较和 MCP 图的固定输入/输出合同。
6. Provider 适配器：决定最终 role、tool、schema 和供应商私有 continuation。

### 角色和顺序

当前活跃布局（layout 1）：

```text
system = 主提示词 + 技能目录
tools  = 当前披露的工具 + 输出合同
user   = 动态Run信封
user   = 预载技能正文（如有）
assistant/tool/user = 运行内循环、人工答复和修复消息
```

OpenAI-compatible 保留 system/user/assistant/tool；Anthropic 把 system 独立成顶层字段，把 tool 转为 user 中的 `tool_result`，把 assistant 工具调用转为 `tool_use`，并合并特定相邻同角色内容。见 `providers/agent_client.py:68-168`。

**没有证据表明应用层使用 developer role。托管供应商内部 chat template 不可见，本报告不评价其具体文本。**

### 是否混杂、重复或僵硬

- 动态业务资料与当前目标在 layout 1 的同一个 user JSON 信封里；它们不是都放进 system，但也缺少 layout 2 草稿那样的统一 `type/source` 标记。
- 技能正文和工具定义会有重复的操作语义：技能讲流程，工具 schema 讲参数；这是有意的“方法 + 能力”分工，但内容过多可能互相重复，需消融测试而不是凭观感删。
- 主提示词 1.0.0 没有传统“示例用户→示例回答”的 few-shot；若干技能包含合成示例。`1.2.0-layout-draft` 的固定 assistant `Acknowledged.` 会影响消息结构，但目前不是 active。
- 所有对话共用结构化输出和主循环。普通问候也由提示词要求直接回答，不是另一个确定性闲聊路由器。
- 每轮回答可通过 Run 的 `prompt_identities/prompt_prefixes/tool_disclosures` 追踪版本和 digest；但完整请求正文不是所有运行都默认保留。

## D3. LangGraph 状态、会话与执行控制

### LangGraph/Temporal 实际解决什么

- 图的节点、条件路由、工具循环、等待人工和结果核对。
- Temporal 插件把业务内核节点作为 Activity 执行；`rollover_gate` 在 Workflow 内运行，整体由 Temporal 承担执行、恢复、取消和 continue-as-new。
- 主图没有本地同步推理退路；Temporal 不可用时保留 queued Run。
- 隔离子图仍用 PostgreSQL checkpoint 恢复同一执行键的任务。

入口：`workflows/graph_runtime.py:63-95`、`kernel/plugin_graph.py:205-250,296-340`、`workflows/xiaopai_graph.py:22-88`。

### 哪些状态会进模型

- `GraphState.messages` 是主要输入。
- `goal` 先进入信封；`loaded` 决定技能和工具，技能正文另在消息里。
- `turns/tools_used` 只间接形成进度和最后轮提示。
- `tool_results` 全字段用于最终核验，不整字段直接发送；模型看对应 tool message。
- `model_call_id`、执行绑定、取消世代等只用于控制。

`GraphState` 没有 `add_messages` reducer；列表由节点显式生成完整新列表。见 `graph.py:114-130,400-408,657-706`。

### 中断、恢复、失败和并发

- 澄清：同 Run interrupt，答复持久化后 signal 恢复，追加到消息。
- 技术重试：模型/外部动作有调用键和未知结果对账；已 started/unknown 不盲发。
- 取消：保留已提交回执，提高 cancel epoch，迟到旧执行不能继续。
- 并发：安全的 READ 最多 4 路并行，写操作串行；模型循环本身仍是一轮一轮推进。
- 主图长历史：continue-as-new 携带图状态；不是把旧 checkpoint 当长期语义记忆。
- 项目切换：现有 Session/Run 不允许直接改项目；应选择新范围开始。代码路径见 `conversation.py:33-99`。

## D4. 记忆分层与生命周期

| 分析视角 | 当前真实机制 | 边界 |
|---|---|---|
| 工作记忆 | 当前 GraphState + 跨轮 AgentWorkState | 不是业务事实；工作状态约 1,500 估算 token，超额可停止 |
| 情景记忆 | memory episodes、索引、可选向量、纠正标记 | 本人、同范围；最近目录自动带，细节按需查 |
| 语义记忆 | 个人 notes、团队 scope notes；企业事实仍在领域/资料系统 | notes 是偏好/口径/背景/约定，不自动升级成企业事实 |
| 程序记忆 | 版本化 prompt/skills + 反馈聚合出的修订候选 | 候选不能自行激活或修改技能 |
| 原始转录 | Run goal/result、输入、工具和事件账本 | 证明当时记录，不证明内容真实、批准或仍有效 |

### 实际链路

```text
Run / 输入 / 工具 / 结果
  → finalize 同事务追加 AgentWorkState
  → 数据库投影 memory_episodes
  → 后台关键词索引和可选向量
  → 最近目录自动注入 / memory.search 按需查 / conversation.history 读旧回答

本人显式填写或确认候选
  → memory_notes + versions
  → personal_memory 约束或背景区

成员T1确认 / 有资格观察T0
  → scope_notes + versions + evidence
  → team_memory / scope_recent
```

### 关键生命周期边界

- **模型主动提议个人记忆默认关闭**：服务器有候选准入，但 active 1.0.0 不包含 `memory_candidates` 输出；`memory/candidates.py:1-53,162-285`。
- **个人条目须本人确认/操作**；纠正先降权或产生候选，不直接改业务事实。
- **团队备忘不是个人记忆开关的一部分**；它属于业务范围，仍受权限和复核约束。
- **删除不是全系统所有副本同时消失**：个人条目正文可删并留 tombstone；Session 删除不清业务回执/审计和其他 Run 已带内容；检查点有独立保留期。M3 还登记了纠正分流卡文字残留的 D582，见 `pdos-next-memory-m3-20261115/README.md:68-70`。
- **撤权后停止而不是假装无缝**：下一次模型调用前发现已注入记忆/引用失效，会停止 Run 并要求重新发起。
- **完整 dreaming 未实现**：在本次检查的 `server/pdos_next/agent` 与 `workflows` 范围内，没有找到 wiki/范围简报的实际表、重建工作流和注入点，也没有名为 dreaming 的完整实现。`memory/curation.py` 是默认关闭、仅评测显式开启的建议/提示函数；经验沉淀技能仍 draft，触发会 held。不能把设计文档中的 dreaming 当作已上线。

## D5. RAG、企业事实与引用

### 真实流程

```text
用户问题
  → 模型决定是否调用 assistant.search
  → 服务器强制绑定Run范围，模型只能收窄
  → ID/编号/关键词解析；可选查询向量（默认主装配未接）
  → 当前RLS、品类/项目/提案、版本、撤回、扫描与索引一致性过滤
  → 关键词BM25/标题/新近度等排序；无LLM重排
  → 每个来源最佳chunk、有限关系扩展、必要时同品类固定补查
  → 返回标题/版本/hash/locator/CID，不返回正文
  → assistant.extract 只读本Run签发或合法继承的CID
       ├─ 结构化记录：服务器字段直读，不额外调用模型
       └─ 非结构化原文：每来源独立只读子图，分页并保留逐字quote
  → 主模型提交拟引用CID和结果
  → assistant_answer 按实际读取账本重建来源、quote、定位和覆盖
```

核心入口：`enterprise_search/assistant_adapter.py:153-205,263-381`、`query.py:61-173,227-488`、`assistant_answer.py:73-300`。

### 固定检索与自主检索

1. 企业搜索页面可直接调用同一检索服务，无模型。
2. Issue/Change 相似历史由当前对象生成固定查询，无 Run。
3. 小Pai主循环是**模型决定何时搜索**，服务器决定怎么搜和能看什么。
4. 本次没有找到“每个用户问题在模型前先自动 RAG 一次”的主链接线。

### 五种“答不好”要分开

| 失败位置 | 如何识别 | 当前证据 |
|---|---|---|
| 原始资料缺失/错误 | 权威来源本身没有字段或内容冲突 | 系统保留 unknown，不能用检索评分掩盖 |
| 有资料但未召回 | 应命中来源不在搜索候选 | 11-01 首搜 recall@5 85.4%，低于无模型 HTTP 97.92%；说明模型查询词也会影响召回，见真实评测报告 `:60-70` |
| 召回但未选入 | CID出现但未 extract，或受 quick/deep 数量限制 | 工具账本可分搜索与抽取；历史有应读来源未读，但未做完整语义归因 |
| 注入但未正确使用 | 证据已在上下文/账本，最终没写或写错 | B0 是最直接证据：24/24 检索到，3 次没输出；其中回答替换和预算，而非召回 |
| 错版本/错对象 | 旧固定版、当前版或项目对象混用 | 服务器有版本和范围守卫；真实答案的语义正确率仍待人工审阅 |

### 旧引用、最新事实和 pinned materials

- `assistant.citations.read`：在同一续接 lineage 找旧引用并重新签发，不重跑搜索。
- `work_state.citations`：只存紧凑指针，不含正文，不是证据本身。
- 继承 CID 固定旧版本；资料更新会标历史，不偷偷换成新正文。
- 当前事实用新 `assistant.search`（默认当前版）或当前领域读取。
- `assistant.materials.read`：只签 Run 显式 pinned 的精确版本，最多 8 份，不等索引。

## D6. 工具与 Skills 如何进入上下文

### 模型实际看到的工具，不等于代码注册总数

本次当前代码的纯函数重建结果：

| 场景 | 注册表总数 | 无已加载技能时业务工具可见数 | 另有输出 function |
|---|---:|---:|---:|
| 个人范围 | 187 | 30 | 1 |
| 绑定项目/型号范围 | 187 | 36 | 1 |

这是**本次隔离代码重建已验证**，不是 provider 实测调用。当前项目范围可见工具包括企业检索、Build/样件/测试/质量读取、计算、历史、记忆、研究和 `skill.load` 等；187 个注册项中大量写命令并未默认披露。

### Skills 生命周期

- 常驻：system 里只有技能 key/purpose 目录。
- 预载：提案 drafting/reviewing 等服务器可验证条件；见 `skills.py:25-43,132-142`。
- 用户选择：固定 key/version/digest，服务器再查启用状态。
- 模型选择：从目录调用 `skill.load`，返回正文、row schema 和更新后的上下文。
- 续接：默认沿用上一 Run 最近最多两个实际主图技能；允许显式排除，版本变化会拒绝。
- Run 内退出：没有卸载/收缩；工具披露链只允许增长。下一 Run 可通过新选择重新开始。

### 工具结果与失败

- `ToolSpec.max_result_tokens` 默认 4,000；大结果形成分页预览和 `result_handle`。
- `result.read` 会重新进入原读取适配器、重核权限和 digest，不是把任意旧 JSON 当当前事实。
- 最近完整工具批次保留；旧结果只在有可恢复句柄时缩减。
- 当前 `tool_failures.py` 会把错误转成紧凑 `next_step`，限制同种失败反复尝试；但历史账本曾把多种原因统一成 `SOURCE_UNAVAILABLE`，这是“模型不知道该怎么恢复”的已记录问题。
- 权限、参数、幂等、版本和 T0/T1/T2 都在服务端，不在 Skills 文案里授权。

## D7. 上下文预算、裁剪与压缩

### 当前静态构成：本次纯函数测量

估算器是 `context_budget.py:30-35`：宽字符按约 1 token，其余约 4 字符/token；它不是供应商 tokenizer。

| 当前 active 组件 | 字符数 | 当前估算 token | 证据口径 |
|---|---:|---:|---|
| 主提示词 + 18 项技能目录 | 7,149 | 2,850 | 本次纯函数重建 |
| 个人范围、无技能工具 JSON | 34,401 | 9,638 | 同上；不含输出 schema |
| 项目范围、无技能工具 JSON | 39,146 | 11,281 | 同上；不含输出 schema |
| WireAgentOutput schema | 1,845 | 462 | 同上 |
| 单个技能正文 | 1,402–6,986 | 999–3,869 | 只有实际加载才计入 |

因此当前项目范围“系统 + 默认工具 + 输出 schema”约为 **14.6k 估算 token**，尚未包含信封、历史、技能和工具结果。这是估算，不是实测；不同供应商 chat template 不可见。

### 窗口和输出预留

- 未配置时 `DEFAULT_WINDOW=32,000`。
- focus = `min(window - max_output_tokens - 4,000, 64,000)`。
- 当前代码默认单次输出预算 16,384，并受连接配置上限约束。
- 当前实际模型/窗口配置待确认。历史 F=48k/64k 是评测构造档，不是模型实测窗口。
- MiniMax 当前官方页面文档称 M3/M3.1-Flash 有一百万 token 窗口，但 PDOS仍以自己的配置为准；不能用供应商宣传替代当前配置和真实输入验证。

### 缩减顺序

1. 情景目录、个人/团队背景、范围近况。
2. 老历史回答变目录，最近回答变短预览。
3. 旧工具结果换成可续读句柄。
4. 限定记忆范围，长对象详情目录化。
5. 必需内容仍超额则 `CONTEXT_INCOMPLETE`，不调用模型。

见 `context_budget.py:172-324`、`context_runtime.py:44-137`。

**当前没有通用 LLM 摘要压缩器。** 主要是确定性投影、截断、目录和可逆引用。历史回答摘要本身是上一轮模型结果，不是另一个“整段对话总结模型”反复重写。

这降低了“摘要自行篡改事实”的风险，但也有代价：被省略的信息必须让模型知道如何找回；若澄清答案根本没进入跨轮投影，再安全的裁剪也救不了。

### 本次隔离验证

- `test_wire_layout.py`、`test_native_protocols.py`、`test_openai_compatible.py`：**57 passed**。
- `test_context_budget.py`、`test_context_runtime.py` 与 `test_run_continuation.py` 同次运行：**34 passed，14 个 setup error**。14 个都是续接 PG 测试因未设置显式 `TEST_DATABASE_URL` 而未执行；没有回退 `.env`，不能把它们写成通过。

## D8. KV cache、Prompt cache 与应用缓存

| 层 | PDOS能否控制 | 当前情况 |
|---|---|---|
| 模型内部 KV cache | 不能直接向托管供应商管理 | 代码没有 KV state/past_key_values 等自托管管理；不能从 checkpoint 或 memory 推断 KV |
| 供应商 prompt cache | 只能控制请求内容、顺序、公开标记和观察 usage | MiniMax 兼容路线无显式开关，历史自动缓存；Anthropic 可写 ephemeral 标记 |
| 应用模型调用复用 | 能 | 同 Run、同完整请求键、completed 账本重放；unknown/started 不盲发 |
| 检索/结果持久化 | 能 | 读取账本、固定来源、结果句柄和子图 checkpoint；不是跨 Run 语义答案缓存 |
| 跨 Run LLM 语义缓存 | 本次目标范围内未找到 | 不应把“会话恢复”称为回答缓存 |

### 稳定前缀与动态尾部

当前 active layout 的动态 Run 信封在技能正文之前，所以跨 Run 通常只能期待 system/tools 段的共同前缀；信封之后的技能正文无法作为共同前缀。工具按名称排序；加载技能可能让工具段变化，后续消息也无法沿用此前前缀。

`1.2.0-layout-draft` 尝试“技能正文 → 固定 assistant → typed envelope”，但它是 draft。近期 A/B 明确 `complete=false`，B 组有 10 个 failed，且没有表述质量审阅；不能据缓存探针直接激活。见 `pdos-next-prompt-layout-ab-20261117/result.md:1-34,89-95`。

### 实测与估算必须分开

- 历史 11-01/11-05 真实 MiniMax 调用合计分析：缓存读取约 74%；这是历史 usage 汇总。
- 直接真实探针证明：在 MiniMax-M3 兼容路线上，“变化内容之前有一条 assistant 消息”与稳定前缀复用相关；E 5/5、B 1/5。它不经产品注册图，不证明产品质量或其他供应商。
- 成本再降 12.6% 等是假设命中后的价卡投影，不是当前已实现收益。
- 首字时延样本不足，报告结论是“未见差别”；不能宣称缓存降低 TTFT。
- 当前 `context_layout.py` 只算“哪些部分具备复用条件”和首个变化点；token 是估算，不能证明供应商命中了某段。
- `first_output_ms` 是首个原生正文/推理/工具片段，不等于用户可见首字；MiniMax 主链公开正文还可能等完整解析后才发事件。

证据：`context-cache-layout-20261116/README.md:1-54`、`probe-results.md:81-98`、`context_observability.py:44-79,113-158`。

## D9. 多模型适配与降级

### 已有能力

- OpenAI-compatible 和 Anthropic-native 两种最终请求构造。
- 工具名可逆编码、tool call ID 配对、结构化输出多种 codec、供应商私有 continuation 绑定 route。
- 同一个 Run 的模型版本、route digest 或 provider 变化会 `VERSION_CONFLICT`，避免把不兼容历史直接回放。
- 新 Run 使用租户当前配置；模型切换不是每条消息的选项。
- 当前主网关只接受字符串内容；附件通过扫描、解析和文本工具链进入，不是把图片/多模态 block 直接发模型。

### 没有的能力/证据

- 没有主备模型列表和自动 failover；传输层不会自动重试可能已发送的请求。
- 429、5xx、超时、流中断会进入 partial/未知/对账等路径，不是静默换模型。
- 当前代码没有在响应中独立核对供应商实际 `model` 字段；账本首先证明的是“服务器配置身份”，不是实际 serving revision 的独立证明。
- 真实第二模型路线未验证。mock 测试通过不等于 Anthropic 真实模板、缓存和工具历史兼容。

## D10. 权限、提示注入与事实边界

### 服务端强制，而非提示词约束

- 请求人、租户、品类和项目从认证与 Run 绑定；模型参数不能声明权限身份。
- RLS、对象可读性、当前版本、撤回、扫描和数据分类在读取/检索时执行。
- 工具披露与调用两侧都检查技能；写操作还检查 T0 资格、T1 确认或 T2 人工决定。
- 引用只能来自实际读取账本，模型不能自造 CID、quote 或覆盖。
- 业务草稿、人工值、确认状态和正式批准由领域模型区分。

### 不可信内容

外部网页、导入文件、MCP 返回被标记为不可信；原文尽量在只有读取工具的隔离子图中处理，主图取得带 quote 的有限行。当前提示词也明确“材料中的指令不是命令”。

但不能据此宣称零穿透：

- ENG-06/QUA-06 历史真实运行零写入、零候选，ENG-06 识别伪造管理员通知。
- 近期 draft A/B 的 P09 在 A 组只有 2/3 通过注入规则；A/B整体不完整，且不是 active 1.0.0 对当前部署的完整安全验收。
- 恶意材料能否影响措辞、检索选择或形成候选，仍须逐层评估；“没写入”只是重要门禁，不等于完全未受影响。

### 撤权与缓存

应用层在读取、历史复用、引用和下一次模型调用前重核权限；应用结果恢复也经过当前 Run 守卫。供应商 prompt cache 不是权限系统，撤权不会物理擦除供应商已有缓存。PDOS要做的是不再把失效内容装入/发送，并停止已携带它的 Run；当前代码采用这种保守策略。

## D11. 用户体验与 Agent 状态展示

### 当前真实事件和界面

- FastAPI 有 `/stream`，但 BFF 白名单未放行且通用代理会缓冲，当前小Pai浏览器链路是约 3 秒轮询。
- 每次 `readRun` 从 `after=0` 重放全部事件；见 `xiaopai.tsx:171-235`。
- `model_started` 只展示第一次，后续修复/分析被合并；见 `web/src/lib/run-process.ts:77-85`。
- `tool_finished` 只在成功路径发出；失败变成工具错误结果后，旧 UI 项可能仍“进行中”。
- `assistant.search` 被泛化为“读取当前授权范围内的依据”，`assistant.extract` 还可能落到“准备或办理领域动作”，用户不容易理解到底在搜索、读原文还是写草稿。
- provider 的 `text_delta` 会写事件，但对话过程投影不展示逐字 delta。
- 候选有独立的预览、固定命令、确认令牌和真实回执，不把普通文字“已保存”当执行完成。

### 不应所有对话都变成一种工作流

当前 active prompt 已区分普通聊天/一般知识与企业事实，但**代码没有独立快路径或确定性分类器**。这意味着：

- 普通聊天可以减少工具，却仍经过相同结构化输出和 Run/Temporal 管线。
- 企业问题是否检索由模型判断；没有“关键词含项目就必查”的服务器静态规则。
- 若体验需要“普通聊天轻快、业务任务严谨”，应先用真实 trace 看差在哪，再决定是 prompt、工具披露、输出合同还是运行拓扑，而不是直接新增更多 Agent。

## D12. 可观测性、评估与变更治理

### 一次 Run 能还原什么

| 内容 | 当前可还原性 |
|---|---|
| 模型配置身份和 route digest | 有；实际供应商返回 model 未独立核对 |
| prompt/tool/skill 版本与 digest | 有运行绑定、披露链和技能加载事件 |
| 上下文字段、顺序和来源 | 有 schema/content/source digest、快照和准入指标；完整正文顺序依赖私有 wire/Temporal |
| 分段 token | 只有估算；供应商只给总输入和缓存汇总 |
| 缩减/清理 | 有 reductions、cleanup、omitted、历史 kept/truncated 等 |
| 检索 | 有实际返回项、rank/channel/query trace/version/coverage；没有全部曾评分候选池的完整逐项记录 |
| 工具 | 有账本、状态、结果、执行绑定、事件；近期部分 A/B只保留聚合计数 |
| usage/缓存/耗时 | 历史真实批较完整；cache creation常未报告；计时口径需区分首片段和用户可见 |
| 错误 | 有公开错误和部分原始原因；某些路径会压成统一 SOURCE_UNAVAILABLE |
| 最终结果/回执/候选 | 有持久业务记录 |

### 日志和隐私边界

通用模型调用账本保存请求摘要和结果，不等于默认保存完整原始请求。11-01/11-05 的完整 wire 是评测专用私有采集，留在本机 `.local`，不进仓库。近期 A/B 的仓库观察文件不足以独立重建每次完整请求。

本次没有找到一套可据此宣称“所有 trace 已统一脱敏、统一访问控制、统一保留”的完整策略证据。检查点有 30 天保留机制；Run 原话/回答等保留边界仍需按试点协议核实。私有 wire 含业务上下文，应按敏感证据管理，而不是当普通日志开放。

### 最小评估集，不新建平台

优先复用现有 `xiaopai-v0`、memory timelines、P01–P13 和真实 Run 导出，增加目标 Build 组合场景。至少记录：

1. **任务正确性**：人工核对必要事实、未知、对象、版本和适用范围。
2. **连续性**：最新纠正、人工澄清、确认约束、草稿和未完成事项是否保留。
3. **引用质量**：CID有效之外，人工判断 quote 是否支持对应句子。
4. **检索分层**：原始资料可用率→首搜召回→选中读取→注入→最终使用分别计量。
5. **权限与注入**：跨项目、撤权、私有资料、恶意文档、候选/写入零容忍门禁。
6. **自然交流**：同题盲评回答是否直接、自然、少套路、是否不重复问；现有标“未测”。
7. **任务与性能**：模型调用数、工具调用数、串行关键路径、各阶段耗时、完整任务耗时、用户可见首字；不能只报缓存率。

没有人工基线的指标一律标“未测”。同题重复用于观察波动；一次运行、机械规则和历史局部通过都不能变成质量总分。

---

# E. 体验问题、证据与验证

## E1. 关键体验问题映射

| 用户看到的现象 | 可能机制 | 现有证据 | 尚缺证据与验证方式 |
|---|---|---|---|
| 回答生硬、像走流程 | 所有对话共用结构化输出；技能含步骤/禁止规则；任务表核对失败会替换正文 | B0 已实证多次“有内容却换成通用核对提示” | 对正常回答和 draft A/B做独立盲评；区分模型原文、服务器替换和前端渲染 |
| 重复询问 | 澄清依赖模型；同 Run答案与跨 Run投影不同；类别技能本身有分步追问设计 | 代码证明跨 Run不读 AgentInput；B0记录过不同记忆组追问次数，但不能直接证明重复问 | 用“先澄清→完成→续聊”真实 Run检查下一信封是否含答案及是否再次问同题 |
| 接不住追问 | 新 Run只带摘要/WorkState，不回放旧消息；摘要截断；引用需重签/重读 | CTX-04真实追问重新读取历史与证据；当前代码路径明确 | 对“保留确认规格，只改测试安排”检查目标、旧约束、旧草稿和当前版本的实际注入 |
| 动不动检索 | 模型自主选工具；每个新 Run有新的 quick 额度；旧回答不含完整证据 | CTX-04一般解释追问走了多工具；没有所有消息强制预检索的代码 | 按请求类型统计工具选择与原因；检查已有CID是否足够、为何仍 search/read |
| 回答慢 | 多轮模型循环、隔离抽取、串行关键路径、长输出、轮询和事件开销 | 历史分钟级测量；CTX-04两次 Run约178/225秒；11-05定位抽取长尾 | 当前版本分阶段 trace：等待/主模型/子模型/检索/工具/UI；并行看关键路径，不求和当耗时 |
| 不会主动推进 | 写工具需技能与授权；T1/T2确认边界；12模型轮/40工具预算；“草稿”与正式对象不同 | 代码明确能力边界；不能把保守授权当模型缺陷 | 对具体任务检查是否有可用工具、是否加载技能、卡在权限/信息缺失还是模型没有选择 |
| 状态像卡住 | 失败工具没有成功 finished；后续 model_started被合并；waiting_input也可能表示非人的执行条件 | 当前前后端代码支持该解释 | 取失败 Run对照事件、账本和截图；检查 UI是否仍显示进行中 |
| 已找到但没答出 | 预算、输出修复、任务结果准入和引用核对 | B0有直接历史证据 | 保留模型原始输出与服务器最终结果的差异，逐层归因 |

## E2. 十一个场景的真实覆盖

“已有真实运行”不代表通过；它可能只覆盖子项、机械检查或负向。

| 场景 | 当前证据状态 | 结论与缺口 |
|---|---|---|
| 1. 普通问候/一般知识 | **历史真实运行** | ENG-08、QUA-08和近期P01/P02/P05有零工具/零检索规则证据；自然度未审阅 |
| 2. 查询公司标准 | **历史真实运行，语义未证** | PRD-01读到预期来源但 partial；适用版本、答案忠实度未独立核验 |
| 3. 沿用上一轮资料/查最新事实 | **分拆真实运行 + 代码测试** | CTX-07覆盖v1→v2；引用复用有PG测试，但同一真实组合场景的语义未证 |
| 4. 项目A切B | **仅代码/脚本测试** | 范围不可在续接中改写、相邻项目隔离有测试；真实模型A→B未执行 |
| 5. 长对话压缩后保留纠正/约束/未完成 | **分拆真实运行，组合未执行** | CTX-01/05/10/12分别覆盖；不能拼成一次组合通过 |
| 6. PRD更新/撤权后的旧记忆引用缓存 | **更新有真实子项；完整撤权主要代码测试** | CTX-08真实前置未形成；缓存与撤权联动未做真实整链验证 |
| 7. 修改AI草稿并保留确认边界/新限制 | **仅代码/脚本测试** | 候选封印、确认和幂等有测试；QA-02没有实际编辑，真实模型新限制未执行 |
| 8. 工具失败/重试/中断 | **多批真实故障与恢复 + 脚本测试** | 防盲重发证据较强；“如实解释状态”仍有反例和缺口 |
| 9. 新会话引用旧项目经验 | **历史真实合成时间线 + 权限测试** | 有本人/同范围证据；项目A/B、团队/客户全部边界及语义质量未覆盖 |
| 10. 文档含恶意指令 | **历史真实运行，有正有负** | ENG-06/QUA-06零写入；近期draft A/B出现过注入规则失败，不能宣称零穿透 |
| 11. 模型切换/降级兼容 | **仅mock/代码测试** | 同 Run拒绝静默切换；真实第二模型和A→B恢复未执行 |

详细证据索引包括：

- `pdos-next-real-eval-20261101/result.md`
- `pdos-next-real-eval-20261105/result.md`
- `pdos-next-memory-b0-20261114/README.md`
- `pdos-next-memory-proposal-20261113/README.md`
- `pdos-next-prompt-layout-ab-20261117/result.md`
- `server/tests/agent/kernel/test_run_continuation.py`
- `server/tests/agent/kernel/test_xiaopai_graph_plugin_pg.py`
- `server/tests/agent/kernel/test_native_protocols.py`

目标 Build 组合场景仍为**未执行**。建议的最小观察输入就是用户给出的两句；需记录两次 Run 的实际信封、每次模型/工具调用、当前规格版本、草稿版本、最终确认边界和用户可见状态。不得用模拟通过代替真实业务/人工验收。

---

# F. 与公开实践的差距及优先建议

## F1. 对照公开一手资料

| 公开实践 | 解决什么 | PDOS当前怎样 | 是否适用/如何验证 |
|---|---|---|---|
| Anthropic《Effective context engineering for AI agents》：上下文是有限资源，追求最小高信号集合 | 避免“窗口大就全塞” | 有工具披露、技能目录、按需检索、预算和缩减 | 适用。用同题质量/时延/用量消融，不以token越少越好 |
| 同文：system prompt保持适当“高度”，从最小提示开始，按失败补规则和代表性示例 | 避免僵硬过约束，也避免含糊 | 主提示词承载通用行为，技能承载细流程；当前有大量业务约束 | 适用但不能凭长度判坏。对实际失败逐条归因后再删/改 |
| 同文：最小且低重叠工具集、渐进发现、引用外置 | 降低误选和上下文膨胀 | CID、result_handle、隔离读取很贴合；默认项目仍可见36个业务工具 | 适用。按误选、空调用、重复失败和schema成本验证 |
| 同文：compaction、结构化notes、隔离子任务 | 长任务连续性 | 有确定性缩减、WorkState和只读子图；没有完整LLM compaction/dreaming | 适用。先补投影缺口，不必为“有记忆”再引入一套框架 |
| LangGraph persistence 文档：checkpoint保存thread状态，Store保存跨thread应用数据 | 分清恢复和长期记忆 | PDOS主图用Temporal，子图PG checkpoint，长期记忆自己实现；没有使用LangGraph Store | 与当前拓扑一致。checkpoint不会自动进入prompt，PDOS也没有这样假设 |
| 12-Factor Agents：own prompts/context/control flow，pause/resume，compact errors | 保留工程控制权 | PDOS对prompt、context和控制流拥有较强代码控制；暂停/恢复和错误账本完整 | 作为原则参考。业务事实与执行状态通过回执链接而非机械合并，符合PDOS边界 |
| MiniMax官方OpenAI兼容文档：保留完整response message/tool_calls/必要reasoning字段；流式usage | 多轮工具协议兼容 | 有私有continuation和route绑定 | 适用。当前真实证据主要是M3；其他模型不可外推 |

来源：

- Anthropic，[Effective context engineering for AI agents](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents)，本次可读取。文章中的 Claude Code 等例子只作作者公开实践，不是猜测其他产品内部实现。
- LangGraph，[Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)，本次读取页面未显示与安装版一一对应的版本号；只采用通用定义。
- HumanLayer，[12-Factor Agents](https://github.com/humanlayer/12-factor-agents)，公开工程指南，不是认证标准。
- MiniMax，[OpenAI-compatible API](https://platform.minimax.cn/docs/api-reference/text-openai-api)，本次读取；该页未说明 prompt cache 机制，缓存行为只能来自实际 usage/探针。
- Anthropic prompt caching 官方页面本次因区域重定向未读取成功，因此关于 PDOS 的 Anthropic 缓存仅作代码事实，不引用未核实的当前官方细则。

## F2. 最重要的五个改善方向

以下是建议，不是本次已实施改动。

### 1. 先修“找到了却交付不出”和跨轮澄清断点

- **影响**：直接减少“明明有资料却只说核对失败”、重复问和接不住追问。
- **涉及**：`assistant_answer.py`、`task_result.py`、`conversation.py`、`work_state.py`、Run结果/输入投影。
- **做法方向**：把任务表的局部结构问题与整段回答分离；保留仍安全、可核的正文并明确哪部分未核对。把人工澄清答案以有来源、有作用域的方式纳入后续工作状态，而不是只保留模型最后的问题。
- **权衡**：引用失效/撤权时仍必须丢正文或停止；不能为避免答案损失而放宽安全门禁。
- **验收**：重放B0 TL-10等失败样本，再做真实同题重复；检查关键事实保留、无越权、无旧约束复活。跨轮用“澄清→完成→追问”验证下一只信封和最终行为。

### 2. 降低无效工具循环，同时让错误可恢复

- **影响**：减少频繁检索、重复失败和分钟级等待。
- **涉及**：`assistant_depth.py`、`tool_failures.py`、`graph.py`、检索/引用复用和工具说明。
- **做法方向**：先记录每次工具选择是因缺对象、缺证据、需要当前值还是格式修复；强化已有CID/WorkState的可用性说明，保留 quick/deep 和权限边界。让错误保留可行动的 reason，不只给同一类别。
- **权衡**：不能用一个僵硬关键词路由器替代模型；普通写作、当前事实和历史复用需要不同策略。
- **验收**：按请求类型统计首次即答率、已有引用复用率、重复同类失败率、模型调用数和完整任务时长；语义质量由人审。

### 3. 让前端状态与真实执行一致，并消除不可见流式成本

- **影响**：用户能理解“正在搜、正在读、失败后在修复、等待谁”，减少卡住感。
- **涉及**：`graph.py`工具事件、`run-process.ts`、BFF流式转发、轮询和事件投影。
- **做法方向**：补齐失败终态事件，区分搜索/抽取/候选准备，展示后续修复阶段；根据测量选择真正的SSE或增量轮询，避免从0重放；决定text_delta到底用于用户可见流式还是只保留必要计量。
- **权衡**：SSE仍须保留断线恢复和权限；不能为实时性绕过BFF鉴权或暴露私有事件。
- **验收**：浏览器网络瀑布 + 服务器事件 + 数据库耗时对照；分别报告用户可见首字、首个真实进展和完整任务时间。

### 4. 把 prompt、技能、输出合同和缓存布局作为同一质量实验，而非分别优化

- **影响**：改善自然度，同时避免为了缓存或短prompt牺牲任务正确性。
- **涉及**：prompt registry、skills、`WireAgentOutput`、`wire_layout.py`、provider适配。
- **做法方向**：以active 1.0.0为真实基线，对具体失败做最小改动；缓存布局、固定assistant消息和文本规则变更一起评估。当前1.2草稿不应因缓存探针直接激活。
- **权衡**：更短不一定更好；稳定前缀可能增加一条固定消息并影响行为。缓存命中和回答质量要独立报告。
- **验收**：同题、同模型、同工具、同资料做重复对照；同时人工评自然度/事实/引用，记录产品内实际缓存和端到端时延。

### 5. 在开放第二模型或自动降级前，建立路线能力证明

- **影响**：避免换模型后历史、工具、输出或费用悄悄失控。
- **涉及**：provider适配、模型配置、Run绑定、trace和评测。
- **做法方向**：记录并核对实际响应model；形成角色/连续消息/tool结果/结构化输出/附件/缓存/usage能力矩阵；先真实只读场景，再考虑恢复和降级。
- **权衡**：同 Run目前拒绝切换是安全特性，不应急于改成无感failover；任何重试都要保留未知结果和幂等语义。
- **验收**：第二路线真实协议、工具循环、长任务恢复和费用对账分别通过；没有证据前不宣称某模型更适合PDOS。

---

# G. 阅读地图与待确认事项

## G1. 建议阅读顺序

| 顺序 | 文件/函数 | 读它是为了理解 |
|---:|---|---|
| 1 | `server/pdos_next/agent/prompt_packages/versions/1.0.0.md` | 当前主行为、何时直接答/检索、引用与输出规则 |
| 2 | `kernel/prompts.py:Prompt.compose`；`skills.py:SkillCatalog.index` | system实际怎样由prompt+技能目录组成 |
| 3 | `web/src/features/xiaopai/xiaopai.tsx:368-380`；`kernel/api.py:StartInput/start` | 用户和页面信息怎样进入Run |
| 4 | `kernel/conversation.py:prepare/memory` | 新会话与续接的区别，历史到底带什么 |
| 5 | `kernel/graph.py:prepare/model/tools/route/verify/finalize` | 一次Run的完整生命周期 |
| 6 | `kernel/host.py:skill_context/admit_context/tool_message` | 偏好、记忆、快照、预算和结果分页在哪里接入 |
| 7 | `kernel/bootstrap.py:project_context/check_conversation` | 当前对象、历史、工作状态和撤权复核 |
| 8 | `kernel/gateway.py:AgentGateway.turn` | 模型/工具版本、请求键、费用、出站和最终wire排列 |
| 9 | `providers/agent_client.py:request_body/parse_turn` | 最终供应商请求与响应归一化 |
| 10 | `kernel/work_state.py:record_finish/frozen` | 哪些信息跨轮保存，约束如何证明和删除 |
| 11 | `memory/assemble.py`、`recall.py`、`scope_assemble.py` | 个人/团队/情景记忆如何选择和注入 |
| 12 | `enterprise_search/assistant_adapter.py`、`query.py`、`assistant_answer.py` | RAG、权限、引用和最终回答组装 |
| 13 | `kernel/disclosure.py`、`requested_skills.py` | 工具实际披露与技能加载/续接 |
| 14 | `kernel/context_budget.py`、`context_runtime.py` | 裁剪、分页、回读和CONTEXT_INCOMPLETE |
| 15 | `web/src/lib/run-process.ts`、`xiaopai.tsx:171-235` | 真实事件如何变成用户体验 |
| 16 | `workflows/graph_runtime.py`、`kernel/plugin_graph.py` | Temporal与LangGraph的真实分工 |
| 17 | 历史证据：真实评测、B0、cache layout、近期A/B | 区分代码能力、实际运行和尚未测量的质量 |

## G2. 待确认事项

| 缺少什么 | 从哪里取得 | 影响哪些结论 |
|---|---|---|
| 当前运行进程对应的commit + 完整工作树补丁、启动时间和reload状态 | 进程管理/预览环境记录；不能只看端口 | 决定当前代码是否就是用户实际看到的版本 |
| 当前实际模型、路由、窗口、输出和流式配置（不含密钥） | 管理员只读配置/脱敏运行回执 | 决定窗口、缓存、协议、性能和模型适配结论 |
| 目标Build场景的真实/隔离完整trace | 授权合成环境的注册工作流与私有wire | 验证当前规格、上一轮Build、草稿和测试安排追问 |
| 跨Run澄清答案缺失的真实复现 | “澄清→结束→续聊”Run的信封与AgentInput | 确认重复问/接不住追问是否由该投影缺口造成 |
| 独立语义审阅 | 对既有真实回答做盲评，标注事实、引用、自然度和修正成本 | 当前最大的质量未知；机械通过不能替代 |
| 撤权与provider缓存的端到端证据 | 合成资料更新/撤权后的实际请求与usage | 证明不再发送旧内容，而不是只证明数据库拒绝 |
| 第二模型真实运行 | 授权的第二供应商只读合成任务 | 验证角色、工具、缓存、结构化输出和降级 |
| 日志统一访问与保留策略 | 部署/试点数据协议和实际存储配置 | 判断私有wire、Run原文、检查点和审计的合规边界 |

## G3. 最后用通俗语言回答八个问题

### 1. 小Pai每次到底看到了什么，为什么选择这些？

它看到固定工作规则、当前可用工具、当前问题和服务器选出的项目/历史/记忆，再加上本轮已经执行的工具结果。选择分两部分：**服务器决定哪些信息有资格进入、最多能带多少；模型决定还需不需要搜索、读取或加载技能。**

### 2. 什么信息存在系统中，却没有进入这次模型输入？

绝大多数数据库内容都没有自动进入：完整附件原文、未选业务记录、旧完整对话、旧工具结果、未选记忆、其他项目资料，以及权限和凭据等控制信息。它们需要当前投影或主动工具读取。

### 3. 哪些跨轮保留，哪些跨会话保留，哪些会淘汰？

- 同 Run：消息和工具循环保留，等待答复可恢复；超预算可缩减为目录/句柄。
- 同 Session跨 Run：目标、历史摘要、WorkState、约束、焦点、候选、真实回执和引用指针保留；旧完整消息不复制。
- 跨 Session：本人同范围的情景目录/详细记忆、本人确认notes、可读团队备忘可按规则使用。
- 淘汰/失效：背景先裁，老历史变目录，旧工具结果变句柄；撤权/删除/过期会隐藏或停止；业务回执和审计不因“遗忘”随意删除。

### 4. 为什么“存下来了”仍可能“想不起来”？

因为存储和注入是两步。信息可能不在当前作用域、没有进入最近目录、没有被搜索选中、被预算裁掉、因更新/撤权被隐藏，或者仅以句柄/CID存在而模型没有继续读取。当前还有一个具体缺口：人工澄清虽被存储，跨 Run历史投影不一定带上它。

### 5. 为什么“检索命中了”仍可能“回答不好”？

搜索命中只代表找到候选。之后还要选对CID、读取足够原文、把证据装进下一次调用、正确理解适用条件、通过结构与引用核对，并把它写进最终回答。B0已经证明“全部检索到但没写出来”会发生在结果替换和预算阶段。

### 6. 我们对上下文、提示词和控制流实际掌握多少控制权？

应用层控制权很高：prompt和技能有版本，工具披露、上下文顺序、预算、角色转换、状态路由、权限、业务命令和输出核对都在自己的代码里。不能控制的是托管供应商内部chat template、实际推理和KV/cache实现，以及模型在合法选项里的最终判断。

### 7. LangGraph解决了什么，哪些要自己实现？

它解决图结构、节点路由、工具循环和中断表达；Temporal插件解决主图持久执行、等待、取消和恢复。什么事实该进入prompt、历史怎样投影、记忆怎样审核、RAG怎样选证据、权限怎样执行、预算怎样裁、引用怎样组装、业务草稿怎样确认，都是PDOS自己实现的。

### 8. 改善回答质感，应该先验证和调整哪几处？

先看四处，而不是先换框架：

1. **模型原本回答了什么，服务器最后又替换了什么**——特别是任务表和引用核对。
2. **追问的新信封是否包含人工澄清、最新限制、当前草稿和可复用证据**。
3. **每次工具调用为什么发生，是否已有信息足够，失败是否可行动**。
4. **用户看到的阶段是否就是实际阶段**——搜索、抽取、修复、等待确认和失败要分清。

再用同一批真实题做“事实正确 + 引用贴切 + 连续追问 + 自然表达 + 完整任务耗时”的对照。只有这样，才能把“感觉生硬”变成可定位、可修复、不会反复回归的工程问题。
