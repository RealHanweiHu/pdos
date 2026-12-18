# 小Pai 响应链路定稿确认（agy，2026-12-16）

对照 `.local/w23-response-chain/final.md` 与上一轮 `.local/w23-response-chain/reply-agy.md`，并按代码复核两项代选结论，回复如下。

## 1. 是否同意定稿作为最终方案
**同意**（可作为 P286 最终方案进入实施，无阻断性异议）。

## 2. 阻断性异议与非阻断意见
- **阻断性异议**：无。
- **非阻断意见（3 条，落入 S1 / S2 实施记录即可）**：
  1. **S1 `_recheck_dispatch` 必须区分“锁外 KMS 元数据核对”与“锁内 DB 摘要核对”**（`server/pdos_next/agent/governance/model_routes.py:112-129`、`gateway.py:573, 599, 971-983`）：`resend > 0` 退避后与 `_count_context` 网络返回后，须在重新进入 DB 权威事务**之前（锁外）**调一次 `current_secret()`（仅 KMS 版本元数据、不解密）核对 `secret_digest`，再在 DB 锁内核对 `version.binding_digest`；切勿误实现为“仅比对 DB `version.secret`”，并把“KMS 侧轮换后重发必拒”补进 S1 隔离 PG 回归用例。
  2. **S2 非私有摘要须“先滤私有项、再算计数”并显式标注**（`server/pdos_next/agent/domain_bindings/personal_work_reads.py:671-691`）：`boards.read()` 当前包含本人私有项目，D873/S2 在非私有个人对话生成摘要时必须先剔除私有项再汇总计数（避免只裁明细不裁总数导致计数泄露和口径打架）；当 `private_items_excluded=true` 时在摘要中附明确说明（不含私有项，需完整私有项时调 `my_work.read`），S2 对照评测也区分“无私有项（目标 1 轮）”与“含私有项（按预期显式调 `my_work.read` 走 2 轮）”两类样本。
  3. **S1 返回后单事务合并不改失败兜底与回放幂等语义**（`server/pdos_next/agent/governance/gateway.py:531-539, 804-818`、`context_observability.py:142-162`）：`proposal_context.check` 须排在合并结算事务最前，失败回滚后仍走 `release_call(..., unknown=True)`；幂等回放分支（`saved is not None`）保留 `observe_context(..., only_if_missing=True)` 与 `record_call`。

## 3. 对两项代选结论的专项确认
1. **S2 边界 A（非私有对话摘要只含品类可见项、标 `private_items_excluded`，私有项由模型显式调 `my_work.read` 触发 P222）：成立。**
   - 与 `personal_work_reads.py:51-53, 299-341, 748` 既有机制完全兼容：既不会绕过 P222 静默带入私有项目信息，也不会把普通非私有个人对话提前打上 `private_items_included` 污点而误伤后续写入或联网检索；确需私有项时显式调 `my_work.read` 照常触发 `guard_private_read`。
2. **`_recheck_dispatch` 只比对凭据绑定摘要、不再解密（是否仍能在派发前发现凭据轮换）：成立，前提是“摘要”来自锁外实时 `current_secret()` 而非只读 DB。**
   - **能发现轮换的依据**：`AliyunKms.current_version`（`server/pdos_next/agent/model_configuration/kms.py:1, 38-73`，`ListSecretVersionIds`）与 `LocalKeychainKms.current_version`（`local_kms.py:6, 100-107`）只读 `ACSCurrent` 版本元数据、**永不解密密文**；`SecretPort` 契约（`ports.py:41`）要求每次轮换分配新版本，`TenantRuntime.binding`（`host.py:345-351`）把 KMS 版本号编入 `SecretBinding.version`，从而改变 `secret_digest`。因此只调 `current_secret()` 比对 `secret_digest(latest) == secret_digest(version.secret)`、不调 `secrets.resolve()` 解密，即可在派发前发现 KMS 侧轮换或吊销（与 `embedding_query.py:230-232` 一致；注：本地开发 `LocalKeychainKms` 既有 5 s TTL 缓存不变，生产 `AliyunKms` 无缓存、实时生效）。
   - **必须守住的边界**：KMS 侧轮换发生时数据库 `ModelConfigurationVersion.secret` 尚未由管理员重新保存（见 `test_model_configuration_transactions.py:108-111`、`test_host_runtime_process.py:237-241`），仅比对 DB `version.binding_digest` 无法发现 KMS 侧轮换。因此落法固定为：**锁外**用 `current_secret()`（仅元数据、不解密）查 KMS 侧轮换（`resend > 0` 与 `_count_context` 后必做），**锁内**权威事务只查 DB `version.binding_digest`（覆盖库内配置修改/停用/换绑），同时满足“持锁零 KMS 调用”与“派发前发现轮换”。
