"""Project team (P34-1, P55, P56, P60-4) over real G0 projects and database guards."""

# ruff: noqa: F811

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from g0_fixture import add_category_human, create_g0_project
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import TenantAdministrator
from pdos_next.core.database import tenant_session
from pdos_next.core.models import (
    Artifact,
    Grant,
    ObjectAudience,
    Principal,
    Product,
    UploadedOriginal,
    now,
)
from pdos_next.core.service import Context
from pdos_next.domain.categories.products.models import DefinitionRevision
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.team import service
from pdos_next.domain.projects.team.models import (
    MemberAudience,
    MemberRole,
    ProjectMember,
    RoleCatalogVersion,
    TeamChange,
)
from projects.work_pg.test_workflow import original_security_work, work  # noqa: F401

TABLES = (
    "project_role_catalog_versions",
    "project_team_changes",
    "project_members",
    "project_member_roles",
)


def team_path(setup, project):
    return (
        f"/v1/categories/{setup.category}/products/{project.product_id}"
        f"/projects/{project.project_id}/team"
    )


def headers(setup, person):
    return {"Authorization": f"Bearer {setup.tokens[person]}"}


def read(setup, project, person=None):
    response = setup.client.get(
        team_path(setup, project), headers=headers(setup, person or setup.human)
    )
    assert response.status_code == 200, response.text
    return response.json()


def change(setup, project, changes, *, person=None, revision=None, key=None):
    body = {
        "expected_revision": read(setup, project)["revision"] if revision is None else revision,
        "request_key": str(key or uuid4()),
        "changes": changes,
    }
    return setup.client.post(
        team_path(setup, project), headers=headers(setup, person or setup.human), json=body
    ), body


def audience(setup, project):
    with Session(setup.admin) as s:
        return set(
            s.scalars(
                select(ObjectAudience.principal_id).where(
                    ObjectAudience.tenant_id == setup.tenant,
                    ObjectAudience.object_type == "projects",
                    ObjectAudience.subject_id == project.project_id,
                )
            )
        )


def members(view):
    return {item["principal_id"]: item for item in view["members"]}


def sees_project(setup, project, person):
    with tenant_session(
        setup.engine, setup.tenant, actor_id=person, category_id=setup.category
    ) as s:
        return s.get(Project, project.project_id) is not None


def test_g0_registers_audience_as_team_and_owner_maintains_it(setup):
    project = create_g0_project(setup, visibility="private")
    newcomer = add_category_human(setup, name="合成结构工程师")
    view = read(setup, project)
    # P55: the G0 audience (proposal owner/project owner and reviewer) is the team.
    assert set(members(view)) == {str(setup.human), str(setup.peer)}
    assert all(item["roles"] == [] for item in view["members"])
    assert members(view)[str(setup.human)]["is_owner"] is True
    assert view["revision"] == 1 and view["can_manage"] is True
    assert view["membership_controls_visibility"] is True
    assert view["catalog"]["revision"] == 0 and view["catalog"]["default"] is True
    assert {role["name"] for role in view["catalog"]["roles"]} >= {"产品经理", "电池安全"}
    assert audience(setup, project) == {setup.human, setup.peer}
    with Session(setup.admin) as s:
        decided = s.execute(
            text(
                "SELECT result FROM action_receipts WHERE operation='proposal.g0.decide' "
                "AND subject_id=:id"
            ),
            {"id": project.proposal_id},
        ).scalar()
    assert sorted(decided["project_member_ids"]) == sorted([str(setup.human), str(setup.peer)])

    response, body = change(
        setup,
        project,
        [
            {
                "action": "add",
                "principal_id": str(newcomer),
                "roles": [{"key": "mechanical", "lead": True}],
            },
            {
                "action": "set_roles",
                "principal_id": str(setup.peer),
                "roles": [{"key": "quality", "lead": True}, {"key": "mechanical"}],
            },
        ],
    )
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["revision"] == 2
    assert members(view)[str(newcomer)]["roles"] == [
        {"key": "mechanical", "name": "结构", "lead": True}
    ]
    assert members(view)[str(newcomer)]["added_by"] == str(setup.human)
    assert "mechanical" not in view["vacant_roles"] and "quality" not in view["roles_without_lead"]
    # Private project: joining is joining the project audience.
    assert audience(setup, project) == {setup.human, setup.peer, newcomer}
    assert sees_project(setup, project, newcomer)
    # Same request replays; a stale revision and a second lead are refused.
    replay = setup.client.post(
        team_path(setup, project), headers=headers(setup, setup.human), json=body
    )
    assert replay.status_code == 200 and replay.json()["revision"] == 2
    stale, _ = change(
        setup, project, [{"action": "set_roles", "principal_id": str(newcomer)}], revision=1
    )
    assert stale.status_code == 409 and stale.json()["code"] == "VERSION_CONFLICT"
    double, _ = change(
        setup,
        project,
        [
            {
                "action": "set_roles",
                "principal_id": str(setup.human),
                "roles": [{"key": "mechanical", "lead": True}],
            }
        ],
    )
    assert double.status_code == 422 and double.json()["detail"]["reason"] == "one_lead_per_role"
    # The lead can move in one request.
    moved, _ = change(
        setup,
        project,
        [
            {
                "action": "set_roles",
                "principal_id": str(newcomer),
                "roles": [{"key": "mechanical"}],
            },
            {
                "action": "set_roles",
                "principal_id": str(setup.human),
                "roles": [{"key": "mechanical", "lead": True}],
            },
        ],
    )
    assert moved.status_code == 200, moved.text
    # Only the project owner maintains the team.
    peer_write, _ = change(
        setup,
        project,
        [{"action": "set_roles", "principal_id": str(setup.peer)}],
        person=setup.peer,
    )
    assert peer_write.status_code == 403 and peer_write.json()["detail"]["reason"] == "owner_only"
    assert "candidates" not in read(setup, project, setup.peer)

    # Leaving: off the audience at once, history and roles at departure kept.
    left, _ = change(setup, project, [{"action": "remove", "principal_id": str(newcomer)}])
    assert left.status_code == 200, left.text
    view = left.json()
    assert str(newcomer) not in members(view)
    assert view["departed"][0]["principal_id"] == str(newcomer)
    assert view["departed"][0]["roles"] == [{"key": "mechanical", "name": "结构", "lead": False}]
    assert audience(setup, project) == {setup.human, setup.peer}
    assert not sees_project(setup, project, newcomer)
    owner_out, _ = change(setup, project, [{"action": "remove", "principal_id": str(setup.human)}])
    assert owner_out.status_code == 422 and owner_out.json()["detail"]["reason"] == "owner_stays"
    # Re-joining opens a new stint.
    back, _ = change(setup, project, [{"action": "add", "principal_id": str(newcomer)}])
    assert back.status_code == 200, back.text
    with Session(setup.admin) as s:
        stints = s.scalars(
            select(ProjectMember).where(
                ProjectMember.project_id == project.project_id,
                ProjectMember.principal_id == newcomer,
            )
        ).all()
    assert len(stints) == 2 and sum(row.left_at is None for row in stints) == 1


