# agy implementation review request: P286 platform-configured tenant models (2026-12-17)

Round 3. Your implementation review (`agy-review.md`, block) is applied; see `claude-response-2.md`. Also confirm the new `server/tests/agent/model_configuration/test_platform_models_pg.py`.
Read-only: do not edit any file except your report.

## What to review (uncommitted in this worktree, `git diff` against HEAD `9782d6ee`)
- `server/pdos_next/agent/model_configuration/{host.py,service.py,persistence.py,commands.py,runtime.py}`
- `server/pdos_next/agent/governance/{model_routes.py,skill_qualification.py}`
- `server/pdos_next/domain/my_work/getting_started.py`
- `server/pdos_next/schemas/model_configuration/dto.py`, `server/pdos_next/core/error_catalog.py`
- `web/src/features/settings/model-configuration/connected-settings.tsx`
- tests: `server/tests/agent/model_configuration/test_platform_models.py`, `server/tests/manufacturing/preparation/test_public_protocol.py`
- decision text: P286 at the end of `docs/design/2026-10-08-pdos-next-design-confirmation.md`
- cutover script (not in git, local only): `/Users/huhanwei/Developer/ai-native-R&D-platform/.local/cloud-ai-switch-qwen38-20261215/switch-cloud-qwen38-p286.py` (read it if you can reach that path; otherwise skip and say so).

## Check
1. Each of your design blockers 1-6: resolved, partly, or not, with file:line.
2. Tenant isolation: can any caller obtain another tenant's platform model, or a platform model while its RLS scope cannot see the tenant?
3. Fail-closed behaviour when `PDOS_TENANT_RUNTIME_CONFIG` is set but unreadable, and that tenants without platform models behave exactly as before (digests unchanged).
4. Secret handling: the three pinned-secret comparisons skip only for explicit platform versions.
5. Save path: `plan`, `apply_plan` and the command `prepared` refuse platform-managed tenants, including a disabled baseline.
6. Host-file validation: whitelist and limit equality, connection_id refusal, route cross-checks, failover refusal.
7. Anything missed: other readers of the tenant model that still bypass the store, UI/API contract, tests that should exist.

Number findings with severity (blocker / should-fix / nit), file:line and a concrete fix, then a verdict (approve / approve with changes / block).
Write only `docs/reports/evidence/w22-p286-platform-models-20261217/agy-review-2.md`.
