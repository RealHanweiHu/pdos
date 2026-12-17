"""Actual named same-version reviews, owner publication and atomic recovery."""

from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from g0_fixture import create_g0_project
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import TenantAdministrator
from pdos_next.core.models import Principal
from pdos_next.domain.categories.products import freeze
from pdos_next.domain.categories.products.models import DefinitionRevision
from pdos_next.errors import DomainError
from tests.projects.npi.test_framework import FRAMEWORK
from tests.projects.npi.test_pump_project_pg import framework_command
from tests.projects.test_project_first_plan import accepted, cmd


@pytest.fixture
def review_framework(setup):
    admin = setup.admin
    with Session(admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human, active=True))
    framework = {**deepcopy(FRAMEWORK), "definition_review_roles": ["test_engineering"]}
    draft, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.draft",
            {
                "project_type": "new_product",
                "expected_framework_revision": 0,
                "framework": framework,
                "reason": "Synthetic same-version professional review framework",
            },
        ),
    )
    accepted(
        setup,
        framework_command(
            setup,
            "work.framework.publish",
            {
                "project_type": "new_product",
                "expected_framework_revision": 1,
                "framework_id": draft["subject_id"],
                "action": "publish",
                "reason": "Synthetic framework",
            },
        ),
    )


def test_owner_freezes_reviewed_g0_snapshot_after_stale_review_and_atomic_retry(
    setup, review_framework, monkeypatch
):
    admin = setup.admin
    project = create_g0_project(setup)
    base = f"/v1/categories/{setup.category}/products/{setup.product}/projects/{project.project_id}"
    route = f"/v1/categories/{setup.category}/commands"

    def read(actor=None):
        response = setup.client.get(
            base + "/specification",
            headers={"Authorization": f"Bearer {setup.tokens[actor or setup.human]}"},
        )
        assert response.status_code == 200, response.text
        return response.json()

    def post(command, actor=None, preview=False):
        return setup.client.post(
            route + ("/preview" if preview else ""),
            json=command,
            headers={"Authorization": f"Bearer {setup.tokens[actor or setup.human]}"},
        )

    team = setup.client.get(base + "/team", headers=setup.headers).json()
    result = setup.client.post(
        base + "/team",
        headers=setup.headers,
        json={
            "expected_revision": team["revision"],
            "request_key": str(uuid4()),
            "changes": [
                {
                    "action": "set_roles",
                    "principal_id": str(person),
                    "roles": [{"key": "test_engineering"}],
                }
                for person in (setup.human, setup.peer)
            ],
        },
    )
    assert result.status_code == 200, result.text
    initial = read()
    assert initial["checks"][0]["state"] == "pending"
    assert initial["can_publish"] is False and not initial["can_review_roles"]
    assert read(setup.peer)["can_review_roles"] == ["test_engineering"]
    member_governance = setup.client.get(
        base + "/governance", headers={"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    )
    assert member_governance.status_code == 200, member_governance.text

    def command(operation, **extra):
        value = read()
        return cmd(
            setup,
            operation,
            {
                "project_id": project.project_id,
                "definition_id": project.definition_id,
                "expected_definition_revision": 1,
                "expected_review_revision": value["review_revision"],
                "reason": "Synthetic professional review or named freeze",
                **extra,
            },
        )

    review = command(freeze.REVIEW, role_key="test_engineering", decision="accepted")
    assert post(review, preview=True).status_code == 403
    prepared = post(review, setup.peer, True)
    assert prepared.status_code == 200, prepared.text
    reviewed = post(prepared.json()["command"], setup.peer)
    assert reviewed.status_code == 200, reviewed.text
    after_review = read()
    assert after_review["can_publish"] is True
    # Walkthrough N7: the check names its reviewer rather than a raw identifier.
    with Session(admin) as s:
        peer_name = s.scalar(select(Principal.name).where(Principal.id == setup.peer))
    assert peer_name
    assert after_review["checks"][0]["review"]["actor_name"] == peer_name
    publish = command(freeze.PUBLISH)
    assert post(publish, setup.peer, True).status_code == 403
    stale = post(publish, preview=True)
    assert stale.status_code == 200, stale.text
    returned = post(
        command(freeze.REVIEW, role_key="test_engineering", decision="returned"), setup.peer, True
    )
    assert returned.status_code == 200, returned.text
    assert post(returned.json()["command"], setup.peer).status_code == 200
    assert post(stale.json()["command"]).status_code == 409
    assert read()["can_publish"] is False
    again = post(
        command(freeze.REVIEW, role_key="test_engineering", decision="accepted"), setup.peer, True
    )
    assert again.status_code == 200, again.text
    assert post(again.json()["command"], setup.peer).status_code == 200
    approved = post(command(freeze.PUBLISH), preview=True)
    assert approved.status_code == 200, approved.text
    original_finalize = freeze.finalize_receipt

    def interrupted(*args):
        original_finalize(*args)
        raise DomainError("INTEGRATION_REQUIRED", "Synthetic freeze tail interruption", 503)

    with monkeypatch.context() as patch:
        patch.setattr(freeze, "finalize_receipt", interrupted)
        failed = post(approved.json()["command"])
        assert failed.status_code == 503, failed.text
    with Session(admin) as s:
        original = s.get(DefinitionRevision, UUID(project.definition_id))
        assert (
            original.sealed
            and original.status == "draft"
            and original.publication_receipt_id is None
        )
    frozen = post(approved.json()["command"])
    assert frozen.status_code == 200, frozen.text
    assert post(approved.json()["command"]).json()["id"] == frozen.json()["id"]
    result = read()
    assert result["workflow_state"] == "published" and result["receipt_id"] == frozen.json()["id"]
    assert not result["can_review_roles"] and result["can_publish"] is False
    from pdos_next.core.database import tenant_session
    from pdos_next.core.service import Context
    from pdos_next.domain.categories.preproject.baseline import published_baseline

    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.peer, category_id=setup.category
    ) as session:
        parent = published_baseline(
            session,
            Context(setup.tenant, setup.peer, setup.peer, category_id=setup.category),
            setup.product,
            1,
            UUID(project.definition_id),
        )
        assert parent["publication"]["receipt_id"] == frozen.json()["id"]
    team = setup.client.get(base + "/team", headers=setup.headers).json()
    removed = setup.client.post(
        base + "/team",
        headers=setup.headers,
        json={
            "expected_revision": team["revision"],
            "request_key": str(uuid4()),
            "changes": [{"action": "remove", "principal_id": str(setup.peer)}],
        },
    )
    assert removed.status_code == 200, removed.text
    from pdos_next.core.models import Receipt

    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.peer, category_id=setup.category
    ) as session:
        assert session.get(Receipt, UUID(frozen.json()["id"])) is None
    with Session(admin) as s:
        assert (
            s.execute(
                text("SELECT m3_published_baseline(:t,:c,:p,:d,1)"),
                {
                    "t": setup.tenant,
                    "c": setup.category,
                    "p": setup.product,
                    "d": UUID(project.definition_id),
                },
            ).scalar()
            is True
        )
        try:
            s.execute(
                text("UPDATE definition_revisions SET purpose='Forged change' WHERE id=:d"),
                {"d": UUID(project.definition_id)},
            )
            s.commit()
            raise AssertionError("Published definition was editable")
        except IntegrityError:
            s.rollback()
