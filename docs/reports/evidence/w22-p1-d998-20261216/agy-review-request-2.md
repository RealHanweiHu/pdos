# D998 复核请求（给 agy）：六项本人新建操作移出技能包（P284）

Per P276 item 3 (narrows what 小Pai sees). Round 2. Your round-1 verdict was block (agy-review.md); fixes are in claude-response-1.md (now seven operations incl. work.plan.propose, plus work_management and field_feedback skills, verification_candidates.py and its test, rubric). Claude decided under the "决策权" section: make them HUMAN_ONLY and rewrite the skills (P284 at the end of docs/design/2026-10-08-pdos-next-design-confirmation.md explains why not T1 candidates). You did not write it.

Uncommitted changes (w22-p1; D974 files in the same worktree are a separate, already-reviewed item — ignore them):
- server/pdos_next/agent/domain_bindings/{tools.py (HUMAN_ONLY +6), generic_candidates.py (PENDING_CANDIDATE_LIMIT 12 -> 6), command_usage.json (limits/sources for the six)}
- server/pdos_next/agent/skill_packages/{change_control.md 0.1.8-draft, test_verification.md 0.1.6-draft, quality_issue.md 0.1.5-draft}
- tests: test_h1_exposure_and_rubrics.py, test_h2_dry_run_verifier.py, test_p0_tool_surface_and_cache.py, test_work_skill_contracts.py, test_scene_recipes_pg.py

Please check: (1) is any of the six actually usable by 小Pai today through any path (candidate bridges, verification_candidates, progress intake, automations, DingTalk, NPI fallback) so that HUMAN_ONLY would remove a working capability? (2) Are the skill rewrites consistent (no remaining instruction to create issues/CAPAs/change requests/requests/schedules; eval case type rename "测试失败分诊" acceptable?) (3) Anything else that must change (rubric, scene recipes, figures, my_work, UI hints that tell users to "ask 小Pai to create")? (4) Is "HUMAN_ONLY" right versus wiring T1 candidates now?

Constraints: READ-ONLY except one file: write your report to docs/reports/evidence/w22-p1-d998-20261216/agy-review-2.md. No other edits, no staging/commits, no tests or database access, no dev servers.

Deliverable: verdict "approve", "approve with changes" or "block", numbered findings with file:line, severity, failure scenario, fix. Chinese.
