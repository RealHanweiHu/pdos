"""P137: a tenant with no NPI framework is offered the standard one as its first draft."""

from uuid import UUID

import pytest
from g0_fixture import create_g0_project
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import TenantAdministrator
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.npi.rules import Framework
from pdos_next.domain.projects.npi.starter import STARTERS, presets, starter
from tests.projects.npi.test_pump_project_pg import framework_command
from tests.projects.test_project_first_plan import accepted


@pytest.mark.parametrize("project_type", sorted(STARTERS))
def test_standard_frameworks_pass_the_framework_rules(project_type):
    document = starter(project_type)
    assert Framework.model_validate(document).model_dump(mode="json", exclude_none=True) == document
    redlines = {o["key"] for o in document["outcomes"] if o["redline"] and not o["when_any"]}
    assert {"eol_test_capability", "first_production_release"} <= redlines
    # Every outcome names a role the default role catalog actually has.
    from pdos_next.domain.projects.team.roles import DEFAULT_ROLES

    assert {o["role"] for o in document["outcomes"]} <= {key for key, _ in DEFAULT_ROLES}

    for preset in presets(project_type):
        offered = preset["framework"]
        assert offered == starter(project_type, preset["key"])
        validated = Framework.model_validate(offered)
        assert validated.model_dump(mode="json", exclude_none=True) == offered


def test_starter_is_offered_only_until_a_framework_exists_and_publishes_unchanged(setup, engines):
    admin, _, _ = engines
    with Session(admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human, active=True))
    path = f"/v1/categories/{setup.category}/npi-frameworks/new_product/settings"
    empty = setup.client.get(path, headers=setup.headers)
    assert empty.status_code == 200, empty.text
    assert empty.json()["items"] == []
    offered = empty.json()["starter"]
    assert offered == starter("new_product")

    draft, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.draft",
            {
                "project_type": "new_product",
                "expected_framework_revision": 0,
                "framework": offered,
                "reason": "隔离合成：采用标准新品框架作为首版",
            },
        ),
    )
    after_draft = setup.client.get(path, headers=setup.headers).json()
    assert after_draft["starter"] is None and len(after_draft["items"]) == 1
    published, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.publish",
            {
                "project_type": "new_product",
                "expected_framework_revision": 1,
                "framework_id": draft["subject_id"],
                "action": "publish",
                "reason": "隔离合成：具名发布标准新品框架",
            },
        ),
    )
    project = create_g0_project(setup)
    with Session(admin) as s:
        pinned = s.get(Project, UUID(str(project.project_id))).framework_id
    assert str(pinned) == published["subject_id"]
    root = f"/v1/categories/{setup.category}/products/{project.product_id}/project-work"
    # D853: the promise-fulfillment read is gone; the project-work read carries the binding.
    response = setup.client.get(
        root, headers=setup.headers, params={"project_id": project.project_id},
    )
    assert response.status_code == 200, response.text
    assert response.json()["project"]["framework_bound"] is True


def test_inflator_preset_is_offered_publishes_unchanged_and_pins_new_projects(setup, engines):
    """P227 (D806): the pump preset can be adopted as a category's flow as offered."""
    admin, _, _ = engines
    with Session(admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human, active=True))
    path = f"/v1/categories/{setup.category}/npi-frameworks/new_product/settings"
    offered = setup.client.get(path, headers=setup.headers).json()
    preset = next(item for item in offered["presets"] if item["key"] == "portable_inflator")
    assert preset["framework"] == starter("new_product", "portable_inflator")

    draft, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.draft",
            {
                "project_type": "new_product",
                "expected_framework_revision": 0,
                "framework": preset["framework"],
                "reason": "隔离合成：套用便携充气泵预设作为首版",
            },
        ),
    )
    published, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.publish",
            {
                "project_type": "new_product",
                "expected_framework_revision": 1,
                "framework_id": draft["subject_id"],
                "action": "publish",
                "reason": "隔离合成：具名发布便携充气泵框架",
            },
        ),
    )
    project = create_g0_project(setup)
    with Session(admin) as s:
        assert str(s.get(Project, UUID(str(project.project_id))).framework_id) == (
            published["subject_id"]
        )
    # The stage path itself is derived when the first plan is adopted (covered for the
    # standard flow in test_pump_project_pg); here the pinned document is the pump one.
    after = setup.client.get(path, headers=setup.headers).json()
    current = next(item for item in after["items"] if item["id"] == published["subject_id"])
    assert [stage["name"] for stage in current["framework"]["stages"]] == [
        "立项规划", "设计", "开模", "试模", "认证", "试产", "量产",
    ]
