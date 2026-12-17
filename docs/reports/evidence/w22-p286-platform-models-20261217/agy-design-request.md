# agy design review request: P286 platform-configured tenant models (2026-12-17)

You are reviewing a design, not code yet. Read-only: do not edit any file except your report.

## Context
- Decision record: `docs/design/2026-10-08-pdos-next-design-confirmation.md`, section P286 (end of file). Also read P235 and P285 there.
- Today a tenant's baseline model and every tier candidate (`task_models`/`subtask_models` in the host runtime config) must be a DB `model_configuration_versions` row written by a named tenant admin through preview -> confirm (`kernel_model_configuration_atom` in `server/migrations/versions/s0_0719_model_configuration.py`). The user decided (12-17) the model must be configured by the platform in the backend, with no human confirmation.
- Proposed: host config `HostConfiguration` (`server/pdos_next/agent/model_configuration/host.py`) gains `platform_models`; `SessionConfigurationStore.current` (`persistence.py`) returns a platform baseline when one exists for the tenant; `evaluated_version` resolves platform candidates; platform versions get a deterministic id/digest with a "platform" source marker and do not pin the KMS secret version (current secret read at call time); settings page read-only when platform-managed.

## Read at least
- `server/pdos_next/agent/model_configuration/{host.py,persistence.py,service.py,commands.py}`
- `server/pdos_next/agent/governance/{model_routes.py,task_routing.py,policy.py,skill_qualification.py,development_budget.py}`
- the settings page for 小Pai与模型 under `web/src/features/settings/` (find it by grepping `model.configuration`).

## Answer
1. Is the host-config approach sound versus writing platform rows into the DB? Anything that silently depends on a DB row existing (FKs, SQL functions, receipts, ledgers, qualification tables keyed by `provider_version`, failover routes, research/rerank, DingTalk, scheduled automations)?
2. Secret semantics: is dropping the secret version from the platform digest safe? Where would a rotated key now go unnoticed, and is that acceptable?
3. Precedence: platform baseline overrides an admin-confirmed DB version. Any in-flight run, budget or qualification hazard at the switch moment?
4. Validation rules the host loader must enforce (one baseline per tenant, whitelist + price card match, key uniqueness, metadata/whitelist field equality, tenant scoping).
5. Anything in the decision text that is wrong or missing.

Write findings numbered, each with severity (blocker / should-fix / nit), file:line evidence and a concrete fix, then a verdict (approve / approve with changes / block).
Write only `docs/reports/evidence/w22-p286-platform-models-20261217/agy-design-review.md`.
