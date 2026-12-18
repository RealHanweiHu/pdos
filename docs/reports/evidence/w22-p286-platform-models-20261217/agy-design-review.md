# agy Design Review: P286 Platform-Configured Tenant Models (2026-12-17)

**Verdict: Approve with changes**

The core architecture—declaring platform-managed tenant baselines and candidates in server-owned `HostConfiguration` (`platform_models`) instead of synthesizing DB `model_configuration_versions` rows—is sound. No external table has a foreign key to `model_configuration_versions`, and avoiding fake principals preserves the `principals.kind IN ('human','agent')` and `kernel_model_configuration_atom` invariants without a schema migration.

However, the current design leaves **6 blockers** (silent DB-row assumptions, missing host-config plumbing on runtime sessions, an RLS bypass hazard, a secret-comparison failure mode, a `connection_id` split-brain, and a kill-switch/resurrection gap) plus **5 should-fix** and **2 nit** items that must be resolved before or during implementation.

---

## Direct Answers to Review Questions

### 1. Host-config vs DB rows & silent DB-row dependencies
- **Soundness**: Host-config is the right choice. `model_configuration_versions` has `FOREIGN KEY (tenant_id, created_by) REFERENCES principals (tenant_id, id)` (`server/migrations/schema_s0_0719.py:5`), FORCE RLS requiring `kernel_admin_authorized() AND created_by = scope_actor()`, and the deferred constraint trigger `kernel_model_configuration_atom` requiring a full T1 confirmation + receipt + audit + outbox atom (`server/migrations/versions/s0_0719_model_configuration.py:50-88`, updated in `s0_0938_tenant_model_settings.py:50-66`).
- **No external FKs**: No other table references `model_configuration_versions`. Legacy tables (`runs`, `qualifications`, `model_invocations`, `model_budget_reservations` in `server/pdos_next/core/models.py:539,566,934,958`) store `provider_version` as `VARCHAR(160)` strings with no FK. Active `AgentGateway` runs bind `route.version = version.metadata.model_version` and `route.configuration_digest = version.binding_digest` (`server/pdos_next/agent/governance/model_routes.py:130,147-148`).
- **Unaffected subsystems**:
  - `research` (`server/pdos_next/agent/research/runtime.py`) and `rerank` (`server/pdos_next/agent/enterprise_search/embedding_rerank.py`) are already host-config-only and resolve `secret_arn` directly.
  - `embeddings` (`embedding_profiles.py` / `embedding_provider.py`) use `ManagedConnection` (`connection_id`) and do not read `SessionConfigurationStore`.
  - `automation_service_start(uuid)` SQL function (`server/migrations/schema_s0_0791.py:4`) does not query `model_configuration_*`.
- **Broken / silently dependent paths** (detailed in Findings 1–4, 9):
  - `SessionConfigurationStore` receives no `HostConfiguration` on Worker (`model_routes.py`), HTTP run start (`session/api.py`), DingTalk (`integrations/dingtalk/admission.py`), manual/scheduled Automations (`domain/automations/runtime.py`, `service_runtime.py`), `policy._model_matches_qualification`, `skill_qualification` reads (`management_api.py`), `development_budget.current`, and `getting_started`.
  - `commands.py:163` (`task_models_reading`) crashes with `AttributeError` when `actual.version_id` is not in `model_configuration_versions`.
  - `skill_qualification.py:151-152` (`current_model`) short-circuits to `None` when `head.revision == 0`, breaking skill qualification and P165 `exempt_view` for platform-only tenants.
  - `getting_started.py:125-131` (`_pai_status`) queries `ModelConfigurationVersion` directly, permanently reporting `"小Pai 暂未开通"` for platform-only tenants.
  - `model_routes.py:117`, `service.py:289`, `runtime.py:58` fail closed on `secret_digest(secret) != secret_digest(version.secret)`.
  - `FailoverRoute` (`host.py:225-240`) is omitted from P286 even though it mirrors `EvaluatedModel`.