def test_membership_is_not_a_permission_root(setup):
    project = create_g0_project(setup, visibility="private")
    outsider = add_category_human(setup, name="合成无授权同事")
    with Session(setup.admin) as s, s.begin():
        s.execute(
            update(Grant)
            .where(Grant.tenant_id == setup.tenant, Grant.principal_id == outsider)
            .values(expires_at=now() - timedelta(minutes=1))
        )
    candidates = {item["principal_id"]: item for item in read(setup, project)["candidates"]}
    assert candidates[str(outsider)]["grant"] == "expired"
    assert str(setup.agent) not in candidates
    refused, _ = change(setup, project, [{"action": "add", "principal_id": str(outsider)}])
    assert refused.status_code == 403
    assert refused.json()["detail"]["reason"] == "category_grant_required"
    assert "需要品类授权" in refused.json()["message"]
    # 小Pai is never a member.
    agent, _ = change(setup, project, [{"action": "add", "principal_id": str(setup.agent)}])
    assert agent.status_code == 422 and agent.json()["detail"]["reason"] == "agent_not_member"
    # A member whose grant lapses stays on the team but is shown as needing a grant;
    # the team never restores visibility the category no longer gives.
    with Session(setup.admin) as s, s.begin():
        s.execute(
            update(Grant)
            .where(Grant.tenant_id == setup.tenant, Grant.principal_id == setup.peer)
            .values(expires_at=now() - timedelta(minutes=1))
        )
    assert members(read(setup, project))[str(setup.peer)]["grant"] == "expired"
    assert not sees_project(setup, project, setup.peer)


def test_category_shared_team_does_not_change_visibility(setup):
    project = create_g0_project(setup, visibility="category")
    bystander = add_category_human(setup, name="合成品类同事")
    assert sees_project(setup, project, bystander)
    view = read(setup, project)
    assert view["membership_controls_visibility"] is False
    added, _ = change(setup, project, [{"action": "add", "principal_id": str(bystander)}])
    assert added.status_code == 200, added.text
    removed, _ = change(setup, project, [{"action": "remove", "principal_id": str(bystander)}])
    assert removed.status_code == 200, removed.text
    assert sees_project(setup, project, bystander)


def make_admin(setup, person):
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=person))


def test_role_catalog_versions_and_referenced_roles(setup):
    project = create_g0_project(setup, visibility="private")
    root = "/v1/role-catalog"
    current = setup.client.get(root, headers=setup.headers).json()
    assert current["revision"] == 0 and current["can_publish"] is False
    roles = current["roles"]
    body = {"expected_revision": 0, "request_key": str(uuid4()), "roles": roles}
    assert setup.client.post(root, headers=setup.headers, json=body).status_code == 403
    make_admin(setup, setup.human)
    edited = [*roles, {"name": "成本", "active": True}]
    body = {"expected_revision": 0, "request_key": str(uuid4()), "roles": edited}
    first = setup.client.post(root, headers=setup.headers, json=body)
    assert first.status_code == 200, first.text
    assert first.json()["revision"] == 1 and first.json()["default"] is False
    cost = next(role for role in first.json()["roles"] if role["name"] == "成本")
    assert cost["key"].startswith("r_")
    assert setup.client.post(root, headers=setup.headers, json=body).json()["revision"] == 1
    stale = setup.client.post(
        root, headers=setup.headers, json={**body, "request_key": str(uuid4())}
    )
    assert stale.status_code == 409
    # A tenant-added role can be assigned; then it can only be deactivated.
    held, _ = change(
        setup,
        project,
        [
            {
                "action": "set_roles",
                "principal_id": str(setup.peer),
                "roles": [{"key": cost["key"]}, {"key": "battery_safety"}],
            }
        ],
    )
    assert held.status_code == 200, held.text
    remaining = [role for role in first.json()["roles"] if role["key"] != "battery_safety"]
    deleted = setup.client.post(
        root,
        headers=setup.headers,
        json={"expected_revision": 1, "request_key": str(uuid4()), "roles": remaining},
    )
    assert deleted.status_code == 409
    assert deleted.json()["detail"]["reason"] == "role_referenced"
    assert "电池安全" in deleted.json()["message"]
    deactivated = [
        {**role, "active": role["key"] != "battery_safety"} for role in first.json()["roles"]
    ]
    second = setup.client.post(
        root,
        headers=setup.headers,
        json={"expected_revision": 1, "request_key": str(uuid4()), "roles": deactivated},
    )
    assert second.status_code == 200, second.text
    # Existing holders keep a deactivated role; nobody new can take it.
    keep, _ = change(
        setup,
        project,
        [
            {
                "action": "set_roles",
                "principal_id": str(setup.peer),
                "roles": [{"key": "battery_safety"}],
            }
        ],
    )
    assert keep.status_code == 200, keep.text
    give, _ = change(
        setup,
        project,
        [
            {
                "action": "set_roles",
                "principal_id": str(setup.human),
                "roles": [{"key": "battery_safety"}],
            }
        ],
    )
    assert give.status_code == 422 and give.json()["detail"]["reason"] == "role_inactive"
    # Category-scoped calls cannot touch the tenant catalog.
    scoped = setup.client.get(
        f"/v1/categories/{setup.category}/role-catalog", headers=setup.headers
    )
    assert scoped.status_code == 404


