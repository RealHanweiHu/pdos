# D982 复核请求（给 agy）

Independent review of D982 (P276 item 3: a change to undo scope / write tiers needs review by the other party before commit). You are reviewing Claude's work; you did not write it.

Workspace: this worktree (w22-p1, branch w22/p1-figures). The change is UNCOMMITTED. Read it with `git status` and `git diff` plus the new untracked files:
- server/pdos_next/domain/categories/preproject/proposal_revert.py (new)
- server/pdos_next/core/run_revert.py (wiring; proposal.item.patch added to DIRECT_OPERATIONS)
- server/migrations/versions/s0_1022_proposal_item_run_undo.py (new; string-replaces 4 guard functions: m3_atom_guard, revert_originals_consumed, m3_evidence_link_atom, m3_evidence_run_revert_atom)
- server/tests/categories/preproject/test_proposal_item_revert_pg.py (new)
- server/tests/agent/kernel/test_run_revert_coverage.py (proposal.item.patch leaves KNOWN_GAPS)
- tasks/ai-native-integrated-todo.md, entry D982 (design, implementation notes, evidence)

What it does: whole-run undo (`ai.run.revert`) now covers 小Pai's `proposal.item.patch`. Each item the run touched gets one appended compensating version by the confirming human (run-created item -> removed version with empty source_refs; changed item -> exact copy of the version before the run), the proposal gets revision+1 and one proposal_revisions row; proposal_sources are recounted at commit inside the m3_atom_guard revert branch (definer), the same way m3_evidence_link_atom does for link reverts. The whole undo is refused with 409 UNDO_BLOCKED_BY_DEPENDENCY when: proposal not draft/returned or not the requester's; item changed or confirmed after the run; a submission since the run; another current item references a run-created item; a foreign active evidence link on the base or run versions. Patterns it follows: domain/categories/preproject/knowledge_revert.py (D916) and products/definition_items.prepare_revert.

Please check, adversarially:
1. Can an undo succeed when it should be refused (silent loss of a human value, evidence, or a reference; partial undo of a mixed Claim+link+item run)? Can a forged or replayed revert pass the new DB branches (identity, xmin/same-transaction binding, manifest equality)?
2. Can a legitimate undo be wrongly refused (false blocks), e.g. proposals that were returned and then revised by 小Pai, prepared-candidate (T1-confirmed) items, runs with several patches of the same item?
3. SQL correctness of the replaced guard text (syntax, NULL handling, ordering of deferred triggers, the source recount vs m3_proposal_guard path), and that downgrade restores the original function text exactly.
4. Consistency with AGENTS.md non-negotiable 1 (T0 reversibility, AI never gets T2) and the DC-11 / P165 / P241 rules.
5. Test gaps that matter.

Constraints: READ-ONLY except one file: write your report to docs/reports/evidence/w22-p1-d982-20261212/agy-review.md. Do not edit, create or delete any other file, do not stage or commit, do not run alembic or anything that writes to any database, and do not start dev servers. Offline reasoning and reading code/migrations is enough; you may run read-only commands (git, grep, cat).

Deliverable (in that report file): a verdict — "approve", "approve with changes" or "block" — and a numbered list of findings, each with file:line, severity (blocker / should-fix / nit), the concrete failure scenario, and a suggested fix. Say explicitly if you found nothing in an area. Write in Chinese.