### 2. Secret semantics: dropping secret version from the platform digest
- **Mostly safe, with two caveats**:
  - **What stays safe**: Revoking/deleting a KMS key still fails closed immediately on the next call (`secret is None or not secret.available` in `model_routes.py:114-119`), mid-resolve rotation is still caught (`model_routes.py:126-129`), and tenant/protocol scoping in `current_secret()` (`service.py:109-117`) is unchanged.
  - **Where a rotated key now goes unnoticed**:
    1. *Across turns/retries of an in-flight multi-turn `AgentRun`*: Turn 1 can execute on KMS key `v1` and Turn 2 on `v2` without triggering `VERSION_CONFLICT`, because `ProviderRoute.digest` (`providers/types.py:120-149`) hashes `configuration_digest` and excludes credentials. For routine same-account key rotation this is acceptable and desirable (avoids killing live conversations or breaking `task_models` digests).
    2. *Between `RuntimeConfiguration.select()` and `currentness()`* (`runtime.py:115,156`): rotation between permit selection and dispatch goes unnoticed (revocation is still caught).
    3. *Forensic attribution & secret-slot repointing*: Previously, `model_configuration_versions` persisted `(secret_reference, secret_version)`. For platform versions, neither `binding_digest` nor the call ledger records which KMS key version served a call—meaning if ops accidentally rotates a key to a different billing tier/account (e.g., different data-retention terms at the same `base_url`), it is invisible in run records. Furthermore, dropping `secret_version` does not require dropping the static **slot identity** (`slot.reference`); pinning `slot.reference` (or logging non-secret `secret_version` UUID in call observability) preserves slot-change detection without breaking key rotation (see Finding 8).
  - **Critical implementation trap**: The secret-version comparison bypass MUST key on an explicit `platform` source flag, never `version.secret is None` (see Finding 4).

### 3. Precedence hazards at the switch moment (DB → platform, and platform → DB)
- **In-flight runs (DB → platform)**: Safe by construction *if* `binding_digest` includes the `"platform"` source marker (`D_plat != D_db` even with identical metadata). `model_routes.py:90` (`decision.baseline_digest != version.binding_digest`) and `gateway.py:377` (`prior_route != route.digest`) immediately halt in-flight runs at the next model/tool/write boundary with `VERSION_CONFLICT`. In-progress HTTP calls settle against their already-claimed `cost_lease` / `RateCard`.
- **API / Worker skew**: If API and Worker do not observe the updated `tenant-runtime.json` simultaneously (multi-host rollout or non-atomic write), newly created runs freeze `D_plat` on API and fail with `VERSION_CONFLICT` on Worker (or vice versa).
- **Orphaned `task_models` / `subtask_models` on cutover**: Because `D_plat != D_db`, existing `task_models` entries still referencing `D_db` silently stop matching (`task_routing.py:110` returns `[]`), degrading all `fast`/`reasoning` tasks back to `standard` without error unless validated at load time (see Finding 7).
- **Skill qualification**: `TenantSkillEnablement` keys on `model_identity(metadata)` (`qualification_binding.py:16-35`), which excludes `binding_digest` and credentials. Moving DB → platform with *identical* `ModelMetadata` preserves existing T0 qualifications and `kernel_skill_quality_counts` windows seamlessly; changing model or `openai_reasoning_effort` marks qualifications stale and forces re-review (as intended).
- **Budget**: `ValidationBudget` is per-requester; in-flight reservations settle on their claimed `RateCard`. Only `development_budget.current()` (`development_budget.py:19-38`) depends on `SessionConfigurationStore.current` and must see the platform baseline immediately.
- **Two real hazards at switch time**:
  1. *In-flight T1 confirmation race*: An admin who previewed `model.configuration.save` seconds before ops enables a platform baseline can still submit `apply` unless BOTH `plan` and `apply_plan` reject platform-managed tenants (Finding 6).
  2. *Reverse switch / kill-switch resurrection*: Without `enabled: bool` on `PlatformModel`, removing a platform baseline to disable AI silently resurrects an old `enabled=True` DB version and re-enables admin editing (Finding 6).

