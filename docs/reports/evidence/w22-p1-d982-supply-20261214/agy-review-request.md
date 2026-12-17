# D982 供应承诺撤回与 D995 复核请求（给 agy）

Independent review of D982 part 2 (supply commitments) and D995 (P276 item 3: a change to whole-run undo scope or to what 小Pai can write needs review by the other party before commit). You are reviewing Claude's work; you did not write it.

Workspace: this worktree (w22-p1, branch w22/p1-figures, HEAD 80ae093a). The change is UNCOMMITTED. Read it with `git status` and `git diff`, plus these new untracked files:
- server/pdos_next/domain/manufacturing/supply_commitments/revert.py (new: prepare/targets/apply)
- server/migrations/versions/s0_1025_supply_commitment_run_undo.py (new; down_revision s0_1024)
- server/tests/agent/kernel/test_supply_commitment_run_revert_pg.py (new, 6 PostgreSQL cases)
Modified:
- server/pdos_next/core/run_revert.py (supply.commitment.record joins DIRECT_OPERATIONS; plan, targets, apply, supply_commitment_changes manifest)
- server/pdos_next/domain/manufacturing/supply_commitments/service.py (`_demand`, D995)
- server/tests/agent/kernel/test_run_revert_coverage.py (supply.commitment.record leaves KNOWN_GAPS)
- server/tests/agent/kernel/test_universal_run_revert_pg.py (the "refused honestly" case now uses field.feedback.create, still a gap)

What it does

1. Whole-run undo (`ai.run.revert`) of 小Pai's `supply.commitment.record`, modelled exactly on the external-wait undo (D935 `s0_1001`, D967 `s0_1017`; Python in domain/projects/external_wait/revert.py). Commitments are an append-only version chain (`supply_commitment_versions`) with one live pointer (`supply_commitment_currents`) that every reader goes through (build supply-commitments page, get_commitment, supply recovery options `_build_commitments`, personal attention `attention_supply_commitment.py`, 小Pai `supply.commitment.read` -> build_view). Undo deletes the pointer; versions and receipts stay. Only a run that created the commitment (revision 1 `create`) and wrote every later version itself can be undone; a run that only revised/closed/reopened a pre-existing commitment, a later human version, or any other row referencing the commitment or its version ids -> 409 UNDO_BLOCKED_BY_DEPENDENCY. Migration s0_1025: GRANT DELETE + DELETE policy on supply_commitment_currents (same build-visibility predicate as read/advance); DELETE branch in protect_supply_commitment_current(); new deferred constraint trigger require_supply_commitment_withdraw(); string-replaced revert_originals_consumed (new commitment_ids, target branch, reuse of the wait_tables nested-uuid scan), revert_subjects_consumed (preflight requires live pointer) and m3_evidence_run_revert_atom (probe list, target union, supply_commitment_changes manifest, per-original "pointer gone" check). Downgrade refuses while withdrawn commitments exist; on an empty DB the round trip restored all function text byte for byte.

2. D995, found while testing: 小Pai could never create a supply commitment. `validate` -> `_demand` -> supply_execution `_bound` -> builds.demand.load_bound_demand -> builds.service._linked -> configurations.get_engineering, whose `_human` gate admits only a named human ("配置草稿由当前具名本人办理", 403). 小Pai's revise/close/reopen do not load demand, so they worked. Fix: for a non-human context, `_demand` reads the pinned demand in a separate READ ONLY REPEATABLE READ `tenant_session` as the run's requester (actor=requester=run.requester_id), the same way 小Pai's read tools already run (`project_work_reads` uses `human_snapshot`). The write itself is unchanged: still the run's T0 write, checked by the existing DB atom `require_supply_commitment` (AI branch needs a bound run, source_claim time basis and exact original lines). The configuration `_human` gate is not changed.

Please check, adversarially:
1. Can an undo succeed when it should be refused (silent loss of a human value or of a reference; partial undo of a mixed run, e.g. commitment + Claim or + external wait in one run)? Can a forged/replayed DELETE pass require_supply_commitment_withdraw (same-transaction receipt binding via xmin, consumed confirmation, run binding)?
2. False refusals of a legitimate undo (e.g. create+revise+close in one run; two commitments in one run; rows that legitimately mention a commitment, such as notifications auto-emitted for the commitment's own receipt).
3. SQL correctness of each replaced fragment (anchors unique, syntax, NULL handling, ar.product_id NULL, ordering of deferred triggers, revert_nested_uuids scan cost), and downgrade symmetry.
4. D995: does reading the pinned demand as the requester in a separate snapshot widen what 小Pai can see or write beyond what the requester could? Any consistency hole from reading demand outside the write transaction (build revision is re-checked by `_build`; readiness snapshot is pinned)? Is a different fix better (e.g. relax configurations `_human` for bound runs)? Are other AI-exempt supply operations broken the same way (e.g. `supply.kit.compute` goes through supply_execution `_human`, "供给来源与计算由当前具名本人办理") and should they be listed as phantom exemptions like D935 did?
5. Consistency with AGENTS.md non-negotiable 1 (T0 reversibility, AI never gets T2), DC-11 / P165 / P241, and the D935/D967 precedent.
6. Test gaps that matter.

Constraints: READ-ONLY except one file: write your report to docs/reports/evidence/w22-p1-d982-supply-20261214/agy-review.md. Do not edit, create or delete any other file, do not stage or commit, do not run alembic or anything that writes to any database, and do not start dev servers. Reading code and migrations is enough; you may run read-only commands (git, grep, cat).

Deliverable (in that report file): a verdict — "approve", "approve with changes" or "block" — and a numbered list of findings, each with file:line, severity (blocker / should-fix / nit), the concrete failure scenario, and a suggested fix. Say explicitly if you found nothing in an area. Write in Chinese.