def test_database_guards_and_no_agent_access(setup):
    project = create_g0_project(setup, visibility="private")
    newcomer = add_category_human(setup, name="合成新成员")
    with Session(setup.admin) as s:
        for table in TABLES:
            assert s.scalar(
                text(
                    "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname=:t"
                ),
                {"t": table},
            )
            for privilege in ("SELECT", "INSERT,UPDATE,DELETE"):
                assert not s.scalar(
                    text("SELECT has_table_privilege('pdos_agent',:t,:p)"),
                    {"t": table, "p": privilege},
                )
    # s0_0915 (P33 ④, 按角色分派): 小Pai acting for the project owner may read that
    # project's members and roles so server-side NPI commands can check the team. It
    # reads nothing else, nothing when acting for anyone but the owner, and writes nothing.
    def agent_for(requester):
        return tenant_session(
            setup.engine,
            setup.tenant,
            actor_id=setup.agent,
            requester_id=requester,
            category_id=setup.category,
        )

    with agent_for(setup.human) as s:
        rows = s.scalars(select(ProjectMember).where(ProjectMember.tenant_id == setup.tenant))
        assert {(row.project_id, row.principal_id) for row in rows} == {
            (UUID(str(project.project_id)), setup.human),
            (UUID(str(project.project_id)), setup.peer),
        }
        assert s.scalars(select(TeamChange).where(TeamChange.tenant_id == setup.tenant)).all() == []
    with agent_for(setup.peer) as s:
        for model in (TeamChange, ProjectMember, MemberRole, RoleCatalogVersion):
            assert s.scalars(select(model).where(model.tenant_id == setup.tenant)).all() == []
    # No write policy: the row-level filter leaves the agent nothing to update.
    with agent_for(setup.human) as s:
        changed = s.execute(
            update(ProjectMember)
            .where(ProjectMember.project_id == project.project_id)
            .values(left_at=now())
        )
        assert changed.rowcount == 0
    with Session(setup.admin) as s:
        assert all(
            row.left_at is None
            for row in s.scalars(
                select(ProjectMember).where(ProjectMember.project_id == project.project_id)
            )
        )

    def owner_session():
        return tenant_session(
            setup.engine, setup.tenant, actor_id=setup.human, category_id=setup.category
        )

    def team_change(s):
        latest = s.scalar(
            select(TeamChange.revision)
            .where(TeamChange.project_id == project.project_id)
            .order_by(TeamChange.revision.desc())
            .limit(1)
        )
        row = TeamChange(
            tenant_id=setup.tenant,
            project_id=project.project_id,
            revision=latest + 1,
            source="owner",
            author_id=setup.human,
            request_key=uuid4(),
            request_sha256="0" * 64,
            changes=[],
        )
        s.add(row)
        s.flush()
        return row

    def join(s, person, change_row):
        s.add(
            ProjectMember(
                tenant_id=setup.tenant,
                project_id=project.project_id,
                principal_id=person,
                joined_at=now(),
                added_by=setup.human,
                joined_change_id=change_row.id,
            )
        )
        s.flush()

    # The agent principal cannot be inserted as a member even by the owner.
    with pytest.raises(DBAPIError, match="active named person"):
        with owner_session() as s:
            join(s, setup.agent, team_change(s))
    # A member row without the matching audience row fails at commit, and vice versa.
    with pytest.raises(DBAPIError, match="differs from its current members"):
        with owner_session() as s:
            join(s, newcomer, team_change(s))
    with pytest.raises(DBAPIError, match="differs from its current members"):
        with owner_session() as s:
            s.add(
                ObjectAudience(
                    tenant_id=setup.tenant,
                    category_id=setup.category,
                    object_type="projects",
                    subject_id=project.project_id,
                    owner_id=setup.human,
                    principal_id=newcomer,
                )
            )
            s.flush()
    # History rows are append only: no privilege for the app, a trigger for everyone else.
    rewrite = (
        update(TeamChange).where(TeamChange.project_id == project.project_id).values(changes=[])
    )
    with pytest.raises(DBAPIError, match="permission denied"):
        with owner_session() as s:
            s.execute(rewrite)
    with pytest.raises(DBAPIError, match="append only"):
        with Session(setup.admin) as s, s.begin():
            s.execute(rewrite)
    # The reviewer cannot write the owner's team directly either.
    with pytest.raises(DBAPIError):
        with tenant_session(
            setup.engine, setup.tenant, actor_id=setup.peer, category_id=setup.category
        ) as s:
            s.add(
                TeamChange(
                    tenant_id=setup.tenant,
                    project_id=project.project_id,
                    revision=2,
                    source="owner",
                    author_id=setup.peer,
                    request_key=uuid4(),
                    request_sha256="0" * 64,
                    changes=[],
                )
            )
            s.flush()
    with Session(setup.admin) as s:
        assert s.scalar(select(Principal.kind).where(Principal.id == setup.agent)) == "agent"


def visible(setup, person, model, identity):
    with tenant_session(
        setup.engine, setup.tenant, actor_id=person, category_id=setup.category
    ) as s:
        return s.get(model, identity) is not None