### 4. Host loader validation rules
See Findings 5, 6, 7, 12, 13 for full details. At minimum, `HostConfiguration` must enforce:
1. Bounded `PlatformModel` schema (`ClosedDTO`: `tenant_id`, `key` pattern/length, `baseline: bool`, `enabled: bool`, `metadata: ModelMetadata`, **`metadata.connection_id is None`**).
2. At most one `baseline=True` per `tenant_id`.
3. Unique `(tenant_id, key)` and unique derived `version_id` and `(tenant_id, binding_digest)` across `platform_models`.
4. Exact tenant-scoped whitelist match in `self.models` on `(tenant_id, protocol, base_url.rstrip("/"), model, model_version)` (preferring exact `base_url` equality to avoid `ProviderRoute.digest` drift).
5. Structural pricing validity on the matched `ModelHost.pricing` (`tzinfo` present, `verified_at < valid_until`, `output_cap_covers_all_billing is True`, `covers_all_fees is True`—without checking wall-clock `now()` at load time so one expired card does not brick the entire host file).
6. Metadata/whitelist field consistency: `metadata.max_output_tokens <= matched.max_output_tokens` (or exact match when `<= 32768`, since `model_routes.py:136` overwrites `route.max_output_tokens` with `ModelHost.max_output_tokens`) and `metadata.context_window_tokens == matched.context_window_tokens` (preventing silent 32k fallback).
7. Cross-reference integrity for `task_models`, `subtask_models`, `failover_routes` against `platform_models`: forbid cross-tenant `configuration_id`, reject digest mismatch or disabled target when `configuration_id` matches a `PlatformModel`, and reject orphaned `task_models.main_digest` for tenants with a platform baseline.

### 5. Decision text (P286) issues
See Finding 11 for the complete list of inaccuracies, missing specs, and missing acceptance criteria in `docs/design/2026-10-08-pdos-next-design-confirmation.md:4503-4522`.

---

## Numbered Findings

### 1. [blocker] `SessionConfigurationStore` and `evaluated_version` lack `HostConfiguration` on nearly all runtime paths
- **Evidence**:
  - `server/pdos_next/agent/model_configuration/persistence.py:93-126` (`SessionConfigurationStore` only holds `self.session`; `evaluated_version` only receives `(session, tenant_id, choice)`).
  - `server/pdos_next/api.py:996,1029,1044,1074` are the **only** 4 places in the entire codebase that set `session.info["model_configuration_secrets"]`.
  - Every other runtime caller opens a plain `tenant_session` / `category_transaction` without setting `session.info`:
    - Worker route resolution: `server/pdos_next/agent/governance/model_routes.py:79,109` via `server/pdos_next/agent/domain_bindings/domain_adapter.py:59-66`
    - Run creation (`freeze_at_start`): `server/pdos_next/agent/governance/task_routing.py:107` (called from `agent/session/api.py:377`, `integrations/dingtalk/admission.py:156`, `domain/automations/runtime.py:302`, `domain/automations/service_runtime.py:468`) — note `task_routing.py:100` already loaded `config = configuration()` but does not pass it to `SessionConfigurationStore`!
    - T0 qualification match: `server/pdos_next/agent/governance/policy.py:121` (called via `BoundHost.qualified` and `domain_adapter.py:513,550`, which only sets `session.info["domain_command_owner"]`)
    - Skill qualification & exempt reads: `server/pdos_next/agent/governance/skill_qualification.py:152` via `server/pdos_next/agent/governance/management_api.py:158-160`
    - Development budget read: `server/pdos_next/agent/governance/development_budget.py:26` via `budget_management.py:380`
    - Cold-start readiness: `server/pdos_next/domain/my_work/getting_started.py:125` via `getting_started_api.py:14-18` and `personal_work_reads.py:285-296`
- **Risk**: Platform baselines and platform candidates will be invisible to the Worker, DingTalk, Automations, T0 policy checks, skill qualification UI, and onboarding readiness—silently falling back to DB rows or `MODEL_NOT_CONFIGURED`. Conversely, reading `PDOS_TENANT_RUNTIME_CONFIG` ad hoc per call breaks tests that inject `RuntimePorts` without env vars and reparses the JSON file on every call. Worse, swallowing a broken host config (`DomainError("SOURCE_UNAVAILABLE")`) and falling back to a DB version would silently downgrade a platform-managed tenant to a stale DB model.
- **Concrete fix**:
  1. Give `SessionConfigurationStore(session, host_config=...)` and `evaluated_version(session, tenant_id, choice, host_config=...)` an explicit optional `host_config` / `routing_configuration` argument and pass it directly from callers that own `ports` (`model_routes.py`, `task_routing.py`, `commands.py`).
  2. Attach the `TenantRuntime` (or `routing_configuration` callable) to the SQLAlchemy `Engine` (e.g., `engine._pdos_tenant_runtime` in `Bootstrap.__init__`, matching `bootstrap.py:57`) and/or `session.info` in `tenant_session` so read endpoints (`management_api.py`, `getting_started_api.py`, `policy.py`, `development_budget.py`) resolve the exact same cached `TenantRuntime` without per-call disk reads or env-var drift.
  3. Fail closed: if a host-config source is configured and fails to load/validate (`DomainError("SOURCE_UNAVAILABLE")`), propagate the error rather than falling back to a DB version.

