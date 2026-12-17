# Qwen3.8 业务模拟重跑（12-17，P286 平台路由）

用户 12-17 授权：MiniMax 上做的真实模型评测按新模型重跑。路由按 P286 由平台配置：默认 `qwen3.8-flash`（低思考强度），困难任务走 `qwen3.8-max`。隔离库 d938-rehearsal，16 个业务场景（BIZ-01–16）。

## 结果

| 批次 | 目录 | 场景 | 通过 | 费用 |
|---|---|---|---|---|
| 第一轮全量 | `run/` | 16 | 9 | \$0.063 |
| 修复后补跑 BIZ-12–16 | `run-2/` | 5 | 4 | \$0.018 |
| 修复后补跑 BIZ-03/08/12 | `run-3/` | 3 | 2 | \$0.084 |
| 单独重跑 BIZ-08 | `run-4/` | 1 | 0 | \$0.050（大部分是按预留估算） |
| BIZ-08 绕过本地代理直连 | `run-5/` | 1 | 1 | \$0.010 |

合并后：**16 个场景全部通过**（BIZ-08 在 `run-5` 通过）。12-06 MiniMax 四批共 29 次运行，26 次通过。Qwen 各场景平均费用约为 MiniMax 的 1/5–1/10（如 BIZ-06 \$0.011 对 \$0.067）。本轮没有一次运行走到 Max：16 个场景都没有被判为困难任务。

## 评测发现的平台缺陷（已修）

1. **对话历史含 build 时 `prepare_context` 失败**（BIZ-12–16 全部失败）。`conversation_permissions.metadata` 用 `literal(col.key)` 生成 jsonb 键，`builds.status` 的键是 `quoted_name`，参数没有类型，PostgreSQL 报 “could not determine data type of parameter”。改为显式 `String` 类型。线上 `a6b9e617` 有同样代码。新增 PG 测试 `tests/agent/kernel/test_conversation_history_metadata_pg.py`，覆盖所有登记类型；修复前失败，修复后通过。
2. **计算工具收到 JSON 小数时整次运行失败**（BIZ-03）。D860 让计算器接受 `0.25`，但数据库的读取证明只接受整数或十进制字符串，记录调用时报 IntegrityError。MiniMax 一直传字符串，所以没暴露。修法：`providers/quirks.py` 新增 `DECIMAL_TEXT`，对所有模型生效。参数结构同时允许数字和字符串的位置，小数改成同值的十进制字符串（超过 15 位有效数字的保持原样，交由领域拒绝）。旧账本按 `BEFORE_DECIMAL_RULES` 回放。

## 评测脚本问题（已修，非产品问题）

BIZ-12 第二轮：启动脚本传了短镜像 ID `1240b4490c0e`，沙箱要求完整的 `sha256:…`，于是返回“数据源暂不可用”。改为完整 ID 后通过。

## BIZ-08 与网络波动（已查明，不是代码缺陷）

- `run-3` 在 05:51–06:00 期间，到 `dashscope.aliyuncs.com` 的连接出了 5 次错：`ConnectTimeout` 2 次、`RemoteProtocolError` 2 次、`ReadTimeout` 1 次。平台按设计重发（`model_resent`，`PROVIDER_RESULT_UNKNOWN`）。第一轮 04:00 的 86 次调用一次都没出错。
- 失败调用记的 16,384 输出 token 是**按预留额度估算**（`cost_state=estimated_unknown`），不是模型真的输出了这么多。所以前面写的“Flash 输出失控”不对。这一批约 \$0.08 的费用主要是保守估算，不是实际消耗。
- BIZ-08 的提取子任务在 05:54:51 之后收不到任何字节，等满 D718 设的流式读取上限才重发（05:58:55）。这时评测的 420 秒已经用完，运行并没有卡死。
- `run-4`（06:15–06:25）又是同样情况：主模型调用两次各静默 180 秒后 `ReadTimeout`，还有一次 `RemoteProtocolError`，420 秒内没跑完。06:30 从本机探测 `dashscope.aliyuncs.com`，6 次里 2 次 TLS 握手失败（curl 35），成功的握手耗时 1.7–4.3 秒；连接耗时 0.3 ms，说明经过本地代理。**在网络恢复前，BIZ-08 的结果不能判断**。不再付费重跑，等网络稳定后单独补一次。
- 第一轮 BIZ-08 失败的原因是：引用材料被判为受绑定材料（`assistant_citation_is_bound_material`），之后确认候选失败。这是模型的取材路径问题，单独重跑一次看是否稳定（见 `run-4/`）。

## 网络原因（已查明）

12-18 查明：本机设置了系统代理 `127.0.0.1:7897`（环境变量与 macOS 系统代理都有），经代理访问 `dashscope.aliyuncs.com` 时 10 次里 4–6 次失败；绕过代理直连 10/10 成功。DashScope 是国内端点，不需要走代理。`run-5` 只在评测进程里把 `.aliyuncs.com` 加入 `NO_PROXY`，用时 137 秒，结果通过。其余工具失败都是模型可自行纠正的参数或取材错误，运行正常结束。本机后续跑真实模型评测时，DashScope 应绕过代理。

## 验证

- 受影响测试：离线 806 通过；PG 32 通过（含新测试）。
- 检查门（W1，含两项修复与 P286）：ruff 0 新增、合同 3、无库 12,020、前端全部通过（`.local/check-gate/20261217T055231598137Z`）。
