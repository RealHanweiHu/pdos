# agy Implementation Review (Round 3): P286 Platform-Configured Tenant Models (2026-12-17)

**Verdict: Approve with changes**

All 3 Round 2 blockers (`error_catalog.py` public category, `_valid_platform_routes` paused-baseline / chained-subtask handling, and `getting_started._pai_status` fail-open DB fallback) and all high-priority Round 2 should-fix items (`runtime.select` mid-resolve secret check, `task_routing` / `development_budget` fail-closed handling, `commands.prepared` admin-first ordering, Settings UI paused/credential display + `contracts.ts`, and `test_platform_models_pg.py`) have been addressed.

Local verification executed (read-only):
- `tests/agent/model_configuration/test_platform_models.py` + `tests/manufacturing/preparation/test_public_protocol.py`: **41 passed**
- `tests/agent/model_configuration/` (excluding `_pg`): **155 passed**
- `web/src/features/settings/model-configuration/render.test.mjs`: **10 passed**
- `test_platform_models_pg.py`: verified statically against `conftest.py`, `test_model_configuration_transactions.py`, and `test_host_runtime.py` (no PG database touched in this read-only review).

No blockers remain for commit or Beijing ECS cutover. There are **3 should-fix** items (one edge case when pausing a baseline referenced by `subtask_models`, an open `POST /v1/model-connections` write path on platform-managed tenants, and remaining test assertions/coverage) plus **2 carried-over nits**.

---

## Check-by-Check Assessment

### 1. Design Review Blockers 1–6 Status
| # | Design Blocker | Status | Evidence & Notes |
|---|---|---|---|
| 1 | `SessionConfigurationStore` / `evaluated_version` host plumbing & fail-closed | **Resolved** | `persistence.py:94-117` caches `TenantRuntime(PDOS_TENANT_RUNTIME_CONFIG)` by path; `host.py:410-425` re-validates on `(st_ino, st_mtime_ns, st_size)` and raises `SOURCE_UNAVAILABLE` fail-closed. `task_routing.py:99-112` and `development_budget.py:26-29` handle `SOURCE_UNAVAILABLE` consistently. (Not adding an explicit `host_config` parameter is an acceptable trade-off: mid-call `os.replace` skew fails closed via digest mismatch / `VERSION_CONFLICT`.) |
| 2 | RLS tenant isolation before returning platform models | **Resolved** | `persistence.py:148-159` (`SessionConfigurationStore.current`, `populate_existing=True`), `persistence.py:120-135` (`evaluated_version` via `_tenant_visible` scalar SQL select), `model_routes.py:72-79` (`kernel_model_configuration_lock`), `skill_qualification.py:148-153`, and `getting_started.py:124-127` all enforce FORCE RLS on `ModelConfigurationHead` before returning any platform model. `commands.py:96-99` and `service.py:193-194,268-269` verify admin authority before `refuse_platform_managed`. |
| 3 | Three direct DB readers (`task_models_reading`, `skill_qualification.current_model`, `getting_started._pai_status`) | **Resolved** | All three now read through `SessionConfigurationStore(session).current(...)` (`commands.py:170-176`, `skill_qualification.py:148-153`, `getting_started.py:124-127`). Full codebase grep confirms no remaining direct `ModelConfigurationVersion` readers bypass the store. |
| 4 | Pinned-secret checks skip only for explicit platform versions | **Resolved** | `ConfigurationVersion.source: Literal["tenant", "platform"]` (`service.py:57`) and `.platform` (`service.py:74-75`); all 3 comparisons (`model_routes.py:119-121`, `service.py:300-301`, `runtime.py:59-61`) skip only when `.platform` is `True`. Availability (`secret is None or not secret.available`) and mid-resolve rotation (`model_routes.py:130-133`, `runtime.py:118-120`) remain enforced for both tenant and platform versions. |
| 5 | `PlatformModel.metadata.connection_id` split-brain | **Resolved** | `host.py:229-235` (`PlatformModel.host_secret_only`) refuses `connection_id is not None`. |
| 6 | `enabled` kill-switch + dual-gate save refusal | **Resolved** | `PlatformModel.enabled` (`host.py:226`, `service.py:350`), `host.py:363-366` (pausing a baseline with `task_models` keeps the host file valid), `service.py:194,269,327-336`, `commands.py:96-99`, and `error_catalog.py:889` (`"MODEL_CONFIGURATION_PLATFORM_MANAGED": "FORBIDDEN_SCOPE"`, HTTP 403). One narrow `subtask_models`-targeting-baseline edge case remains in Finding 1. |

