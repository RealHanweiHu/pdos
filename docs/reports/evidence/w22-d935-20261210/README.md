# W22 D935 Evidence: Real Whole-Run Undo (`work.external_wait.record`), Phantom Exemption Removal, and 12-Operation Audit

Date: 2026-12-10  
Owner: agy (reviewed by Claude per P276 item 3)  
Worktree: `/Users/huhanwei/orca/workspaces/ai-native-R&D-platform/w22-frontend` (isolated DB: `.local/w22-agy/runtime.json`, `127.0.0.1:54842/pdos_test`, marker `3cc092e0-0f53-4c62-badf-bab33fa17ebf`)

---

## 1. Design Chosen and Why (P276 / D935)

### 1.1 `work.external_wait.record` — delete live `ExternalWaitCurrent` pointer under deferred DB guard

- **Mechanism**: When a human confirms `ai.run.revert` on a run that created an external wait (`revision == 1`, `action == 'create'`), `domain/projects/external_wait/revert.py` deletes the wait's row from `external_wait_currents`. Immutable `external_wait_versions`, `action_receipts`, `audit_entries`, and `outbox_events` stay untouched as permanent history.
- **Why deleting `ExternalWaitCurrent` (instead of a `withdrawn` state on `ExternalWaitCurrent`)**:
  - Every active reader across the platform inner-joins `external_wait_currents`:
    - `domain/projects/external_wait/views.py` (`workspace`, `target_suggestions`)
    - `domain/projects/cockpit/overview.py` (actions, overdue waits)
    - `domain/projects/work/views.py` (`_blocked` task derivation)
    - `domain/my_work/attention_external_wait.py` (personal attention queue)
    - `domain/automations/template_attention.py` (`external_wait_overdue` escalation)
    - `public.personal_inbox_reminders` SQL view (`s0_0941`)
    - `public.project_handover_items_of` SQL function
    - `domain/projects/tooling_progress.py` (`_waits`)
    - `agent/enterprise_search/business_sources.py`
    - `agent/domain_bindings/project_work_reads.py` (`work.external_wait.read` — untouched; returns 0 items and 403 by `wait_id` automatically)
  - Zero side-table tombstones (`UNIVERSAL_REVERT_OPERATIONS` stays `frozenset()`), zero per-view filters, and zero edits to `project_work_reads.py`.
  - No foreign keys reference `external_wait_currents`.
- **Database guards (`s0_1001_external_wait_run_undo.py`, `down_revision = "s0_1000"`)**:
  1. `GRANT DELETE ON public.external_wait_currents TO pdos_next_app` + RLS policy `external_wait_withdraw` using the same category write + project visibility predicate as `external_wait_advance` (`external_wait_versions` stays strictly immutable with no `DELETE` grant or policy).
  2. `protect_external_wait_current()` (`BEFORE INSERT OR UPDATE OR DELETE`) permits `DELETE` only for an active human acting as requester (`scope_actor() = scope_requester()`) with category write access.
  3. Deferred constraint trigger `external_wait_current_withdraw_atom` (`require_external_wait_withdraw()`) verifies at commit that:
     - a same-transaction `action_receipts` row (`operation = 'ai.run.revert'`, `subject_type = 'agent_run'`, `actor_id = requester_id = scope_requester()`, `run_id IS NULL`, `agent_run_id IS NULL`) exists;
     - its `confirmations` row is consumed for that exact `agent_run`;
     - `agent_runs.revert_receipt_id` and `reverted_at` match that receipt and scope;
     - every `external_wait_versions` row of `OLD.wait_id` (from `revision = 1, action = 'create'` through `OLD.revision`) belongs to that reverted run with no other receipts.
  4. `revert_nested_uuids(jsonb, integer)` + `revert_subjects_consumed(uuid, uuid, jsonb, uuid[])` learn `work.external_wait.record` / `external_wait` and refuse with 409 `UNDO_BLOCKED_BY_DEPENDENCY` whenever:
     - the run only modified a pre-existing wait (`revision 1` was not created by this run — no restore),
     - any later receipt touched the wait, or
     - any other row in any legacy or work/wait/attention/automation/supply/notification/inbox/handover table references the wait id or any of its version ids by column, FK, or nested JSONB (including nested `"id"` keys like `replaces: {"id": ...}` or task JSONB links, which `lifecycle_payload_links` previously skipped).

### 1.2 `quality.issue.create` and 6 other human-only phantom exemptions — removed from `private_drafts.RULES` and `KNOWN_GAPS`

