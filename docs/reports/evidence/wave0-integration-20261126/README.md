# Wave 0 三线合流与干净基线建立检查点（2026-11-26）

- **主线分支**：`pdos-next/design-v1.1`
- **Alembic 迁移链头**：`s0_0949_memory_tool_call_copies.py`（单调链 `s0_0946` D757 → `s0_0947` W-A → `s0_0948` W-B D478 → `s0_0949` W-E D484）
- **决策记录序号对齐**：`P198`（D749）→ `P199`（D478）→ `P200`（D712 + D725①）→ `P201`（D757 第二步）→ `P202`（P0-1 工具面瘦身与保缓存清理）→ `P203`（P0-2 原生正文优先与业务安全流式）→ `P204`（P0-3 声明式提示词能力与 `2.0.0-p0-draft`）

## 一、合流提交与清理

| 顺序 | 来源 | 提交 | 摘要 |
|---|---|---|---|
| 1 | 主线 A 线未提交收口 | `e3a48e59` | D681 工具参数校验失败与领域拒绝重试计数分离（`tool_failures.py`，25/25 通过） |
| 2 | 独立工作树 C 线收口 | `56bf7ecf` | P0 Agent Harness（`P202`、`P203`、`P204`，48 文件） |
| 3 | 合入 B 线（Wave 1 + Wave 2） | `3668f55a` | 合入 `agy/w2-d712-d725`（含 W-B D478/P199、W-E D500/D484、D749/P198、W-I 契约与前端扫雷、W-H D767/D675/D35 `<2s`、W-G D712 第一批/D725①/71 项 `when`），解决 `design-confirmation.md` P199–P201 编号顺序 |
| 4 | 合入 C 线（P0 Harness） | `97e383e2` | 零冲突合入 `agy/p0-agent-harness`（`change_control.md` 与 `quality_issue.md` 同时保留 D500 `x-memory` 与 P202 `tool_group`） |
| 5 | 集成回归修复与文档同步 | 本提交 | 修复合流发现的 5 类问题（见第二节），同步唯一清单与设计索引 |

- **已清理合并工作树与临时分支**：`wt-wave1-integration`、`wt-w2-polish-contracts`、`wt-w2-d675-d767`、`wt-w2-d712-d725`、`p0-agent-harness` 及失效的 `wt-merge`（5 条分支均先经 `git merge-base --is-ancestor` 核实已完全合入 `HEAD`）。

## 二、合流检查点发现并修复的问题

1. **D675 漏登历史 ACL（产品缺陷）**：`server/pdos_next/agent/session/conversation_acl.py` 补登 `my_work.read` 进 `CURRENT_ONLY`（个人跨项目待办随实时状态变化，后续轮次重查，不作为静态历史依赖缓存），修复 `test_conversation_acl.py`。
2. **D500 技能摘要在基类/领域目录间漂移（产品缺陷）**：`server/pdos_next/agent/kernel/skills.py` 将 frontmatter `x-memory` 统一折入 `context_schema["x-memory"]`，`domain_bindings/skill_catalog.py` 仅做 `validate_recipe` 校验不改键位，保证基类 `SkillCatalog` 与领域 `SkillCatalog` 计算的技能资格摘要一致，修复 `test_context_x3_capacity.py::test_default_skill_digests_follow_the_selected_prompt`。
3. **CSS Module 不纯选择器导致 Next.js 生产构建失败（构建缺陷）**：`web/src/features/projects/project-work.module.css:247` 将顶层 `:global(.workspace-group-head) > svg` 收敛为 `.taskList :global(.workspace-group-head) > svg`。
4. **P202 + D675 合并后工具面与技能组契约同步**：
   - 零技能常驻工具数由 `43` 收敛为 **`37`**（P202 门控 6 项 `calc.*` + `work.reference.checklist.read`，D675 新增 `my_work.read`），现行 `1.5.1-grounded-reply-draft` 固定准入估算 **`17,694 tokens`**（较此前 ~22,355 下降约 4,661 tokens）；同步 `test_field_feedback_source_contract.py`、`test_role_native_source_contract.py`、`tools/tests/test_xiaopai_context_admission.py`。
   - `test_verification_candidates.py` 改用 `binding_operations(catalog, [skill_source])` 对齐 P202 `test_verification` 技能分组披露。
   - `test_context_layout.py` 为多轮读操作返回差异载荷以兼容 D685 连续空读早停。
   - 5 个 `calc.*` PG 测试文件（`test_read_proof_transactions.py`、`test_m3_spec_compare_pg.py`、`test_private_spec_compare_pg.py`、`test_m3_definition_diff_pg.py`、`test_private_analysis_pg.py`）在 `ModelBinding.loaded_skills` 补齐归属 `SkillBinding` 以适配 P202 技能门控（待隔离 PG 复跑验证）。

