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
def test_frozen_parent_requires_registered_change(setup, review_framework, manual):  # noqa: F811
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
    response = post(setup, command)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "MISSING_REQUIRED_EVIDENCE"
    command["payload"]["change_request_id"] = str(uuid4())
    response = post(setup, command)
    assert response.status_code == 403, response.text
