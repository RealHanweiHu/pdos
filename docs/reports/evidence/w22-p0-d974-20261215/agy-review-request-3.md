# D974 第三轮（小范围）复核请求（给 agy）

Your round-2 verdict was approve with changes (agy-review-2.md). Claude applied your three should-fixes and two nits, plus two changes you have not seen. Please review ONLY these, read-only:

1. `server/migrations/versions/s0_1030_build_kit_confirmation.py`: `revert_originals_consumed` now lists `build_kit_confirmations` in `wait_tables` (your nit 5c), so a whole-run undo is blocked when a named kit confirmation cites the run's supplier commitment. Upgrade/downgrade restore byte for byte (checked on a fresh DB).
2. NEW: `server/pdos_next/domain/builds/operational_facts/service.py` no-ledger branch: the bundle nature is `synthetic` when every operational issuer configured for this tenant/product/project is synthetic (a local drill), else `real`. Reason: change completion (`domain/change/build_adoption.py:281-286`) refuses mixing synthetic and real facts; with the ledger skipped, starts in synthetic drills had become `real` and broke `tests/change/execution/test_certified_order_pg.py`. Question: is deriving nature from the configured issuer sound, and can a real tenant ever get `synthetic` (or a drill get `real`) wrongly?
3. Applied: contracts re-exported (KitShortage pattern), `enumFields` has `allocation`, the stale-confirmation wording distinguishes old revision vs ownership change, `can_confirm` also requires write access, new PG test `tests/manufacturing/test_supply_commitments.py::test_kit_confirmation_cites_this_trials_commitments_only`.

Constraints: READ-ONLY except one file: write your report to docs/reports/evidence/w22-p0-d974-20261215/agy-review-3.md. No other edits, no staging/commits, no tests or database access, no dev servers.

Deliverable: verdict "approve", "approve with changes" or "block", numbered findings with file:line, severity, failure scenario, fix. Chinese.
