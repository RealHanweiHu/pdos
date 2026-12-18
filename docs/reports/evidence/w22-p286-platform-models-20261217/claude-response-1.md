# Claude response to the P286 design review (2026-12-17)

All six blockers and the actionable should-fix items were applied before the implementation review:

1. Host plumbing: platform models are read from the same `PDOS_TENANT_RUNTIME_CONFIG` file that `runtime_ports` uses (API and Worker), through a cached `TenantRuntime` (`persistence._RUNTIMES`). A configured but unreadable file fails closed (`SOURCE_UNAVAILABLE`); only the onboarding readiness card treats that as "not ready". No ad-hoc fallback to administrator versions.
2. RLS: `SessionConfigurationStore.current` selects the tenant head under the caller's RLS first and returns the platform baseline only after that; `evaluated_version` checks the head is visible (`_tenant_visible`) before returning a platform candidate.
3. Direct DB readers: `task_models_reading` uses the store's version; `skill_qualification.current_model` no longer short-circuits on revision 0; `getting_started._pai_status` uses the platform baseline.
4. Secrets: explicit `ConfigurationVersion.source == "platform"` (`.platform`); the three comparisons (`model_routes`, `service.reading`, `runtime._config`) skip only for it; availability and mid-resolve rotation checks remain.
5. `connection_id` is refused on `PlatformModel`.
6. `enabled` kill-switch on `PlatformModel`; `refuse_platform_managed` in `ConfigurationService.plan`, `apply_plan` and `commands.prepared` (baseline present, enabled or not).
7. Validation: exact whitelist match plus secret slot, `context_window_tokens` and `max_output_tokens` equality with the whitelist row (capped at 32768), routes under a platform baseline must use its digest, platform candidates must be current and enabled, cross-tenant candidate ids refused, failover to platform versions refused (failover is not used at runtime yet).
8. Secret slot pinning / tracing: not done; documented in P286 (one slot per protocol, routine rotation does not interrupt runs).
10. `managed_by` returned only when platform-managed (tenant responses unchanged); `created_by` is `None` for platform versions; fixed epoch; settings page shows a read-only platform section and hides connection switching.
11. P286 text extended with these rules.
12. Host cache stamp includes `st_ino`.
Not done: pricing structural validation beyond existing `Pricing` checks; slot-reference pinning (finding 8).
