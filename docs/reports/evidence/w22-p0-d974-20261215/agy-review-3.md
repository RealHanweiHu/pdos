# D974 第三轮（小范围）独立复核意见（agy）

- **复核范围**：按 `agy-review-request-3.md` 仅复核三项改动（`s0_1030` `wait_tables`、无台账分支 `nature` 推导、第二轮 5 项已落地修复），全程只读核查，未修改其他文件、未暂存/提交、未执行测试或接触数据库。
- **结论（Verdict）**：**`approve with changes`**
  - 第 1 项（`s0_1030` 将 `build_kit_confirmations` 纳入 `revert_originals_consumed` 的 `wait_tables`）与第 3 项（第二轮 3 处 `should-fix` + 2 处 `nit` 共 5 项修复）**全部通过，无回归**。
  - 第 2 项（无台账分支按 `_pdos_operational_issuers` 推导 `nature`）：**真实租户不会误判为 `synthetic`**，但**演练环境在未配置已停用的操作台账签发器时会误判为 `real`**（存在 **1 处 `should-fix`** 与 **2 处 `nit`**）。按问题 1 在 `_resolved()` 补 4 行兜底后即可放行提交，无需再开第四轮复核。

---

## 一、三项复核项逐项核验结论

### 1. `s0_1030_build_kit_confirmation.py`：`revert_originals_consumed` 纳入 `build_kit_confirmations`

- **结论**：**通过**（升降级锚点精确对称，运行时扫描与 RLS 策略闭环）。
- **核验要点**：
  - 锚点匹配：`s0_1022_proposal_item_run_undo.py:124` 已将 `wait_tables` 末尾改写为 `'export_audits']; first_version integer;`，因此 `s0_1030:25-26` 的 `ORIGINALS_BEFORE` / `ORIGINALS_AFTER` 在 `revert_originals_consumed` 中唯一匹配；`upgrade()`（`s0_1030:143-145`）先建表再改函数，`downgrade()`（`s0_1030:163-165`）先还原函数再删表，无悬空表引用且可字节级还原。
  - 权限与表结构：`build_kit_confirmations` 具备 `tenant_id`、`category_id` 非空列（`s0_1030:34`）与 `aggregate_owner`（`FOR SELECT TO pdos_next_owner USING (true)`，`s0_1030:57`），`SECURITY DEFINER` 函数在按 `tenant_id` / `category_id` 动态扫描时可见全部行（含私有试制轮次）；行无 `receipt_id` 列，`payload->>'receipt_id'` 为 `NULL`，不会误触发 `CONTINUE`。
  - 引用识别与双端拦截：`public.revert_nested_uuids`（`s0_1001:129-160`）在 `depth=0` 不跳过 `commitments`，递归进入数组元素对象（`depth=2`）后可提取全部 36 位 UUID（即 `commitment_id`），命中 `ids`（含 `commitment_id` 及所有版本 ID，`s0_1025:173-176`）；预检 `revert_subjects_consumed`（`s0_1017:32`）与提交原子触发器 `m3_evidence_run_revert_atom`（`s0_1017:87`）均调用 `revert_originals_consumed`，两端同时拦住已被齐套确认引用的供方承诺整次撤回。

### 2. 新增：无台账分支 `nature` 推导（`operational_facts/service.py:1172-1200`）专项回答

对请求中的三个具体问题直接答复：

1. **真实租户是否会误得 `synthetic`？—— 不会（正常宿主管控下安全）。**
   - `nature="synthetic"` 要求 `issuers` 非空且范围内所有操作签发器均为 `synthetic`（`operational_facts/service.py:1183`）。
   - 真实/试点环境无操作签发器（`issuers == []`）或仅配置 `real` 签发器，均落入 `drill = False` → `"real"`；`bootstrap/operational.py:189,247`（及 `api.py:206-213`）在写入任何合成操作签发器前均强制执行 `verify_test_target(engine)`（`core/safety.py:6-32`，锁定本机 `pdos_test` + 环境变量 + `environment_guard` 表校验），生产库无法注入合成操作签发器。
2. **演练环境是否会误得 `real`？—— 会。**
   - 见下方**问题 1（`should-fix`）**：P279/D974 已停用操作台账，而 `PDOS_PROFESSIONAL_SYNTHETIC_SCOPE/PROFILES` 与 `PDOS_OPERATIONAL_SYNTHETIC_PROFILE(S)` 是两套独立启动开关（`asgi.py:15-38`、`api.py:184-213`）。任何仅开启合成专业权威、不再配置已弃用操作台账签发器的本地演练（或操作签发器仅绑到另一项目），`load_bundle` 会返回 `nature="real"`，导致最终 `execution_result.nature="real"` 与 `change` 领域（由专业权威推导的 `"synthetic"`）冲突。
