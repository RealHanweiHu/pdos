# D982 快照整次撤回实现复核（agy，第二轮）

> **Verdict：approve with changes**
>
> **总体判断**：实现完整落地了第一轮设计复核的 6 项核心方向（`s0_1029` 双函数守卫与逐字往返、纯快照 409 拒绝、`servable_snapshots` 过滤、`preview_view` 与前端基础渲染、`KNOWN_GAPS == frozenset()` 与 `KEPT_ON_REVERT` 单项锁、P282 记录）。SQL 层面不存在通过快照回执偷渡其他主体绕过消费扫描的漏洞，也不存在误拒合法整次撤回的情况，无 `blocker`。
>
> 但存在 **4 项 `should-fix`**（采纳候选分支仅信任 JSON 字段 `prepared_by_run_id`、清单校验漏判 `item->'reason'` 的 JSON 类型且 `btrim` 未去空白控制符、撤回预览在确认前显示过去时文案“已一并撤回”、以及前后端关键测试缺口）与 **3 项 `nit`**，建议修改后再提交。

---

## 一、专项核查结论摘要

1. **SQL 片段正确性与偷渡防护**：
   - `s0_1029_snapshot_run_undo_kept.py` 升级/降级对 `revert_originals_consumed` 和 `m3_evidence_run_revert_atom` 的替换锚点均唯一匹配且反向逐字节还原；`downgrade()` 先 `LOCK TABLE public.action_receipts IN SHARE MODE` 再按 `result ? 'kept_public_snapshots'` 阻止破坏历史。
   - **偷渡核查通过**：`revert_originals_consumed` 虽将 `'research.snapshot.register'` 排除出 `targets` 存在性校验，但紧接着强制校验 `rr.subject_type = 'public_web_snapshot'`、`rr.subject_revision = 1` 且 `public_web_snapshots` 中存在同租户、同品类、同 `id`、同 `receipt_id`、同 `registered_by_run_id`、同 `owner_id` 的行；`own_receipts` 必须是该运行的完整回执集合；`targets` 循环对非白名单类型（含 `'public_web_snapshot'`）一律 `RETURN true` 拒绝；且其他领域的回执仍全部进入 `targets` 与 `ids` 接受下游消费扫描，无法借快照回执偷渡其他主体。
   - **NULL / 排序 / 排序规则（collation）核查**：
     - `r.result ? 'kept_public_snapshots' AND jsonb_typeof(...) IS DISTINCT FROM 'array'` 正确拦截 JSON `null`/对象/标量；`CASE WHEN jsonb_typeof(item)='object'` 正确拦截非对象数组元素；两侧均使用 `coalesce(jsonb_agg(...), '[]'::jsonb)` 正确处理空集。
     - `ORDER BY item->>'receipt_id'` 与 `ORDER BY source.id::text` 同为 `text` 且共享数据库默认 collation，右侧 `source.id` 主键唯一非空，因此重复 `receipt_id`、缺失项、多余项、大小写篡改或 `NULL` 均会被 `IS DISTINCT FROM` 稳定拒绝。
     - 键集合 `array_agg(k ORDER BY k)` 与 `ARRAY['reason','reason_code','receipt_id','snapshot_id']` 比对在 C / POSIX / UTF-8 / en_US / zh_CN / ICU 下顺序一致（`reason` 是 `reason_code` 前缀，且 `a < c`、`r < s`），但存在非字符串 `reason` 穿透缺陷（见 Finding 2）。
2. **合法撤回误拒 / 非法撤回放行核查**：
   - 合法组合（快照 + 品类知识、快照 + 论断/关联/提案条目/定义条目/外部等待/供方承诺/现场反馈/发布包、私有提案快照、NPI 混合运行走 NPI 局部撤回早退分支）均未被误拒。
   - 纯快照运行在应用层（`run_revert.py:357-361`，409）与数据库层（`s0_1029:62-63`）均被拒绝。
   - 唯一数据库层弱放行见 Finding 1（未确认的 `prepared_by_run_id` 伪造回执）与 Finding 2（非字符串 `reason`）。
