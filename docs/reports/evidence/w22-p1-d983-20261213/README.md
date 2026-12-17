# D983 小Pai 中途停下：最近停下的原因与修复 · 2026-12-13

接 D735、D741。先查最近真实运行为什么停下，再只改查实的原因。没有调用真实模型，没有写任何库。

## 1. 查了哪些记录

- **范围**：D735、D741 修复生效（11-29）之后、用真实模型 MiniMax-M3 跑的运行。按 `agent_tool_calls.execution_binding.model_version` 筛真实模型调用，测试库里大量用合成模型的运行不计。
  - 个人预览库（`pdos-next-test-20261002-aeefa3f6`，迁移到 `s0_0982`）：11-29 至 12-06 共 22 次有模型调用的运行，加上 1 次在第一次模型调用前就停下的（`fe7f9106`），未正常完成的共 11 次。这个库容器 12-10 随 Docker 重启退出，之后没再拉起；本次临时 `docker start` 后只读查询（`default_transaction_read_only=on`），查完已 `docker stop`，状态和查之前一样，没有改 `runtime.json`。
  - 11-29 走查测试库（`walkthrough-20261129`，`98c51f4f`）：12-06 的 16 场景业务模拟（[xiaopai-tool-health-20261206](../xiaopai-tool-health-20261206/README.md)）共 29 次真实运行，其中未正常完成的 10 次。
  - 12-06 之后没有真实模型运行：`d859`、`d383` 只有合成模型和测试夹具；12-12 走查库没有小Pai 运行。
- **Temporal 历史**：预览命名空间只保留 3 天。离线复制 `.local/agent-runtime/temporal.sqlite` 解码后，每个工作流只剩启动事件，11-29 的失败细节已经没有了。所以 11-29 的两次失败从预览 Worker 日志的调用栈（`.local/personal-preview/worker.log`）读原因；12-06 的从模型调用账本存下的原始回复离线重放核对。
- 工具：`tools/xiaopai_trace.py`、运行事件（`agent_run_events`）、模型调用账本（`agent_tool_calls`），以及只读脚本（在会话临时目录，不入库）。12-06 的工具失败分布已由 tool-health 报告查过，这里不重复查。

## 2. 原因表（11-29 之后，真实运行中未正常完成的 21 次）

| 类别 | 次数 | 例子 | 原因 | 处理 |
|---|---|---|---|---|
| **最终回答结构不合格，修复提示指错字段** | 3 | `4e4b18bc`、`a5dc9ffc`、`25a4348a`（12-06） | 最终回答工具 `pdos_agent_output` 的参数不符合回答结构（表格单元格写成 `{"text": {"$text": …}}`，或把单元格的字段当列名；记忆候选的 `trigger` 写成对象）。`parse_turn` 发现后只留下摘要 `{"summary"}`，`verify` 再用 `AgentOutput` 核对，提示给模型的却是“`status` 缺失”。模型三次修复都在挪 `status`（`4e4b18bc` 第二次在 `assistant` 里加了 `status`，第三次又在 `result` 里加），用完次数后以部分完成结束，回答标“未经系统核对”。 | **本次已修**，见 §3 |
| 工具参数或领域校验被拒，模型没改对 | 5 | `439d74f1`（计算器权重 0.25）、`5c475ccb`、`d8e8c5de`（提案调用被拒）、`9c8a95a8`（11-29 `workspace.inspect` 参数）、`39cd1af7`（引用未发放） | 都是模型给的参数不对、服务器按规则拒绝。 | 12-06 的 D838–D846、D860、D861 和 11-30 的门面参数契约已修；`d8e8c5de` 的自造 `human` 引用是已知余项 |
| 有回答，但覆盖附注把状态标成“部分完成” | 8 | `60f50d9b`、`9f2756c9`、`9b379032`、`c6ef5e5e`、`b7917442`（11-29、11-30）；`10e8713b`、`91e04724`（12-06 公开调研）；`8c771af7` | 回答完整，只是附注“项目当前记录有未读取部分”“企业资料覆盖尚未核对”“研究仍有未读取来源”。`8c771af7` 另有一次检索因本轮查找预算用完被拒（`RATE_LIMITED`）。 | 11-30 P233 与检索覆盖分类已修前两类；调研覆盖属规则本身。不算中途停下 |
| 运行期间项目被别人改了 | 1 | `675e2e1c`（11-29，`SOURCE_STALE`） | 第 4 次模型调用前复核项目依据：16:27:54 有人对同一项目执行了 `work.plan.apply` 并新建约 15 个任务（`action_receipts`），而这次运行正在起草首版计划。按设计停下。 | 不改（是真实的并发变化） |
| Worker 程序错误 | 1 | `84f52c39`（11-29，`INTERNAL_ERROR`） | `dingtalk_reads._run` 调 `commands.transaction(scope, read_snapshot=True)` 时抛 `TypeError`（Worker 日志里有调用栈），整次运行关闭。 | 已由 D794 修（HEAD 改为 `tenant_session(..., read_snapshot=True)`） |
| 第一次模型调用前服务器核对未过 | 1 | `fe7f9106`（11-29，`SOURCE_UNAVAILABLE`） | 第一次模型调用之前就停了，没有模型调用记录，紧接着预览 Worker 被重启（SIGTERM）。原因原文在 Temporal 历史里，已过期；日志只有通用文案。 | 无法再查，记为未分类 |
| 用户或测试框架取消 | 1 | `2f80040d`（12-06） | 品类候选出现、运行转为等待确认后被业务模拟框架取消。 | 不是故障 |
| 等用户回答 | 1 | `05564baf`（11-30） | 模型问“首发面向哪个市场”，至今没人回答。 | 不是故障 |

