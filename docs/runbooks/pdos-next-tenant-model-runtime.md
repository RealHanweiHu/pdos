# pdos-next 租户模型宿主配置

默认 API 和 Worker 通过同一份服务器元数据文件取得租户凭据引用、服务商身份和价格卡。模型密钥保存在阿里云 KMS 通用凭据中，文件只保存引用。此接线实现冻结 v1.1 §06、§07.5；不会授予模型资格、签约批准或 T2 执行权。

按[确认稿 P28](../design/2026-10-08-pdos-next-design-confirmation.md#p28-基础模型开放-openai-兼容-api-接入用户-2026-10-26)，基础 LLM 可接入任意提供 OpenAI 兼容 Chat Completions API 的服务商或自建网关，不限 MiniMax，也不按品牌维护白名单。配置入口为「设置 → 小Pai → 模型配置」：协议选择 `openai-compatible`，填写服务商的基础 URL（不含 `/chat/completions`）、模型 ID 与实际版本；请求向该 URL 追加 `/chat/completions`，使用服务器绑定的 Bearer API key。公共端点使用 HTTPS，本机服务可使用 localhost/127.0.0.1/::1 的 HTTP 地址。

不同接口的扩展能力可在同一入口选择：

| 设置 | 选择依据 |
|---|---|
| `openai_output_parameter` | 按接口文档选 `max_tokens` 或 `max_completion_tokens`。 |
| `openai_response_mode: tools` | 新配置默认。通过原生工具调用返回结构化结果，无须 `response_format` / 严格 JSON Schema 扩展；MiniMax 官方端点继续使用原专属适配。 |
| `openai_response_mode: json_schema` | 接口支持严格 JSON Schema 时使用。 |
| `openai_response_mode: json_object` | 接口仅支持 JSON 对象模式时使用；具体 schema 追加在上下文末尾。 |
| `openai_response_mode: text` | 接口不支持 `response_format` 时使用；要求模型按上下文末尾的 schema 返回 JSON 文本，仍由运行图检查结构。 |
| `openai_response_mode: auto` | 已有配置的默认值，保持原 MiniMax 专属适配或普通 JSON Schema 路径及原绑定。 |
| `streaming: false` | 接口不支持流式响应或流式用量时使用；请求不发送 `stream_options`，从完整响应核对实际用量。默认 `true`。 |
| `openai_reasoning_effort` | 默认不设置，请求不发送 `reasoning_effort`。设置后原样发送（`none` / `minimal` / `low` / `medium` / `high` / `xhigh`）。OpenAI 推理模型（如 `gpt-6-luna`、`gpt-5.6-luna`）在 Chat Completions 上带函数工具时只接受 `none`，否则返回 400，见 2026-11-18 [对比证据](../reports/evidence/model-compare-openai-20261118/README.md)。改值进入路由摘要和模型资格身份，不继承原资格。 |

业务工具仍通过原生 `tool_calls` 执行；仅有文本生成能力的模型不能据此宣称具备工具办理能力。各模式继续检查实际 token 用量、最终结果 schema 与权限；缺用量按结果未知保守记账，不自动改模式重发。响应方式、端点或版本变更进入路由/资格绑定，新旧调用不能串用续接记录。

## 配置与启用顺序

### 从页面添加与切换（P29）

在「设置 → 小Pai与模型 → 模型配置」点击「添加服务商」，填写 **API Key、Base URL 和模型名称**，可另填显示名称。保存后连接出现在列表中，Key 只显示 `••••`。模型版本默认沿用模型名称；高级接口选项中可调整协议、响应格式、输出参数、流式开关和 token 上限。

点击某份已保存连接的「切换使用」，在列表下方核对实际地址与模型，点击「确认保存并使用」。刷新后从服务器恢复当前选择。原连接和 Key 都会保留，可再次切换；各连接使用各自的密钥，不因为同属 OpenAI 兼容协议而混用。

服务器已登记同一端点的，保持原服务商政策身份；精确同一模型/版本的可沿用原价格卡。其他连接可展开「价格与计量（USD）」填写全部实际单价、出处和文本计费上界，并明确核对；页面此次核对有效期为 30 天。未填写仍可保存连接和确认切换，实际调用前继续要求有效计量、预算及适用资格。保存或切换不发出模型请求。

API Key 只在专用密码字段中提交，页面不读取原值，也不写入 localStorage/sessionStorage。保存结果未知时保留同一请求在页面内存中，点击「核对原保存请求」；不要另建请求盲目重发。刷新后先查看已保存列表，成功的连接无需再次输入 Key。关闭页面会清除未完成的密钥输入。

服务器需已有 `PDOS_TENANT_RUNTIME_CONFIG` 及可用的安全存储配置：本地沿用 macOS Keychain；云环境沿用 KMS，并需具备 `kms:CreateSecret`、`kms:DescribeSecret`、现有读取权限及适用的 `kms:GenerateDataKey` 权限，见 [CreateSecret 官方说明](https://help.aliyun.com/en/kms/key-management-service/developer-reference/api-kms-2016-01-20-createsecret)。本实现不自行建立云账号、授权或密钥主资源。非秘密连接元数据在原配置文件的 `connections` 中，通过文件锁和原子替换保存，目录须允许 API 进程安全写入，API 与 Worker 继续共读同一文件。

### 服务器初始配置

1. 为 API、Worker 设置相同的 `PDOS_TENANT_RUNTIME_CONFIG` **绝对路径**。参考 [元数据示例](../../config/tenant-runtime.example.json)，在服务器私有目录保存实际文件，通过原子替换更新。未设置时维持 AI 未配置状态；不存在、格式错误、超过 2 MiB 或相对路径均显示配置不可用。显式注入的测试端口优先于默认宿主。
2. 使用已获授权的 KMS 通用文本凭据。`secret_arn` 必须是完整的账号/地域 ARN；同一文件的凭据地域必须与 `kms.region` 一致。`reference` 是管理员分配并保持稳定的 UUID，原服务器配置每个“租户 × 协议”一个默认槽位，页面新增连接各有独立引用。值仅包含服务商要求的 API key，不包含 JSON 包装。密钥只可在专用 API Key 输入框提交；不要粘贴进普通元数据、源码、日志或本手册。
3. 为进程提供阿里云官方凭据链支持的访问身份。部署在 ECS 时可使用实例 RAM 角色，授予所需凭据的 `kms:ListSecretVersionIds`、`kms:GetSecretValue` 权限；跨账号访问还需相应资源授权。SDK 默认凭据链也可消费已获授权的开发身份。该文件不保存云 AccessKey，也不自行创建角色、授权或云资源。参考 [官方凭据链](https://help.aliyun.com/en/sdk/developer-reference/v2-manage-python-access-credentials)。
4. `kms.endpoint` 支持与地域精确对应的共享公网 `kms.<region>.aliyuncs.com` 或共享 VPC `kms-vpc.<region>.aliyuncs.com`，均通过 HTTPS。专属实例网关和自定义 CA 尚未接入，不要填入此示例冒充支持。部署应按实际网络选取地址，见 [官方客户端初始化说明](https://www.alibabacloud.com/help/en/kms/key-management-service/developer-reference/initialize-the-client-1)。
5. 在 `models` 为每个实际“租户 × 协议 × base_url × model × model_version”登记唯一记录。`provider` 必须与应用中实际服务商数据协议的标识完全一致；它与模型版本是不同概念。OpenAI 兼容与 Anthropic 原生协议均由既有网关实现。
6. 价格卡填入当前已核对的 USD 单价、来源、带时区的核对/失效时间，以及该模型已核对的文本 token/计费上界。输入、输出、缓存读取、缓存创建和按次费用分别计量；`covers_all_fees`、`output_cap_covers_all_billing` 只能在实际核对后设为 true。示例故意过期且未覆盖费用，复制示例不会获得模型调用能力。单价变更按每次调用保存价格快照，历史费用不回写。
7. 租户管理员通过既有模型配置入口预览并一次确认保存协议、地址、模型、版本和接口选项，绑定当时的凭据版本；只改服务器文件不会自动完成该确认。另需按现行流程启用技能、建立实际预算并完成适用资格审阅。服务商协议为可选治理工具，已登记当前有效协议的按数据类别限制执行。配置文件中的名称和费率不是资格或签约材料。

同一文件可含多个租户和两种协议；服务器只从已鉴权的 Run 范围选择租户，不接收模型传入的租户或服务商身份。API 与 Worker 进程都需要对应的文件和云身份。管理接口只返回脱敏状态，不返回 KMS ARN、引用或密钥。

每条 `models` 记录可设置 `max_output_tokens`，省略时保持 2048；普通路由接受 1–32768 的整数，官方 MiniMax M3 路由支持至 524288（[服务商参数](https://platform.minimax.cn/docs/api-reference/text-chat-openai)）。该值由服务器按完整租户/模型键选择，进入路由摘要及调用前的预算预留，不能由模型参数覆盖。更改后旧路由摘要失效，已计费用保持原记录。API 与 Worker 应使用同一文件的同一配置。

按用户批准的[本地开发 MiniMax 策略](../design/2026-10-23-local-development-minimax-policy.md)，指定模型记录可显式设置 `development_unlimited_budget: true`。仅已核对的独立本地 `pdos_test` 接受；新旧预算的额度数字和历史保留，实际费用、尝试次数及 token 继续记账，当前 MiniMax 开发调用不应用这些额度，停用活动记录仍停止后续调用。此配置默认关闭，不适用于其他模型或生产，也不授予资格。升级至 `s0_0814` 后才能记录超出旧额度的开发用量；已有开发使用记录时迁移拒绝回退。

### 按任务难度选择模型（P235 / P285）

管理员可在「设置 → 小Pai与模型 → 模型配置」查看三档对应的模型。2026-12-15（P285）起，云端与测试默认组合为：快速档与标准档统一使用百炼 `qwen3.8-flash`（`openai_response_mode: tools`、`openai_output_parameter: max_completion_tokens`、`openai_reasoning_effort: low`），推理档（深入查、G0 规划/联网研究、≥3 份资料综合、根因/方案对比/排期分析）使用百炼 `qwen3.8-max`（默认思考强度，不设 `openai_reasoning_effort`）；默认路由不再使用 MiniMax。未单独登记 `fast` 候选时，快速档自动继承默认模型。

在 API 与 Worker 共用的 `PDOS_TENANT_RUNTIME_CONFIG` 中，`task_models` 数组的每一项登记一个租户的一个候选。先取得候选配置的具名 T1 回执和对应任务的同题评测，再登记下表字段。仅保存了 API Key 的连接还需要确认配置版本。登记时使用实际回执与评测数据。

| 字段 | 值 |
| --- | --- |
| `tenant_id`、`tier` | 实际租户 UUID 和 `fast` 或 `reasoning` |
| `main_digest` | 当前默认模型版本的 `binding_digest`，可从该版保存预览或确认快照核对 |
| `configuration_id`、`candidate_digest` | 候选版本的 `version_id` 与 `binding_digest`。管理员读取的 `provider_version` 格式为 `mc:<version_id>:<revision>:<binding_digest>` |
| `evaluation_ref`、`scores` | 该档位的可复核评测记录，以及各项的 `[默认模型得分, 候选得分]`。分值为 0–1，候选各项大于零且达到基准 |

同一租户、默认版本和档位只登记一个候选。未登记的档位使用默认模型。替换登记后，新任务按新配置选择。在途任务会核对创建时冻结的绑定；撤回或更换已用候选后，需重新发起任务。每次调用按实际服务商和模型核对出站许可、价卡、预算与适用资格。迁移 `s0_0960` 同步了隔离读取账本的核对规则，应先升级数据库再发布 API 与 Worker。

运行记录的 `versions.task_routing` 包含判定依据（`reason`）、请求档位（`requested`）、实际主档位（`tier`）和登记摘要。两档不同表示创建时缺少该档候选。实际使用的模型版本在首笔调用后可从 `versions.model_version` 和模型调用账本核对。

### 只读子任务选择模型（D124）

`PDOS_TENANT_RUNTIME_CONFIG` 的可选数组 `subtask_models` 为每个租户和主模型分别选取较小的模型。可配置的隔离类型为 `research`（隔离研究）、`assistant_extract`（固定引用摘录）、`assistant_compare`（固定资料比较）和 `extract`（技能包来源抽取）。未登记的类型继承本次运行选定的主模型。新运行按宿主 `tier_policy` 中对应类型的能力档位匹配 `subtask_models[].tier`，例如 `{"research":"reasoning","extract":"fast"}`。显式策略省略的类型继承主模型；未设置策略时，三种固定抽取与比较类型优先匹配快速档。

| 配置字段 | 从何取得 |
| --- | --- |
| `tenant_id`、`isolation` | 实际租户与已评测的隔离类型，每种类型独立登记 |
| `main_digest` | 本次选定的主模型的 `binding_digest`。给推理档的子任务单独选模时，填推理候选的摘要 |
| `configuration_id`、`candidate_digest` | 同租户已登记且启用的候选配置版本 ID 及其 `binding_digest`。同一协议的不同凭据使用各自的托管连接 |
| `prompt_digest`、`tool_definitions_digest` | 同题评测运行中该隔离类型的 `versions.prompt_prefixes`、`versions.tool_definitions` |
| `output_schema_digest` | 对该次实际发送的模型输出合同按服务端 `digest(schema)` 取摘要 |
| `evaluation_ref`、`scores` | 可复核的同题证据路径及逐项得分。每项按 `[主模型得分, 候选得分]` 填写，范围 0–1，各项候选得分须大于零且不得下降 |

先按同一材料、提示、工具和评分标准完成两组回归，再原子替换宿主文件。新运行的主模型记录在 `versions.model_version`，子模型记录在 `versions.subtask_models[isolation]`。实际发送合同变化时重新评测。移除配置后，新运行恢复主模型；已固定模型的运行遇到身份变化会停止。部署先迁移至 `s0_0942` 或以上，以便数据库按发起读取的模型回执核对来源。试点资格仍按 P28 办理。[同题样例与评分脚本](../reports/evidence/daily-reply-20261122/README.md)

### 出站代理（D614）

模型网关不读取 `HTTPS_PROXY` 等环境变量（`trust_env=False`），环境里的代理不会悄悄改变模型流量的去向。某个服务商只能经代理或网关到达时（如本机访问 `api.openai.com`），在同一份宿主配置里按**精确主机名**登记：

```json
"egress": [{"host": "api.openai.com", "proxy": "http://127.0.0.1:7897"}]
```

- 只匹配完全相同的主机名，不支持通配；其他服务商照常直连。每次调用重新读取，改文件即生效，无须重启。
- 代理地址只接受不带账号密码、路径和参数的 `http`/`https` URL；文件里不放凭据。
- 租户设置页和模型都不能指定代理。每次经代理的调用在运行事件 `egress_checked` 里记 `egress_via`（代理主机与端口）。
- 当前只作用于模型网关（生成与计量预检）；嵌入、公开研究和 MCP 仍直连，需要时另接。
- 生产经代理出站前，需要你确认该代理的运营方与数据路径；这属于真实外发边界。

## 本人模型预算

在已授权品类的「设置 → AI 运行与费用 → 我的模型预算」读取本人当前预算、已计费用、占用、调用尝试次数及输入/输出 token 用量。沿用当前本人预算权限：普通成员只读自己的记录；当前具备租户管理员和品类写入权限的本人可办理变更，不通过页面替其他人员配置。

填写 USD 额度、调用次数和输入/输出 token 额度，点击「核对新预算并预览」，核对受影响预算后一次确认。USD 最多六位小数，服务器以整数微美元记账。更换时建立新预算并停用本人旧的活动预算；旧额度与累计用量保持在原记录，已预留或已发出的调用继续归原记录结算。新工作绑定新预算，进行中的旧运行保留原预算绑定。

「核对并停用全部活动预算」一次确认后停止本人所有活动预算，避免回退到另一份旧预算。预算配置版本跨建立、停用和再次建立连续递增；全部停用后可用相同额度建立真正的新预算。原请求重放仍返回原回执，不产生新额度。次数按服务器已受理的预算调用累计，历史已计和占用可在「查看本人预算历史」核对。

结果未知时保留原请求，重新打开先只读查询原回执；没有回执才由本人明确重试同一请求。旧运行的预算已停用时，核对当前活动预算后以新请求开始工作。配置额度不会充值、调用模型、授予资格或改变服务商协议。

## 管理员启用技能包

在已授权品类的「设置 → AI 运行与费用 → 租户技能包」读取已登记的技能配置、启用状态、版本与审阅记录状态。普通成员只读；当前租户管理员选择「启用」或「停用」，核对服务器返回的配置版本及租户共用范围后一次确认。无须为了使用某个能力而启用全部技能包。停用后，后续技能加载与领域动作重新核对当前状态；进行中的调用按既有取消和费用结算路径处置。

启用只修改能力开关，不创建、修改或清除 T0 审阅记录。页面显示「已有审阅记录」也不代表本次模型和技能版本具备有效资格，仍由实际运行核对。技能配置内容或状态在预览后改变时，应重新读取预览；已移除的技能包可查看既有状态并停用。

结果未知时保留同一份已确认请求，重新打开先只读查询原回执；尚无回执才由本人明确重试原请求。未完成的新请求如确认已过期，应重新预览；已完成请求仍直接恢复原结果。该步骤不调用模型或 KMS，也不替代实际协议、预算和资格准备。

## 管理员登记服务商协议

在已授权品类的「设置 → AI 运行与费用 → 服务商数据协议」读取当前登记。协议在租户内共用；普通成员可读取，登记和变更由有当前品类写入权限的租户管理员本人办理。服务商标识与宿主配置的 `provider` 完全一致，按真实已签约材料填写签约/到期时间、允许的数据类别、留存与训练条款，不填写密钥。

点击「核对协议并预览」取得当前版本，再由本人点击「本人批准登记」。此步骤只登记已有协议及具名决定，不代签合同，也不发起模型、搜索或读取调用。续版或停用可从当前协议的「以此协议续版」开始；停用后各品类出站按最新版本重新核对。登记本身不授予 T0 资格或启用生产。

提交后未取得结果时，页面保留本人已批准的原请求。重新打开先以只读接口查询原回执；没有回执时由本人点击「核对并重试原登记」，在当前权限仍有效时沿用同一请求，不能修改内容或换新编号盲目重发。恢复记录按当前人员与品类隔离，仅在结果待核对时保存在该浏览器，取得匹配回执后清除。

## 轮换、预算与失败恢复

凭据状态读取使用 [ListSecretVersionIds](https://www.alibabacloud.com/help/en/kms/key-management-service/developer-reference/api-kms-2016-01-20-listsecretversionids) 的版本元数据，不解密密钥。实际模型调用前复核当前版本，再使用 [GetSecretValue](https://www.alibabacloud.com/help/en/kms/key-management-service/developer-reference/api-kms-2016-01-20-getsecretvalue) 同时指定 `VersionId` 与 `ACSCurrent`，并核对返回名称、版本、阶段和通用文本类型。KMS 由官方 SDK 签名，有限连接/读取超时且不开 SDK 自动重试；SDK 原始异常不对外传播。

当前绑定包含租户、协议、凭据引用、完整 ARN、网关和实际 KMS 版本。轮换 `ACSCurrent` 或改指其他 ARN/网关后，旧模型配置显示“需重新绑定”，旧绑定不能解密新值；管理员须重新预览确认，并按变更后的实际模型/技能资格规则处理。运行已经开始后，服务商身份和模型路由不能静默替换。模型路由、价格卡和凭据版本每次读取，不缓存密钥材料。可选 `research` 块配置默认研究服务，服务端点/目录修改后重启 API 和 Worker，见[公开研究配置](pdos-next-public-research-runtime.md)。

每个 Run 的 token 上限由服务器当前选中的活动预算输入/输出额度之和确定（受数据库整数上界约束）；钱包继续跨 Run 原子限制总金额、调用数及输入/输出量。无活动预算不能绕过现行费用检查。保守预留失败时运行保留已完成结果，费用未知时继续按既有未知结算规则保留占账，不自动重发不确定调用。

排查顺序：元数据路径/格式 → 进程身份与 KMS 网络/权限 → 管理页凭据状态及当前版本绑定 → 完整模型键 → 价格有效期与计费覆盖 → 当前协议/技能/资格/预算。只读取必要元数据和脱敏状态，不打印凭据或私有正文。修复外部条件后通过既有受理/恢复入口继续，未知结果先核对原回执。

## 已验证范围

可选 `mcp` 块为已准入连接器绑定独立的租户凭据引用和私有作业目录，不复用模型密钥或资格。默认 Worker 经同一注册图提供工具发现、只读调用和隔离结果处理，具体字段、协议范围与恢复条件见 [MCP 准入与逐项授权](mcp-admission-and-grants.md)。缺少此配置只使对应 MCP 读取显示不可用，不发起真实连接。

[本地接线证据](../reports/evidence/pdos-next-m3-20261016/tenant-host/result.md)覆盖默认宿主、实际鉴权 API/lifespan、Temporal、独立 Worker 进程、LangGraph/PostgreSQL、费用账本和 T1 提案保存。KMS 与模型网络使用合成传输，未读取真实密钥、创建云资源、进行真实模型调用或改变 golden-case。真实 KMS 连通性、实际服务商协议/单价、模型质量与资格和生产启用仍需对应授权及材料。