3. **不将 `category.knowledge.add` 加入 `probe_receipt` 是否可接受**：
   - **可接受（非阻断）**。所有含 `research.snapshot.register` 的运行（包括最典型的“快照 + 品类知识”）均已因 `'research.snapshot.register'` 进入 `probe_receipt` 而唤醒 `m3_evidence_run_revert_atom()`，D982 自身的快照清单与主体校验不会漏检。
   - **明确记录的剩余边界**：纯 `category.knowledge.add` 运行（无快照、无 claim/link/proposal 等）仍会在 `m3_evidence_run_revert_atom()` 入口 `RETURN NULL`，因此数据库原子触发器不会拦截“在纯知识撤回回执上伪造 `kept_public_snapshots`”。这与 `s0_0986` 原有边界一致（纯知识运行由 `m3_material_atom()` 守卫），本次不扩大范围合理，后续若统一所有整次撤回进原子触发器时再一并收口（另见 Nit 7）。

---

## 二、编号问题清单（Findings）

### 1. 采纳候选分支仅核对 JSON 字段 `result->>'prepared_by_run_id'`，在数据库层可伪造

- **严重程度**：`should-fix`
- **位置**：
  - `server/migrations/versions/s0_1029_snapshot_run_undo_kept.py:39`
  - `server/pdos_next/agent/session/run_store.py:340-345`
- **分析与失败场景**：
  - 经正常 HTTP API（`snapshot_command.py:prepared()`）时，人工登记快照必须通过 `prepared_event_id` 走 T1 确认，`core/service.py` 会写入 `confirmation_id`、`result.proof_version = 1`、`result.prepared_by_run_id`，`finalize_receipt()` 会写入 `agent_run_events`（`type='snapshot_candidate_adopted'`），且 `kernel_snapshot_registration_guard()`（`schema_s0_0744.py:69-74`）在提交时校验已消费确认单。因此普通 HTTP 调用方不能直接伪造。
  - 但在本仓库一贯设防的 `pdos_next_app` 数据库守卫层面上，`result->>'prepared_by_run_id'` **并不具备不可伪造性**：
    1. `kernel_snapshot_registration_guard()`（`schema_s0_0744.py:110`）对缺少 `proof_version` 的回执直接 `RETURN NULL` 跳过；
    2. `kernel_snapshot_guard()`（`s0_0706`）不校验 `a.confirmation_id`、`a.actor_id`、`a.result->>'prepared_by_run_id'` 或 `agent_run_events`；
    3. 对比同函数中紧邻的两个采纳分支：`evidence.claim.record`（`revert_originals_consumed` 核验 `claims.confirmed_by`，由 `m3_evidence_claim_atom` 绑定 `confirmations` + `claim_candidate` 事件）、`product.definition.item.patch`（核验 `definition_specs.confirmed_by`）以及 NPI 候选（`run_store.py:338` 调用 `npi_candidate_receipt()`），本分支仅检查 `rr.result->>'prepared_by_run_id'=ar.id::text`，完全不核对 `rr.confirmation_id`、`confirmations` 或 `agent_run_events`。
  - **失败场景**：在 `pdos_next_app` 会话中（或历史/缺陷路径下）写入一条无 `proof_version`、无 `confirmation_id`、无 `snapshot_candidate` 事件的人工 `research.snapshot.register` 回执（仅在 `result` 中带 `prepared_by_run_id`）及对应快照行，后续整次撤回会被 `prepare_run_revert` 与 `revert_originals_consumed` 放行并登记入 `kept_public_snapshots`，而不是作为未确认/不一致回执拒绝。（现有单测 `test_snapshot_run_revert_pg.py:33-68` 中 `_snapshot(..., adopted=True)` 甚至在 `confirmation_id=None` 且无 `confirmations`/`AgentEvent` 的情况下直接通过，印证了该放行口。）由于快照本身只保留不删除，不造成数据破坏，定级为 `should-fix`。
