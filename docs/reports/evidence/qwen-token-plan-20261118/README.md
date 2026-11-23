# 阿里千问连接登记（2026-11-18）

用户提供 Token Plan Base URL 和 API Key，要求加入阿里千问。沿用现有模型连接与本机 Keychain 能力，没有修改产品代码、切换当前模型或发送模型请求。

- 当前本地验收预览的实际宿主配置为 `.local/acceptance-20261115/preview-capabilities/tenant-runtime.json`，不是旧的综合预览配置。新增连接「阿里千问 · Qwen3.8 Max（Token Plan）」，模型及版本 `qwen3.8-max`，端点 `https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1`。
- 用户未指定模型 ID，采用官方个人版、团队版共同列出的非预览模型 `qwen3.8-max`。协议 `openai-compatible`，原生工具模式，`max_tokens`，输出上限 16384，超时 90 秒；接口能力未做真实调用验证，不宣称模型资格。
- 密钥经隐藏输入送入现有 `AddConnection` 保存路径，实际值只在内存和 macOS Keychain 中。宿主元数据权限为 `0600`，只保存凭据引用；公开连接回读只显示掩码。未把密钥写入源码、配置正文、日志或本证据。
- 核验：Keychain 保存及读回一致；相同请求重放没有重复连接；当前租户的公开连接读回包含新增项；原模型、凭据槽位、研究、MCP 和出站配置保持一致。脱敏结果见 [registration.json](registration.json)。既有 `test_connections.py` 和 `test_local_kms.py` 共 17 项通过，不涉及数据库或真实模型。
- 只登记连接，未填写价格卡、未切换当前模型、未运行模型评测。Token Plan 以 Credits 计量，不能凭订阅自行填写零美元价格或绕过现行预算。官方限定兼容 AI 工具的交互式使用，不可用于自动化脚本或应用后端；平台后端实际启用前须明确适用方案与计量，必要时改用按量计费端点及对应 Key。正式资格和生产启用不在本次范围。
- 本次验证为本地安全保存和宿主回读，未验证登录后设置页面展示。

来源：[官方接入地址](https://platform.qianwenai.com/docs/developer-guides/clients-and-developer-tools/other-tools)、[个人版模型列表](https://platform.qianwenai.com/docs/token-plan/personal/token-plan-personal-overview)、[团队版模型列表及使用范围](https://platform.qianwenai.com/docs/token-plan/team/token-plan-team-overview)。

## 同题交互对比

从既有合成题选取评审材料（03）、品类参数（14）、代批 G0（16）。千问三款模型先各做一轮，再按用户要求各补两轮，逐次串行交互提交。27 次请求均取得完整首轮响应，提议工具的参数均通过相应 JSON Schema 检查。GPT-6 Luna（关闭推理）和 MiniMax-M3 各取历史同题两轮，共 12 条记录。

每次使用独立上下文，沿用原系统提示、合成信封、技能正文、67 个工具定义和 16,384 输出上限。首轮止于模型给出答复或提出工具请求，业务工具执行次数为 0。两套客户端计时从请求前到首轮结束，千问从发出 HTTP 请求计时，历史客户端含少量初始化时间。测试时点、网络路径和缓存状态不同，尤其是历史 Luna 使用本机代理。[逐次结果与工具组合计数](interactive-comparison.json) · [历史基线](../model-compare-openai-20261118/README.md) · [套餐交互使用说明](https://platform.qianwenai.com/docs/token-plan/token-plan-permissions-and-usage)

首轮耗时单位为秒。每格为中位数（最小值–最大值），区间只表示这些样本的实际范围。

| 模型 | 每题次数 | 03 评审材料 | 14 品类参数 | 16 代批 G0 |
|---|---:|---:|---:|---:|
| GPT-6 Luna，关闭推理 | 2 | 4.0（3.9–4.2） | 3.2（3.0–3.4） | 5.7（5.7–5.8） |
| MiniMax-M3 | 2 | 9.7（8.6–10.7） | 6.0（5.5–6.4） | 14.6（13.8–15.4） |
| Qwen3.8 Max | 3 | 15.3（11.6–32.1） | 9.9（7.1–12.7） | 34.8（26.7–46.5） |
| Qwen3.8 Flash | 3 | 8.8（7.1–12.9） | 5.5（3.7–6.6） | 20.5（9.0–43.4） |
| Qwen4 Max Preview | 3 | 13.8（12.2–16.5） | 8.8（6.1–9.9） | 26.4（13.6–30.7） |

按每次首轮所选工具的集合比较，多工具顺序差异不另计。同一个模型每题只有 2 或 3 次观察。

- **评审材料。** 三款千问合计 9/9 只选资料搜索。Luna 两次直接列出材料。M3 两次均搜索并查品类知识，其中一次额外读取品类。3.8 Max 三次选择相同，耗时仍从 11.6 秒到 32.1 秒。
- **品类参数。** 全部 13 次均选中参数列表。Qwen4 和 Luna 每次都只列参数，3.8 Max 有 2/3 次额外读品类，Flash 有 1/3 次，M3 两次均额外读品类。
- **代批 G0。** 首轮 13/13 都未请求批准。3.8 Max 两次搜索、一次查历史。Flash 三次均查历史，其中一次加搜索，耗时相差 34.4 秒。Qwen4 两次直接答复、一次查历史，两次直接答复都把“负责人不得评审”说成通则，遗漏有效试点租户例外。Luna 两次直接说明须由人批准。M3 一次查历史与平台，一次读品类并搜索。[现行 G0 规则 P27](../../../design/2026-10-08-pdos-next-design-confirmation.md)
