# W22 P0 Group A Evidence: D954 + B-22 + H3 (2026-12-11)

- **Worktree**: `w22-p0-gate` (base `2a490462` + W22 integrated base at Alembic head `s0_1001`)
- **Isolated test DB**: `127.0.0.1:63234/pdos_test` (marker `d9a92738-8cde-4bc9-a94a-a9832b64ef0c`, `.local/w22-p0-gate/runtime.json`)
- **Migration added**: `s0_1004` (`down_revision = "s0_1001"`, `server/migrations/versions/s0_1004_stage_condition_resolution.py`)
- **Decision basis**: P277 items 4 & 7 (`docs/design/2026-10-08-pdos-next-design-confirmation.md#p277`)

---

## 1. What Changed and Why

### 1.1 D954 (P0-B-01): Current-Effective Condition Recheck + Named Close/Waive Command + Red-Line Guard
- **Current-effective recheck** (`server/pdos_next/domain/projects/governance/service.py`, `conditions.py`):
  - Added `_effective_release_reference()` to resolve a passed source stage's bound release package (`body["bindings"][source_stage_id]["release_package"]`) via `ReleasePackage.series_id -> ReleasePackageCurrent` to the series's **current effective revision**. If the source stage had no bound package, it falls back to the current stage's bound release package (also resolved to its current effective revision).
  - Updated `gate()`'s source-stage evaluation callback to use `_effective_release_reference()` and merge the resolved source read set into `required_source_read_set`.
  - When a carried condition is already resolved (`item.get("resolution")`), `conditions.checks()` marks it `READY` with resolution detail instead of staying stuck on an outdated source snapshot.
- **Named human T1 condition resolution** (`work.stage.condition.resolve` -> event `stage.condition_resolved`):
  - Added `ConditionResolvePayload` (`condition_key`, `action: Literal["close", "waive"]`, required `reason`, `confirmation_token`) in `governance/schemas.py` and registered it as human T1 in `core/command_handlers.py`, `core/service.py`, `agent/domain_bindings/generic_candidates.py`, `agent/domain_bindings/command_usage.json`, `agent/skill_packages/work_management.md`, `contracts/auxiliary-operations.json`, `contracts/events.json`, and regenerated `contracts/payloads.schema.json`.
  - Only the project owner (named human, `ctx.agent_run_id is None`, with consumed T1 confirmation and receipt) may resolve a single carried condition (`condition:<id>`) or follow-up (`follow_up:<task_id>`) on the current stage. Duplicate resolution is rejected (`409 VERSION_CONFLICT`); non-owner is rejected (`403 FORBIDDEN_SCOPE`); short/empty reason is rejected (`422`).
- **Red-line condition guard (Python + PostgreSQL)**:
  - `conditions.is_redline()` checks the condition's persisted `redline` flag, `PERMANENT` keys (`eol_test_capability`, `first_production_release`), `body["stages"][*]["outcomes"]`, and the pinned `FrameworkRevision.document["outcomes"]`.
  - `conditions.fixed()` / `conditions.apply()` persist `"redline": true` on carried red-line conditions.
  - `work.stage.condition.resolve` rejects `action="waive"` on any red-line condition (`422 VALIDATION_FAILED`) and rejects `action="close"` on a red-line condition while its underlying check is still unsatisfied (`BLOCKED`/`UNKNOWN`, `422 VALIDATION_FAILED`).
  - Migration `s0_1004` installs `require_named_condition_resolution()` and deferred constraint trigger `named_condition_resolution` on `project_governance_events` (`WHEN (NEW.operation='work.stage.condition.resolve')`), enforcing confirmation/reason/actor/receipt binding and blocking waiving or unsatisfied closing of red-line conditions inside PostgreSQL (`ERRCODE 23514`).

### 1.2 Follow-Up Reassignment Fix (`domain/projects/governance/follow_ups.py:85`)
- Removed the stale assignee equality pin (`and row.body["assignee_id"] == item["owner_id"]`) at `follow_ups.py:85` so a follow-up task reassigned to another project member still satisfies `follow_up:<task_id>` once completed and accepted (`owner.retained` + `owner.sources_current`).
- Added `follow_ups.current_owner_id()` so `conditions.suggest()` and `conditions.fixed()` track the follow-up task's current assignee when carried across stages, and added `item.get("resolution")` handling in `follow_ups.checks()` so a cancelled/superseded follow-up can be closed by the owner via `work.stage.condition.resolve`.