- **建议修复**：
  - 在 `s0_1029_snapshot_run_undo_kept.py:39` 的人工采纳分支中同步核对已消费确认单及采纳事件（对应 `snapshot_command.py:382-393,441-453` 必然写入的事实）：
    ```sql
    OR (rr.actor_id=ar.requester_id AND rr.operation='research.snapshot.register'
     AND rr.result->>'prepared_by_run_id'=ar.id::text
     AND rr.confirmation_id IS NOT NULL
     AND EXISTS(SELECT 1 FROM confirmations cp
      WHERE cp.tenant_id=t AND cp.id=rr.confirmation_id AND cp.actor_id=ar.requester_id
       AND cp.category_id=c AND cp.product_id IS NOT DISTINCT FROM rr.product_id
       AND cp.operation='research.snapshot.register' AND cp.consumed
       AND cp.snapshot->>'registered_by_run_id'=ar.id::text
       AND cp.snapshot->>'snapshot_id'=rr.subject_id::text)
     AND EXISTS(SELECT 1 FROM agent_run_events ev
      WHERE ev.tenant_id=t AND ev.run_id=ar.id
       AND ev.body->>'type'='snapshot_candidate_adopted'
       AND ev.body->>'receipt_id'=rr.id::text))
    ```
  - 在 `server/pdos_next/agent/session/run_store.py:340-345` 同步校验 `receipt.confirmation_id is not None` 及对应的 `AgentEvent`（`snapshot_candidate_adopted`）记录。
  - 相应更新 `test_snapshot_run_revert_pg.py` 的 `adopted=True` 夹具以写入真实的已消费 `Confirmation` 与 `AgentEvent`，并补一条负例断言缺确认单/事件时被拒。

### 2. `kept_public_snapshots` 数据库校验未检查 `item->'reason'` 必须为 JSON 字符串，且 `btrim` 未过滤制表符/换行

- **严重程度**：`should-fix`
- **位置**：
  - `server/migrations/versions/s0_1029_snapshot_run_undo_kept.py:89-94`
  - `web/src/features/xiaopai/run-withdrawal-result.tsx:13`
- **分析与失败场景**：
  - `s0_1029:93` 写的是 `OR length(btrim(coalesce(item->>'reason','')))=0`。
  - 在 PostgreSQL 中，`->>` 会把非字符串 JSONB 转成文本：`"reason": {}` 变成 `'{}'`（长度 2），`"reason": []` 变成 `'[]'`（长度 2），`"reason": false` 变成 `'false'`（长度 5），`"reason": 0` 变成 `'0'`（长度 1），全部绕过非空原因守卫。
  - 另外 PostgreSQL 单参数 `btrim(text)` 只裁剪 ASCII 空格 `' '`，`"reason": "\t\n"` 同样绕过。
  - **失败场景**：一旦回执中写入 `"reason": {}`（例如篡改或序列化错误），数据库触发器放行；前端 `run-withdrawal-result.tsx:13` 直接渲染 `<p className="subtle">{items[0].reason}</p>`，React 会抛出 `Objects are not valid as a React child` 导致整个小Pai 面板渲染崩溃。
- **建议修复**：
  - 在 `s0_1029:92-93` 补齐 JSON 类型校验与完整空白裁剪：
    ```sql
    OR jsonb_typeof(item->'reason') IS DISTINCT FROM 'string'
    OR length(btrim(item->>'reason', E' \t\n\r'))=0
    ```
  - 顺便可在 `ORDER BY k`、`ORDER BY item->>'receipt_id'`、`ORDER BY source.id::text` 处加 `COLLATE "C"`（与 `schema_s0_0744.py:172` 保持风格一致，彻底消除区域设置依赖）。

### 3. 撤回预览卡片在用户确认前就显示过去时文案“本次运行产生的可撤回草稿已一并撤回”

- **严重程度**：`should-fix`
- **位置**：
  - `server/pdos_next/core/run_revert.py:55-57`
  - `server/pdos_next/core/run_revert.py:459`
  - `web/src/features/xiaopai/run-withdrawal-result.tsx:12-13`
  - `web/src/features/xiaopai/xiaopai.tsx:496`
