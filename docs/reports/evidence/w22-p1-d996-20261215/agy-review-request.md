# D996 复核请求（给 agy）：五项确定性计算移出免资格清单（P281）

Independent review per P276 item 3 (a write-tier change: this NARROWS 小Pai's exemptions). You found D996 in the 12-14 review; Claude decided and implemented it. You did not write it.

Workspace: this worktree (w22-p1, branch w22/p1-figures), UNCOMMITTED on top of a5e616ce. Files:
- server/pdos_next/agent/domain_bindings/private_drafts.py — five computes removed from RULES; DERIVED_COMPUTE_OPERATIONS deleted
- server/pdos_next/agent/domain_bindings/tools.py — the five added to HUMAN_ONLY
- server/pdos_next/agent/skill_packages/{build_execution,change_control,test_verification}.md — tools removed, text says the named person computes on the page and 小Pai only cites existing results; versions bumped (0.1.8-draft / 0.1.7-draft / 0.1.5-draft)
- tests: test_run_revert_coverage.py (HUMAN_ONLY_NOT_EXEMPT), test_p241_reduced_approvals.py, test_h1_exposure_and_rubrics.py (count 47→52), test_p0_tool_surface_and_cache.py, test_work_skill_contracts.py, test_scene_recipes_pg.py (version pins)
- docs/design/2026-10-08-pdos-next-design-confirmation.md — new P281 at the end (revises P270 item 3)

Decision and reasons are in P281. Facts it relies on: build.readiness.compute is refused for any run by builds/service.py validate; the other four go through manufacturing/supply_execution/service.py `_human` (directly or via change/execution `_human` and verification/launch); supply/cost input reads are also `_human`; result and impact reassess the computing person's professional authority. Offline tests touching these skills/registries: 262 passed.

Please check: (1) are the facts right — is there any path where 小Pai could actually run one of the five today (so this would remove a working capability)? (2) does anything else still expose or reference them to the model (registries, facades, command_usage.json, primitive_facades, rubric, scene recipes, automation rules, DingTalk) that should change too; (3) does bumping the three skill versions break anything (qualification digests, enablement, scene recipes, memory procedures); (4) is "move to HUMAN_ONLY" right versus offering a one-confirmation T1 path; (5) test gaps.
Related but out of scope unless you think it must ride along: D935 left other human-only tools still listed as T0 in skills (change.request.create, product.definition.draft, verification.request.create, verification.schedule.propose); say whether that should be a separate item.

Constraints: READ-ONLY except one file: write your report to docs/reports/evidence/w22-p1-d996-20261215/agy-review.md. Do not edit, create or delete any other file, do not stage or commit, do not run alembic or anything that writes to any database, and do not start dev servers.

Deliverable (in that report file): a verdict — "approve", "approve with changes" or "block" — and numbered findings with file:line, severity (blocker / should-fix / nit), the concrete failure scenario, and a suggested fix. Write in Chinese.
