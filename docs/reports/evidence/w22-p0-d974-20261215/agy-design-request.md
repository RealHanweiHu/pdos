# D974（P279 第 1 项）方案共同决定请求（给 agy，先定方案再实现）

Co-decision per P276 item 3 (new named confirmation tier + DB guard on build start). Claude proposes; judge the design BEFORE implementation. You did not write any of this.

Workspace: w22-p1 (branch w22/p1-figures, head 5549070b). A PG regression is running in this tree: READ-ONLY, do not run tests or anything touching a database.

## P279 (user decided 12-12, docs/design/2026-10-08-pdos-next-design-confirmation.md "### P279")
Pilot does not compute inventory. "齐套" becomes a one-time named confirmation by the owner with the shortage list and supplier commitments attached; `build.start` no longer pre-reserves inventory; samples and lots are still recorded; inventory/occupancy tables stay read-only history. Acceptance: on a real DB a build with no inventory records starts after the owner confirms kit by name, producing no occupancy; without the confirmation it is refused with the shortage list; historical occupancies stay readable; tests fail before and pass after.

## Facts found (please verify)
- `build.start` (domain/builds/start/service.py apply ~953) calls `operational_facts.service.reserve` (~1015-1028), which writes `operational_material_holds` and `operational_resource_occupancies` and bumps `operational_asset_sentinels`, storing them in `build_starts.reservations`.
- An unmanaged path already exists: no `build_operational_current` row + category default policy → bundle READY with `external_allocation_not_used` ("本轮无外部物料或资源台账，开工由工程和制造具名批准。"), `reserve` returns empty, start marked `"allocation":"unmanaged"` (operational_facts/service.py 1174-1207, 1446-1452; start/service.py 926, 1058). No test in tests/builds/start covers it.
- With operational facts present, `material_shortage` is BLOCKED and NON_WAIVABLE includes `complete_atomic_material_and_resource_reservation` (start/rules.py 10-17).
- DB: `protect_build_start_binding()` (s0_0413) requires assessment + two approvals + current pointers; nothing about holds/kit. `category_policy_fallback_allowed(...,'build',...)` (s0_1006) allows the unmanaged fallback only without a `build_operational_current` row.
- No named kit confirmation exists. `Build.owner_id` exists (domain/builds/models.py:78).

## Proposal
1. New T1 named command `build.kit.confirm` (one confirmation, by `Build.owner_id` in person; AI never executes it — not in any exemption or instructed-direct list; prepare-only candidate is fine later but not now). Payload: build ref + revision, `shortages` (list of {material/BOM line ref or free text, quantity, unit, note}; may be empty = "已齐套"), `commitments` (refs to current supply commitments of this build, optional), `note`. Stored version + current pointer + named receipt (new tables `build_kit_confirmations` / `build_kit_current`, migration s0_1030, RLS like other build facts). A later confirmation supersedes; build.end / build revision change makes it not current.
2. `build.start` always takes the unmanaged path: it never calls `reserve`, never writes holds/occupancies/sentinels; `reservations` records `{"allocation":"not_managed","kit_confirmation":{id,revision}}`. Operational material/resource checks stop gating start (they stay readable history); the execution assessment keeps the non-operational checks (scope, baseline, engineering/manufacturing applicability). Open question: how to drop the operational checks from assessment/NON_WAIVABLE with the least churn — make `_load_bundle` always return the not-used READY result for start, or remove the two operational checks from the start rule set?
3. `build.start` requires a current kit confirmation for this build and revision; without it 409 `KIT_CONFIRMATION_REQUIRED` with the shortage list from the latest `supply.kit.compute` projection if any, else the saved demand lines marked "未核对".
4. DB: new migration extends `protect_build_start_binding()` to require a current kit confirmation row for the build (same tenant/product/build/revision, confirmed by the build owner, human). Optionally revoke INSERT on `operational_material_holds` / `operational_resource_occupancies` from `pdos_next_app` so nothing writes them any more (read-only history) — is anything else still writing them (operational facts import, release, lifecycle)?
5. UI: build-start page shows the kit confirmation form (prefilled shortages from the kit projection / demand, supplier commitments list) and the current confirmation; the "随本次开工保存：物料保留/资源占用" line only for historical starts.
6. Tests: update the reservation-asserting tests (tests/builds/start/test_transactions.py 386/452/468/636/1037, operational_facts tests) to the new semantics or move them to "history stays readable"; add PG acceptance: no inventory → confirm → start OK with zero holds; no confirmation → 409 with shortages; historical holds readable.
7. Decision record P283 refining P279's implementation.

## Please answer
- Is the scope right (does "不再预占" mean also resources/equipment occupancy, not only material)? Anything in P277/P279/P272 contradicting it?
- Best way to remove operational gating from start (point 2 question) without breaking assessment digests and replay (`recheck_reservation`, `reservation_watermarks`).
- Who may confirm: Build.owner_id only, or also the project owner? Should confirmation be T1 (one confirmation) or a T2 named decision?
- DB guard shape (point 4) and whether to revoke INSERT on holds/occupancies.
- Anything else that must change (readiness texts, my_work attention items, figures registry, 小Pai build_execution skill text about 齐套, cockpit).
- Verdict: "agree", "agree with changes" or "disagree (with your alternative)".

Constraints: READ-ONLY except one file: write your answer to docs/reports/evidence/w22-p0-d974-20261215/agy-design.md. Do not edit any other file, do not stage or commit, do not run tests or anything that writes to a database, no dev servers. Write in Chinese, with file:line for each point.