- **分析与失败场景**：
  - `KEPT_SNAPSHOT_REASON` 为 `"公开网页快照是不可变的公开引用，整次撤回不删除；本次运行产生的可撤回草稿已一并撤回。"`。
  - `preview_view()` 原样把 `kept_public_snapshots` 返回给前端，`xiaopai.tsx:496` 在用户尚未点击“确认本次撤回”的预览区调用 `<RunWithdrawalResult preview value={{ kept_public_snapshots: revert.review.kept_public_snapshots }} />`，于是界面在标题 `将保留的公开网页快照` 下直接展示“**本次运行产生的可撤回草稿已一并撤回。**”。
  - 这违背预览不得宣称已办理的约定（参考 `web/src/features/xiaopai/xiaopai.test.mjs:626` 对 NPI 预览专门断言 `assert.doesNotMatch(preview, /已办理/)`）。
  - **失败场景**：用户点击“预览本次撤回”后，看到卡片写着“可撤回草稿已一并撤回”，误以为已经撤回完成而关闭弹窗，实际未提交确认，草稿仍留在库中。
- **建议修复**：
  - 将 `KEPT_SNAPSHOT_REASON`（`run_revert.py:55-57`）改为预览与回执两处均成立的中性时态文案，例如：
    `"公开网页快照是不可变的公开引用，整次撤回不删除，仅撤回本次运行产生的可撤回草稿。"`
  - 或在 `KeptSnapshots` / `preview_view()` 中按 `preview` 区分将来时与过去时文案（改为中性时态更简洁，且预览与回执完全一致）。

### 4. 前后端关键回归测试缺口

- **严重程度**：`should-fix`
- **位置**：
  - `web/src/features/xiaopai/xiaopai.test.mjs:620-629`
  - `web/src/features/xiaopai/candidate-batch.test.mjs:176`
  - `server/tests/agent/kernel/test_snapshot_run_revert_pg.py:97-264`
- **分析与失败场景**：
  1. **前端零新增测试**：本次改动了 `run-withdrawal-result.tsx`、`xiaopai.tsx`、`candidate-undo.tsx` 三个文件，但未新增任何前端用例。`xiaopai.test.mjs:620-629` 未测无 `npi_changes` 时 `RunWithdrawalResult` 渲染 `kept_public_snapshots`（含 `preview=true` 不得含“已一并撤回”与 `preview=false` 展示快照列表）；`candidate-batch.test.mjs:176` 仅匹配 `/不能单条撤回/`，连旧的默认兜底文案都能过，未真正断言新文案（`整次撤回运行时保留快照`）。
  2. **缺少“含快照运行中，派生论断/知识被下游消费时仍须 409 阻断”的负例**：`test_snapshot_run_revert_pg.py:102-115` 只测了他人引用保留快照**不阻断**，但未测同一运行里别人消费了派生 Claim 或 KnowledgeEntry 时**仍被阻断**，未能直接回归验证“快照不掩盖其余主体的消费扫描”。
  3. **缺少多项数据库守卫与降级边界测试**：
     - 未测绕过 Python 预检直接提交纯快照撤回被数据库 `revert_originals_consumed` 拒绝；
     - 未测 `kept_public_snapshots` 的非数组（`null`/`{}`）、非字符串 `reason`（`{}`/`123`）、`snapshot_id` 篡改、重复 `receipt_id`、多余键名被数据库拒绝；
     - 未测 `s0_1029` 的 `downgrade()` 在存在 `kept_public_snapshots` 撤回回执时拒绝降级。
  4. **私有快照用例缺 `status` 过滤与实际撤回链路验证**：`test_snapshot_run_revert_pg.py:236-264` 仅以 `setup.admin` 测试了 `visibility='private'`，未测 `status NOT IN ('ok', 'partial')`（不可用状态不遮挡也不阻断），也未实际对含 `visibility='private'` 快照的运行执行整次撤回。
  5. **采纳候选测试未覆盖真实确认单/事件及伪造拒绝**（与 Finding 1 联动）。
