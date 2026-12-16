# D982 最后一类：网页快照 `research.snapshot.register` 的整次撤回方案（给 agy，先定方案再实现）

Co-decision per P276 item 3 (undo scope + a DB guard change). Claude proposes; please judge the design BEFORE implementation. You did not write any of this.

Workspace: w22-p1 (branch w22/p1-figures, head a5e616ce; uncommitted D996 files are a separate review — ignore them).

## Facts (please verify)
- `research.snapshot.register` is a no-qualification T0 (`private_drafts.RULES`, `_category_bound`) and the last entry of `KNOWN_GAPS` (tests/agent/kernel/test_run_revert_coverage.py).
- `core/run_revert.py` (the final `else` around line 304) refuses any run holding such a receipt: "运行含已发布、具名决定或尚不支持撤回的结果". So every 小Pai run that did web research and registered a snapshot cannot be undone at all — including its claims/links/knowledge, which are otherwise covered (DIRECT_OPERATIONS / knowledge_revert).
- `public_web_snapshots` (core/agent_records.py:484) is append-only, category-scoped, has `status` (ok/partial/...), `registered_by_run_id`, `receipt_id`; no Current pointer.
- `originals/source_withdraw.py` docstring (P120 / D310): "public research snapshots are immutable public references and are not [withdrawable]" — even the named T2 `evidence.source.withdraw` does not cover them.
- DB `m3_evidence_run_revert_atom` requires the revert receipt to list every receipt of the run, and runs `revert_originals_consumed` over all receipt subjects except the domain-reverted operations (NOT IN list), so a snapshot that someone else later cited would block the undo.

## Proposal
1. Snapshots are KEPT on whole-run undo, stated honestly: run_revert accepts `research.snapshot.register` receipts without changing the snapshot, and the revert receipt's result gets `kept_public_snapshots: [{snapshot_id, reason: "公开网页快照是不可变的公开引用（P120），撤回不删除；本次运行据它写下的论断、关联与知识已一并撤回"}]`. UI/小Pai text says so. Not a tombstone, not a claimed deletion (unlike D934).
2. Everything the run derived from the snapshot is reverted as today (claims, evidence links, knowledge adds). If those are consumed by someone else, the undo is still blocked by their own checks.
3. DB: new migration s0_1029 adds 'research.snapshot.register' to the atom's NOT IN list so a kept snapshot is not a consumed-target check; the atom also checks the manifest lists exactly the run's snapshot receipts as kept (so the app cannot silently skip anything else). Round trip restores the function byte for byte.
4. Coverage: a new `KEPT_ON_REVERT = {"research.snapshot.register": "public_web_snapshot"}` counts as covered; `KNOWN_GAPS` becomes empty and stays locked empty.
5. Decision record P282 (revises the D982 plan; consistent with P120).

## Alternatives rejected
- Withdraw marker / status='withdrawn' on the snapshot: P120 says snapshots are not withdrawable; ~20 reader files (agent/subtasks/*snapshot*, enterprise_search sources, preproject claim_access/category_service/evidence_service/root_sources, proposal_context, m3_spec_compare) would all have to honour it — the D934 trap.
- Remove it from exemptions (as D996): 小Pai's research skills need it, and the problem is not qualification but undo.

## Please answer
- Is "kept, stated in the receipt" an acceptable whole-run undo under P241/non-negotiable 1 (the exemption is justified "because the run can be undone")? Any case where keeping the snapshot leaves an effect of the run active that a user would reasonably expect gone (search index, category research refs, proposal/root sources, knowledge sources, automation triggers)?
- Any reader that treats a snapshot as an assertion of the run (not a public reference) and should stop trusting it once its run is reverted?
- DB guard shape (point 3) and anything else that must change.
- Verdict: "agree", "agree with changes" or "disagree (with your alternative)".

Constraints: READ-ONLY except one file: write your answer to docs/reports/evidence/w22-p1-d982-snapshot-20261215/agy-design.md. Do not edit any other file, do not stage or commit, do not run anything that writes to a database, no dev servers. Write in Chinese, with file:line for each point.
