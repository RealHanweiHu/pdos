"""P165: a write into the requester's own private draft needs no qualification."""

from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from pdos_next.agent.domain_bindings import private_drafts
from pdos_next.agent.kernel.types import RunScope
from pdos_next.agent.session.models import TenantSkillEnablement
from pdos_next.domain.categories.preproject.models import Proposal, ProposalSubmission

OPERATION = "proposal.item.patch"
SKILL = NS(key="rfq_extraction")


def _scope(**changes):
    values = {
        "tenant_id": uuid4(), "requester_id": uuid4(), "writer_id": uuid4(),
        "session_id": uuid4(), "run_id": uuid4(), "category_id": uuid4(),
        "proposal_id": uuid4(),
    }
    return RunScope(**{**values, **changes})


def _world(scope, *, enablement=None, proposal=None, submitted=False):
    """A session over one enablement row, one proposal and its submissions."""
    enabled = NS(enabled=True, quality_paused=False, qualification_revoked=False)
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


def test_own_private_never_submitted_draft_is_exempt_and_locked_at_execution():
    scope = _scope()
    session, locked = _world(scope)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION) is True
    assert locked == []
    assert private_drafts.exempt(session, scope, SKILL, OPERATION, lock=True) is True
    assert locked == [Proposal]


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
    assert private_drafts.exempt(session, scope, SKILL, OPERATION) is False


def test_a_proposal_that_was_ever_submitted_is_not_exempt():
    scope = _scope()
    session, _ = _world(scope, submitted=True)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION) is False


@pytest.mark.parametrize(
    "enablement",
    [{"enabled": False}, {"quality_paused": True}, {"qualification_revoked": True}],
)
def test_administrator_switches_still_stop_it(enablement):
    scope = _scope()
    session, _ = _world(scope, enablement=enablement)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION) is False


def test_missing_enablement_row_and_missing_proposal_fail_closed():
    scope = _scope()
    session = NS(scalar=lambda query: None)
    assert private_drafts.exempt(session, scope, SKILL, OPERATION) is False
    unbound = _scope(proposal_id=None)
    session, _ = _world(unbound)
    assert private_drafts.exempt(session, unbound, SKILL, OPERATION) is False


def test_only_listed_operations_and_only_the_main_run_qualify():
    scope = _scope()
    session, _ = _world(scope)
    for operation in ("proposal.create", "work.task.create", "work.plan.propose",
                      "work.external_wait.record", "work.status_update.create"):
        assert private_drafts.exempt(session, scope, SKILL, operation) is False
    child = scope.child("extract")
    assert private_drafts.exempt(session, child, SKILL, OPERATION) is False
    assert set(private_drafts.RULES) == {OPERATION}


def test_every_exempt_operation_is_a_registered_t0_write():
    from pdos_next.agent.domain_bindings.tools import default_registry

    registry = default_registry()
    for operation in private_drafts.RULES:
        spec = registry.get(operation)
        assert spec.kind == "write" and spec.tier == "T0"