- **建议修复**：
  - 在 `xiaopai.test.mjs` 增补 `RunWithdrawalResult` 渲染 `kept_public_snapshots` 的预览与实际结果断言（含 `preview` 不出现过去时“已一并撤回”），在 `candidate-batch.test.mjs:176` 断言新快照说明。
  - 在 `test_snapshot_run_revert_pg.py` 增补：(a) 含快照运行中派生 Claim/Knowledge 被下游消费仍返回 409；(b) 非字符串 `reason` / 非数组 / 篡改 `snapshot_id` / 重复 `receipt_id` 均被触发器拒绝；(c) 私有快照运行整次撤回成功且 `servable_snapshots` 同时排除 `visibility='private'` 与非 `ok`/`partial` 状态；(d) 缺失确认单/事件的伪造 `prepared_by_run_id` 采纳回执被拒；(e) 有历史记录时 `s0_1029` 降级保护报错。

### 5. 前端非 NPI 撤回结果缺少撤回回执号展示，且预览态 `aria-label` 未切换

- **严重程度**：`nit`
- **位置**：`web/src/features/xiaopai/run-withdrawal-result.tsx:11,22`
- **分析与失败场景**：
  - 第 11 行在 `preview={true}` 时 `aria-label` 仍写死 `"保留的公开网页快照"`（对比第 24 行区分 `"拟保留结果"` / `"实际撤回结果"`）。
  - 第 22 行 `if (!value?.npi_changes) return kept;` 在非 NPI 实际撤回结果（`preview=false`）中丢弃了 `value.receipt_id`，用户无法像 NPI 撤回结果（第 37 行）那样看到 `撤回记录 {value.receipt_id}`。
- **建议修复**：
  - `aria-label={preview ? "将保留的公开网页快照" : "保留的公开网页快照"}`；并在 `!preview && value?.receipt_id` 时在 `KeptSnapshots` 底部展示 `<p className="subtle break-all">撤回记录 {value.receipt_id}</p>`。

### 6. NPI 与快照混合运行在 `retained_items` 中的保留原因文案不准确

- **严重程度**：`nit`
- **位置**：`server/pdos_next/domain/projects/npi/withdrawal.py:270-271`（经 `server/pdos_next/core/run_revert.py:153-162` 路由）
- **分析与失败场景**：
  - 若一次项目运行同时含 NPI 操作（如 `work.task.create`）与 `research.snapshot.register`，`run_revert.py:153` 会走 NPI 局部撤回路径（数据库侧 `m3_evidence_run_revert_atom` 走 NPI 早退分支，不会报错）。但 `npi/withdrawal.py:271` 会给快照回执附上通用原因 `"此条属于其他领域，保留原内容及回执，按该领域的撤回规则办理。"`，暗示存在该领域的单独撤回入口，与 P120/P282 不符。
- **建议修复**：
  - 在 `npi/withdrawal.py:270-271` 对 `receipt.operation in KEPT_ON_REVERT` 特判，返回 `"公开网页快照是不可变的公开引用，整次撤回不删除。"`。

### 7. `s0_1029` 触发器允许空数组 `kept_public_snapshots: []` 与 `downgrade()` 判据存在轻微不对称

- **严重程度**：`nit`
- **位置**：`server/migrations/versions/s0_1029_snapshot_run_undo_kept.py:83-88,133-135`
- **分析与失败场景**：
  - 当运行不含快照时，`m3_evidence_run_revert_atom()` 允许回执带 `"kept_public_snapshots": []`（虽然 `run_revert.py:588` 正常不写该键），但 `downgrade()` 检查的是 `result ? 'kept_public_snapshots'`，会连带阻止降级。
  - 另外如摘要所述，纯 `category.knowledge.add` 运行未进 `probe_receipt`，后续若统一将纯知识运行纳入 `m3_evidence_run_revert_atom()`，即可让“无快照运行不得带清单”覆盖全部领域。
- **建议修复**：
  - `downgrade()` 改为 `result ? 'kept_public_snapshots' AND jsonb_typeof(result->'kept_public_snapshots')='array' AND jsonb_array_length(result->'kept_public_snapshots')>0`（或在触发器中对无快照运行直接禁止出现 `kept_public_snapshots` 键）。

---

## 三、复核结论

- **Verdict**：**approve with changes**
- 落地 **Finding 1–4**（4 项 `should-fix`）并跑通新增的前后端测试后，即可收口 D982 / P282。
