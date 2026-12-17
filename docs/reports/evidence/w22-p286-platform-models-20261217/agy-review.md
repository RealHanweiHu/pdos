# agy Implementation Review: P286 Platform-Configured Tenant Models (2026-12-17)

**Verdict: Block**

The implementation adopts the right core architecture and addresses most of the Round 1 design review, including `ModelConfigurationHead` RLS gating in `SessionConfigurationStore` and `evaluated_version`, explicit `source == "platform"` secret-check scoping, `connection_id` refusal, `enabled` kill-switch modeling, `st_ino` cache stamping, and exact `dto.py` protocol digest pinning (`769c9b8b...`).

However, there are **3 blockers** that must be fixed before commit or ECS cutover—an unregistered public error category (`INVALID_STATE`), a host-validation bug that bricks the entire host file when pausing a platform-managed tenant with `task_models` (and rejects chained `subtask_models`), and a fail-open DB fallback in `getting_started._pai_status`—along with **5 should-fix** and **3 nit** items.

---

## Check-by-Check Assessment

### 1. Design Review Blockers 1–6 Status
| # | Design Blocker | Status | Evidence & Notes |
|---|---|---|---|
| 1 | `SessionConfigurationStore` / `evaluated_version` host plumbing & fail-closed | **Partly** | `persistence.py:94-117` caches `TenantRuntime(PDOS_TENANT_RUNTIME_CONFIG)` in `_RUNTIMES` and fails closed with `SOURCE_UNAVAILABLE` when unreadable. Remaining gaps: no optional `host_config` injection from `ports`/`session.info` (split caches & snapshot skew) and `task_routing.py:99-108` breaks fail-soft admission when host file is unreadable (Finding 5). |
| 2 | RLS tenant isolation before returning platform models | **Partly** | `persistence.py:148-159` (`SessionConfigurationStore.current`) and `persistence.py:120-135` (`evaluated_version` via `_tenant_visible`) query `ModelConfigurationHead` under FORCE RLS first. Remaining gap: `getting_started.py:129-139` calls `platform_baseline` directly instead of `SessionConfigurationStore` (Finding 3). |
| 3 | Three direct DB readers (`task_models_reading`, `skill_qualification.current_model`, `getting_started._pai_status`) | **Partly** | `commands.py:170-176` (**resolved**) and `skill_qualification.py:148-153` (**resolved**, also unblocks `skill_quality.py:220`). `getting_started.py:129-139` (**not fully resolved**) catches `DomainError` and falls back to DB `ModelConfigurationVersion` (Finding 3). |
| 4 | Pinned-secret checks skip only for explicit platform versions | **Partly** | Explicit `ConfigurationVersion.source` / `.platform` (`service.py:57,69-75`); all 3 comparisons (`model_routes.py:119-121`, `service.py:300-301`, `runtime.py:59-61`) skip only when `.platform` is `True` and keep availability checks. Remaining gap: `runtime.py:118` discards `latest_secret`, silently missing mid-resolve KMS rotation in `RuntimeConfiguration.select()` (Finding 4). |
| 5 | `PlatformModel.metadata.connection_id` split-brain | **Resolved** | `host.py:229-235` (`PlatformModel.host_secret_only`) rejects `connection_id is not None`. |
| 6 | `enabled` kill-switch + dual-gate save refusal | **Partly** | `PlatformModel.enabled` (`host.py:226`, `service.py:350`) and `refuse_platform_managed` in `service.py:194,269` and `commands.py:94` are in place. Two blockers: `MODEL_CONFIGURATION_PLATFORM_MANAGED` maps to invalid category `"INVALID_STATE"` (Finding 1), and setting `enabled=False` on a tenant with `task_models` bricks host-file loading in `_valid_platform_routes` (Finding 2). |

### 2. Tenant Isolation & RLS
- `SessionConfigurationStore.current` (`persistence.py:148-159`) queries `ModelConfigurationHead` with `populate_existing=True` under Postgres FORCE RLS (`kernel_model_configuration_access`) before reading `platform_baseline(tenant_id)`. If RLS hides the tenant, `MODEL_CONFIGURATION_STORAGE_NOT_PROVISIONED` is raised.
- `evaluated_version` (`persistence.py:120-135`) filters `platform_versions(tenant_id)` by `row.tenant_id == tenant_id` (`host.py:384`) and requires `_tenant_visible(session, tenant_id)` (scalar SQL select on `ModelConfigurationHead.tenant_id` under FORCE RLS) before returning a platform candidate.
- `model_routes.py:72-79` locks `kernel_model_configuration_lock(:tenant)` first (`0 is not None` for revision-0 platform-only tenants; unprovisioned or out-of-scope tenants fail before `SessionConfigurationStore`).
- `host.py:368-370` rejects cross-tenant platform `configuration_id` references in `task_models` / `subtask_models`.
- **Exception**: `getting_started.py:130` calls `platform_baseline(ctx.tenant_id)` directly without checking `ModelConfigurationHead` RLS (mitigated on existing entrypoints by `_identity`, but should go through `SessionConfigurationStore`; Finding 3).