- `quality.issue.create` cannot execute inside an agent run today: `quality/execution/service.py:_human` (L125) and `builds/professional_authority/service.py:351` reject `ctx.actor_id != ctx.requester_id` with 403 `NAMED_PERSON_REQUIRED`, `service.py:676` hardcodes `writer_id=ctx.requester_id`, and live DB `assert_quality_change_receipt()` requires `actor_id = requester_id` and `outbox_events.correlation_id = receipt.command_id`.
- Per Claude's P276/D935 decision, `quality.issue.create` stays human-only (no relaxation of `assert_quality_change_receipt`, no edits to SHA-256 frozen `schemas/quality_issues/contracts.py`), and its phantom exemption was removed from `private_drafts.RULES` and `KNOWN_GAPS`.
- Auditing the remaining 12 `KNOWN_GAPS` operations uncovered 6 more identical human-only phantom exemptions (`quality.capa.draft`, `change.request.create`, `product.definition.draft`, `verification.request.create`, `verification.schedule.propose`, `work.plan.propose`), which were given the same treatment (removed from `private_drafts.RULES` and `KNOWN_GAPS`, locked out by `test_human_only_operations_are_not_exempt`).
- `KNOWN_GAPS` shrank from **14 → 6** real AI-executable operations.

---

## 2. Audit of All 12 Other `KNOWN_GAPS` Operations (Code + Live DB + Tool Exposure)

### 2.1 Phantom exemptions removed in D935 (7 total, including `quality.issue.create`)

| Operation | Tool / Skill Exposure | Code Guard | Live DB Guard | Verdict |
|---|---|---|---|---|
| `quality.issue.create` | T0 in `tools.py`, `quality_issue.md` | `quality/execution/service.py:125` (`_human`) + `professional_authority/service.py:351` reject `actor_id != requester_id` (403); L676 writes `writer_id=ctx.requester_id` | `assert_quality_change_receipt` requires `actor_id = requester_id` & `outbox.correlation_id = receipt.command_id` | **Phantom** (removed) |
| `quality.capa.draft` | T0 in `tools.py`, `quality_issue.md` | Same host (`quality/execution/service.py:303,383,676`) | Same (`assert_quality_change_receipt`) | **Phantom** (removed) |
| `change.request.create` | T0 in `tools.py`, `change_control.md` | `change/execution/service.py:484` calls `supply_execution._human` (403 when `actor_id != requester_id` or non-human); L244 `professional.assess(..., write=True)` | Same (`assert_quality_change_receipt`) | **Phantom** (removed) |
| `product.definition.draft` | T0 in `tools.py`, `change_control.md` | `products/definitions.py:51-55` rejects `actor_id != requester_id` / `kind != 'human'` (403); `definition_inherit.py:75` calls `human()` | `m3_definition_publication_guard` | **Phantom** (removed) |
| `verification.request.create` | T0 in `tools.py`, `test_verification.md` | `verification/preparation/service.py:336` calls `supply_execution._human` (403) + `professional.assess(..., write=True)` | Formal verification binding / receipt checks | **Phantom** (removed) |
| `verification.schedule.propose` | T0 in `tools.py`, `test_verification.md` | Same host (`verification/preparation/service.py:336`) | Same | **Phantom** (removed) |
| `work.plan.propose` | T0 in `tools.py`, `work_management.md` | `projects/service.py:127` calls `npi.automatic.require_context` (`work.plan.propose` not in `NPI_AUTOMATIC` -> `CONFIRMATION_REQUIRED`); L130 also rejects non-`PlanApplyPayload` | `guard_plan_revision_base` | **Phantom** (removed) |

### 2.2 Real AI-executable operations remaining in `KNOWN_GAPS` (6 total, ordered by risk/priority)