### 2. Tenant Isolation & RLS
- Confirmed no caller can obtain another tenant's platform model or read a platform model outside its RLS scope:
  - `SessionConfigurationStore.current` (`persistence.py:148-159`) requires `ModelConfigurationHead` under FORCE RLS with `populate_existing=True` before calling `platform_baseline(tenant_id)`.
  - `evaluated_version` (`persistence.py:120-135`) filters by `row.tenant_id == tenant_id` (`host.py:393`) and requires `_tenant_visible(session, tenant_id)` (column scalar select, never served from ORM identity map) before returning any platform candidate.
  - `host.py:378-379` refuses cross-tenant platform `configuration_id` references in `task_models` and `subtask_models`.
  - `getting_started._pai_status` (`getting_started.py:124-127`) now routes through `SessionConfigurationStore`.

### 3. Fail-Closed Behaviour & Non-Platform Tenant Compatibility
- Unset `PDOS_TENANT_RUNTIME_CONFIG`: `platform_versions` returns `[]` and `platform_baseline` returns `None` (`persistence.py:104-106`).
- Configured but unreadable/corrupt/relative host file: `TenantRuntime.configuration()` (`host.py:410-425`) raises `DomainError("SOURCE_UNAVAILABLE")` on every call; `getting_started._pai_status` returns `model_disabled` (no DB fallback), `task_routing.freeze_at_start` sets `head = None` (admitting the run for durable Worker failure), and `development_budget.current` returns `False`.
- Non-platform tenants: `ConfigurationVersion.binding_digest` omits `"source"` (`service.py:69-70`), preserving byte-for-byte existing digests (`test_platform_models.py:112-116`); `GET /v1/model-configuration` returns `{"configuration": None, "can_edit": True}` without `managed_by` (`commands.py:145-149`, `test_platform_models_pg.py:72`).

### 4. Secret Handling
- All three pinned-secret comparisons (`model_routes.py:119-121`, `service.py:300-301`, `runtime.py:59-61`) skip **only** for `getattr(..., "platform", False)` (`source == "platform"`). DB versions with `secret=None` still fail closed if a KMS secret appears.
- Availability checks remain intact everywhere, and both `model_routes.py:130-133` and `runtime.py:118-120` catch mid-resolve key rotation.

### 5. Save Path
- `ConfigurationService.plan` (`service.py:193-194`), `restore_reviewed_plan` (via `plan` at `service.py:255`), `apply_plan` (`service.py:268-269`), and `commands.prepared` (`commands.py:96-99`) all check admin authority first and then call `refuse_platform_managed(tenant_id)`.
- `refuse_platform_managed` (`service.py:327-336`) refuses whenever any `baseline=True` platform entry exists—whether `enabled=True` or `enabled=False`—with `403 FORBIDDEN_SCOPE` (`MODEL_CONFIGURATION_PLATFORM_MANAGED`).
- Note: `POST /v1/model-connections` (`connections.py:175-182`) is not yet gated by `refuse_platform_managed` (Finding 2).