## 三、已完成验证

- **全仓契约**：`tools/validate_contracts.py` 通过（87 operations, 105 events, 70 acceptance IDs）；`tools/export_contracts.py` 核对 151 项 payload schema 与 OpenAPI 路由无漂移。
- **后端无库与契约回归**：
  - 核心 25 个内核/契约测试文件 + 4 个 `calc` 单测文件：`635 passed`。
  - 合流修复专项 10 文件（`test_conversation_acl`、`test_context_x3_capacity`、`test_architecture`、`test_m3_skill_contracts`、`test_work_skill_contracts`、`test_scene_recipe_catalog`、`test_field_feedback_source_contract`、`test_role_native_source_contract`、`test_verification_candidates`、`tools/tests/test_xiaopai_context_admission`）：**217/217 通过**（含 `ruff check` 0 errors）。
  - 218 个 `tests/agent/` + `tests/originals/` 无库扫描：`3,590 passed`，识别出上述 5 类合流问题并全部修复；另记录 6 个合流前即存在桩字段漂移的旧无库测试（`test_work_candidate_terminal.py`、`test_plugin_graph_waits.py`、`test_assistant_depth_integration.py`、`test_context_correction_start.py`、`test_context_x3_full_disclosure.py`、`test_retrieval_feedback.py`，均属此前 D740/`daily_reply`/`1.5.1`/D632 引入的旧测试桩漂移，留作 Track C2 顺手清理）及沙箱限制项（`evidence_processing` 需 `ps`、研究 HTTP/PDF 需网络或容器）。
- **前端校验与 `3038` 预览构建**：
  - `cd web && pnpm exec tsc --noEmit`：0 errors。
  - `eslint --max-warnings 0`（合流涉及 10 个 `.tsx` 文件）：0 errors, 0 warnings。
  - `node --test`（`xiaopai`、`memory-usage`、`answer-knowledge`、`project-work`、`my-work` 等 6 套关联测试）：全部通过（含 `project-work.test.mjs` 30/30）。
  - 离线生产构建 `.local/personal-preview/work-release/web` 成功并已原子切换（`BUILD_ID=aYYm_nPlDMnoKhnlYa5M_`）。

## 四、因本机 Docker 未启动暂停的验证项（恢复条件明确）

> 检查时本机 Docker Desktop 守护进程未运行（`docker.sock` 不可连），Postgres.app 仅装有 PG 14 且无 `pgvector`。按 `AGENTS.md` 暂停依赖 Docker 的两项，**不宣称合流后 PG 整链已复验通过**：

1. **隔离 PG 16 + `pgvector` 合流检查点与 `s0_0001 ↔ s0_0949` 迁移往返**（含刚改完的 5 个 `calc.*` PG 测试及 18 套合流 PG 套件）：启动 Docker Desktop 后运行一键脚本即可完成验证并自动销毁临时容器：
   ```bash
   server/.venv/bin/python /Users/huhanwei/.gemini/antigravity/brain/fa40698e-8216-402e-8118-e667d9ecd03a/scratch/run_wave0_pg_checkpoint.py
   ```
2. **个人预览库升级与重拉**（当前 `status.json` 仍停在 `s0_0942`，容器 `pdos-next-test-20261002-aeefa3f6` 端口 `51797` 未运行）：启动 Docker Desktop 与预览容器后，用预览库的 `MIGRATION_DATABASE_URL` 执行 `alembic upgrade head` 升至 `s0_0949`，再按 `.local/personal-preview/` 脚本启动 API、Worker 与已构建好的 `3038` Web。
