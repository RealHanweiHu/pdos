"""DingTalk group audience: the same whole-run check as shared threads (D392, P62 第 3 项).

Before 小Pai's answer is shared into a DingTalk group with its citations, every source
the run read is checked against every person in the group, exactly as a shared
discussion thread does before it posts a reply (`agent_delivery.audience_check`). One
check, two channels. The fixed-footprint ledger recheck of the quoted citations stays
on top of it: that one proves the quotes are the same bytes, this one proves every
member may read every source.

The group's members are only people whose DingTalk identity is bound to an active
PDOS person of this tenant; one unbound member, an incomplete member list or a list
for another application withholds citations. Nothing here sends anything.
"""

from sqlalchemy import select

from pdos_next.core.database import tenant_session

from .models import Binding


def bound_people(engine, ctx, app, members):
    """The PDOS people behind every group member, or None when any member is unbound."""
    if (
        members is None
        or not members.complete
        or not members.external_user_ids
        or members.application_id != app.id
    ):
        return None
    with tenant_session(
        engine,
        ctx.tenant_id,
        actor_id=app.service_principal_id,
        requester_id=app.service_principal_id,
        read_snapshot=True,
    ) as session:
        # This private app metadata lookup gives no member any other person's Run or sources.
        rows = list(
            session.scalars(
                select(Binding).where(
                    Binding.application_id == app.id,
                    Binding.active.is_(True),
                    Binding.external_user_id.in_(members.external_user_ids),
                )
            )
        )
    by_external = {row.external_user_id: row.owner_id for row in rows}
    if set(by_external) != set(members.external_user_ids):
        return None
    return sorted(set(by_external.values()), key=str)


def run_manifest(session, run):
    """Every source this run (and the session turns it continued) read, as the requester."""
    from pdos_next.agent.session.conversation import lineage
    from pdos_next.agent.session.conversation_acl import manifests
    from pdos_next.errors import DomainError

    try:
        ancestors = [run, *lineage(session, run)]
        return manifests(session, [run], ancestors=ancestors, consumer=run)[str(run.id)]
    except (DomainError, KeyError, TypeError, ValueError):
        return None


def check(engine, ctx, run, manifest, people):
    """`agent_delivery.audience_check` over the group's bound people; (covered, receipt)."""
    from pdos_next.domain.projects.discussions.agent_delivery import audience_check

    if people is None:
        return False, {"result": "audience_unbound", "audience_size": None}
    return audience_check(engine, ctx, run, manifest, people)
