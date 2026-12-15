# D982 现场反馈撤回复核请求（给 agy）

Independent review of D982 part 3, whole-run undo of `field.feedback.create` (P276 item 3: a change to whole-run undo scope needs review by the other party before commit). You are reviewing Claude's work; you did not write it.

Workspace: this worktree (w22-p1, branch w22/p1-figures, HEAD 80ae093a). UNCOMMITTED. The supply-commitment undo you reviewed earlier (s0_1025, D995) is in the same uncommitted diff; this round is about field feedback, built on top of it:
- server/pdos_next/domain/quality/field_feedback/revert.py (new)
- server/migrations/versions/s0_1026_field_feedback_run_undo.py (new; down_revision s0_1025; anchors on text s0_1025 installed)
- server/tests/agent/kernel/test_field_feedback_run_revert_pg.py (new, 6 PostgreSQL cases)
- server/pdos_next/core/run_revert.py (field.feedback.create joins DIRECT_OPERATIONS; plan, targets, apply, field_feedback_changes)
- server/tests/agent/kernel/test_run_revert_coverage.py (field.feedback.create leaves KNOWN_GAPS)

What it does: same shape as the supply-commitment undo, already hardened per your two rounds (the pointer guard requires the receipt to list this pointer in its manifest and refuses NPI partial withdrawals). 小Pai writes only revision 1; location (`field.feedback.locate`), actions and follow-up links are confirmed steps a named person takes, and each blocks the undo. The undo deletes the `field_feedback_currents` pointer while it is still at revision 1, with no later version, no `field_response_records` row and no other reference; versions and receipts stay. Differences from supply: feedback can be category-level (product NULL), so every product comparison is `IS NOT DISTINCT FROM`; the DELETE policy copies the installed `field_advance` predicate from pg_policies at upgrade time; field_response_records is checked explicitly (it is not in the nested-reference scan lists). Readers checked: field feedback page and owner.current (via Current), enterprise search `field_feedback_sources` (inner join on the pointer), relations (edges between versions), project lifecycle, change graph.

Evidence so far: 小Pai create works end to end through the real adapter (no D995-style blocker); 6 PG cases pass (every-reader removal + versions/receipt kept + non-requester 403 + second undo 409; a named location after the run blocks; a notification referencing it blocks; an incomplete manifest rolls back two pointers and retry succeeds, DB log shows the new pointer guard refusing; direct DELETE refused); upgrade/downgrade round trip restored the four functions byte for byte.

Please check, adversarially:
1. Can an undo succeed when it should be refused, or a forged/replayed DELETE pass `require_field_feedback_withdraw()`? Category-level NULL handling in every new fragment.
2. False refusals (e.g. two feedbacks in one run, category- vs product-level runs, rows that legitimately mention the feedback such as its own outbox/audit).
3. Readers that bypass the Current and would still show undone feedback as live (enterprise search events/relations/presence/action_sources, exports, my-work, 小Pai reads).
4. SQL correctness of each replaced fragment, the dynamic policy copy, and downgrade symmetry.
5. Test gaps that matter.

Constraints: READ-ONLY except one file: write your report to docs/reports/evidence/w22-p1-d982-field-20261215/agy-review.md. Do not edit, create or delete any other file, do not stage or commit, do not run alembic or anything that writes to any database, and do not start dev servers.

Deliverable (in that report file): a verdict — "approve", "approve with changes" or "block" — and a numbered list of findings, each with file:line, severity (blocker / should-fix / nit), the concrete failure scenario, and a suggested fix. Say explicitly if you found nothing in an area. Write in Chinese.