def upstream_rows(setup, person):
    with Session(setup.admin) as s:
        return {
            (row.object_type, row.inserted, row.released_at is not None)
            for row in s.scalars(
                select(MemberAudience).where(
                    MemberAudience.tenant_id == setup.tenant, MemberAudience.principal_id == person
                )
            )
        }


def test_private_member_gets_and_loses_the_owned_model_and_definition(setup):
    project = create_g0_project(setup, visibility="private")
    newcomer = add_category_human(setup, name="合成新成员")
    assert not visible(setup, newcomer, Product, UUID(project.product_id))
    added, _ = change(setup, project, [{"action": "add", "principal_id": str(newcomer)}])
    assert added.status_code == 200, added.text
    assert members(added.json())[str(newcomer)]["needs_model_access"] == []
    # Joining brings the model and G0 definition the project owner owns.
    for model, identity in (
        (Project, project.project_id),
        (Product, UUID(project.product_id)),
        (DefinitionRevision, UUID(project.definition_id)),
    ):
        assert visible(setup, newcomer, model, identity)
    assert upstream_rows(setup, newcomer) == {
        ("products", True, False),
        ("definition_revisions", True, False),
    }
    removed, _ = change(setup, project, [{"action": "remove", "principal_id": str(newcomer)}])
    assert removed.status_code == 200, removed.text
    assert removed.json()["departed"][0]["handover_pending"] is False
    # Full removal leaves nothing visible that joining added.
    for model, identity in (
        (Project, project.project_id),
        (Product, UUID(project.product_id)),
        (DefinitionRevision, UUID(project.definition_id)),
    ):
        assert not visible(setup, newcomer, model, identity)
    assert upstream_rows(setup, newcomer) == {
        ("products", True, True),
        ("definition_revisions", True, True),
    }
    # The reviewer's model access came from G0, not from the team, and stays.
    out, _ = change(setup, project, [{"action": "remove", "principal_id": str(setup.peer)}])
    assert out.status_code == 200, out.text
    assert not visible(setup, setup.peer, Project, project.project_id)
    assert visible(setup, setup.peer, Product, UUID(project.product_id))


def test_unhanded_work_keeps_only_own_items_until_the_removal_completes(setup, monkeypatch):
    project = create_g0_project(setup, visibility="private")
    newcomer = add_category_human(setup, name="合成待交接成员")
    joined, _ = change(setup, project, [{"action": "add", "principal_id": str(newcomer)}])
    assert joined.status_code == 200, joined.text
    open_work = {"tasks": 1, "commitments": 1, "external_waits": 0}
    real = service.pending_items
    monkeypatch.setattr(
        service,
        "pending_items",
        lambda s, ctx, project_row, person: (
            open_work if person == newcomer else real(s, ctx, project_row, person)
        ),
    )
    assert members(read(setup, project))[str(newcomer)]["pending"] == open_work
    left, _ = change(setup, project, [{"action": "remove", "principal_id": str(newcomer)}])
    assert left.status_code == 200, left.text
    view = left.json()
    assert str(newcomer) not in members(view)
    assert view["departed"][0]["handover_pending"] is True
    assert view["departed"][0]["pending"] == open_work
    # P56 (D37 ⑤): membership, roles and the project audience end now; only the
    # model claims the person's own open items still need stay until it settles.
    # The full lane path over real work is in discussions_pg/test_handover_and_tasks.py.
    assert not visible(setup, newcomer, Project, project.project_id)
    assert audience(setup, project) == {setup.human, setup.peer}
    assert visible(setup, newcomer, Product, UUID(project.product_id))
    early, _ = change(setup, project, [{"action": "complete", "principal_id": str(newcomer)}])
    assert early.status_code == 422 and early.json()["detail"]["reason"] == "handover_open"
    open_work.update(tasks=0, commitments=0)
    done, _ = change(setup, project, [{"action": "complete", "principal_id": str(newcomer)}])
    assert done.status_code == 200, done.text
    assert done.json()["departed"][0]["handover_pending"] is False
    assert not visible(setup, newcomer, Project, project.project_id)
    assert not visible(setup, newcomer, Product, UUID(project.product_id))
    again, _ = change(setup, project, [{"action": "complete", "principal_id": str(newcomer)}])
    assert again.status_code == 409


def test_rejoining_during_handover_keeps_the_added_model_access(setup, monkeypatch):
    project = create_g0_project(setup, visibility="private")
    newcomer = add_category_human(setup, name="合成回归成员")
    change(setup, project, [{"action": "add", "principal_id": str(newcomer)}])
    monkeypatch.setattr(
        service,
        "pending_items",
        lambda *_args: {"tasks": 1, "commitments": 0, "external_waits": 0},
    )
    change(setup, project, [{"action": "remove", "principal_id": str(newcomer)}])
    back, _ = change(setup, project, [{"action": "add", "principal_id": str(newcomer)}])
    assert back.status_code == 200, back.text
    assert back.json()["departed"][0]["handover_pending"] is False
    assert visible(setup, newcomer, Product, UUID(project.product_id))
    # The new membership now owns the rows the first one added.
    assert upstream_rows(setup, newcomer) == {
        ("products", True, True),
        ("definition_revisions", True, True),
        ("products", True, False),
        ("definition_revisions", True, False),
    }


def lead_project(setup, monkeypatch, *, visibility="private", source=None):
    """A G0 project whose owner is neither the proposal owner nor the reviewer."""
    import g0_fixture

    lead = add_category_human(setup, name="合成项目负责人")
    run = g0_fixture.run_command

    def decide_with_lead(target, operation, payload, **options):
        if operation == "proposal.g0.decide":
            payload = {**payload, "project": {**payload["project"], "owner_id": str(lead)}}
        return run(target, operation, payload, **options)

    monkeypatch.setattr(g0_fixture, "run_command", decide_with_lead)
    return lead, create_g0_project(setup, visibility=visibility, source=source)


