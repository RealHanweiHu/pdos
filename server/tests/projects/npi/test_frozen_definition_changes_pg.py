"""D957: a reviewed specification remains the project basis until a scoped ECN is signed."""

from copy import copy
from uuid import uuid4

import pytest
from g0_fixture import create_g0_project

from pdos_next.domain.categories.products import freeze
from tests.categories.products.test_definition_inherit_pg import inherit
from tests.categories.products.test_definition_transactions import payload, source
from tests.projects.npi.test_definition_freeze_pg import review_framework  # noqa: F401
from tests.projects.test_project_first_plan import accepted, cmd, post
from tests.team_fixture import _change


def assign_reviewer(setup, project):
    _change(
        setup,
        project,
        {
            "action": "set_roles",
            "principal_id": str(setup.peer),
            "roles": [{"key": "test_engineering"}],
        },
    )


def review(setup, project, definition, revision):
    reviewer = copy(setup)
    reviewer.headers = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    declaration = {
        "project_id": project,
        "definition_id": definition,
        "expected_definition_revision": revision,
        "expected_review_revision": 0,
        "reason": "Reviewed the exact synthetic specification.",
    }
    accepted(
        reviewer,
        cmd(
            reviewer,
            freeze.REVIEW,
            dict(declaration, role_key="test_engineering", decision="accepted"),
        ),
    )
    return cmd(setup, freeze.PUBLISH, dict(declaration, expected_review_revision=1))


@pytest.mark.parametrize("manual", [False, True], ids=["inherit", "full"])
def test_frozen_parent_before_any_configuration_is_revised_without_change(
    setup, review_framework, manual  # noqa: F811
):
    """P280 / D987: no engineering configuration used the line yet, so a frozen
    specification is drafted and frozen again through the ordinary named review.
    ``test_definition_revision_order_pg`` keeps the D957 rule once one exists."""
    project = create_g0_project(setup, visibility="category")
    assign_reviewer(setup, project.project_id)
    # Before a first freeze, the sealed G0 seed can still be freely continued.
    free = post(setup, inherit(setup, project.definition_id))
    assert free.status_code == 200, free.text
    frozen = free.json()["subject_id"]
    accepted(setup, review(setup, project.project_id, frozen, 2))
    if manual:
        artifact = source(setup, "category")
        command = cmd(
            setup,
            "product.definition.draft",
            payload(artifact, parent_definition_id=frozen, expected_parent_revision=2),
            artifact,
        )
    else:
        command = inherit(setup, frozen, 2)
    # A change request that does not exist is still refused when one is given.
    wrong = {**command, "payload": {**command["payload"], "change_request_id": str(uuid4())}}
    assert post(setup, wrong).status_code in {403, 422}
    response = post(setup, command)
    assert response.status_code == 200, response.text
    revised = response.json()["subject_id"]
    if not manual:
        # Freezing it again needs only the named review, no change order.
        accepted(setup, review(setup, project.project_id, revised, 3))
        # D952 still moves the project link to the newly frozen version.
        from uuid import UUID

        from sqlalchemy import select
        from sqlalchemy.orm import Session

        from pdos_next.domain.projects.models import ProjectProductLink

        with Session(setup.admin) as s:
            link = s.scalars(select(ProjectProductLink).where(
                ProjectProductLink.project_id == UUID(str(project.project_id)))).one()
            assert (str(link.definition_id), link.definition_revision) == (revised, 3)
        # The revised row carries no G0 decision of its own; the project stays
        # openable through its lineage back to the G0 definition (walkthrough N1).
        for token in (setup.headers, {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}):
            opened = setup.client.get(
                f"/v1/personal/projects/{project.project_id}", headers=token
            )
            assert opened.status_code == 200, opened.text
        listed = setup.client.get("/v1/personal/projects", headers=setup.headers)
        assert listed.status_code == 200, listed.text
        assert str(project.project_id) in listed.text
        assert "没有向你开放的原件" not in listed.text