3. **仅按已配置的操作签发器推导 `nature` 是否稳妥？—— 不够稳妥。**
   - 除了上述演练漏标外，还存在无台账路径隐式依赖内存态操作签发器导致的重算漂移风险（见下方**问题 2（`nit`）**）。当前测试 `test_certified_order_pg.py` 之所以通过，是因为上游夹具 `operational_work`（`server/tests/builds/operational_facts/fixtures.py:228-237`）仍沿用了 D974 前的 `operational.configure_local_synthetic(...)`。

### 3. 第二轮 5 项已落地修复核验

| # | 改动项 | 位置 | 核验结论 |
|---|---|---|---|
| 1 | `contracts/payloads.schema.json` 重导出 | `contracts/payloads.schema.json:7488-7494` | **通过**：`KitShortage.material` 已含 `"pattern": "\\S"`，与 `schemas.py:48` 一致。 |
| 2 | `enumFields` 补 `"allocation"` | `web/src/features/builds/build-start.tsx:22,39,41,46` | **通过**：`"allocation"` 已在 `enumFields` 中，`"unmanaged"` 正确译为“试点不预占库存与设备”。 |
| 3 | 失效齐套确认区分改版与负责人移交 | `web/src/features/builds/build-kit.tsx:25-28,76` | **通过**：传入 `buildRevision={build.revision}`，`value.build_revision !== buildRevision` 提示“属于旧版试制计划”，否则提示“原确认人已不再是本轮或项目负责人，须由现负责人重新确认”。 |
| 4 | `can_confirm` 校验品类写权限 | `server/pdos_next/domain/builds/start/service.py:1351-1355,1589-1593` | **通过**：复用 `capabilities_by_build[...]["readiness_compute"]`（已执行 `require_access(..., write=True)` 与同源 `_human(...)`），在尚无评估前也正常求值，与 `kit.validate` 权限口径一致。 |
| 5 | 供方承诺 PG 正反用例 | `server/tests/manufacturing/test_supply_commitments.py:432-465` | **通过**：`test_kit_confirmation_cites_this_trials_commitments_only` 真实覆盖了 `commitments` 非空写入（含 `require_build_kit_confirmation` 延迟触发器的 `jsonb_array_elements` 检查）与陌生承诺被拒 `403 FORBIDDEN_SCOPE`。 |

---

## 二、逐项问题清单

### 1. [should-fix] 未配置已停用操作签发器的本地合成演练仍会得出 `execution_result.nature == "real"`，导致变更采纳报 `FACT_NATURE_MISMATCH`

- **位置**：
  - `server/pdos_next/domain/builds/operational_facts/service.py:1172-1199`
  - `server/pdos_next/domain/builds/start/service.py:897-925`（`_resolved`）
  - 联动下游：`server/pdos_next/domain/change/build_adoption.py:280-286`
- **严重级别**：`should-fix`
- **故障场景**：
  1. D974 后试制开工不再消费操作台账；本地合成演练若按新架构只配置合成专业权威（`PDOS_PROFESSIONAL_SYNTHETIC_SCOPE/PROFILES` 或 `authority.configure_local_synthetic`）而不再配置已废弃的 `PDOS_OPERATIONAL_SYNTHETIC_PROFILE(S)`（两者在 `asgi.py:15-38`、`api.py:184-213` 完全独立；或者操作签发器仅配置在同型号的 `project_A` 而当前试制属于 `project_B`），则 `_load_bundle` 中 `issuers` 为空，`bundle.nature` 落为 `"real"`。
  2. 随后 `engineering`/`manufacturing` 批准与 `build.start` 均在 `authority_snapshot["synthetic"] == True` 下落库，但 `_resolved(assessment, engineering, manufacturing)`（`start/service.py:897-925`）原样拷贝 `assessment.result`，导致 `saved.reservations["execution_result"]["nature"]`（即 `projection["current_result"]["nature"]`）被固化为 `"real"`。
  3. 变更领域本身一律从专业权威推导性质（`domain/change/execution/service.py:1083`、`domain/change/coverage/owner.py:452`），批次与样件也记为 `observation_nature="synthetic"`。走到 `change.effectivity.record` 时，`build_adoption.py:280-286` 校验 `projection["current_result"].get("nature") == nature`（`"real" != "synthetic"`），直接以 **`409 FACT_NATURE_MISMATCH`** 阻断演练闭环；同时开工页评估卡片（`web/src/features/builds/build-start.tsx:57`）也漏显演练提示。
