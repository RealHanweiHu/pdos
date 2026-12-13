# D982 第二轮独立复核报告（agy）

- **复核对象**：工作区 `w22-p1`（分支 `w22/p1-figures`）未提交的 D982 修订版，对照 [claude-response-1.md](claude-response-1.md) 逐项复核当前 `git diff` 与新增文件
- **结论**：**approve**

第一轮的 2 项 `blocker` 和主要 `should-fix` 均已实质堵住；Claude 不同意修改的两处（Finding 5.1 与 Finding 4 中 `run_store` 既有 403）经查代码事实与推演理由均成立；`revert_originals_consumed` 知识分支新增的提交期条件与 `s0_1022` 全部 4 个函数离线逐字节往返均未发现新缺陷。仅剩 3 项非阻塞 `nit`（含提交前顺手同步 `tasks/ai-native-integrated-todo.md` D982 的旧证据描述），不影响提交。

---

## 一、第一轮问题逐项验证

1. **Finding 1（`blocker`：条目 + 知识混合运行提交崩溃）— 已彻底堵住**
   - `s0_1022_proposal_item_run_undo.py:111-123` 在 `revert_originals_consumed` 知识分支补入提交期补偿态识别；
   - `s0_1022_proposal_item_run_undo.py:183-186` 改为 `SELECT DISTINCT receipt.subject_type typ, receipt.subject_id id`，消除同一知识谱系多次 `category.knowledge.add` 产生的重复目标；
   - `s0_1022_proposal_item_run_undo.py:239-246` 在 `m3_evidence_run_revert_atom` 的 `FOR original` 循环补入 `category.knowledge.add` 分支，核对 `category_knowledge_current` 指向同事务撤回补偿版本（`e.receipt_id=r.id AND e.xmin=rx`）；
   - 新增实库用例 `test_run_that_also_added_category_knowledge_reverts_both` 覆盖端到端整撤。

2. **Finding 2（`blocker`：`m3_atom_guard` 允许借非条目运行伪造空 `proposal_revisions`）— 已彻底堵住**
   - `s0_1022_proposal_item_run_undo.py:76-87` 在 `proposal_revisions` 撤回分支补齐三项强制前提：`jsonb_typeof(NEW.changed_items) IS DISTINCT FROM 'array'`、`NOT EXISTS(... proposal_item_versions v ... v.receipt_id=r.id)`、以及 `NOT EXISTS(... action_receipts o ... o.agent_run_id=undo_run.id AND o.operation='proposal.item.patch')`。纯 Claim/Link 立项书运行已无法夹带空 `proposal_revisions`。

3. **Finding 3（`should-fix`：同运行先建关联再改写同一条目被误挡）— 已彻底堵住**
   - `proposal_revert.py:40-46` 新增 `ProposalPlan.covers_link(item_id, target_version)`（允许 `first_version - 1 <= target_version <= last.version`），`run_revert.py:223-236` 接入该放行逻辑，且 `test_mixed_claim_link_and_item_run_reverts_together` 已扩充为“建条目 → 建关联 → 同运行再改写该条目”的 5 回执整撤回归。

4. **Finding 4（`should-fix`：T1 人工确认候选报 403）— 理由成立，领域层亦已修妥**
   - 核实 `server/pdos_next/agent/session/run_store.py:328-353` 与 `server/pdos_next/errors.py:22`：在进入 `proposal_revert.prepare` 之前，`prepare_run_revert` 仅对 `evidence.claim.record`、`product.definition.item.patch` 和 NPI 候选放行 `actor_id == run.requester_id` 的回执，其余候选类型（含既有的 `category.knowledge.add` 与本次 `proposal.item.patch`）统一在更早一层抛出 403 `FORBIDDEN_SCOPE`。该行为确实早于 D982 存在且属通用层策略，不在 D982 改动范围内。
   - 同时 `proposal_revert.py:68, 94-95` 已按建议调整为领域层返回 409 `UNDO_BLOCKED_BY_DEPENDENCY`（日后若通用层放开转发即可无缝衔接），并新增 `test_item_a_person_confirmed_from_the_run_refuses_the_whole_undo` 验证零修改整次拒绝。

5. **Finding 5（`should-fix`：三处 DB 守卫偏松）— 5.1 理由成立，5.2 / 5.3 已彻底堵住**
   - **5.1（`LINK_CHANGES` 不禁跨其他运行版本跳跃）**：理由**成立**。该条 `evidence_link` 本身归属被撤回运行 `R1`（`origin='ai_draft'`、`original.agent_run_id=R1`），既不在 `proposal_decisions` 或封存定义中，也不再计入当前文档或 `proposal_sources`（已被后续版本替换）；标记其 `reverted_by_receipt_id=r.id` 不会影响其他运行版本，也不会造成人工值或有效依据静默丢失。且 `s0_1022:177` 已补上 `compensation.xmin = (SELECT x.xmin FROM action_receipts ...)` 同事务绑定；Python 侧 `covers_link`（`first_version - 1 <= target_version`）仍保持更严口径，不构成风险。
   - **5.2（`RUN_CHANGES` 清单完整核对）**：`s0_1022:209-225` 已改为对整个 `r.result->'proposal_item_changes'` 对象做精确 JSONB 等值比对（含 `proposal_id`、`revision`、按 `v.item_id::text` 排序的完整 `items` 及每项 `restored_version`），排序口径与 Python `sorted(..., key=str)` 一致（固定格式小写十六进制 UUID），多余键或伪造字段均被拒。
   - **5.3（`ATOM_REVERT` 原版本自校）**：`s0_1022:58-63` 已逐版核对 `o.actor_id=undo_run.writer_id AND v.origin='ai_draft' AND v.confirmed_by IS NULL AND v.writer_id=undo_run.writer_id AND v.run_id=undo_run.id`；因表约束强制 `origin='ai_draft' => run_id IS NOT NULL` 且其余列均 `NOT NULL`，`NOT (...)` 不存在 SQL 三值逻辑 `UNKNOWN` 逃逸。

