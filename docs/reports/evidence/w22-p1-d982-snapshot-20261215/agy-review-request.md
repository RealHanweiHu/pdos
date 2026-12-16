# 快照整次撤回实现复核（给 agy，第二轮）

You agreed the design with six required changes (agy-design.md in this folder). Claude implemented them; read claude-response-1.md here for the mapping. Review the IMPLEMENTATION per P276 item 3. You did not write it.

Files (uncommitted, on top of a5e616ce; D996 files in the same worktree are a separate, already-reviewed item — ignore them):
- server/migrations/versions/s0_1029_snapshot_run_undo_kept.py (new)
- server/pdos_next/core/run_revert.py (KEPT_ON_REVERT, _kept_snapshot, preview/apply manifest, pure-snapshot 409)
- server/pdos_next/agent/session/run_store.py (adopted snapshot candidate)
- server/pdos_next/agent/subtasks/registered_snapshot_reads.py (servable_snapshots)
- web/src/features/xiaopai/{run-withdrawal-result,xiaopai,candidate-undo}.tsx
- tests: tests/agent/kernel/test_snapshot_run_revert_pg.py (new), test_run_revert_coverage.py, test_universal_run_revert_pg.py
- docs/design/2026-10-08-pdos-next-design-confirmation.md (P282 at the end)

Please check: SQL correctness of every fragment (including NULL/ordering/collation in the manifest comparison, and that a snapshot receipt can't be used to smuggle another subject past the consumed scan); any legitimate undo now refused or illegitimate one admitted; the adopted-candidate branch (is `prepared_by_run_id` in the receipt result unforgeable enough?); whether leaving `category.knowledge.add` out of probe_receipt is acceptable; frontend rendering; test gaps.

Constraints: READ-ONLY except one file: write your report to docs/reports/evidence/w22-p1-d982-snapshot-20261215/agy-review.md. Do not edit any other file, do not stage or commit, do not run anything that writes to a database, no dev servers.

Deliverable: verdict "approve", "approve with changes" or "block", numbered findings with file:line, severity (blocker / should-fix / nit), failure scenario, suggested fix. Write in Chinese.