def customer_original(setup):
    """A customer input only its registrant can read, cited by line and quote."""
    registered = setup.client.post(
        f"/v1/categories/{setup.category}/commands",
        headers=headers(setup, setup.human),
        json={
            "category_id": str(setup.category),
            "command_id": str(uuid4()),
            "idempotency_key": str(uuid4()),
            "operation": "evidence.artifact.register",
            "product_id": None,
            "expected_revision": 1,
            "source_read_set": [],
            "payload": {
                "title": "合成客户询价原件",
                "source_label": "合成",
                "content": "要求便携\n噪声工况未知",
                "visibility": "private",
            },
        },
    )
    assert registered.status_code == 200, registered.text
    receipt = registered.json()
    return {
        "type": "artifact",
        "id": receipt["subject_id"],
        "version": 1,
        "line": 1,
        "quote": "要求便携",
    }


def listed_project(setup, project, person):
    return setup.client.get(
        f"/v1/personal/projects/{project.project_id}", headers=headers(setup, person)
    )


def baseline(setup, project, person):
    return setup.client.get(
        f"/v1/categories/{setup.category}/products/{project.product_id}/baseline",
        headers=headers(setup, person),
    )


def test_g0_sources_reach_the_named_project_owner_and_the_team(setup, monkeypatch):
    # P231: a proposal drafted from a customer original only its author can read.
    # The project manager G0 names did not review it, yet must open and run the project.

    ref = customer_original(setup)
    source = UUID(ref["id"])
    outsider = add_category_human(setup, name="合成团队外成员")
    lead, project = lead_project(setup, monkeypatch, source=ref)
    with Session(setup.admin) as s:
        cited = s.scalars(
            text("SELECT artifact_id FROM definition_sources WHERE definition_id=:id"),
            {"id": project.definition_id},
        ).all()
    assert cited == [source]
    assert visible(setup, lead, Artifact, source)
    assert not visible(setup, outsider, Artifact, source)
    opened = listed_project(setup, project, lead)
    assert opened.status_code == 200, opened.text
    assert opened.json()["unavailable_count"] == 0
    read = baseline(setup, project, lead)
    assert read.status_code == 200, read.text
    assert read.json()["baseline_kind"] == "g0"

    newcomer = add_category_human(setup, name="合成待授权成员")
    added, _ = change(
        setup, project, [{"action": "add", "principal_id": str(newcomer)}], person=lead
    )
    assert added.status_code == 200, added.text
    assert members(added.json())[str(newcomer)]["needs_model_access"] == []
    assert upstream_rows(setup, newcomer) == {
        ("products", True, False),
        ("definition_revisions", True, False),
        ("artifact_versions", True, False),
    }
    assert visible(setup, newcomer, Artifact, source)
    assert listed_project(setup, project, newcomer).status_code == 200
    assert baseline(setup, project, newcomer).json()["baseline_kind"] == "g0"
    removed, _ = change(
        setup, project, [{"action": "remove", "principal_id": str(newcomer)}], person=lead
    )
    assert removed.status_code == 200, removed.text
    assert not visible(setup, newcomer, Artifact, source)
    assert not visible(setup, outsider, Artifact, source)


def test_an_uploaded_customer_file_cited_at_g0_reaches_the_team(
    original_security_work, monkeypatch
):
    # P231, the pilot's ordinary path: the product manager uploads the customer's RFQ
    # before any model exists, drafts the proposal from it, and a project manager runs it.
    from originals.test_durable_evidence import upload_input
    from originals.test_original_security import reference

    from pdos_next.originals.access import parse_uploaded
    from pdos_next.originals.security import scan_requested

    security = original_security_work
    setup = security.setup
    prior, setup.client = setup.client, security.client
    try:
        base = f"/v1/categories/{setup.category}/originals"
        sent = security.client.post(
            base,
            headers=setup.headers,
            json=upload_input(
                "合成客户询价\n要求便携\n".encode(), visibility="private"
            ).model_dump(mode="json"),
        )
        assert sent.status_code == 200, sent.text
        original = UUID(sent.json()["subject_id"])
        scanned = security.client.post(
            f"{base}/{original}/scan",
            headers=setup.headers,
            json={"expected_epoch": 1, "idempotency_key": str(uuid4())},
        )
        assert scanned.status_code == 200, scanned.text
        envelope = {**reference(security, original), "product_id": None}
        assert (
            scan_requested(setup.engine, {**envelope, "subject_id": scanned.json()["subject_id"]})[
                "status"
            ]
            == "clean"
        )
        assert parse_uploaded(setup.engine, envelope, security.store)["status"] == "parsed"
        with Session(setup.admin) as s:
            source = s.scalar(select(Artifact.id).where(Artifact.original_id == original))
        ref = {
            "type": "artifact",
            "id": str(source),
            "version": 1,
            "line": 2,
            "quote": "要求便携",
        }
        lead, project = lead_project(setup, monkeypatch, source=ref)
        for model, identity in ((Artifact, source), (UploadedOriginal, original)):
            assert visible(setup, lead, model, identity)
        assert listed_project(setup, project, lead).status_code == 200
        assert baseline(setup, project, lead).json()["baseline_kind"] == "g0"
        newcomer = add_category_human(setup, name="合成待授权成员")
        added, _ = change(
            setup, project, [{"action": "add", "principal_id": str(newcomer)}], person=lead
        )
        assert added.status_code == 200, added.text
        assert {kind for kind, _, _ in upstream_rows(setup, newcomer)} == {
            "products",
            "definition_revisions",
            "artifact_versions",
            "uploaded_originals",
        }
        assert listed_project(setup, project, newcomer).status_code == 200
        assert baseline(setup, project, newcomer).json()["baseline_kind"] == "g0"
        removed, _ = change(
            setup, project, [{"action": "remove", "principal_id": str(newcomer)}], person=lead
        )
        assert removed.status_code == 200, removed.text
        for model, identity in ((Artifact, source), (UploadedOriginal, original)):
            assert not visible(setup, newcomer, model, identity)
    finally:
        setup.client = prior


