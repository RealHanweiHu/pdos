# Wave 1 + D749 集成检查点证据（2026-11-24）

- **集成分支与工作树**：`agy/wave1-integration`（`.claude/worktrees/wt-wave1-integration`），从已合入主树收口 + W-D + W-A + W-F 的主线 `b8eb9981` 切出（因主工作区有另一活跃会话正在写入 D757，故未动主工作区，待其提交后可直接快进/变基合回 `pdos-next/design-v1.1`）。
- **单调 Alembic 迁移链**：`s0_0946`（D757，主线）→ `s0_0947`（W-A，原 `s0_0991`）→ `s0_0948`（W-B，原 `s0_0992`）→ `s0_0949`（W-E，原 `s0_0993`）。

## 合入提交顺序

| 顺序 | 赛道 / 来源 | 提交 | 摘要 |
|---|---|---|---|
| 1 | 主树基线（Codex NPI 2.0 / PM） | `5c8ab7c6` | P171 冻结点、D688 智能预填、D689/D446 到期提示、D444/D447 周期与冲突计数（已在 `pdos-next/design-v1.1`） |
| 2 | 主树基线（RFQ P175–P190） | `e6fd4cba` | RFQ 抽取引用投影、第 7–11 轮证据与 D749/D680 记录（已在 `pdos-next/design-v1.1`） |
| 3 | W-D（`codex/hardware-p1-d472-d433`） | `90dc61c0` | D472 试模样件产出批次追踪 + D433 BOM 替代料批准判定（已在 `pdos-next/design-v1.1`） |
| 4 | W-A（`codex/perf-d385-d35`） | `42d51a55` | D385 ① 检索与 8 个 RLS 函数优化 + D35 计划物化优化，迁移重排 `s0_0947`（已在 `pdos-next/design-v1.1`） |
| 5 | W-F（`agy/d748-test-health`） | `b8eb9981` | D748/技能合同/中断引用测试修复 + Next.js 错误边界/404、±8h 时区与知识索引并发 4（已在 `pdos-next/design-v1.1`） |
| 6 | W-B（`claude/d478-answer-outbox`） | `1631adce` | D478 追问答复轮次绑定与 Outbox 持久投递（[P199](../../../design/2026-10-08-pdos-next-design-confirmation.md#p199)），迁移重排 `s0_0948` |
| 7 | W-E（`claude/memory-recipes-d500-d484`） | `52dc1981` | D500 场景记忆配方 + D484 删除个人备忘工具调用副本清扫，迁移重排 `s0_0949` |
| 8 | D749（`claude/d749-proposal-skeleton`） | `d16a2dc1` | P198 立项提案先建骨架、规格参数版本补全（按“先 P190 投影、再 P198 补全”与 W-E `proposal_drafting.md` 合并） |
| 9 | 集成收口与验收修复 | 本提交 | `test_interrupted_citations_pg` / `test_run_continuation` 实测 PG 收口 + `P199` 确认稿 + 整合清单同步 |

## 集成验收结果

- **隔离临时数据库**：`127.0.0.1:55692/pdos_test`（`marker=e67e9731-1f8a-4d43-8460-632db1bffe18`，显式绑定 `TEST_DATABASE_URL`，未读 `.env`，独立应用/认证/派发/属主/AI 角色；验证后停机保留）。
- **全链迁移往返**：`alembic upgrade head (s0_0949) → downgrade base → upgrade head (s0_0949)` 一次通过，见 [migration-roundtrip.log](migration-roundtrip.log)。
- **全仓合同校验**：`tools/validate_contracts.py` 通过（87 operations, 105 events, 70 acceptance IDs）。
- **后端无库回归**：
  - W-F 内核组（`test_context_runtime`、`test_graph_final_turn`、`test_m3_skill_contracts`、`test_bound_read_host`）：**123/123 通过**。
  - W-E 记忆与技能契约组（`test_memory_recipe`、`test_work_skill_contracts`、`test_m3_skill_contracts`、`test_scene_recipe_catalog`、`test_tool_call_copies_schedule`）：**98/98 通过**。
  - P190 + P198 + D500 联合组（`test_spec_parameters`、`test_extracted_spec`、`test_scene_recipe_catalog`、`test_m3_skill_contracts`）：**85/85 通过**。
- **后端隔离 PG + 本地 Temporal 联合检查点（12 个测试文件，64/64 通过）**：
  - W-D：`test_bom_alternate_approvals_pg`（1/1）、`test_disposition_outcome_pg`（5/5）
  - W-A：`test_authority_query_cache_pg`（1/1）、`test_activation_read_cost_pg`（3/3）
  - W-B：`test_answer_outbox_pg`（4/4，含真实 Temporal、`os._exit(47)` 与租约重试）
  - W-E：`test_scene_recipes_pg`（5/5）、`test_tool_call_copies_pg`（11/11，含 `s0_0949` 往返）
  - W-F：`test_public_temporal_domain`（2/2）、`test_run_continuation`（19/19）、`test_interrupted_citations_pg`（4/4）
  - D749 + P190：`test_spec_parameters_pg`（4/4）、`test_extracted_spec_pg`（5/5）
- **前端全量校验**：
  - `tsc --noEmit`：**0 errors**
  - `eslint --max-warnings 0`（8 个新增/改动文件）：**0 errors, 0 warnings**
  - 11 套关联 `.mjs` 套件合跑：**137/137 通过**（含 `project-work.test.mjs` `Asia/Shanghai` + `America/Los_Angeles` 双时区验证）
- **代码风格**：本次新增/重排的 11 个 Python 文件 `ruff check` **All checks passed**。