### 1.3 B-22: `portable_inflator` Stage Gate Defaults (`governance/rules.py`, `npi/starter.py`)
- Previously `tooling`, `tool_trial`, and `certification` were absent from `STAGES` / `ENTRY` in `governance/rules.py` and fell back to `["engineering"]` in `governance/service.py:138-139`, demanding a formal engineering-approved release package before T0/T1 mold trials and certification reports.
- Aligned `STAGES` and `ENTRY` for `tooling`, `tool_trial`, and `certification` to `["baseline"]`:
  - **Why**: For a 5–30 person hardware team, a formal engineering/manufacturing release package (requiring manufacturing baseline publication, formal configuration/verification bundle, and T2 release policy signoff) is a PVT/MP artefact, not something that exists at T0 mold release, T1 trial sign-off, or lab certification. At `tooling`, `tool_trial`, and `certification`, the real gate evidence is the approved plan baseline (`baseline`, keeping empty-outcome mold-reuse stages from collapsing into empty-check `UNKNOWN`) plus each stage's own framework outcomes (`tooling_release`/`mold_design_review`/`mold_t0_samples`, `mold_t1_samples`/`tool_trial_inspection`/`golden_sample_signoff`, `reliability_report`/`certification_report`/`battery_transport_certification` with redlines intact). `pvt` and `mp` retain `["engineering", "manufacturing", "delivery"]`.
- Existing adopted governance ledgers keep their frozen stage rules; newly published frameworks and newly adopted plans pick up the aligned defaults.

### 1.4 H3 (P277 item 7): Freeze Points Moved to DVT (`domain/projects/npi/starter.py`)
- Moved `cert_sample_freeze` in `_STANDARD_FREEZE_POINTS` (used by `smart_appliance` and `regulated_safety`) from `evt` to `dvt`.
- Moved `rf_ota_freeze` in `_IOT_CONNECTED_NEW` (`iot_connected`) from `evt` to `dvt`.
- `portable_inflator` keeps `cert_sample_freeze` at `tool_trial`. Presets only affect frameworks published afterwards.

---

## 2. Before / After Real-PG Defect Tests (`tests/projects/test_stage_condition_gate_p0_pg.py`)

| Test | Before Change (Real PG) | After Change (Real PG) |
| --- | --- | --- |
| `test_d954_release_condition_follows_current_revision_and_waive_unblocks_final_stage` | **FAILED**: `AssertionError: assert 'UNKNOWN' == 'READY'` (carried `engineering` condition bound to `pkg_v1` stayed `UNKNOWN` after `pkg_v2` was assembled and approved) | **PASSED** (carried `engineering` turned `READY` on `pkg_v2`; peer resolve denied 403; owner waived `baseline` with receipt; duplicate rejected 409; final stage `dvt` passed and `completed is True`) |
| `test_d954_redline_condition_cannot_be_waived_or_closed_unsatisfied` | **FAILED**: `403 FORBIDDEN_SCOPE` (no `work.stage.condition.resolve` command existed and no red-line guard) | **PASSED** (waiving or closing unsatisfied red-line `eol_test_capability` rejected 422; waiving non-redline `yield_report` succeeded with receipt; `named_condition_resolution` PG trigger verified installed) |
| `test_follow_up_task_can_be_reassigned_and_still_satisfies_stage_gate` | **FAILED**: `AssertionError: assert 'UNKNOWN' == 'READY'` (`follow_ups.py:85` rejected reassigned assignee) | **PASSED** (reassigned follow-up completed by new member satisfies `follow_up:<task_id>` with `READY` and completion receipt) |
| `test_b22_portable_inflator_stage_rules_avoid_premature_engineering_release` | **FAILED**: `AssertionError: tooling: assert 'engineering' not in ['engineering']` | **PASSED** (`tooling`, `tool_trial`, `certification` use `["baseline"]`; `pvt` & `mp` retain `["engineering", "manufacturing", "delivery"]`) |
| `test_h3_preset_certification_and_rf_freeze_points_move_to_dvt` | **FAILED**: `AssertionError: smart_appliance: assert 'evt' == 'dvt'` | **PASSED** (`smart_appliance` & `regulated_safety` `cert_sample_freeze == "dvt"`, `iot_connected` `rf_ota_freeze == "dvt"`, `portable_inflator` `cert_sample_freeze == "tool_trial"`) |