### 6. Host-File Validation & Cutover Script
- Whitelist + secret slot match (`host.py:341-346`), `context_window_tokens` and `min(max_output_tokens, 32768)` equality (`host.py:349-352`), `connection_id` refusal (`host.py:229-235`), unique `(tenant_id, key)` and single baseline (`host.py:334-339`), paused-baseline `task_models` acceptance and chained `subtask_models` acceptance (`host.py:363-375`), cross-tenant candidate refusal (`host.py:378-379`), disabled non-baseline candidate / stale digest refusal (`host.py:381-383`), and `failover_routes` refusal (`host.py:384-386`) are implemented and tested.
- Remaining edge case in `_valid_platform_routes`: pausing a baseline that is also referenced as a `subtask_models` candidate (`host.py:381-383`, Finding 1).
- Cutover script (`/Users/huhanwei/Developer/ai-native-R&D-platform/.local/cloud-ai-switch-qwen38-20261215/switch-cloud-qwen38-p286.py`): reachable and unchanged since Round 2 (carried-over Nit 4).

### 7. Other Readers, UI/API Contract, `test_platform_models_pg.py`
- No other direct DB readers of tenant model configuration remain in `server/pdos_next/`.
- `server/tests/manufacturing/preparation/test_public_protocol.py:362-364` matches `dto.py` SHA-256 (`769c9b8b...`) and passes.
- `connected-settings.tsx:107-115,126` and `contracts.ts:41-42` cleanly render loading, paused, non-bound credential, and routed tier summaries while keeping editable sections hidden until `reading` resolves and whenever `managed_by === "platform"`.
- `test_platform_models_pg.py` covers revision-0 platform tenant end-to-end on real PG (settings reading, `managed_by`, bound KMS credential, 403 `FORBIDDEN_SCOPE` on preview, non-admin/other-tenant 403, `skill_qualification.current_model`, onboarding without `model_disabled`, and non-platform tenant coexistence). See Finding 3 for one loose assertion (`!= 403`) and remaining runtime/secret/UI test gaps.

---

## Numbered Findings

### 1. [should-fix] Pausing a baseline (`enabled=false`) still rejects the host file when a `subtask_models` entry targets that baseline
- **Location**: `server/pdos_next/agent/model_configuration/host.py:381-383` (same topology tested in `server/tests/agent/model_configuration/test_platform_models.py:268-277`).
- **Problem**: `host.py:363-366` computes `baselines` with `enabled=True` so pausing a platform-managed tenant with `task_models` keeps `tenant-runtime.json` valid. However, in the common two-model topology (`flash` baseline + `max` reasoning `task_model` + `max -> flash` `subtask_model`, exactly as constructed in `test_platform_models.py:268-277`), `subtask_models` names the baseline `flash` as `configuration_id`. When ops pauses the tenant by setting `flash.enabled = False`, lines 381–383 check `not entry.enabled or route.candidate_digest != version.binding_digest` against the disabled `flash` entry and raise `ValueError`, rejecting the entire `tenant-runtime.json` for all tenants. (Does not affect the initial Beijing cutover since `switch-cloud-qwen38-p286.py:114` clears `subtask_models`.)
- **Concrete fix**: In `host.py:381-383`, when `entry.baseline` is `True`, compare `route.candidate_digest` against `baselines[route.tenant_id].binding_digest` (the enabled baseline digest) instead of rejecting `not entry.enabled`; keep `not entry.enabled` rejected for non-baseline candidates. Runtime safety is unaffected because `model_routes.py:82`, `task_routing.py:113`, and `evaluated_version` (`persistence.py:132`) all refuse disabled baselines/candidates. Add a regression test in `test_platform_models.py` pausing the baseline in `test_subtasks_may_chain_from_a_routed_candidate_but_not_cross_tenants`.

