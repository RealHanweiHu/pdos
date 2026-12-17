"""D916: every no-qualification T0 write can be undone with its whole run.

P241 and non-negotiable 1 let 小Pai write these without prior qualification only
because the run can be reverted. A write that no whole-run undo covers is listed in
``KNOWN_GAPS``; the list may only shrink. Adding an operation to the exemption
lists without an undo fails here.
"""

from pdos_next.agent.domain_bindings.private_drafts import (
    RULES,
    TEAM_REVERSIBLE_T0_OPERATIONS,
)
from pdos_next.core.run_revert import (
    DIRECT_OPERATIONS,
    KEPT_ON_REVERT,
    UNIVERSAL_REVERT_OPERATIONS,
)
from pdos_next.domain.projects.npi.automatic import OPERATIONS as NPI_PLAN_OPERATIONS

# Undone by run through another command, not ``ai.run.revert`` (D502: scope notes
# are category-scoped; ``scope_note.retire`` with ``run_id`` withdraws that run's).
BY_RUN_ELSEWHERE = {"scope_note.observation.record": "scope_note.retire"}

# D916 -> P270 (compute ops are derived) -> P271 -> P276 / D934 -> D935:
# P271 covered 14 ops with a side-table tombstone that most readers ignored. D935 wired a
# real whole-run undo for ``work.external_wait.record`` (deletes ExternalWaitCurrent under a
# deferred DB trigger) and removed 7 human-only phantom exemptions (``quality.issue.create``,
# ``quality.capa.draft``, ``change.request.create``, ``product.definition.draft``,
# ``verification.request.create``, ``verification.schedule.propose``, ``work.plan.propose``)
# from ``private_drafts.RULES``. D982 covered ``proposal.item.patch`` (append-only
# compensation, ``s0_1022``) and ``supply.commitment.record`` (removes the run-created Current,
# ``s0_1025``) and ``field.feedback.create`` (same, ``s0_1026``), and dropped
# ``knowledge.candidate.create`` as a phantom exemption (see HUMAN_ONLY_NOT_EXEMPT), and
# covered ``release.package.assemble`` (removes the run-started series' Current, ``s0_1027``).
# P282 closed the last gap: a public web snapshot is an immutable public reference (P120), so
# whole-run undo keeps it, says so in preview and receipt (``KEPT_ON_REVERT``, checked by
# ``s0_1029``) and reverts everything the run derived from it.
KNOWN_GAPS: frozenset[str] = frozenset()

# P276 / D935: human-only operations that cannot execute inside an agent run today must not
# reappear as phantom exemptions in ``private_drafts.RULES``.
HUMAN_ONLY_NOT_EXEMPT: frozenset[str] = frozenset(
    {
        "quality.issue.create",
        "quality.capa.draft",
        "change.request.create",
        "product.definition.draft",
        "verification.request.create",
        "verification.schedule.propose",
        "work.plan.propose",
        # D982: no enabled skill discloses it (``experience_distillation`` is a draft) and
        # P160 has the owner submit the system's deterministic prefill themself.
        "knowledge.candidate.create",
        # D996: P270 listed these as derived computations needing no undo, but none can run
        # inside an agent run (named person only; results and impact also reassess the
        # person's professional authority).
        "build.readiness.compute",
        "change.impact.compute",
        "cost.estimate.compute",
        "supply.kit.compute",
        "test.result.compute",
    }
)

COVERED = (
    DIRECT_OPERATIONS
    | UNIVERSAL_REVERT_OPERATIONS
    | NPI_PLAN_OPERATIONS
    | frozenset(KEPT_ON_REVERT)
    | frozenset(BY_RUN_ELSEWHERE)
)


def test_every_exempt_write_has_a_whole_run_undo_or_is_a_known_gap():
    exempt = frozenset(RULES) | TEAM_REVERSIBLE_T0_OPERATIONS
    uncovered = exempt - COVERED
    assert uncovered <= KNOWN_GAPS, sorted(uncovered - KNOWN_GAPS)


def test_known_gaps_only_shrink():
    exempt = frozenset(RULES) | TEAM_REVERSIBLE_T0_OPERATIONS
    # A gap that is now covered, or no longer exempt, must leave the list.
    assert KNOWN_GAPS <= exempt - COVERED, sorted(KNOWN_GAPS - (exempt - COVERED))


def test_no_tombstone_only_undo():
    # P276 / D934 (agy amendment): a revert that only writes ``run_reverted_records`` leaves
    # the record active for every reader that does not join that table. Never again.
    assert UNIVERSAL_REVERT_OPERATIONS == frozenset()


def test_human_only_operations_are_not_exempt():
    # P276 / D935: human-only operations cannot run in an agent run and must not hold
    # phantom entries in ``private_drafts.RULES`` or ``KNOWN_GAPS``.
    assert not (HUMAN_ONLY_NOT_EXEMPT & frozenset(RULES))
    assert not (HUMAN_ONLY_NOT_EXEMPT & KNOWN_GAPS)


def test_no_exempt_write_is_left_without_an_undo():
    assert KNOWN_GAPS == frozenset()


def test_kept_on_revert_stays_the_single_public_snapshot_exception():
    # P282: keeping a result is honest only for an immutable public reference; it must not
    # grow into a second way around a real reverse (D934).
    assert KEPT_ON_REVERT == {"research.snapshot.register": "public_web_snapshot"}
