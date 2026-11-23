"""Writes into the requester's own private draft need no qualification (P165).

The user decided on 2026-11-23 that a T0 operation which only writes a draft nobody
else can read may run without a skill qualification. This is a closed list. Each entry
proves from stored rows and the run's own binding that the target is such a draft;
nothing here reads a model argument.

Everything else about a T0 write is unchanged: the actual model call, loaded skill,
tool disclosure and command digest are still verified by the caller, the write is
signed by 小Pai, a human value still falls back to one confirmation, and the run can
be reverted. An isolated subtask never qualifies.
"""

from sqlalchemy import select

from pdos_next.agent.session.models import TenantSkillEnablement


def _own_unshared_proposal(session, scope, *, lock):
    """The run's proposal: owned by the requester, private, a draft, never submitted.

    A submitted proposal is readable by its reviewer (m3_audience_member), and stays so
    after it is returned, so any submission ends the exemption.
    """
    from pdos_next.domain.categories.preproject.models import Proposal, ProposalSubmission

    if scope.proposal_id is None or scope.category_id is None:
        return False
    query = select(Proposal).where(
        Proposal.tenant_id == scope.tenant_id, Proposal.id == scope.proposal_id
    )
    row = session.scalar(query.with_for_update() if lock else query)
    if (
        row is None
        or row.category_id != scope.category_id
        or row.owner_id != scope.requester_id
        or row.visibility != "private"
        or row.effective_visibility != "private"
        or row.status != "draft"
        or row.current_submission_id is not None
    ):
        return False
    return (
        session.scalar(
            select(ProposalSubmission.id)
            .where(
                ProposalSubmission.tenant_id == scope.tenant_id,
                ProposalSubmission.proposal_id == row.id,
            )
            .limit(1)
        )
        is None
    )


# operation -> rule(session, scope, *, lock) -> bool. Adding an entry needs a note under
# P165 saying why nobody else can read the object, and a test.
RULES = {"proposal.item.patch": _own_unshared_proposal}


def exempt(session, scope, skill, operation, *, lock=False):
    """True when this write may run without a qualification. Fails closed."""
    rule = RULES.get(operation)
    if rule is None or scope.isolation != "main":
        return False
    row = session.scalar(
        select(TenantSkillEnablement).where(
            TenantSkillEnablement.tenant_id == scope.tenant_id,
            TenantSkillEnablement.skill_key == skill.key,
        )
    )
    # The administrator's switches still apply: off, revoked or on a quality hold.
    if row is None or not row.enabled or row.quality_paused or row.qualification_revoked:
        return False
    return rule(session, scope, lock=lock)