- **修复建议**：
  - 在 `server/pdos_next/domain/builds/start/service.py:897-925` 的 `_resolved(assessment, engineering, manufacturing)` 中，补充从已落库不可变批准快照传播合成标记：
    ```python
    if (
        engineering.authority_snapshot.get("synthetic") is True
        or manufacturing.authority_snapshot.get("synthetic") is True
    ):
        result["nature"] = "synthetic"
    ```
  - 理由与安全性：
    - 真实租户的专业授权（`grant_facts.py:91` 或真实签发器）永远满足 `synthetic is False`，不可能被误标为 `"synthetic"`。
    - `_resolved` 仅依赖已持久化的不可变记录（`assessment`、`engineering`、`manufacturing`），`preview_view`（981 行）、`apply`（1114 行）、`_saved_capabilities`（1286 行一致性核对）与 `_capabilities`（1489 行）共用同一函数，彻底脱离运行时内存态操作签发器。
    - 保留 `operational_facts/service.py:1176-1183` 的现有逻辑可保持 `ready_work` / `bare_work`（先算评估再配置 `professional_issuer`，见 `test_transactions.py:158-170`、`test_kit_confirmation_pg.py:210-222`）及 `test_transactions.py:332` 全部兼容，不破坏任何既有夹具。
    - （注意：不要直接在 `load_bundle` 里读 `_pdos_professional_issuers`，否则会在 `ready_work` / `bare_work` 中因“评估前未配、批准前已配”触发 `_match_bundle` 的 `OPERATIONAL_FACTS_CHANGED`。）

---

### 2. [nit] 无台账分支对 `_pdos_operational_issuers` 缺少 `_TOKEN` 类型校验，且与 `facts_revision` / `_match_bundle` 存在轻度语义不对称

- **位置**：
  - `server/pdos_next/domain/builds/operational_facts/service.py:1176-1198`
  - 对照：`server/pdos_next/domain/builds/operational_facts/service.py:191-198,1300-1309`、`server/pdos_next/domain/builds/start/service.py:485-510,664-665`、`server/pdos_next/domain/builds/start/current.py:102-113`
- **严重级别**：`nit`
- **故障场景**：
  1. 第 1176-1182 行遍历 `_pdos_operational_issuers.values()` 时未校验 `isinstance(issuer, IssuerContext) and issuer._token is _TOKEN`（同文件 `_issuer()` 与台账分支第 1300-1302 行均有此守卫）。
  2. 无台账分支的 `facts_revision`（第 1198 行）未纳入 `nature`，而 `start/service.py:492` 的 `_binding(bundle)` 纳入了 `"nature"`。若演练进程在“评估之后、批准/开工（或 `build.start` 幂等重放 `start/service.py:664-665`）之前”增删或停用了无实际消费的操作签发器，`load_bundle` 的 `nature` 会翻转，`_match_bundle` 会报 `409 OPERATIONAL_FACTS_CHANGED`，但 `reservation_watermarks`（`start/current.py:108-110`）只比对 `facts_revision` 并不感知该变化。真实租户不受影响。
- **修复建议**：
  - 在 `operational_facts/service.py:1176-1182` 的过滤条件中补上 `isinstance(issuer, IssuerContext) and issuer._token is _TOKEN`。若后续逐步清理演练夹具对操作签发器的依赖，可一并评估无台账评估阶段的 `nature` 固定策略。

---

### 3. [nit] `wait_tables` 拦截供方承诺整次撤回尚无端到端 PG 用例直接执行

- **位置**：`server/migrations/versions/s0_1030_build_kit_confirmation.py:24-26,145`、`server/tests/manufacturing/test_supply_commitments.py:432-465`
- **严重级别**：`nit`
- **故障场景**：本次新增的 `test_kit_confirmation_cites_this_trials_commitments_only` 覆盖了齐套确认引用供方承诺的正反写入路径，但未在 PG 上实际跑一次“小Pai 登记供方承诺 → 负责人齐套确认引用 → `ai.run.revert` 被拒”的整链。虽然经静态逐行核验 `revert_originals_consumed`、`revert_nested_uuids` 与 `aggregate_owner` 策略无误，后续若调整 `revert_nested_uuids` 或 `wait_tables` 容易缺乏回归保护。
- **修复建议**：可在本轮顺手或下个闭环于 `test_supply_commitments.py` / 整次撤回测试集补 1 条轻量 PG 断言，确认已被 `build_kit_confirmations.commitments` 引用的供方承诺无法经 `ai.run.revert` 撤回。