| Priority | Operation | AI Execution Path Verified | Backing Tables & Incoming FKs | Reader & Reference Surface | Suggested Undo Strategy |
|---:|---|---|---|---|---|
| 1 | `proposal.item.patch` | `preproject/service.py:297,376` (skips `human()` for patches, protects human values); DB `m3_atom_guard` supports AI drafts; exposed in **10 proposal skills** | `proposal_items` (`<- proposal_item_versions`), `proposal_item_versions` | 13 modules: `preproject/{views,api,service,category_service,evidence_service}`, `m3_object_reads`, `primitive_facades`, `conversation_{acl,permissions}`, `context_admission`, `process_view`, `core/run_revert` (evidence links target `proposal_item`) | Append-only restore/remove version on `proposal_item_versions` + update `proposal_items` pointer (mirrors `knowledge_revert.py` & `definition_items`), blocked if proposal submitted or human edited item |
| 2 | `supply.commitment.record` | `supply_commitments/service.py:111-113` skips `human()` when `agent_run_id`; DB `require_supply_commitment` allows agent with `time_basis='source_claim'`; exposed in `build_execution.md` & `progress_intake.md` | `supply_commitment_currents` (**0 incoming FKs**), `supply_commitment_versions` | 5 modules: `supply_commitments/service`, `supply_execution/service`, `my_work/attention_supply_commitment`, `projects/activity_catalog`, `originals/lifecycle/catalog` | Same pattern as `external_wait`: delete `supply_commitment_currents` under deferred DB trigger for run-created commitments |
| 3 | `field.feedback.create` | `field_feedback/service.py:57` skips `human()` when `agent_run_id`; DB `assert_field_common` allows `actor_id <> requester_id` with `agent_run_id`; exposed in `SKILL.md` | `field_feedback_currents` (**0 incoming FKs**), `field_feedback_versions` (`<- controlled_change_selection_facts`, `field_response_records`) | 12 modules: `field_feedback/{owner,service,storage,views}`, `change/{controlled_store,graph_closure}`, `enterprise_search/{action_sources,field_feedback_*,presence}` | Same pattern as `external_wait`: delete `field_feedback_currents` under deferred DB trigger when no locate/response/change-selection followed |
| 4 | `knowledge.candidate.create` | `knowledge/service.py:114` skips `human()` when `agent_run_id`; DB `assert_knowledge_candidate` allows `actor.kind='agent'`; exposed in `experience_distillation.md` | `knowledge_candidate_currents` (**0 incoming FKs**), `knowledge_candidate_versions` (`<- knowledge_applicability_assessments`, `knowledge_rule_versions`) | 8 modules: `knowledge/{owner,service,views,assistant_*}`, `agent/memory/lessons` | Same pattern as `external_wait`: delete `knowledge_candidate_currents` under deferred DB trigger when unpublished & unassessed |
| 5 | `release.package.assemble` | `release/service.py:100,260` only enforces human/professional checks on `_T2` decisions (not `ASSEMBLE`); DB `assert_release_common` allows `actor_id <> requester_id` with `agent_run_id`; exposed in `release_handover.md` | `release_package_currents` (**0 incoming FKs**), `release_packages` (`<- release_decisions`, `release_exception_decisions`, `external_handoff_authorizations`) | 9 modules: `release/service`, `external_handoff/material_owner`, `governance/{api,npi_outcomes,service}`, `activity_catalog`, `project_current_context`, `conversation_acl` | Same pattern as `external_wait`: delete `release_package_currents` under deferred DB trigger when no decision/exception/handoff references the package |
| 6 | `research.snapshot.register` | `agent/subtasks/snapshot_command.py:325` handles `ctx.agent_run_id`; DB `kernel_snapshot_registration_guard` allows agent run; exposed in `public_research.md` | `public_web_snapshots` (`<- claims.snapshot_id`) | 25 modules: `agent/subtasks/snapshot_*`, `agent/domain_bindings/{category_research_refs,domain_adapter,domain_reads,m3_spec_compare,proposal_context}`, `enterprise_search/*`, `preproject/*` | Status transition (e.g. `withdrawn` on `public_web_snapshots` where every reader already requires `status IN ('ok','partial')`), blocked if any claim/proposal/definition/knowledge cites the snapshot |

---

## 3. Files Changed

- Added (D935):
  - `server/migrations/versions/s0_1001_external_wait_run_undo.py`
  - `server/pdos_next/domain/projects/external_wait/revert.py`
  - `server/tests/agent/kernel/test_external_wait_run_revert_pg.py`
  - `docs/reports/evidence/w22-d935-20261210/README.md`
- Modified (D935):
  - `server/pdos_next/core/run_revert.py` (copied baseline from `dorado`, wired `external_wait_revert` + `DIRECT_OPERATIONS`, kept `UNIVERSAL_REVERT_OPERATIONS = frozenset()`)
  - `server/pdos_next/domain/projects/external_wait/storage_schema.py` (kept SQL declarations in sync with `s0_1001` so `test_storage_schema_drift_pg.py` stays green without adding to `SUPERSEDED`)
  - `server/pdos_next/agent/domain_bindings/private_drafts.py` (removed 7 human-only phantom exemptions)
  - `server/tests/agent/kernel/test_run_revert_coverage.py` (copied baseline from `dorado`, shrank `KNOWN_GAPS` 14 → 6, added `test_human_only_operations_are_not_exempt`)
  - `server/tests/agent/kernel/test_universal_run_revert_pg.py` (copied baseline from `dorado`, updated parametrized ops to remaining `KNOWN_GAPS`: `supply.commitment.record`, `release.package.assemble`)
  - `server/tests/agent/kernel/test_private_drafts.py` (asserted all 7 phantom ops are not exempt)
  - `server/tests/core/test_p241_reduced_approvals.py` (asserted all 7 phantom ops are not exempt; switched `guard_tool` T0 check to `work.external_wait.record`)
  - `server/tests/projects/external_wait/test_storage.py` (asserted `external_wait_versions` has no DELETE policy while `external_wait_currents` has `external_wait_withdraw` + deferred `require_external_wait_withdraw()`)
