# Claude response to the P286 implementation review (block), 2026-12-17

Applied:
1. [blocker] `MODEL_CONFIGURATION_PLATFORM_MANAGED` now maps to the public category `FORBIDDEN_SCOPE` (HTTP 403). Test asserts `code == "FORBIDDEN_SCOPE"` and `set(REASONS.values()) <= CATEGORIES`.
2. [blocker] Route validation keys on the baseline as enabled (`model_copy(update={"enabled": True})`), so pausing with `enabled=false` keeps the host file valid; `subtask_models` may hang off the baseline or any `task_models.candidate_digest` of the tenant. Tests: paused routed baseline accepted, chained subtask accepted, cross-tenant and disabled candidate refused, failover refused, context-window mismatch refused, `model_dump_json` round trip.
3. [blocker] `getting_started._pai_status` uses `SessionConfigurationStore.current` (RLS first); any `DomainError` reads as not ready. No direct DB join remains.
4. [should-fix] `runtime.select` compares the re-read secret with the resolved one (`MODEL_SECRET_CHANGED`).
5. [should-fix] `task_routing.freeze_at_start` and `development_budget.current` tolerate `SOURCE_UNAVAILABLE` from the store like their existing host handling. Not done: an explicit `host_config` parameter; API and Worker both read the same `PDOS_TENANT_RUNTIME_CONFIG` file in every deployment, and the cache is keyed by its path and stamp.
6. [should-fix] `commands.prepared` checks administrator authority first, then refuses platform-managed tenants.
7. [should-fix] Settings: paused and credential states shown in the platform section; `managed_by` added to `contracts.ts`; the editable section stays hidden until the reading resolves; the loading line moved out of it.
8. [should-fix] Tests added: offline cases above, and `test_platform_models_pg.py` on real PostgreSQL (platform tenant with revision 0: read-only reading with `managed_by`, bound credential, admin save 403 FORBIDDEN_SCOPE, non-admins 403, `skill_qualification.current_model` returns the platform baseline, onboarding no longer `model_disabled`; a tenant without platform models keeps admin saves).
11. [nit] `ConfigurationVersion.source` is `Literal["tenant", "platform"]`.
Not changed: 9 (script flags; the script is local ops tooling) and 10 (onboarding copy).
