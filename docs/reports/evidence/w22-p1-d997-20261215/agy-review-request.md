# D997 外部等待指针守卫加固复核请求（给 agy）

Independent review of D997 (P276 item 3; tightening a DB guard on whole-run undo). You are reviewing Claude's work; you did not write it. You proposed it in the supply-commitment and field-feedback rounds.

Workspace: this worktree (w22-p1, branch w22/p1-figures). UNCOMMITTED, on top of the release-package undo you approved (also uncommitted). D997 files:
- server/migrations/versions/s0_1028_external_wait_undo_manifest.py (new; one string replacement in `require_external_wait_withdraw()`)
- server/tests/projects/npi/test_withdrawal_keeps_wait_pg.py (new)
- server/tests/agent/kernel/test_external_wait_run_revert_pg.py (one new case at the end)

What it does: the external-wait pointer guard now requires, like s0_1025–s0_1027, that the same-transaction `ai.run.revert` receipt lists this pointer in `external_wait_changes` (wait_id, removed_revision, status) and is not an NPI partial withdrawal (`project_planning_withdrawals`).

Evidence: round trip s0_1027↔s0_1028 restored the function byte for byte. New PG case: a run applies a plan (NPI) and records an external wait; the NPI partial withdrawal retains the wait; a patched withdrawal that also deletes the wait's Current is refused (422, pointer kept, run not reverted; DB log shows the new message), and the unpatched withdrawal commits with the wait kept. With s0_1028 downgraded the same stray delete committed (200) — the hole was real. Search cleanup case: a run with two versions of one wait, undone, then the ai.run_reverted projection leaves zero chunks for both versions. External-wait undo + NPI withdrawal + coverage: 24 passed.

Please check: correctness of the replaced fragment and the manifest shape it matches (core/run_revert.py external_wait_changes; s0_1017 manifest check), any legitimate undo now falsely refused, whether the NPI negative could pass for the wrong reason, and test gaps. Not in scope: the field-feedback/supply/release NPI negatives (same guard text, same pattern); say if you think one is still needed.

Constraints: READ-ONLY except one file: write your report to docs/reports/evidence/w22-p1-d997-20261215/agy-review.md. Do not edit, create or delete any other file, do not stage or commit, do not run alembic or anything that writes to any database, and do not start dev servers.

Deliverable (in that report file): a verdict — "approve", "approve with changes" or "block" — and numbered findings with file:line, severity (blocker / should-fix / nit), the concrete failure scenario, and a suggested fix. Write in Chinese.