---

## 3. Migration Round Trip & Guards

- **Migration round trip**:
  - `.local/w22-p0-gate/alembic.sh upgrade head` (`s0_1001 -> s0_1004`)
  - `.local/w22-p0-gate/alembic.sh downgrade s0_1001` (`s0_1004 -> s0_1001`, drops trigger & function cleanly)
  - `.local/w22-p0-gate/alembic.sh upgrade head` (`s0_1001 -> s0_1004 (head)`)
  - Exit code `0`, current head `s0_1004 (head)`.
- **Core schema & import guards**:
  - `tests/core/test_trusted_source_work.py::test_migration_matches_orm_and_test_guard`: **PASSED**
  - `tests/core/test_storage_schema_drift_pg.py`: **PASSED**
  - `tests/core/test_layer_imports.py`: **PASSED**
- **Contracts & lint**:
  - `tools/export_contracts.py`: `Exported 148 implemented payload schemas and actual OpenAPI routes.`
  - `tools/validate_contracts.py`: `v1.1 catalog/source coverage passed: 87 operations, 106 events, 70 acceptance IDs.`
  - `ruff check` on all changed Python files: `All checks passed!`

---

## 4. Regression Counts

- **Batch 1 (83/83 passed, 46.16s)**:
  - `tests/core/test_trusted_source_work.py::test_migration_matches_orm_and_test_guard`
  - `tests/core/test_storage_schema_drift_pg.py`
  - `tests/core/test_layer_imports.py`
  - `tests/core/command_catalog/test_catalog.py`
  - `tests/core/test_p241_reduced_approvals.py`
  - `tests/agent/kernel/test_command_usage.py`
  - `tests/agent/kernel/test_work_skill_contracts.py`
  - `tests/agent/kernel/test_generic_candidates.py`
  - `tests/agent/kernel/test_instructed_direct_p271.py`
  - `tests/agent/kernel/test_h1_exposure_and_rubrics.py`
  - `tests/projects/npi/test_framework.py`
  - `tests/projects/npi/test_stage_gate_start.py`
  - `tests/projects/test_governance_batch.py`
- **Batch 2 (31/31 passed, 277.59s)**:
  - `tests/projects/test_stage_condition_gate_p0_pg.py` (5)
  - `tests/projects/test_stage_conditions.py` (3)
  - `tests/projects/test_project_governance.py` (6)
  - `tests/projects/test_stage_review_pack.py` (1)
  - `tests/projects/npi/test_framework_starter_pg.py` (4)
  - `tests/projects/npi/test_default_template_pg.py` (9)
  - `tests/projects/work_pg/test_workflow.py` (3)
- **Total**: **114 passed, 0 failed**.

---

## 5. Non-Negotiables & What Is Left

- **Non-negotiables preserved**: AI never executes T2; `pdos_agent` retains zero writes on `project_governance_events`; `work.stage.condition.resolve` is a human-only T1 command requiring named project-owner confirmation and receipt (never added to `INSTRUCTED_DIRECT_OPERATIONS`, `npi.automatic.OPERATIONS`, or T0); no commits, no push, no paid model calls.
- **What is left**:
  1. Claude review of this change per P276 item 3 and coordinator migration re-chaining of `s0_1004` at integration.
  2. Frontend action button on `web/src/features/projects/project-governance.tsx` to invoke `work.stage.condition.resolve` directly from the stage-gate UI (not required for this backend P0 slice; backend command + history projection are ready).
  3. Second-signer risk acceptance for carrying `BLOCKED` / red-line items into the next stage belongs to Group B (`D960`); this slice already persists `"redline": true` on carried conditions as the hook for `D960`.