### 2. [blocker] Returning platform versions before querying `ModelConfigurationHead` bypasses Postgres FORCE RLS tenant isolation
- **Evidence**:
  - `server/migrations/versions/s0_0719_model_configuration.py:40-50` (`FORCE ROW LEVEL SECURITY` on `model_configuration_heads` and `model_configuration_versions` using `kernel_model_configuration_access(tenant_id)`, which verifies `pdos.tenant_id`, active `scope_actor()`, and active human `scope_requester()`).
  - `server/pdos_next/agent/model_configuration/persistence.py:105-114` (`SessionConfigurationStore.current` queries `ModelConfigurationHead` first and fails with `MODEL_CONFIGURATION_STORAGE_NOT_PROVISIONED` if RLS hides the row).
  - `server/pdos_next/agent/model_configuration/persistence.py:93-98` (`evaluated_version` queries `ModelConfigurationVersion` under RLS).
- **Risk**: If `SessionConfigurationStore.current(tenant_id)` or `evaluated_version(session, tenant_id, choice)` checks in-memory `HostConfiguration.platform_models` *before* checking the database under RLS, any caller with a mismatched `tenant_id` or inactive actor/requester will receive another tenant's platform model configuration, bypassing DB-enforced tenant isolation.
- **Concrete fix**: Always execute the `ModelConfigurationHead` select under RLS (or `kernel_model_configuration_access(tenant_id)` check) *before* returning any platform baseline in `SessionConfigurationStore.current`, and enforce the same session tenant-scope check (plus `platform_version.tenant_id == tenant_id`) in `evaluated_version` before returning a platform candidate.

### 3. [blocker] Three call sites bypass `SessionConfigurationStore.current` or crash when no `ModelConfigurationVersion` DB row exists
- **Evidence**:
  1. `server/pdos_next/agent/model_configuration/commands.py:163-167` (`task_models_reading`):
     `baseline = session.get(ModelConfigurationVersion, actual.version_id)` followed by `baseline.binding_digest` — crashes with `AttributeError: 'NoneType' object has no attribute 'binding_digest'` (HTTP 500 on `GET /v1/model-configuration`) whenever `actual` is a platform baseline.
  2. `server/pdos_next/agent/governance/skill_qualification.py:148-152` (`current_model`):
     `return SessionConfigurationStore(session).current(tenant) if head and head.revision else None` — when a platform-managed tenant has never saved a DB version, `head.revision == 0`, so `current_model` returns `None`, breaking `GET /agent-skill-qualification`, `ai.skill.review.record`, `ai.skill.qualify`, and `skill_quality.py:220` (`exempt_view`).
  3. `server/pdos_next/domain/my_work/getting_started.py:123-132` (`_pai_status`):
     Directly joins `ModelConfigurationVersion` and `ModelConfigurationHead` instead of calling `SessionConfigurationStore(session).current(ctx.tenant_id)`. Every platform-only tenant user sees `"小Pai 暂未开通"` (`state: "model_disabled"`), disabling all onboarding quick-start AI buttons and misreporting gaps in `readiness_diagnostics`.
- **Concrete fix**:
  1. Pass the already-resolved `ConfigurationVersion` (`head`, which carries `head.binding_digest`) directly into `task_models_reading` instead of re-querying `ModelConfigurationVersion`, and pass `config` into `evaluated_version`.
  2. In `skill_qualification.current_model`, remove the `if head and head.revision` short-circuit and delegate unconditionally to `SessionConfigurationStore(session).current(tenant)` (keeping `kernel_model_configuration_lock` when `lock=True`).
  3. In `getting_started._pai_status`, replace the raw SQL join with `SessionConfigurationStore(session).current(ctx.tenant_id)` (handling `MODEL_CONFIGURATION_STORAGE_NOT_PROVISIONED` / `SOURCE_UNAVAILABLE` cleanly as unready).