### 3. Fail-Closed Behaviour & Non-Platform Tenant Compatibility
- When `PDOS_TENANT_RUNTIME_CONFIG` is unset, `platform_versions` returns `[]` and `platform_baseline` returns `None` (`persistence.py:104-106`).
- Non-platform `ConfigurationVersion.binding_digest` omits `"source"` (`service.py:61-71`), keeping existing DB digests byte-for-byte identical.
- When `PDOS_TENANT_RUNTIME_CONFIG` is set and unreadable/corrupt/relative, `TenantRuntime.configuration()` (`host.py:401-416`) raises `DomainError("SOURCE_UNAVAILABLE")` on every call (re-stat'ing with `(st_ino, st_mtime_ns, st_size)`).
- **Exceptions**: `getting_started.py:129-139` fails open to DB `ModelConfigurationVersion` (Finding 3); `task_routing.py:107` and `development_budget.py:26` raise `SOURCE_UNAVAILABLE` uncaught despite surrounding fail-soft `try/except` blocks (Finding 5).

### 4. Secret Handling
- All three pinned-secret comparisons (`model_routes.py:119-121`, `service.py:300-301`, `runtime.py:59-61`) skip **only** when `getattr(..., "platform", False)` is `True` (`source == "platform"`). DB versions with `secret=None` still fail closed if a KMS secret exists.
- Availability (`secret is None or not secret.available`) remains enforced at all three sites, and mid-resolve rotation remains enforced at `model_routes.py:130-133`.
- **Exception**: `runtime.py:118` drops mid-resolve rotation detection for platform versions (Finding 4).

### 5. Save Path
- `ConfigurationService.plan` (`service.py:194`), `restore_reviewed_plan` (via `plan` at `service.py:255`), `apply_plan` (`service.py:269`), and `commands.prepared` (`commands.py:94`) all call `refuse_platform_managed(tenant_id)`, which refuses whenever any `baseline=True` platform entry exists for the tenant—whether `enabled=True` or `enabled=False`—and fails closed with `SOURCE_UNAVAILABLE` if the host file is unreadable.
- **Exceptions**: `MODEL_CONFIGURATION_PLATFORM_MANAGED` emits invalid public category `"INVALID_STATE"` (Finding 1); `commands.py:94` runs before `service._admin(context)` at line 99 (Finding 6).

### 6. Host-File Validation & Cutover Script
- Whitelist + secret slot match (`host.py:341-346`), `context_window_tokens` and `min(max_output_tokens, 32768)` equality (`host.py:349-352`), `connection_id is None` (`host.py:233`), unique `(tenant_id, key)` and single baseline (`host.py:334-339`), cross-tenant candidate refusal (`host.py:368-370`), enabled/digest candidate check (`host.py:373-374`), and `failover_routes` refusal (`host.py:375-377`) are implemented.
- **Exceptions**: `_valid_platform_routes` (`host.py:363-366`) breaks `enabled=False` pausing when `task_models` exist and rejects `subtask_models` chained under `task_models` (Finding 2).
- Cutover script (`/Users/huhanwei/Developer/ai-native-R&D-platform/.local/cloud-ai-switch-qwen38-20261215/switch-cloud-qwen38-p286.py`): reachable and reviewed. Instance/project verification, clearing old routes before digest computation, candidate validation inside `pdos-live-api-1`, atomic replace with `0600` backup + SHA-256 CAS, and dual API/Worker verification are solid; minor nits in Finding 9.

### 7. Other Readers, UI/API Contract, Tests
- Codebase scan for `ModelConfigurationVersion`, `ModelConfigurationHead`, `SessionConfigurationStore`, `evaluated_version`, `ConfigurationService`, and `RuntimeConfiguration` found no other unaddressed direct DB readers outside `getting_started.py`.
- `server/tests/manufacturing/preparation/test_public_protocol.py:362` SHA-256 matches `server/pdos_next/schemas/model_configuration/dto.py` (`769c9b8b9e9841974d4cffa5f7d4ebd650a6007ec9fab2d2d0e153cb65afdeb5`).
- UI/API contract gaps (paused/credential display, TypeScript `ConfigurationReading` drift) and missing integration/unit tests are listed in Findings 7 and 8.

---

## Numbered Findings

### 1. [blocker] `MODEL_CONFIGURATION_PLATFORM_MANAGED` maps to unregistered public error category `"INVALID_STATE"`
- **Location**: `server/pdos_next/core/error_catalog.py:889` (used by `server/pdos_next/agent/model_configuration/service.py:332-336`).
- **Problem**: `REASONS["MODEL_CONFIGURATION_PLATFORM_MANAGED"] = "INVALID_STATE"`, but `"INVALID_STATE"` is an internal reason (`error_catalog.py:330`), **not** one of the 16 frozen public `CATEGORIES` (`error_catalog.py:3-22`, exposed in OpenAPI `PDOSFailure.code.enum` at `core/public_api.py:75`). Running a catalog check confirms it is the only invalid mapping in all of `REASONS`. Every save refusal currently violates v1.1 §08.7 error-code convergence and emits an undocumented `"code": "INVALID_STATE"`.
- **Concrete fix**: Change `error_catalog.py:889` to a valid member of `CATEGORIES`—`"FORBIDDEN_SCOPE"` (with HTTP 403, since `DomainError` enforces 403 for `FORBIDDEN_SCOPE` and editing is forbidden on platform-managed tenants) or `"VERSION_CONFLICT"` / `"VALIDATION_FAILED"` if 409/422 is preferred—and assert `refused.value.code in CATEGORIES` in `test_platform_models.py` (plus `set(REASONS.values()) <= CATEGORIES`).

### 2. [blocker] `_valid_platform_routes` bricks the host file when toggling `enabled=False` and rejects `subtask_models` chained off `task_models`
- **Location**: `server/pdos_next/agent/model_configuration/host.py:361-366`.
- **Problem**:
  1. **Kill-switch outage**: `ConfigurationVersion.binding_digest` hashes `enabled` (`service.py:66`). If ops pauses a platform-managed tenant that has `task_models` (such as `pdos-live` after the Qwen3.8 cutover) by setting `baseline.enabled = False` per P286, `baseline.binding_digest` changes, `route.main_digest != baseline.binding_digest` raises `ValueError`, and `TenantRuntime.configuration()` rejects the **entire `tenant-runtime.json` for all tenants** (`SOURCE_UNAVAILABLE`).
  2. **Chained `subtask_models` rejected**: The loop runs `route.main_digest != baseline.binding_digest` on both `self.task_models` and `self.subtask_models`. In P235 (`task_routing.py:112-117,145-147`; `test_task_model_routing_pg.py:71`), a `SubtaskModel`'s `main_digest` is the parent run's digest—either `baseline.binding_digest` **or** a `TaskModel.candidate_digest` (e.g., `reasoning -> qwen3.8-max` spawning `research -> qwen3.8-flash`). The current check unconditionally rejects valid chained `subtask_models`.
- **Concrete fix**:
  1. Derive each tenant's active baseline digest from the baseline entry with `enabled=True` (`platform_version(row.model_copy(update={"enabled": True})).binding_digest`) when validating `route.main_digest`, so toggling `enabled=False` cleanly pauses the tenant without invalidating its `task_models` (and still rejects stale digests).
  2. Validate `task_models` with `route.main_digest == active_baseline_digest`, and validate `subtask_models` with `route.main_digest in ({active_baseline_digest} | {r.candidate_digest for r in self.task_models if r.tenant_id == route.tenant_id})`.

### 3. [blocker] `getting_started._pai_status` fails open to DB `ModelConfigurationVersion` on unreadable host config and bypasses `SessionConfigurationStore`
- **Location**: `server/pdos_next/domain/my_work/getting_started.py:124-139`.
- **Problem**: When `PDOS_TENANT_RUNTIME_CONFIG` is configured but unreadable/corrupt, `platform_baseline(ctx.tenant_id)` raises `DomainError("SOURCE_UNAVAILABLE")`. Lines 131–139 catch it, set `platform = None`, and fall through to `version = platform or session.scalar(select(ModelConfigurationVersion)...)`. For any platform-managed tenant with an old `enabled=True` admin DB row, `_pai_status` silently resurrects the DB version and reports `"ready": True` ("小Pai 已就绪"), violating P286's fail-closed rule. Calling `platform_baseline` directly also skips `SessionConfigurationStore`'s `ModelConfigurationHead` RLS check inside `_pai_status`.
- **Concrete fix**: Replace lines 126–139 with:
  ```python
  try:
      version = SessionConfigurationStore(session).current(ctx.tenant_id)
  except DomainError:
      version = None
  ```
  Remove the redundant local `from pdos_next.errors import DomainError` (already imported at line 50) and unused `ModelConfigurationHead`/`ModelConfigurationVersion`/`platform_baseline` imports.

### 4. [should-fix] `RuntimeConfiguration.select()` silently misses mid-resolve KMS key rotation for platform versions
- **Location**: `server/pdos_next/agent/model_configuration/runtime.py:118` (interacting with `runtime.py:59-64`).
- **Problem**: `select()` calls `head, secret = self._config(query)` (line 105), resolves `self.secrets.resolve(secret)` (line 108), then rechecks `latest, _ = self._config(query, expected=head)` (line 118), discarding the returned `latest_secret`. For DB versions, `_config` implicitly caught rotation against `head.secret`. For platform versions, `_config` skips that check, so a rotation during resolution now passes `select()` undetected—contradicting line 117's comment and diverging from `model_routes.py:130-133`.
- **Concrete fix**: At `runtime.py:118`, capture `latest, latest_secret = self._config(query, expected=head)` and add `if secret_digest(latest_secret) != secret_digest(secret): fail("MODEL_SECRET_CHANGED")`.

### 5. [should-fix] Env-only `_RUNTIMES` lookup causes split snapshots and conflicts with `task_routing.freeze_at_start` / `development_budget.current` error handling
- **Location**: `server/pdos_next/agent/model_configuration/persistence.py:94-117`, `server/pdos_next/agent/governance/task_routing.py:99-108`, `server/pdos_next/agent/governance/model_routes.py:79-111`, `server/pdos_next/agent/model_configuration/commands.py:166-176`, `server/pdos_next/agent/governance/development_budget.py:26-35`.
- **Problem**:
  - `SessionConfigurationStore` and `evaluated_version` always read `os.environ["PDOS_TENANT_RUNTIME_CONFIG"]` via `persistence._RUNTIMES`, ignoring `HostConfiguration` already loaded by `ports.routing_configuration()` (`task_routing.py:100`, `model_routes.py:98`) or `session.info["model_configuration_secrets"]` (`commands.py:167`). Callers/tests injecting `RuntimePorts(routing_configuration=...)` without setting the env var cannot see platform models, and an atomic `os.replace` mid-call can split snapshots between the two `TenantRuntime` instances.
  - `task_routing.py:101-106` explicitly catches `SOURCE_UNAVAILABLE` from `ports.routing_configuration()` to keep run/automation admission working, but line 107 immediately calls `SessionConfigurationStore(session).current(run.tenant_id)` which raises `SOURCE_UNAVAILABLE` uncaught when the host file is unreadable.
  - `development_budget.py:26` calls `SessionConfigurationStore(session).current(ctx.tenant_id)` outside its `try/except DomainError` block (lines 32–35), causing `GET /v1/agent-budgets` to fail with `SOURCE_UNAVAILABLE` instead of failing closed to `development_unlimited = False`.
- **Concrete fix**: Add an optional `host_config=None` parameter to `SessionConfigurationStore` and `evaluated_version` and pass the already-loaded `config` from `model_routes.py`, `task_routing.py`, and `commands.py`. Wrap `development_budget.py:26` in the existing `try/except DomainError` (returning `False`), and align `task_routing.py:99-108` so `config is None` either intentionally fails admission closed (updating the comment + test) or skips `SessionConfigurationStore` with `base = None` so the Worker durably fails the run with `SOURCE_UNAVAILABLE`.

### 6. [should-fix] `commands.prepared` checks `refuse_platform_managed` before verifying admin authority
- **Location**: `server/pdos_next/agent/model_configuration/commands.py:94-99`.
- **Problem**: On `/v1/categories/{category_id}/commands` and `/commands/preview`, `require_command_category` (`core/category_scope.py:244-251`) does not check tenant admin; `commands.prepared` does so at line 99 (`service._admin(context)`). Running `refuse_platform_managed(ctx.tenant_id)` earlier at line 94 returns `MODEL_CONFIGURATION_PLATFORM_MANAGED` to non-admin callers instead of `FORBIDDEN_SCOPE` (`MODEL_ADMIN_REQUIRED`), inconsistent with `service.plan` (`service.py:193-194`), `service.apply_plan` (`service.py:268-269`), and `/v1/model-configuration`.
- **Concrete fix**: Move `refuse_platform_managed(ctx.tenant_id)` to right after `service._admin(context)` (`commands.py:99`).

### 7. [should-fix] Platform settings UI hides disabled/missing-credential states and `contracts.ts` drifts from `dto.py`
- **Location**: `web/src/features/settings/model-configuration/connected-settings.tsx:29-37,107-112`, `web/src/features/settings/model-configuration/contracts.ts:31-41`.
- **Problem**:
  - When a platform baseline is paused (`enabled=False`) or its KMS key is missing/unavailable, `connected-settings.tsx:107-111` still renders `"模型由平台自动配置 / 小Pai 按任务难度自动选用模型"` and the model name with no paused or credential-status indicator.
  - `contracts.ts:31-41` (`ConfigurationReading`) omits `managed_by?: "tenant" | "platform"`, drifting from `server/pdos_next/schemas/model_configuration/dto.py:100`.
  - While `reading === null` is loading, `<section hidden={reading?.managed_by === "platform"}>` briefly flashes the editable "默认模型 / 添加服务商" section, and `load()` always fetches `v1/model-connections`.
- **Concrete fix**: Display explicit paused (`已停用`) and non-`"bound"` `credential_display` state inside the platform section; add `managed_by?: "tenant" | "platform"` to `ConfigurationReading` in `contracts.ts`; keep the editable section hidden until `reading` resolves with `reading.managed_by !== "platform"`.

### 8. [should-fix] Missing tests for wired callers, secret-handling regression, host-validation edge cases, and UI
- **Location**: `server/tests/agent/model_configuration/test_platform_models.py`, `web/src/features/settings/model-configuration/render.test.mjs`.
- **Problem**: `test_platform_models.py` only exercises `HostConfiguration` and `persistence` helpers with a stub `Visible` session. Key modified paths have zero test coverage:
  - `error_catalog` category validity (`refused.value.code in CATEGORIES` and `set(REASONS.values()) <= CATEGORIES`);
  - `host.py`: `enabled=False` baseline with `task_models`, chained `subtask_models`, cross-tenant `configuration_id`, disabled platform candidate, `failover_routes` refusal, `context_window_tokens` mismatch, and `HostConfiguration.model_dump_json()` round-trip;
  - `getting_started._pai_status` with platform enabled/disabled and unreadable host file + existing `enabled=True` DB row;
  - `model_routes.route`, `service.reading`, `runtime.select`: platform key rotation, mid-resolve rotation, revoked/missing key, and DB `secret=None` still failing closed when a KMS secret appears;
  - `commands.reading` / `task_models_reading`, `skill_qualification.current_model` with `head.revision == 0`, and the T1 `preview` → platform cutover → `apply_plan` race;
  - Frontend render test for `ConnectedModelSettings` with `managed_by: "platform"` (enabled and disabled).
- **Concrete fix**: Add unit tests for the pure/host/service/runtime/UI cases and a PG integration test covering a revision-0 platform tenant through `commands.reading`, `model_routes.route`, `skill_qualification`, `getting_started._pai_status`, and save refusal.

### 9. [nit] Cutover script `switch-cloud-qwen38-p286.py` has a dead flag, stale usage name, and separate lockfile
- **Location**: `/Users/huhanwei/Developer/ai-native-R&D-platform/.local/cloud-ai-switch-qwen38-20261215/switch-cloud-qwen38-p286.py:13-14,62-66,108,207`.
- **Problem**: `--allow-default-effort` is parsed at lines 62–66 but never read (`openai_reasoning_effort="low"` is hardcoded at line 108); lines 13–14 reference `switch-cloud-qwen38.py`; line 207 locks `/run/lock/pdos-live-ai-import.lock` rather than `tenant-runtime.json.connections.lock` (still safe due to SHA-256 CAS at line 210).
- **Concrete fix**: Remove or honor `--allow-default-effort`, update the usage filename, and optionally align the lockfile with `connections.py:85`.

### 10. [nit] Onboarding copy in `getting_started.py` is imprecise for tenant-managed or paused workspaces
- **Location**: `server/pdos_next/domain/my_work/getting_started.py:145,205-209`.
- **Problem**: Line 145 always says `"平台还没有为本工作区配置小Pai 模型..."` even on non-platform workspaces or paused platform tenants, and `STEP_HOW["pai_ready"]` (line 206) still tells administrators to select and enable a default model in Settings even when the model is platform-managed and only personal budget is missing.
- **Concrete fix**: Tailor the `model_disabled` reason and `pai_ready` step instructions when platform-managed vs tenant-managed.

### 11. [nit] Narrow `ConfigurationVersion.source` annotation to `Literal["tenant", "platform"]`
- **Location**: `server/pdos_next/agent/model_configuration/service.py:57`.
- **Problem**: `source: str = "tenant"` accepts arbitrary strings at type-check time.
- **Concrete fix**: Type as `source: Literal["tenant", "platform"] = "tenant"`.