模型或服务商层面：11-29 以后真实运行中没有一次因服务商出错停下。共 3 次 `model_resent`（都是隔离抽取子任务里的 `ConnectError`，`PROVIDER_RESULT_UNKNOWN`，如 `4e4b18bc` 第 5 次调用），D735 的重发机制都接住了，子任务照常完成。没有出现工具参数结尾被截断（D718、11-23 MiniMax 换后端那一类）：12-06 存下的 9 个最终回答参数全部是合法 JSON。

## 3. 修复（D983）

- `providers/agent_client.py`：原生最终回答（`pdos_agent_output`、`ask_clarifying_questions`）不符合参数结构时，除了 P122 保留的摘要，再记下结构在哪里坏了（`__pdos_report_issues__`）：字段路径、规则名，以及期望类型、缺失字段、多出的字段名与可用字段名。每条顶层错误用 `jsonschema` 的 `best_match` 下钻到最具体的一处，可选对象报的就是它里面坏掉的字段，而不是“不是 null”。不复制模型写的任何值。最多 8 条，相同的合并。
- `agent/kernel/nodes_turn.py`：`verify` 的结构修复提示优先用这些问题；没有时（旧账本、非原生路径）照旧用 `AgentOutput` 的报错。
- `agent/kernel/types.py`：新增保留键 `REPORT_ISSUES`。
- 不改冻结前缀：系统提示、工具定义和技能都没动。修复提示本来就追加在上下文末尾，只是内容从错的字段换成对的字段。错误路径不多调模型，修复次数上限不变（`validation_retries = 2`）。执行路径仍只有 Temporal + LangGraph 插件。
- 账本兼容：`structured` 按原样存取（`governance/gateway.py`），旧行没有这个键，回放照旧。

用 12-06 存下的 9 个最终回答离线重放，现在模型会收到这样的提示（以前三次都是 `status` 缺失）：

```
4e4b18bc  result.assistant.task_result.rows.0.cells.status  additionalProperties  unexpected ["$text"]  allowed [citation_id, field_path, quote, status, text]
a5dc9ffc  result.assistant.task_result.rows.0.cells.status  type  expected object
25a4348a  result.context_proposals.memory_candidates.0.trigger  anyOf  expected [string, array]
```

## 4. 测试

- `tests/agent/kernel/test_native_reply_channels.py`：新增 5 例。12-06 的两种单元格写法，分别在 MiniMax 与 Anthropic 原生协议下，确认问题指向正确字段、且不含模型写的值；另有整图用例，确认修复提示写的是坏掉的单元格路径，而不是 `"path": "status"`。原有 2 例的断言按新行为改写（无效回答现在多带问题列表）。
- 先红后绿：把三处源码改动反向应用后，本文件 10 例失败（新增 5 例和改写的 5 例），恢复后 22 例全部通过。
- 受影响回归（无库）：`tests/agent/kernel`、`tests/agent/providers` 全部非 `_pg` 文件，加上用到 `parse_turn`、`agent_client`、`nodes_turn` 的其他 9 个文件，共 3,255 过、10 跳过、0 失败。另有 303 项报 `KeyError: 'TEST_DATABASE_URL'`，是没配测试库的预期结果。本次没有跑带库测试：改动不碰数据库，`structured` 在账本里按原样存取。
- 完整检查门 `tools/check_gate.py --keep-going`（无 `--pg`）全过：ruff 0 新增，contracts 3，no-db 11,993，web-types 2，web-eslint 1，web-mjs 2,191，web-ts 932，新增失败 0。worktree 里没有 `web/node_modules`，第一次跑时 4 个前端阶段起不来；确认 `package.json` 和 `pnpm-lock.yaml` 与主检出逐字节相同后，临时链接主检出的 `node_modules` 重跑，跑完已删除链接。

## 5. 需要用户的事

- 修复没有用真实模型验证过。要验证，可重跑 12-06 的 BIZ-08、BIZ-09 两个场景（周报和任务候选，正是表格单元格出错的两个），按 12-06 的花费估约 US$0.05–0.10。需要用户授权。
- 预览 Worker 要重启才会用上这次改动。预览库容器 12-10 已退出，迁移停在 `s0_0982`，比代码落后很多，要不要整体恢复预览由用户定。
- 模型为什么把单元格写成 `$text` 或拿字段当列名，可能还要在技能或提示词里讲清楚。那会让 T0 资格失效，放到下一次提示词版本一起看，本次不改。
- Temporal 预览命名空间只保留 3 天，所以 11-29 的失败细节已经过期。D834 之后工具失败已写进运行事件，但节点级的失败原因（`result.failure`）只在运行行里；要延长 Temporal 保留期由用户定。
