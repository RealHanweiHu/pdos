"""D916: every no-qualification T0 write can be undone with its whole run.

P241 and non-negotiable 1 let 小Pai write these without prior qualification only
because the run can be reverted. A write that no whole-run undo covers is listed in
``KNOWN_GAPS``; the list may only shrink. Adding an operation to the exemption
lists without an undo fails here.
"""

from pdos_next.agent.domain_bindings.private_drafts import (
    DERIVED_COMPUTE_OPERATIONS,
    RULES,
    TEAM_REVERSIBLE_T0_OPERATIONS,
)
from pdos_next.core.run_revert import DIRECT_OPERATIONS, UNIVERSAL_REVERT_OPERATIONS
from pdos_next.domain.projects.npi.automatic import OPERATIONS as NPI_PLAN_OPERATIONS

# Undone by run through another command, not ``ai.run.revert`` (D502: scope notes
# are category-scoped; ``scope_note.retire`` with ``run_id`` withdraws that run's).
BY_RUN_ELSEWHERE = {"scope_note.observation.record": "scope_note.retire"}

# D916 -> P270 -> P271: zero remaining undo gaps. All exempt additive/draft T0 operations
# are covered by DIRECT_OPERATIONS, NPI_PLAN_OPERATIONS, BY_RUN_ELSEWHERE, or the universal
# ``run_reverted_records`` registry (s0_0989); deterministic ``*.compute`` operations are
# derived and recomputable.
KNOWN_GAPS: frozenset[str] = frozenset()

COVERED = (
    DIRECT_OPERATIONS
    | UNIVERSAL_REVERT_OPERATIONS
    | NPI_PLAN_OPERATIONS
    | DERIVED_COMPUTE_OPERATIONS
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