6. **Finding 6（`should-fix`：墙钟 `created_at` 改为单调 `revision`）— 已彻底堵住**
   - `proposal_revert.py:98-108` 与 `s0_1022:157-159` 均已改为 `ProposalSubmission.revision >= min(o.subject_revision)`；因提交冻结当前 `revision` 再加 1，运行前提交退回必满足 `< started`，运行后提交必满足 `>= started`。新增参数化用例 `test_returned_proposal_undo_follows_the_submission_order` 覆盖两种顺序。

7. **Finding 8（`nit`：降级保护与往返还原）— 已解决**
   - `s0_1022:267-276` 已仿照 `s0_0986` 加表锁并拒绝在存在 `ai.run.revert` 写入的 `proposal_item_versions` 时降级；离线重建 `s0_1021` 全部 4 个函数并执行 `s0_1022` 升级→降级，所有替换锚点均唯一命中且逐字节还原。

---

## 二、新增改动专项检查（含 `revert_originals_consumed` 知识分支）

重点核查 `s0_1022:111-123` 在 `revert_originals_consumed` 知识分支新增的提交期条件：
- **预检阶段（`ar.revert_receipt_id IS NULL`）**：`e.receipt_id = ar.revert_receipt_id` 恒为 `UNKNOWN`（不为真），新增分支在预检期恒不命中，完全保持原有预检语义（当前条目必须是本次运行的未确认 `ai_draft`）。
- **提交阶段（`ar.revert_receipt_id = r.id`）**：仅当 `category_knowledge_current` 已指向本次撤回回执写入的人工补偿版（`e.receipt_id = ar.revert_receipt_id AND e.origin = 'human'`），且其上一版 `prior`（`version = k.current_version - 1`）确为本次运行的未确认 `ai_draft`（`prior.run_id = bound_run_id AND prior.origin = 'ai_draft' AND prior.writer_id = ar.writer_id AND prior.confirmed_by IS NULL AND prior.receipt_id = ANY(own_receipts)`）时放行。
- **与 `m3_material_atom` 协同**：`s0_0986` 的 `m3_material_atom` 仍在同一提交期独立校验该补偿行（同事务已消费确认、`first_version..NEW.version-1` 区间无外部版本、精确恢复运行前版本或撤回新建谱系、人工署名）。若外部已改过该知识谱系，预检与提交双层均拦截；若混合运行漏撤知识，`m3_evidence_run_revert_atom:241-246` 仍以 `e.receipt_id = r.id AND e.xmin = rx` 拦截。
- **结论**：未发现因第二轮修改引入的新安全漏洞、误拒或 SQL 缺陷。

---

## 三、剩余编号发现（均为 `nit`，不阻塞提交）

### 1. [nit] `tasks/ai-native-integrated-todo.md` 中 D982 的实施与证据记录尚未同步第二轮改动

- **位置**：`tasks/ai-native-integrated-todo.md:2139-2140`
- **严重度**：`nit`
- **具体失败场景**：清单 D982 条目仍停留在第一轮提交前文案（如“两种提交顺序未单列用例”、“共 9 项通过”），与当前实际代码及 [claude-response-1.md](claude-response-1.md) 所述的第二轮补齐结果（已含两种提交顺序、混合知识运行、T1 确认候选，共 15 项通过）不一致。
- **建议修法**：提交前顺手更新 `tasks/ai-native-integrated-todo.md:2139-2140`，同步第二轮修复点与实际通过数，并链接两轮复核记录。

### 2. [nit] 若干次级边界场景与 DB 负例仍无实库自动化测试

- **位置**：`server/tests/categories/preproject/test_proposal_item_revert_pg.py:1-407`
- **严重度**：`nit`
- **具体失败场景**：以下路径当前仅靠静态审阅与既有守卫覆蓋，尚无专门实库断言：① 纯 `proposal.item.patch` 携带私有 `source_refs` 撤回后 `proposal_sources` 与 `private_source_count`/`effective_visibility` 的回退；② 外部有效 `evidence_link`（挂在 `base` 版本或运行版本）阻断撤回；③ 其他当前条目引用本次新建条目阻断 vs 引用本次修改的已有条目不误挡；④ `s0_1022` 数据库守卫对抗负例。
- **建议修法**：不阻塞本次提交；可在后续 D982 剩余 5 类操作收尾或测试加固批次顺手补齐。

### 3. [nit] `m3_evidence_run_revert_atom` 未对称校对混合运行中的 `r.result->'knowledge_changes'` 清单

- **位置**：`server/migrations/versions/s0_1022_proposal_item_run_undo.py:239-246`
- **严重度**：`nit`
- **具体失败场景**：在条目 + 知识混合运行中，`m3_evidence_run_revert_atom` 已校对 `proposal_item_changes` 完整清单以及知识表的真实补偿写入（`e.receipt_id=r.id AND e.xmin=rx`），但未校对回执 JSON 中的 `knowledge_changes`（该字段在 D982 之前亦未在触发器中校对，真实业务状态仍由 `m3_material_atom` 与第 241 行保证）。
- **建议修法**：可选加固项，可在后续知识撤回或统一清单校验整理时补齐，无需为此阻塞 D982。