- Copied baseline from `dorado` (unchanged):
  - `server/migrations/versions/s0_1000_run_revert_scope_fks.py`
  - `server/tests/core/test_storage_schema_drift_pg.py`

No forbidden files were modified (main checkout untouched; `project_work_reads.py`, `schemas/quality_issues/contracts.py`, `command_usage.json`, `primitive_facades.py`, `tools.py`, `conversation_acl.py`, `skill_packages/*` all untouched).

---

## 4. Verification Results

All runs executed against our isolated synthetic `pdos_test` (`127.0.0.1:54842/pdos_test`, `.local/w22-agy/runtime.json`):

1. **Migration round-trip (`s0_1000` ↔ `s0_1001`)**:
   - `.local/w22-agy/alembic.sh upgrade head` → **PASS**
   - `.local/w22-agy/alembic.sh downgrade s0_1000` → **PASS**
   - `.local/w22-agy/alembic.sh upgrade head` → **PASS**
2. **Schema & ORM guards**:
   - `tests/core/test_trusted_source_work.py::test_migration_matches_orm_and_test_guard` → **1 passed**
   - `tests/core/test_storage_schema_drift_pg.py` → **1 passed**
3. **New D935 external-wait PG tests (`tests/agent/kernel/test_external_wait_run_revert_pg.py`) — 8 passed**:
   - `test_external_wait_run_revert_removes_wait_from_every_reader_and_figures_agree` (real `DomainCommands.execute` → `figures.agree("tasks", ...)` before/after `work.blocked` 1 → 0 across `page.project_overview`, `page.project_work`, `xiaopai.work_tasks`; disappears from `external-waits` page, `attention`, `template_attention` overdue exceptions, `personal_inbox_reminders`, `xiaopai` `work.external_wait.read` list + direct `wait_id` 403, `project_overview`; non-requester 403; double-revert 409; immutable version + receipt retained)
   - `test_external_wait_later_human_receipt_blocks_run_revert` (409 `UNDO_BLOCKED_BY_DEPENDENCY`)
   - `test_external_wait_run_modifying_preexisting_wait_is_refused` (409 `UNDO_BLOCKED_BY_DEPENDENCY`)
   - `test_external_wait_referenced_by_another_wait_blocks_run_revert` (JSONB `replaces` → 409)
   - `test_external_wait_referenced_by_work_task_json_blocks_run_revert` (task JSONB reference → 409)
   - `test_external_wait_referenced_by_inbox_reminder_state_blocks_run_revert` (`inbox_states` reminder row → 409)
   - `test_external_wait_direct_sql_delete_without_revert_receipt_is_rejected_by_db` (deferred DB trigger rejects raw SQL DELETE)
   - `test_external_wait_multi_revision_within_same_run_reverts_cleanly` (rev 1 + rev 2 in same run reverts cleanly)
4. **Coverage, policy, storage, protocol, and PG regressions**:
   - `tests/agent/kernel/test_run_revert_coverage.py` → **4 passed**
   - `tests/agent/kernel/test_universal_run_revert_pg.py` → **2 passed**
   - `tests/agent/kernel/test_private_drafts.py` → **24 passed**
   - `tests/core/test_p241_reduced_approvals.py` → **8 passed**
   - `tests/projects/external_wait/test_storage.py` → **15 passed**
   - `tests/projects/external_wait/test_common_group.py` → **3 passed**
   - `tests/manufacturing/preparation/test_public_protocol.py` → **29 passed** (frozen `quality_issues/contracts.py` SHA-256 intact)
   - `tests/agent/kernel/test_revert.py` → **11 passed**
   - `tests/agent/kernel/test_progress_intake.py` → **20 passed**
   - `tests/agent/kernel/test_progress_intake_speed.py` → **15 passed**
   - `tests/agent/kernel/test_h1_ref_projections.py` → **3 passed**
   - `tests/agent/kernel/test_public_run_revert.py` → **6 passed**
   - `tests/agent/kernel/test_run_revert_knowledge_pg.py` → **2 passed**
   - `tests/projects/external_wait_pg/test_workflow.py` → **2 passed**
   - `tests/projects/work_pg/test_figure_scenes_pg.py` → **2 passed**
   - `tests/agent/kernel/test_progress_intake_pg.py` → **5 passed**
   - `tests/categories/preproject/test_evidence_revert_pg.py` → **5 passed**
   - `tests/categories/products/test_definition_item_revert_mixed_pg.py` → **3 passed**
   - `tests/agent/kernel/test_skill_quality_pg.py` → **7 passed**
   - **Total: 176 passed, 0 failed.**
5. **Lint & contract validation**:
   - `ruff check` on all 11 changed Python files → **All checks passed**
   - `python tools/validate_contracts.py` → **PASS** (`87 operations, 105 events, 70 acceptance IDs`)
