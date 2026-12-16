# D974 实现复核请求（给 agy）

You co-decided the design (agy-design.md here). Claude implemented it; see claude-response-1.md here for the mapping and two deliberate deviations (no Current pointer table; refusal lists fixed demand lines) plus the removal of `reserve()` and two of its tests. Review the IMPLEMENTATION per P276 item 3. You did not write it.

Uncommitted files (on w22/p1-figures head 5549070b; ignore unrelated todo edits):
- server/migrations/versions/s0_1030_build_kit_confirmation.py (new)
- server/pdos_next/domain/builds/{kit.py (new), models.py, schemas.py, readiness.py}, start/{service.py, current.py, rules.py, schemas.py}, operational_facts/service.py
- server/pdos_next/core/{command_handlers.py, service.py, contracts.py, error_catalog.py}; agent/domain_bindings/{tools.py, command_usage.json, project_work_reads.py}; agent/skill_packages/build_execution.md; domain/projects/activity_catalog.py; domain/manufacturing/supply_commitments/service.py; originals/lifecycle/catalog.py
- contracts/{payloads.schema.json, events.json, auxiliary-operations.json}
- web/src/features/builds/{build-kit.tsx (new), build-start.tsx, lib/build-start-view.ts}; web/src/lib/build-kit-view{.ts,.test.ts} (new)
- tests: tests/builds/start/test_kit_confirmation_pg.py (new), tests/builds/test_kit_rules.py (new), tests/builds/kit_support.py (new), tests/builds/start/test_transactions.py, tests/builds/operational_facts/{test_transactions.py, fixtures.py}, tests/change/execution/approved_configuration_continuation_helpers.py, tests/agent/kernel/{test_h1_exposure_and_rubrics.py, test_p0_tool_surface_and_cache.py}
- docs/design/2026-10-08-pdos-next-design-confirmation.md (P283 at the end)

Please check: SQL of the new table/RLS/trigger and the start guard (any start that should pass but is refused, or vice versa; NULL handling of the reservations JSON; the predecessor-chain check); the no-ledger mode and replay of historical managed and unmanaged starts; the 409 paths; whether deleting `reserve()` and its two tests is acceptable; frontend; anything still writing material holds or build-owned occupancies; missing registrations; test gaps.

Constraints: READ-ONLY except one file: write your report to docs/reports/evidence/w22-p0-d974-20261215/agy-review.md. Do not edit any other file, do not stage or commit, do not run tests or anything touching a database, no dev servers.

Deliverable: verdict "approve", "approve with changes" or "block", numbered findings with file:line, severity (blocker / should-fix / nit), failure scenario, suggested fix. Write in Chinese.
