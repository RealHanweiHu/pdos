"""P165 / D725: a write into the requester's own private draft needs no qualification,
and still obeys withdrawal (>5%/20), modification (>30%/50) and quality-hold gates.
"""

from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from pdos_next.agent.domain_bindings import private_drafts
from pdos_next.agent.governance import skill_quality
from pdos_next.agent.kernel.types import RunScope
from pdos_next.agent.session.models import TenantSkillEnablement
from pdos_next.domain.categories.preproject.models import Proposal, ProposalSubmission

OPERATION = "proposal.item.patch"
SKILL = NS(key="rfq_extraction", version="0.4.9-draft")
MODEL = "minimax/MiniMax-M3"


def _scope(**changes):
    values = {
        "tenant_id": uuid4(), "requester_id": uuid4(), "writer_id": uuid4(),
        "session_id": uuid4(), "run_id": uuid4(), "category_id": uuid4(),
        "proposal_id": uuid4(),
    }
    return RunScope(**{**values, **changes})


def _world(scope, *, enablement=None, proposal=None, submitted=False):
    """A session over one enablement row, one proposal and its submissions."""
    enabled = NS(
        skill_key=SKILL.key,
        enabled=True,
        quality_paused=False,
        qualification_revoked=False,
        reviewed_at=None,
        qualified_skill_version=None,
        qualified_model_version=None,
    )
    draft = NS(
        id=scope.proposal_id, category_id=scope.category_id, owner_id=scope.requester_id,
        visibility="private", effective_visibility="private", status="draft",
        current_submission_id=None,
    )
    rows = {
        TenantSkillEnablement: NS(**{**enabled.__dict__, **(enablement or {})}),
        Proposal: NS(**{**draft.__dict__, **(proposal or {})}),
    }
    locked = []

    def scalar(query):
        entity = query.column_descriptions[0]["entity"]
        if entity is ProposalSubmission:
            return uuid4() if submitted else None
        if getattr(query, "_for_update_arg", None) is not None:
            locked.append(entity)
        return rows[entity]

    return NS(scalar=scalar), locked


@pytest.fixture(autouse=True)
def _clean_quality(monkeypatch):
    """Default unit-test quality metrics: no open hold and zero prior runs."""
    monkeypatch.setattr(skill_quality, "open_hold", lambda *_: None)
    monkeypatch.setattr(
        skill_quality,
        "counts",
        lambda *_: skill_quality.Counts(0, 0, 0, 0, 0),
    )


def test_own_private_never_submitted_draft_is_exempt_and_locked_at_execution():
    scope = _scope()
    session, locked = _world(scope)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION, model_version=MODEL) is True
    assert locked == []
    assert (
        private_drafts.exempt(session, scope, SKILL, OPERATION, model_version=MODEL, lock=True)
        is True
    )
    assert locked == [TenantSkillEnablement, Proposal]


@pytest.mark.parametrize(
    "proposal",
    [
        {"owner_id": uuid4()},
        {"visibility": "category"},
        {"visibility": "audience"},
        {"effective_visibility": "category"},
        {"status": "returned"},
        {"status": "submitted"},
        {"current_submission_id": uuid4()},
        {"category_id": uuid4()},
    ],
)
def test_a_draft_someone_else_can_read_is_not_exempt(proposal):
    scope = _scope()
    session, _ = _world(scope, proposal=proposal)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION, model_version=MODEL) is False


def test_a_proposal_that_was_ever_submitted_is_not_exempt():
    scope = _scope()
    session, _ = _world(scope, submitted=True)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION, model_version=MODEL) is False


@pytest.mark.parametrize(
    "enablement",
    [{"enabled": False}, {"quality_paused": True}, {"qualification_revoked": True}],
)
def test_administrator_switches_still_stop_it(enablement):
    scope = _scope()
    session, _ = _world(scope, enablement=enablement)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION, model_version=MODEL) is False


def test_missing_enablement_row_proposal_or_version_fail_closed():
    scope = _scope()
    session = NS(scalar=lambda query: None)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION, model_version=MODEL) is False
    unbound = _scope(proposal_id=None)
    session, _ = _world(unbound)
    assert private_drafts.exempt(session, unbound, SKILL, OPERATION, model_version=MODEL) is False
    session, _ = _world(scope)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION, model_version=None) is False
    assert (
        private_drafts.exempt(session, scope, NS(key=SKILL.key), OPERATION, model_version=MODEL)
        is False
    )


@pytest.mark.parametrize(
    ("metrics", "expected"),
    [
        (skill_quality.Counts(19, 5, 19, 0, 5), True),
        (skill_quality.Counts(20, 1, 20, 0, 1), True),
        (skill_quality.Counts(20, 2, 20, 0, 2), False),
        (skill_quality.Counts(10, 0, 49, 25, 0), True),
        (skill_quality.Counts(10, 0, 50, 15, 0), True),
        (skill_quality.Counts(10, 0, 50, 16, 0), False),
        (None, False),
    ],
    ids=[
        "runs_window_not_full_na",
        "withdrawal_at_five_percent_ok",
        "withdrawal_over_five_percent_steps_back",
        "writes_window_not_full_na",
        "modification_at_thirty_percent_ok",
        "modification_over_thirty_percent_steps_back",
        "unreadable_counts_fail_closed",
    ],
)
def test_d725_withdrawal_and_modification_thresholds_gate_exempt_writes(
    monkeypatch, metrics, expected
):
    scope = _scope()
    session, _ = _world(scope)
    monkeypatch.setattr(skill_quality, "counts", lambda *_: metrics)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION, model_version=MODEL) is expected


def test_d725_open_quality_hold_stops_exempt_writes(monkeypatch):
    scope = _scope()
    session, _ = _world(scope)
    monkeypatch.setattr(skill_quality, "open_hold", lambda *_: "critical_spot_check")
    assert private_drafts.exempt(session, scope, SKILL, OPERATION, model_version=MODEL) is False


def test_only_listed_operations_and_only_the_main_run_qualify():
    scope = _scope()
    session, _ = _world(scope)
    for operation in ("proposal.create", "work.task.create", "work.plan.propose",
                      "work.external_wait.record", "work.status_update.create"):
        assert (
            private_drafts.exempt(session, scope, SKILL, operation, model_version=MODEL) is False
        )
    child = scope.child("extract")
    assert private_drafts.exempt(session, child, SKILL, OPERATION, model_version=MODEL) is False
    assert set(private_drafts.RULES) == {OPERATION}


def test_every_exempt_operation_is_a_registered_t0_write():
    from pdos_next.agent.domain_bindings.tools import default_registry

    registry = default_registry()
    for operation in private_drafts.RULES:
        spec = registry.get(operation)
        assert spec.kind == "write" and spec.tier == "T0"
