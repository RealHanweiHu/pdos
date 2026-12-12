"""Current project membership and the normal professional authority evaluator (P277)."""

from uuid import UUID, uuid4

from builds.professional_authority import test_transactions as authority_fixtures
from builds.professional_authority.test_transactions import authority_work  # noqa: F401

from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context
from pdos_next.domain.change.order_service import _sole_approver_discipline
from pdos_next.domain.projects.team import service as team
from pdos_next.schemas.verification.contracts import Scope


def test_self_approval_follows_current_membership_and_exact_discipline(setup, authority_work):  # noqa: F811
    work = authority_work
    scope = Scope(
        tenant_id=setup.tenant, product_id=setup.product, project_id=UUID(work["project"])
    )
    operation = "change.order.approve"

    def sole():
        with tenant_session(
            setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
        ) as session:
            return _sole_approver_discipline(
                session, setup.ctx, scope, authority_fixtures.PURPOSE, "engineering"
            )

    def grant(person, role, kind):
        data = authority_fixtures.fact_payload(
            setup,
            work,
            kind,
            subject_id=str(person),
            role=role,
            operations=[operation],
            external_id=f"{person}-{role}-{kind}",
        )
        authority_fixtures.imported(setup, work, data)

    for kind in ("duty", "qualification"):
        grant(setup.human, "engineering", kind)
        grant(setup.peer, "manufacturing", kind)
    assert sole() == "engineering"
    for kind in ("duty", "qualification"):
        grant(setup.peer, "engineering", kind)
    assert sole() is None
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
    ) as session:
        current = team.view(session, setup.ctx, setup.product, scope.project_id)
        team.apply(
            session,
            setup.ctx,
            setup.product,
            scope.project_id,
            team.SetTeam(
                expected_revision=current["revision"],
                request_key=uuid4(),
                changes=[team.MemberChange(action="remove", principal_id=setup.peer)],
            ),
        )
    assert sole() == "engineering"


def test_self_approval_notification_owner_fallbacks_use_existing_visibility(setup, authority_work):  # noqa: F811
    from types import SimpleNamespace

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from pdos_next.core.agent_records import TenantAdministrator
    from pdos_next.core.service import Context
    from pdos_next.domain.change.order_service import _notify_self_approval
    from pdos_next.domain.my_work.notifications.models import Notification
    from tests.g0_fixture import create_g0_project

    def notify(project_id, person):
        project_id, change_id = UUID(str(project_id)), uuid4()
        with tenant_session(
            setup.engine, setup.tenant, actor_id=person, category_id=setup.category
        ) as session:
            ctx = Context(setup.tenant, person, person, category_id=setup.category)
            _notify_self_approval(session, ctx, project_id, change_id, uuid4())
        with Session(setup.admin) as session:
            return set(
                session.scalars(
                    select(Notification.recipient_id).where(
                        Notification.project_id == project_id,
                        Notification.reason == "change.self_approved",
                        Notification.latest["change_id"].astext == str(change_id),
                    )
                )
            )

    # The category owner owns this first G0 project, with no other reachable administrator.
    project = authority_work["project"]
    assert notify(project, setup.human) == set()
    assert notify(project, setup.peer) == {setup.human}
    with Session(setup.admin) as session, session.begin():
        session.add_all(
            [
                TenantAdministrator(tenant_id=setup.tenant, principal_id=person, active=True)
                for person in (setup.human, setup.peer)
            ]
        )
    assert notify(project, setup.human) == {setup.peer}

    # A different project owner signs personally. Its category owner receives the notice.
    delegated = SimpleNamespace(**{**vars(setup), "human": setup.peer, "peer": setup.human})
    other = create_g0_project(delegated, visibility="category")
    assert notify(other.project_id, setup.peer) == {setup.human}


def test_qualified_owner_without_membership_prevents_self_approval(setup, authority_work):  # noqa: F811
    from sqlalchemy import select, text
    from sqlalchemy.orm import Session

    from pdos_next.domain.projects.team.models import ProjectMember

    scope = Scope(
        tenant_id=setup.tenant, product_id=setup.product, project_id=UUID(authority_work["project"])
    )
    authority_fixtures.pair(
        setup, authority_work, role="engineering", operations=["change.order.approve"]
    )
    # Some G0 paths add a member row for the owner. Model an owner-only project.
    with Session(setup.admin) as s, s.begin():
        s.execute(text("SET LOCAL session_replication_role = replica"))
        s.execute(
            ProjectMember.__table__.delete().where(
                ProjectMember.project_id == scope.project_id,
                ProjectMember.principal_id == setup.human,
            )
        )
        assert not s.scalar(
            select(ProjectMember.id).where(
                ProjectMember.project_id == scope.project_id,
                ProjectMember.principal_id == setup.human,
            )
        )
    ctx = Context(setup.tenant, setup.peer, setup.peer, category_id=setup.category)
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.peer, category_id=setup.category
    ) as s:
        assert (
            _sole_approver_discipline(s, ctx, scope, authority_fixtures.PURPOSE, "engineering")
            is None
        )