def test_a_private_fact_cited_at_g0_reaches_the_named_owner_and_the_team(setup):
    # P234: 小Pai or the product manager records a fact from the customer original for
    # this proposal only, and a specification row cites the fact, not the original.
    from types import SimpleNamespace

    from g0_fixture import _product_manager

    from pdos_next.core.models import Claim
    from tests.categories.preproject.test_evidence_commands_pg import artifact, evidence_request
    from tests.categories.preproject.test_g0 import (
        create,
        decide_request,
        post,
        read,
        save,
        submit,
    )

    source = artifact(setup, body="要求便携", visibility="private")
    proposal, _ = create(setup)
    record = evidence_request(
        setup,
        "evidence.claim.record",
        {
            "artifact_id": str(source),
            "line": 1,
            "quote": "要求便携",
            "statement": "客户要求便携",
            "visibility": "private",
            "proposal_id": proposal,
            "content": {"text": "客户要求便携"},
        },
    )
    record["source_read_set"] = [{"artifact_id": str(source), "expected_revision": 1}]
    recorded = post(setup, record)
    assert recorded.status_code == 200, recorded.text
    fact = UUID(recorded.json()["subject_id"])
    item = next(
        row
        for row in read(setup, proposal).json()["items"]
        if row["kind"] == "spec" and row["content"]["key"] == "display"
    )
    cited = post(
        setup,
        evidence_request(
            setup,
            "proposal.item.patch",
            {
                "proposal_id": proposal,
                "ops": [
                    {
                        "kind": "spec",
                        "item_id": item["item_id"],
                        "base_version": item["version"],
                        "content": item["content"],
                        "source_refs": [{"type": "claim", "id": str(fact), "version": 1}],
                    }
                ],
            },
        ),
    )
    assert cited.status_code == 200, cited.text
    outsider = add_category_human(setup, name="合成团队外成员")
    lead = add_category_human(setup, name="合成项目负责人")
    setup.expert = lead  # the helper names this person project owner and item owner
    _product_manager(setup, setup.peer)
    submit(setup, proposal)
    approved, _ = save(setup, decide_request(setup, proposal), actor=setup.peer)
    result = approved["result"]
    setup.product = UUID(result["product_id"])
    project = SimpleNamespace(
        project_id=result["project_id"],
        product_id=result["product_id"],
        definition_id=result["definition_id"],
    )
    with Session(setup.admin) as s:
        assert s.scalar(
            text("SELECT count(*) FROM definition_sources WHERE definition_id=:id"),
            {"id": project.definition_id},
        ) == 0  # the original is reached only through the fact

    def reads(person):
        return visible(setup, person, Claim, fact), visible(setup, person, Artifact, source)

    assert reads(lead) == (True, True)
    assert reads(outsider) == (False, False)
    assert listed_project(setup, project, lead).status_code == 200
    assert baseline(setup, project, lead).json()["baseline_kind"] == "g0"
    newcomer = add_category_human(setup, name="合成待授权成员")
    assert reads(newcomer) == (False, False)
    added, _ = change(
        setup, project, [{"action": "add", "principal_id": str(newcomer)}], person=lead
    )
    assert added.status_code == 200, added.text
    assert reads(newcomer) == (True, True)
    assert listed_project(setup, project, newcomer).status_code == 200
    assert baseline(setup, project, newcomer).json()["baseline_kind"] == "g0"
    removed, _ = change(
        setup, project, [{"action": "remove", "principal_id": str(newcomer)}], person=lead
    )
    assert removed.status_code == 200, removed.text
    assert reads(newcomer) == (False, False)


def test_g0_does_not_pass_on_a_source_the_proposal_owner_does_not_own(setup, monkeypatch):
    # P231 boundary: material someone else registered and the proposal owner can only
    # read stays where its owner put it. The project is then closed to the named owner,
    # which is the state before P231, not a new one.

    holder = add_category_human(setup, name="合成原件持有人")
    prior, setup.human = setup.human, holder
    try:
        ref = customer_original(setup)
    finally:
        setup.human = prior
    source = UUID(ref["id"])
    # Synthetic: no command shares one original with one person, so the fixture
    # writes the row a review or team grant would have left.
    with Session(setup.admin) as s, s.begin():
        s.add(
            ObjectAudience(
                tenant_id=setup.tenant,
                category_id=setup.category,
                object_type="artifact_versions",
                subject_id=source,
                owner_id=holder,
                principal_id=setup.human,
            )
        )
    lead, project = lead_project(setup, monkeypatch, source=ref)
    assert not visible(setup, lead, Artifact, source)
    closed = listed_project(setup, project, lead)
    assert closed.status_code == 404
    # The owner is told what is wrong, not to ask themself for a team seat.
    assert "没有向你开放的原件" in closed.json()["message"]
    listing = setup.client.get("/v1/personal/projects", headers=headers(setup, lead)).json()
    assert [(row["id"], row["mine"]) for row in listing["unavailable"]] == [
        (str(project.project_id), True)
    ]


