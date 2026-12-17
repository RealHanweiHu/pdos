# D982 发布包撤回复核请求（给 agy）

Independent review of D982 part 4, whole-run undo of `release.package.assemble` (P276 item 3). You are reviewing Claude's work; you did not write it.

Workspace: this worktree (w22-p1, branch w22/p1-figures, HEAD 6a4bf452, which already holds the supply-commitment and field-feedback undos you approved). UNCOMMITTED changes:
- server/pdos_next/domain/manufacturing/release/revert.py (new)
- server/migrations/versions/s0_1027_release_package_run_undo.py (new; down_revision s0_1026; anchors on text s0_1026 installed)
- server/pdos_next/domain/manufacturing/release/service.py (`_row` refuses a series with no Current; `list_packages` lists only series that have one)
- server/pdos_next/core/run_revert.py (release.package.assemble joins DIRECT_OPERATIONS; plan, targets, apply, release_package_changes)
- server/tests/manufacturing/release_transactions/test_release_package_run_revert_pg.py (new, 4 PG cases on the real native release fixture)
- server/tests/agent/kernel/test_run_revert_coverage.py (KNOWN_GAPS is now only research.snapshot.register), test_universal_run_revert_pg.py (its example gap is now research.snapshot.register)

What it does: same shape as the two undos you approved, with the same hardened pointer guard (receipt must list the pointer in release_package_changes; never under an NPI partial withdrawal). A package series (`release_packages`, revision 1 has id = series_id) has one live `release_package_currents` pointer. The undo deletes the pointer of a series the run started and alone continued; refused (409) when the run only re-assembled someone else's series, anyone continued it later, an engineering/manufacturing decision (`release_decisions`) or a disposition (`release_dispositions`, D961c) names any version, or anything else references it. Decisions and dispositions are checked explicitly in Python, in `revert_originals_consumed` and in the new `require_release_package_withdraw()` (release_dispositions is not in the nested scan lists). Unlike the earlier two, the release service read versions directly: `list_packages` listed every version and `get_package` tolerated a missing pointer, so an undone package would still have shown. Since a series loses its pointer only through this undo, `_row` (every package read: get_package, assemble's previous, decisions, external handoff via get_package, governance gate evidence via release_evidence) now refuses such a series, and `list_packages` skips it. The DELETE policy copies the installed `release_advance` predicate.

Evidence: 小Pai's assemble works end to end through the real adapter when the run is bound to the originals assembly requires (smoke case); 4 PG cases pass (undo removes it from list and direct read, versions kept, non-requester 403, second undo 409; a person's re-assembly after the run blocks; a run that only re-assembled a person's series is refused; an undo that also deletes a person's package pointer is refused, DB log shows the new guard); upgrade/downgrade round trip restored all four functions byte for byte.

Please check, adversarially:
1. Undo succeeding when it should be refused, or a forged/replayed DELETE passing `require_release_package_withdraw()`.
2. False refusals, and whether the `_row` refusal breaks any legitimate path (superseded versions keep their series pointer; decisions/handoffs on the current version; UI projections; NPI outcomes; governance gates).
3. Readers that still show an undone package as live (enterprise search, 小Pai reads, exports, project overview, external handoff, exceptions).
4. SQL correctness, anchors, dynamic policy copy, downgrade symmetry.
5. Test gaps that matter.

Constraints: READ-ONLY except one file: write your report to docs/reports/evidence/w22-p1-d982-release-20261215/agy-review.md. Do not edit, create or delete any other file, do not stage or commit, do not run alembic or anything that writes to any database, and do not start dev servers.

Deliverable (in that report file): a verdict — "approve", "approve with changes" or "block" — and a numbered list of findings, each with file:line, severity (blocker / should-fix / nit), the concrete failure scenario, and a suggested fix. Say explicitly if you found nothing in an area. Write in Chinese.