### 2. [should-fix] `POST /v1/model-connections` still allows admins on platform-managed tenants to create KMS secrets and rewrite `tenant-runtime.json`
- **Location**: `server/pdos_next/agent/model_configuration/connections.py:175-182`.
- **Problem**: On platform-managed tenants, the UI hides "添加服务商", `PlatformModel` forbids `connection_id`, and `model.configuration.save` refuses activation. However, a tenant administrator calling `POST /v1/model-connections` (or `/v1/categories/{category_id}/model-connections`) directly can still create up to 100 KMS secrets and atomically rewrite `tenant-runtime.json` (using `.connections.lock`, which also differs from the cutover script's lockfile). While `HostConfiguration.model_dump_json()` preserves `platform_models` and the added connection cannot be activated, mutating the host file and KMS on a platform-managed tenant is unnecessary attack/race surface.
- **Concrete fix**: In `add_model_connection` (`connections.py:181`), call `refuse_platform_managed(ctx.tenant_id)` immediately after `authorize(session, ctx, host)`, returning `403 FORBIDDEN_SCOPE`.

### 3. [should-fix] Tighten `test_platform_models_pg.py:76` assertion and cover runtime routing, secret rotation, and UI platform rendering
- **Location**: `server/tests/agent/model_configuration/test_platform_models_pg.py:76`, `server/tests/agent/model_configuration/test_platform_models.py`, `web/src/features/settings/model-configuration/render.test.mjs`.
- **Problem**:
  - `test_platform_models_pg.py:76` checks `assert preview.status_code != 403`, which would silently pass on a `422` or `500` regression; asserting `preview.status_code == 200` proves non-platform preview actually succeeds.
  - Several modified P286 code paths still have no direct unit or PG test coverage:
    1. `ModelBindings.route` resolving a platform baseline and a `task_models` platform candidate, surviving key rotation between calls, and failing on mid-resolve rotation (`model_routes.py:108-133`);
    2. `RuntimeConfiguration.select()` catching mid-resolve KMS rotation on a platform version (`runtime.py:118-120`);
    3. `ConfigurationService.reading()` with rotated/missing secrets on platform vs tenant versions (`service.py:300-306`), and `task_models_reading` with non-empty `task_models` (`commands.py:161-177`);
    4. T1 `preview` created before cutover -> platform baseline added -> `POST /v1/model-configuration` (`apply_plan`) refused with 403, plus `commands.prepared` returning `MODEL_ADMIN_REQUIRED` (not `MODEL_CONFIGURATION_PLATFORM_MANAGED`) for non-admins;
    5. `getting_started._pai_status` returning `model_disabled` (fail-closed) when `PDOS_TENANT_RUNTIME_CONFIG` is unreadable even if an `enabled=True` DB row exists;
    6. Frontend render test for `ConnectedModelSettings` in `managed_by: "platform"` mode (enabled, paused, and missing credential).
- **Concrete fix**: Change `test_platform_models_pg.py:76` to `assert preview.status_code == 200, preview.text`, and add targeted tests for items (1)–(6) above.

### 4. [nit] Carried over: cutover script `switch-cloud-qwen38-p286.py` dead flag and stale usage filename
- **Location**: `/Users/huhanwei/Developer/ai-native-R&D-platform/.local/cloud-ai-switch-qwen38-20261215/switch-cloud-qwen38-p286.py:13-14,62-66,108,207`.
- **Problem**: `--allow-default-effort` is parsed at lines 62–66 but never read (`openai_reasoning_effort="low"` is hardcoded at line 108); lines 13–14 still say `switch-cloud-qwen38.py`; line 207 locks `/run/lock/pdos-live-ai-import.lock` rather than `tenant-runtime.json.connections.lock` (mitigated by SHA-256 CAS at line 210).
- **Concrete fix**: Remove or honor `--allow-default-effort` and update the docstring filename if this script is kept for future cutovers.

### 5. [nit] Carried over: `getting_started.py` onboarding copy for tenant-managed or paused workspaces
- **Location**: `server/pdos_next/domain/my_work/getting_started.py:133,193-197`.
- **Problem**: Line 133 always says `"平台还没有为本工作区配置小Pai 模型..."` even on tenant-managed workspaces or paused platform workspaces, and `STEP_HOW["pai_ready"]` (line 194) still instructs administrators to select and enable a default model in Settings even when the workspace is platform-managed and only personal budget is missing.
- **Concrete fix**: Tailor the `model_disabled` reason and `pai_ready` instructions based on whether the tenant is platform-managed or paused.