### 4. [blocker] Pinned-secret equality checks unconditionally reject platform versions—and must NOT branch on `version.secret is None`
- **Evidence**:
  - `server/pdos_next/agent/governance/model_routes.py:114-119`: checks `secret_digest(secret) != secret_digest(version.secret)` → raises `SOURCE_UNAVAILABLE`.
  - `server/pdos_next/agent/model_configuration/service.py:289-290`: checks `secret_digest(secret) != secret_digest(head.secret)` → reports `"changed"` / `"需重新绑定"`.
  - `server/pdos_next/agent/model_configuration/runtime.py:58-59`: checks `secret_digest(current) != secret_digest(head.secret)` → fails with `MODEL_SECRET_CHANGED`.
  - `server/pdos_next/agent/model_configuration/persistence.py:53-57`: DB-stored `ModelConfigurationVersion` rows explicitly allow `secret_reference IS NULL AND secret_version IS NULL AND secret_available IS NULL`, meaning **DB versions can also have `version.secret is None`**.
- **Risk**: Without updating all three sites, platform models cannot execute or display `"已绑定 ••••"`. If an implementer lazily bypasses the check with `if version.secret is not None:`, then any admin-confirmed DB version saved while KMS was empty will silently accept a later-added secret without admin re-binding, weakening the existing DB security contract.
- **Concrete fix**: Add an explicit `source: Literal["db", "platform"] = "db"` (or `platform: bool = False`) field to `ConfigurationVersion`, include `"source": "platform"` in platform `binding_digest`, and skip the `secret_digest(current) != secret_digest(version.secret)` comparison **only** when `version.source == "platform"` (still enforcing `current is not None and current.available` and mid-resolve `secret_digest(latest) == secret_digest(secret)` at all three sites).

### 5. [blocker] `PlatformModel.metadata.connection_id` causes a validation-vs-runtime split-brain
- **Evidence**:
  - `server/pdos_next/schemas/model_configuration/dto.py:29`: `ModelMetadata.connection_id: UUID | None = None`.
  - `server/pdos_next/agent/model_configuration/host.py:375-400`: `TenantRuntime.model(scope, route)` branches on `if getattr(route, "connection_id", None) is not None: return self.connection(scope.tenant_id, route)`, resolving against `config.connections` (where `ManagedConnection.pricing` is `Pricing | None = None` at `host.py:137` and connections are admin-mutable via `POST /v1/model-connections` at `connections.py:175-182`) instead of `config.models`.
  - `server/pdos_next/agent/model_configuration/service.py:100-106`: `current_secret()` also switches from `port.current(tenant, protocol)` (`config.secrets`) to `port.current_for(tenant, metadata)` (`config.connections`) when `connection_id` is set.
- **Risk**: If a `PlatformModel` entry carries a non-null `connection_id`, host validation checks `config.models` while runtime resolves `config.connections`—leading to runtime `SOURCE_UNAVAILABLE` errors, missing/mismatched pricing, or unintended dependency on admin-created connections.
- **Concrete fix**: Reject `metadata.connection_id is not None` in `PlatformModel`'s validator (matching P286's requirement that platform entries bind to `config.models`). If cross-provider same-protocol platform models (e.g., two different `openai-compatible` API keys for one tenant) are needed later, add an explicit server-owned `secret_reference: UUID | None` field pointing to `config.secrets` rather than reusing admin `connections`.

### 6. [blocker] Missing `enabled` kill-switch on `PlatformModel` creates a DB-resurrection hazard, and `model.configuration.save` needs a dual-gate guard
- **Evidence**:
  - `docs/design/2026-10-08-pdos-next-design-confirmation.md:4507,4517`: specifies `platform_models` without an `enabled` field and states DB versions remain untouched and take effect when no platform baseline exists.
  - `server/pdos_next/agent/model_configuration/service.py:181-279` (`plan` and `apply_plan`) and `server/pdos_next/agent/model_configuration/commands.py:87-133` (`prepared`, `apply`).