def test_members_read_the_g0_root_someone_else_owns(setup, monkeypatch):
    # P229: the product manager owns the model and definition, the project manager
    # owns the project. Whoever the project manager adds can open all three.
    lead, project = lead_project(setup, monkeypatch)
    root = (
        (Project, project.project_id),
        (Product, UUID(project.product_id)),
        (DefinitionRevision, UUID(project.definition_id)),
    )
    newcomer = add_category_human(setup, name="合成待授权成员")
    assert not visible(setup, newcomer, Product, UUID(project.product_id))
    added, _ = change(
        setup, project, [{"action": "add", "principal_id": str(newcomer)}], person=lead
    )
    assert added.status_code == 200, added.text
    assert members(added.json())[str(newcomer)]["needs_model_access"] == []
    for model, identity in root:
        assert visible(setup, newcomer, model, identity)
    assert upstream_rows(setup, newcomer) == {
        ("products", True, False),
        ("definition_revisions", True, False),
    }
    # The personal project list is what "我的工作" and the project page read.
    listed = setup.client.get(
        f"/v1/personal/projects/{project.project_id}", headers=headers(setup, newcomer)
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["unavailable_count"] == 0
    assert [item["project"]["id"] for item in listed.json()["items"]] == [str(project.project_id)]
    removed, _ = change(
        setup, project, [{"action": "remove", "principal_id": str(newcomer)}], person=lead
    )
    assert removed.status_code == 200, removed.text
    for model, identity in root:
        assert not visible(setup, newcomer, model, identity)
    assert upstream_rows(setup, newcomer) == {
        ("products", True, True),
        ("definition_revisions", True, True),
    }


def test_only_the_project_owner_extends_only_the_g0_root_to_current_members(setup, monkeypatch):
    lead, project = lead_project(setup, monkeypatch)
    member = add_category_human(setup, name="合成成员")
    outsider = add_category_human(setup, name="合成非成员")
    added, _ = change(setup, project, [{"action": "add", "principal_id": str(member)}], person=lead)
    assert added.status_code == 200, added.text
    with Session(setup.admin) as s:
        model_owner = s.get(Product, UUID(project.product_id)).owner_id
        other = s.scalar(
            select(Product).where(
                Product.tenant_id == setup.tenant,
                Product.category_id == setup.category,
                Product.id != UUID(project.product_id),
            )
        )
        other_model, other_owner = other.id, other.owner_id
    assert model_owner not in {lead, member, outsider}

    def grant(actor, subject, owner, person):
        with tenant_session(
            setup.engine, setup.tenant, actor_id=actor, category_id=setup.category
        ) as s:
            s.add(
                ObjectAudience(
                    tenant_id=setup.tenant,
                    category_id=setup.category,
                    object_type="products",
                    subject_id=subject,
                    owner_id=owner,
                    principal_id=person,
                )
            )
            s.flush()

    root = UUID(project.product_id)
    for actor, subject, owner, person in (
        (lead, root, model_owner, outsider),  # not on the team
        (member, root, model_owner, outsider),  # a member is not the project owner
        (lead, other_model, other_owner, member),  # not this project's model
    ):
        with pytest.raises(DBAPIError):
            grant(actor, subject, owner, person)
    assert not visible(setup, outsider, Product, root)


def test_migration_backfill_gives_existing_members_the_g0_root(setup, monkeypatch):
    from migrations.schema_s0_0956 import BACKFILL_SQL

    lead, project = lead_project(setup, monkeypatch)
    earlier = add_category_human(setup, name="合成早先成员")
    # Before s0_0956 joining brought nothing the project owner did not own.
    monkeypatch.setattr(service, "_upstream", lambda *_args: [])
    added, _ = change(
        setup, project, [{"action": "add", "principal_id": str(earlier)}], person=lead
    )
    assert added.status_code == 200, added.text
    monkeypatch.undo()
    assert not visible(setup, earlier, Product, UUID(project.product_id))
    for _ in range(2):  # running it again adds nothing
        with setup.admin.begin() as connection:
            connection.exec_driver_sql(BACKFILL_SQL, execution_options={"no_parameters": True})
    assert visible(setup, earlier, Product, UUID(project.product_id))
    assert visible(setup, earlier, DefinitionRevision, UUID(project.definition_id))
    assert upstream_rows(setup, earlier) == {
        ("products", True, False),
        ("definition_revisions", True, False),
    }
    removed, _ = change(
        setup, project, [{"action": "remove", "principal_id": str(earlier)}], person=lead
    )
    assert removed.status_code == 200, removed.text
    assert not visible(setup, earlier, Product, UUID(project.product_id))


def test_migration_backfill_opens_a_project_approved_before_p231(setup, monkeypatch):
    from migrations.schema_s0_0958 import UP_SQL
    from pdos_next.domain.categories.preproject import materialize

    ref = customer_original(setup)
    # Before s0_0958 G0 left the cited original with its owner and the reviewer.
    monkeypatch.setattr(materialize, "grant_definition_sources", lambda *_args: None)
    lead, project = lead_project(setup, monkeypatch, source=ref)
    monkeypatch.undo()
    assert listed_project(setup, project, lead).status_code == 404
    for _ in range(2):  # running it again adds nothing
        with setup.admin.begin() as connection:
            connection.exec_driver_sql(UP_SQL[-1], execution_options={"no_parameters": True})
    assert visible(setup, lead, Artifact, UUID(ref["id"]))
    assert listed_project(setup, project, lead).status_code == 200
    assert upstream_rows(setup, lead) == {("artifact_versions", True, False)}


def test_category_shared_project_adds_no_model_audience(setup, monkeypatch):
    lead, project = lead_project(setup, monkeypatch, visibility="category")
    newcomer = add_category_human(setup, name="合成品类成员")
    added, _ = change(
        setup, project, [{"action": "add", "principal_id": str(newcomer)}], person=lead
    )
    assert added.status_code == 200, added.text
    assert visible(setup, newcomer, Product, UUID(project.product_id))
    assert upstream_rows(setup, newcomer) == set()


def test_pending_items_count_an_actual_assigned_task(work):
    from pdos_next.domain.projects.work.constants import ASSIGN, CREATE
    from projects.work_pg import test_workflow as flow

    setup = work.setup
    _, created = flow.execute(
        work,
        CREATE,
        flow.payload(
            work,
            title="合成交接任务",
            goal="确认待交接计数",
            outcomes=[{"key": "drawing", "text": "图纸", "required": True}],
            plan_task=None,
        ),
    )
    work.task_id = UUID(created["result"]["task_id"])
    flow.execute(
        work,
        ASSIGN,
        flow.payload(
            work,
            task=flow.task(work, "proposed"),
            assignee_id=str(setup.peer),
            recipient_id=str(setup.human),
        ),
    )
    with flow.scoped(work) as s:
        project = s.get(Project, work.project_id)
        ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
        assert service.pending_items(s, ctx, project, setup.peer) == {
            "tasks": 1,
            "commitments": 0,
            "external_waits": 0,
        }
        assert service.pending_items(s, ctx, project, setup.human)["tasks"] == 0


def test_joining_a_team_or_a_category_reaches_the_person_who_joined(setup):
    """D667: the person added hears it; the owner who added them does not."""
    project = create_g0_project(setup, visibility="private")
    newcomer = add_category_human(setup, name="合成新成员")
    notes = "/v1/personal/notifications"

    def items(person):
        response = setup.client.get(notes, headers=headers(setup, person))
        assert response.status_code == 200, response.text
        return response.json()["items"]

    assert items(newcomer) == []
    response, _ = change(setup, project, [{"action": "add", "principal_id": str(newcomer)}])
    assert response.status_code == 200, response.text
    joined = items(newcomer)
    assert [(n["category"], n["reason"], n["reason_label"]) for n in joined] == [
        ("assigned", "team.joined", "把你加入了项目团队")
    ]
    assert all(n["reason"] != "team.joined" for n in items(setup.human))

    # A category grant has no project, so it is read back as recent access instead.
    recent = "/v1/personal/recent-access"
    assert setup.client.get(recent, headers=headers(setup, newcomer)).json()["items"] == []
    members_path = f"/v1/categories/{setup.category}/members"
    revision = setup.client.get(members_path, headers=setup.headers).json()["category_revision"]
    granted = setup.client.post(
        members_path,
        headers=setup.headers,
        json={
            "principal_id": str(newcomer),
            "can_write": False,
            "expected_revision": revision,
            "idempotency_key": str(uuid4()),
            "decision": "批准",
        },
    )
    assert granted.status_code == 200, granted.text
    found = setup.client.get(recent, headers=headers(setup, newcomer)).json()["items"]
    assert len(found) == 1
    assert found[0]["category_id"] == str(setup.category)
    assert found[0]["can_write"] is False and found[0]["granted_by"]
    # The owner granted it themself, so it is not news to them.
    assert setup.client.get(recent, headers=setup.headers).json()["items"] == []


def test_g0_approval_reaches_the_proposal_owner_and_the_named_project_owner(setup, monkeypatch):
    """Walkthrough PM9: approval is news to the two people who must act on it next."""
    lead, project = lead_project(setup, monkeypatch)

    def reasons(person):
        response = setup.client.get("/v1/personal/notifications", headers=headers(setup, person))
        assert response.status_code == 200, response.text
        return [(n["category"], n["reason"]) for n in response.json()["items"]]

    assert reasons(setup.human) == [("assigned", "proposal.approved")]
    assert reasons(lead) == [("assigned", "project.owner_named")]
    # The reviewer made the decision and is not told about it.
    assert reasons(setup.peer) == []


def test_a_private_task_basis_reaches_the_team_and_tasks_go_only_to_members(
    original_security_work,
):
    """P229, walkthrough PJ9: what the owner puts on a task, its assignee can read and act on."""
    from hashlib import sha256
    from types import SimpleNamespace

    from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, CREATE
    from projects.work_pg import test_workflow as flow

    security = original_security_work
    setup = security.setup
    prior, setup.client = setup.client, security.client
    try:
        project = create_g0_project(setup, visibility="private")
        original_id = flow.uploaded(
            security, content=(flow.SOURCE_LINE + "\n").encode(), visibility="private"
        )
        artifact_id = flow.parsed(security, original_id)
        work = SimpleNamespace(
            setup=setup,
            project_id=UUID(project.project_id),
            original_id=original_id,
            source={
                "kind": "artifact",
                "id": str(artifact_id),
                "revision": 1,
                "position": "line:1;quote_sha256:" + sha256(flow.SOURCE_LINE.encode()).hexdigest(),
            },
            security=security,
            task_id=None,
        )
        engineer = add_category_human(setup, name="合成执行人")
        _, created = flow.execute(
            work,
            CREATE,
            flow.payload(
                work,
                title="合成私有依据任务",
                goal="执行人能读到负责人登记的依据",
                outcomes=[{"key": "drawing", "text": "图纸", "required": True}],
                plan_task=None,
            ),
        )
        work.task_id = UUID(created["result"]["task_id"])

        def assignment():
            return flow.payload(
                work,
                task=flow.task(work, "proposed"),
                assignee_id=str(engineer),
                recipient_id=str(setup.human),
            )

        # Nobody outside the team can open a private project, so the task cannot go there.
        flow.refused(work, ASSIGN, assignment(), actor=setup.human, expected=(422,))
        joined, _ = change(setup, project, [{"action": "add", "principal_id": str(engineer)}])
        assert joined.status_code == 200, joined.text
        # Joining already brings what current tasks cite, uploaded file included.
        assert visible(setup, engineer, Artifact, artifact_id)
        assert {kind for kind, _, _ in upstream_rows(setup, engineer)} == {
            "products",
            "definition_revisions",
            "artifact_versions",
            "uploaded_originals",
        }
        flow.execute(work, ASSIGN, assignment())
        flow.execute(
            work, ACCEPT, flow.payload(work, task=flow.task(work, "assigned")), actor=engineer
        )
        assert flow.task(work, "accepted")
        removed, _ = change(setup, project, [{"action": "remove", "principal_id": str(engineer)}])
        assert removed.status_code == 200, removed.text
        assert removed.json()["departed"][0]["handover_pending"] is True
        # Until the handover settles the person keeps only what their own open task needs.
        assert not visible(setup, engineer, Project, project.project_id)
    finally:
        setup.client = prior
