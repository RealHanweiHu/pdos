# D692 测试结果（2026-11-22，隔离库 pdos_test，迁移 head s0_0943）

## PG 与无库测试

```
pytest -v tests/agent/memory/test_memory_m3_pg.py tests/agent/memory/test_memory_m3_rules.py tests/quality/effectiveness/test_capa_effectiveness_pg.py tests/core/test_trusted_source_work.py::test_migration_matches_orm_and_test_guard
tests/agent/memory/test_memory_m3_pg.py::test_fixed_rule_routes_fact_to_the_owner_and_practice_to_signals_only PASSED
tests/agent/memory/test_memory_m3_pg.py::test_personal_route_is_a_proposal_card_until_the_owner_adopts_it PASSED
tests/agent/memory/test_memory_m3_pg.py::test_team_route_waits_for_a_confirmed_scope_note PASSED
tests/agent/memory/test_memory_m3_pg.py::test_fact_route_can_be_forwarded_to_the_object_owner PASSED
tests/agent/memory/test_memory_m3_pg.py::test_ai_identity_cannot_write_review_items_or_decisions PASSED
tests/agent/memory/test_memory_m3_pg.py::test_object_revision_flags_referencing_notes_deterministically PASSED
tests/agent/memory/test_memory_m3_pg.py::test_change_effectivity_flags_notes_on_the_changed_product PASSED
tests/agent/memory/test_memory_m3_pg.py::test_departed_author_hands_review_to_the_object_owner PASSED
tests/agent/memory/test_memory_m3_pg.py::test_procedural_summary_yields_a_candidate_and_adoption_only_names_a_draft PASSED
tests/agent/memory/test_memory_m3_pg.py::test_distillation_trigger_is_held_while_the_skill_is_a_draft PASSED
tests/agent/memory/test_memory_m3_pg.py::test_closed_issue_prefills_a_knowledge_candidate_its_owner_confirms PASSED
tests/agent/memory/test_memory_m3_pg.py::test_nobody_but_the_system_rule_can_write_a_prefill_item PASSED
tests/agent/memory/test_memory_m3_rules.py::test_b6_is_closed_by_default PASSED
tests/agent/memory/test_memory_m3_rules.py::test_t27_entry_check_only_hints_and_never_changes_the_notes PASSED
tests/agent/memory/test_memory_m3_rules.py::test_entry_check_drops_a_judge_quote_not_in_the_passage_and_flags_unreadable PASSED
tests/agent/memory/test_memory_m3_rules.py::test_entry_check_reports_conflict_with_the_current_object_value PASSED
tests/agent/memory/test_memory_m3_rules.py::test_cadence_priority_and_budget_pause_order PASSED
tests/agent/memory/test_memory_m3_rules.py::test_t28_residency_only_suggests_and_admin_sees_a_count PASSED
tests/agent/memory/test_memory_m3_rules.py::test_usage_rows_are_read_from_run_versions PASSED
tests/agent/memory/test_memory_m3_rules.py::test_t22_a_single_case_is_only_a_case_record_with_locked_conditions PASSED
tests/agent/memory/test_memory_m3_rules.py::test_t25_t26_root_sources_counted_once_and_xiaopai_output_is_not_a_source PASSED
tests/agent/memory/test_memory_m3_rules.py::test_distillation_skill_is_registered_as_a_draft_only PASSED
tests/agent/memory/test_memory_m3_rules.py::test_drafting_rules_and_deterministic_rule_are_separate PASSED
tests/agent/memory/test_memory_m3_rules.py::test_next_draft_version PASSED
tests/agent/memory/test_memory_m3_rules.py::test_prepare_skill_and_prompt_drafts_without_activation PASSED
tests/agent/memory/test_memory_m3_rules.py::test_fanout_starts_only_for_memory_events PASSED
tests/agent/memory/test_memory_m3_rules.py::test_correction_routes_follow_both_kinds_of_category PASSED
tests/agent/memory/test_memory_m3_rules.py::test_issue_closure_rule_is_deterministic_and_listens_to_the_real_close_event PASSED
tests/agent/memory/test_memory_m3_rules.py::test_closure_prefills_without_the_skill_gate_or_a_dispatch_port[capa.effectiveness_decided] PASSED
tests/agent/memory/test_memory_m3_rules.py::test_closure_prefills_without_the_skill_gate_or_a_dispatch_port[issue.closed] PASSED
tests/agent/memory/test_memory_m3_rules.py::test_a_stopped_closure_rule_prefills_nothing PASSED
tests/agent/memory/test_memory_m3_rules.py::test_t25_one_root_per_artifact_and_t26_xiaopai_output_is_not_evidence PASSED
tests/agent/memory/test_memory_m3_rules.py::test_prefill_is_a_case_record_locked_to_model_build_and_condition PASSED
tests/agent/memory/test_memory_m3_rules.py::test_prefill_without_a_person_uploaded_original_cannot_be_confirmed PASSED
tests/agent/memory/test_memory_m3_rules.py::test_prefill_with_an_unlocked_condition_cannot_be_confirmed PASSED
tests/quality/effectiveness/test_capa_effectiveness_pg.py::test_the_action_executor_cannot_decide_effectiveness PASSED
tests/quality/effectiveness/test_capa_effectiveness_pg.py::test_extend_then_effective_closes_in_the_same_transaction PASSED
tests/quality/effectiveness/test_capa_effectiveness_pg.py::test_ineffective_returns_to_actioning_and_a_new_root_cause_round_runs PASSED
tests/core/test_trusted_source_work.py::test_migration_matches_orm_and_test_guard PASSED
================== 39 passed, 2 warnings in 810.52s (0:13:30) ==================
```

另行通过：tests/categories/preproject/test_review_fixes.py::test_actual_owner_and_definers_are_non_superuser（1 passed）；无库 test_memory_m3_rules.py + tests/agent/kernel/test_graph.py（44 passed）。

## 迁移

- s0_0942 → s0_0943 → s0_0942 → s0_0943 往返通过；降级后三条 CHECK 不再含 distillation，升级后恢复。
- 函数 memory_prefill_issue_lesson 属主 pdos_next_owner、SECURITY DEFINER；pdos_next_app 可执行，pdos_agent、pdos_next_dispatch 不可。
- 测试后库里有 4 条 distillation 复核项时，降级被守卫拒绝（Memory lesson prefill requires s0_0943），版本仍为 s0_0943。

## 前端

- node --test：src/app/api/route-memory.test.mjs、src/features/my-work/**、src/features/settings/**，69 passed。
- npx tsc --noEmit -p .：通过；eslint（改动的三个文件）：通过。