- **Risk**:
  1. *Kill-switch / resurrection hazard*: If ops removes a tenant's `platform_models` baseline to pause AI (D51 停 LLM) or due to a config edit mistake, any prior admin-confirmed DB version (`enabled=True`) is silently resurrected and traffic resumes on the deprecated model; removing the baseline also flips `can_edit` back to `True`, letting tenant admins save models again.
  2. *T1 confirmation race*: If an admin previews `model.configuration.save` right before ops enables a platform baseline and confirms within the 5-minute window, blocking saves only in the UI or preview allows `apply_plan` to commit a stale DB row + receipt/audit/outbox.
- **Concrete fix**:
  1. Add `enabled: bool = True` (strict) to `PlatformModel` (included in `binding_digest`) so ops can cleanly disable AI for a platform-managed tenant (`MODEL_DISABLED`, read-only UI, no DB resurrection).
  2. Enforce a platform-managed guard (`FORBIDDEN_SCOPE` / clear message) in `ConfigurationService.plan`, `ConfigurationService.apply_plan`, and `commands.prepared` whenever the tenant has a `platform_models` baseline (whether `enabled=True` or `enabled=False`).

### 7. [should-fix] Host loader validation needs whitelist field equality, structural pricing checks, and `task_models`/`subtask_models`/`failover_routes` cross-validation
- **Evidence**:
  - `server/pdos_next/agent/governance/model_routes.py:135-138` and `server/pdos_next/agent/model_configuration/host.py:455-459`: `TenantRuntime.output_limit_for` **replaces** `route.max_output_tokens` with `ModelHost.max_output_tokens`, silently ignoring `PlatformModel.metadata.max_output_tokens` if they differ.
  - `server/pdos_next/agent/model_configuration/host.py:93` vs `server/pdos_next/schemas/model_configuration/dto.py:22`: `TenantRuntime` does **not** copy `ModelHost.context_window_tokens` onto `ProviderRoute`; if `platform_models` omits `context_window_tokens` while `models` sets `200000`, runtime silently degrades to the 32,000-token fallback.
  - `server/pdos_next/agent/model_configuration/host.py:67-82` vs `server/pdos_next/agent/governance/pricing.py:42-61`: `Pricing` DTO does not validate `verified_at < valid_until`, timezone awareness, `output_cap_covers_all_billing is True`, or `covers_all_fees is True`.
  - `server/pdos_next/agent/model_configuration/host.py:261-303` (`unique_bindings`): does not validate `task_models` / `subtask_models` / `failover_routes` references against `platform_models`.
  - `server/pdos_next/agent/governance/task_routing.py:110`: unmatched `main_digest` silently returns `[]` and falls back to `standard` tier.
