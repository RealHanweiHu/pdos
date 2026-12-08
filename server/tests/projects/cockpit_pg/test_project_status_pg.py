"""P226: the project status read agrees with the overview page and the manager cockpit.

Facts are written through the public routes; the read is then compared section by
section with what the same reader gets from the page endpoints.
"""

from uuid import uuid4

from g0_fixture import create_g0_project

from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context, require_access
from pdos_next.domain import figures
from pdos_next.domain.projects.cockpit.status import status
from pdos_next.domain.projects.work import owner as work_owner

from .test_cockpit import auth, overview_path, read_cockpit, read_overview, row_for


def read_status(setup, product_id, project_id, person, *, include_private=False):
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=person,
        requester_id=person,
        category_id=setup.category,
        read_snapshot=True,
    ) as s:
        ctx = Context(setup.tenant, person, person, category_id=setup.category)
        product = require_access(s, ctx, product_id)
        project = work_owner.project(s, ctx, product_id, project_id)
        return status(s, ctx, product, project, include_private=include_private)


def test_status_read_matches_the_overview_page_and_cockpit_row(setup):
    created = create_g0_project(
        setup,
        extra_items=[
            {
                "kind": "commercial_target",
                "content": {
                    "cost": {"amount": "39.50", "currency": "CNY"},
                    "target_price": {"amount": "99", "currency": "CNY"},
                },
            },
        ],
    )
    root = overview_path(setup, created.product_id, created.project_id).removesuffix("/overview")
    for body in (
        {"kind": "issue", "source": "tool_trial", "description": "T1 泵筒合模线需复核"},
        # D876: an open risk is the overview's risk block, not one of its open issues.
        {"kind": "issue", "type": "risk", "severity": "high", "source": "supplier",
         "description": "电机供应商交期可能推迟两周"},
        {"kind": "cost", "expected_revision": 0, "currency": "CNY", "estimate": "42.20",
         "basis": "预估电芯、机芯与装配"},
    ):
        response = setup.client.post(
            root + "/tracking", json=body | {"request_key": str(uuid4())},
            headers=auth(setup, setup.human),
        )
        assert response.status_code == 201, response.text

    view = read_overview(setup, created.product_id, created.project_id, setup.human)
    row = row_for(read_cockpit(setup, setup.human), created.project_id)
    result = read_status(setup, created.product_id, created.project_id, setup.human)

    # The business-figure registry: every registered figure of the project scene agrees.
    read = figures.agree("project", {
        "page.project_overview": view,
        "page.project_cockpit": row,
        "xiaopai.project_status": result,
    })
    assert read["project.open_issues"]["page.project_cockpit"] == 1
    assert read["project.open_risks"]["xiaopai.project_status"] >= 1

    assert result["project_id"] == str(created.project_id)
    assert result["project_revision"] == view["project"]["revision"]
    assert result["project"]["name"] == view["project"]["name"]
    assert result["stage"] == view["stage"]
    assert result["health"] == view["health"]
    delay = result["next_node"].pop("delay_days")
    assert result["next_node"] == view["next_node"]
    assert delay == row["next_node"]["delay_days"]
    page_cost = {k: v for k, v in view["concept_cost"].items() if k != "can_edit"}
    assert result["concept_cost"] == page_cost and page_cost["delta"] == "2.70"
    assert result["open_issues"]["total"] == len(view["risks"]["issues"]) == 1
    assert result["open_issues"]["total"] == row["metrics"]["open_issues"]
    assert result["open_issues"]["items"] == view["risks"]["issues"]
    assert result["open_risks"]["total"] == len(view["risks"]["risks"]) >= 1
    assert {r["id"] for r in result["open_risks"]["items"]} == {
        r["id"] for r in view["risks"]["risks"]
    }

    # A category member who is not the owner reads the same facts.
    peer = read_status(setup, created.product_id, created.project_id, setup.peer)
    assert peer["stage"] == result["stage"] and peer["open_issues"]["total"] == 1