- **Concrete fix**: In `HostConfiguration.unique_bindings`:
  1. Require exact tenant-scoped `ModelHost` match on `(tenant_id, protocol, base_url.rstrip("/"), model, model_version)` (prefer exact `base_url` equality to avoid digest drift).
  2. Require `metadata.context_window_tokens == matched.context_window_tokens`, and require `metadata.max_output_tokens == matched.max_output_tokens` when `matched.max_output_tokens <= 32768` (or `<= matched.max_output_tokens` if `ModelHost` exceeds `ModelMetadata`'s 32768 cap, plus change `model_routes.py:136` to `min(route.max_output_tokens, output_limit_for(...))` so `metadata.max_output_tokens` is never silently raised).
  3. Validate structural `matched.pricing` invariants (`verified_at.tzinfo`, `valid_until.tzinfo`, `verified_at < valid_until`, `output_cap_covers_all_billing is True`, `covers_all_fees is True`)—do **not** check wall-clock `now() < valid_until` at host-load time, because `TenantRuntime.configuration()` (`host.py:334-335`) treats any validation error as total host-config failure for all tenants.
  4. Cross-validate `task_models`, `subtask_models`, and `failover_routes`:
     - If `configuration_id` / `fallback_configuration_id` matches any `PlatformModel`, require same `tenant_id`, `pm.enabled is True`, and exact `digest == pm.binding_digest` (preventing silent stale digests after editing `platform_models`).
     - If a tenant has a platform baseline (`baseline=True`), reject any `task_models` entry for that tenant whose `main_digest != baseline.binding_digest` (catching the #1 cutover error when migrating from DB baseline to platform baseline).

### 8. [should-fix] Secret slot pinning, forensic traceability on key rotation, and single-slot-per-protocol limit
- **Evidence**:
  - `server/pdos_next/agent/model_configuration/host.py:278,283`: `secrets` enforces uniqueness on `(tenant_id, protocol)`.
  - `server/pdos_next/agent/model_configuration/host.py:345-351`: `SecretBinding` separates static slot identity (`slot.reference`) from rotated version (`uuid5(..., version)`).
  - `server/pdos_next/agent/governance/gateway.py:405-413`: `run.versions` records `model_version`, `model_route_digest`, `provider_key`, `main_configuration_digest`—none of which record KMS secret identity/version once DB rows are absent.
- **Concrete fix**:
  1. Decide explicitly whether platform `binding_digest` should pin the static `slot.reference` (so repointing a tenant's `SecretSlot` to a different `secret_arn` invalidates in-flight runs while in-place KMS key rotation does not), or keep `binding_digest` purely metadata-derived and document that repointing `secret_arn` does not halt in-flight runs.
  2. Consider recording the non-secret `secret.version` UUID (already a one-way `uuid5`, never key material) in call-level tracing/metadata if post-incident attribution across key rotations is required.
  3. Document the current limitation: because `connection_id` is forbidden on `PlatformModel` and `secrets` allows one slot per `(tenant_id, protocol)`, all `openai-compatible` platform models for a tenant share one API key (fine for DashScope `qwen3.8-flash` + `qwen3.8-max`, insufficient for multi-provider `openai-compatible` routing/failover until `secret_reference` is added).

### 9. [should-fix] `failover_routes` omitted from platform-candidate resolution
- **Evidence**:
  - `server/pdos_next/agent/model_configuration/host.py:225-240,437-443` (`FailoverRoute` uses `primary_digest`, `fallback_configuration_id`, `fallback_digest`).
  - `server/pdos_next/agent/domain_bindings/bootstrap.py:67-86` (`failover_for` is currently not wired in `Bootstrap.adapters()`, though `AgentGateway._failover_at_boundary` in `gateway.py:881-969` supports it).
  - `docs/design/2026-10-08-pdos-next-design-confirmation.md:4509`: mentions only `task_models` and `subtask_models`.
- **Concrete fix**: Extract a shared helper (e.g., `resolve_version_by_digest(session, tenant_id, configuration_id, expected_digest, host_config=...)`) used by `evaluated_version` and ready for `FailoverRoute` resolution, and include `failover_routes` in both P286 and `HostConfiguration.unique_bindings` validation.

### 10. [should-fix] Settings API/UI contract and onboarding copy mismatch for platform-managed tenants
- **Evidence**:
  - `server/pdos_next/agent/model_configuration/commands.py:142`: hardcodes `"can_edit": True`.
  - `server/pdos_next/agent/model_configuration/service.py:45-53,297-306` & `server/pdos_next/schemas/model_configuration/dto.py:89-99`: `ConfigurationVersion.created_by: UUID`, `created_at: datetime`, `revision: int` have no nullable/source representation for platform versions.
  - `web/src/features/settings/model-configuration/connected-settings.tsx:107-121`: renders the editable "默认模型 / 已保存的模型服务商 / 添加服务商 / 切换使用" panel above `ModelConfigurationSettings` and always calls `GET v1/model-connections`.
  - `web/src/features/settings/model-configuration/settings.tsx:35,83,136`: renders `当前版本：{props.reading.revision}`, `{!canEdit && <p>仅当前授权管理员可修改模型配置。</p>}`, and `"任何配置或密钥版本变更都需重新核对资格。"` — all misleading when platform-managed.
  - `web/src/features/settings/model-configuration/embedding-connection-picker.tsx:56,76`: **also** uses `v1/model-connections`, so that endpoint must remain available for embedding setup even when chat models are platform-managed.
  - `server/pdos_next/domain/my_work/getting_started.py:201-205`: `STEP_HOW["pai_ready"]` instructs admins to select and enable a workspace default model even when only personal budget is missing on a platform-managed tenant.
- **Concrete fix**:
  1. Add `managed_by: Literal["platform", "tenant"]` (or `platform_managed: bool`) to `GET /v1/model-configuration` alongside `can_edit: False` when platform-managed.
  2. Make `created_by: UUID | None = None` on `ConfigurationVersion` (never forge a principal UUID) and use a deterministic epoch or `datetime | None` for `created_at` (never `now()` or file `mtime`, which drift between API and Worker); avoid showing `"当前版本：0"` for platform versions.
  3. In `connected-settings.tsx`, when platform-managed, hide the "已保存的模型服务商 / 添加服务商 / 切换使用" section (and skip `GET v1/model-connections` there) while leaving `v1/model-connections` untouched for `embedding-connection-picker.tsx`; render a read-only "由平台配置" banner + 3-tier summary (`fast` / `standard` / `reasoning`) without the editable `<form>` or misleading admin-permission/key-rotation copy.
  4. Adjust `getting_started.py` copy for `pai_ready` when model is platform-managed and ready (only budget is missing).

### 11. [should-fix] Decision record P286 has inaccuracies, missing specifications, and incomplete acceptance criteria
- **Evidence**: `docs/design/2026-10-08-pdos-next-design-confirmation.md:4503-4522`.
- **Concrete fix**: Update P286 to address:
  1. *Imprecise wording (line 4508)*: Clarify that T0 skill qualification (`model_identity`) already excludes credentials; dropping `secret_version` from platform `binding_digest` prevents key rotation from breaking runtime calls and `task_models`/`subtask_models` routing digests.
  2. *Missing specs*: Add `enabled: bool = True` kill-switch semantics (and note the DB-resurrection hazard if a platform baseline is deleted instead of disabled); forbid `connection_id` on `platform_models`; include `failover_routes`; specify RLS tenant-scope preservation and `HostConfiguration` injection into `SessionConfigurationStore`; document the audit tradeoff (platform changes do not write `action_receipts`/`audit_entries`/`outbox_events`, while every `AgentRun` still freezes `model_version`, `model_route_digest`, and `baseline_digest`); note single-host atomic rename / API-Worker skew during rollout.
  3. *Missing acceptance criteria (判据, lines 4518-4522)*: Explicitly require tests covering:
     - a fresh tenant with `model_configuration_heads.revision == 0` (zero DB versions) across `model_routes`, `task_routing`, `policy`, `skill_qualification` (read + review + qualify), `skill_quality.exempt_view`, `getting_started._pai_status`, `development_budget`, `commands.reading` (with `task_models`), DingTalk, and Automations;
     - in-flight T1 confirmation race (`preview` before platform baseline → `apply` after → rejected) and in-flight run halt on DB → platform switch;
     - cross-tenant RLS isolation on `SessionConfigurationStore.current` and `evaluated_version`;
     - DB version with `secret=None` still failing closed (`MODEL_SECRET_CHANGED`) when a KMS secret appears.

### 12. [nit] `TenantRuntime._config_cache` stamp should include `st_ino`, and `platform_models` must round-trip via `model_dump_json`
- **Evidence**:
  - `server/pdos_next/agent/model_configuration/host.py:327`: `stamp = (st.st_mtime_ns, st.st_size)`.
  - `server/pdos_next/agent/model_configuration/connections.py:122-135`: `connections.add` calls `config.model_copy(update={"connections": ...}).model_dump_json(indent=2)` and atomically replaces `host.path`.
- **Concrete fix**: Change cache stamp to `(st.st_ino, st.st_mtime_ns, st.st_size)` so atomic `os.replace` within the same mtime tick and byte length always reloads, and add a unit test verifying `HostConfiguration` with `platform_models` round-trips cleanly through `model_dump_json()` → `model_validate_json()`.

### 13. [nit] Bound `PlatformModel.key` and verify `provider_version` stays within `VARCHAR(160)`
- **Evidence**:
  - `server/pdos_next/agent/model_configuration/service.py:69-71`: `provider_version` must fit `Qualification.provider_version` (`String(160)` in `core/models.py:566`, also checked in `agent/model_gateway/persistent_budget.py:37`).
- **Concrete fix**: Constrain `PlatformModel.key` to a safe bounded identifier regex (e.g., `^[A-Za-z0-9][A-Za-z0-9:_.@/-]{0,119}$`) and keep `ConfigurationVersion.provider_version` at fixed-length `f"mc:{self.id}:{self.revision}:{self.binding_digest}"` (~106 chars) or `f"pm:{self.id}:{self.binding_digest}"` (~104 chars), never interpolating unbounded strings into `provider_version`.
