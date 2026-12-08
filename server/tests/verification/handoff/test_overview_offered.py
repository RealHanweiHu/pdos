"""D408: an offered sample handoff appears in the project's 需要办理, owned by the role."""

# ruff: noqa: F811 -- imported fixtures are intentional
from uuid import UUID

from verification.handoff.fixtures import (
    current,
    handoff_work,  # noqa: F401
    known_configuration,  # noqa: F401
    operational_work,  # noqa: F401
    ready_work,  # noqa: F401
    selected,  # noqa: F401
)
from verification.handoff.test_transactions import methods, offered


def overview(work):
    setup = work.setup
    project = UUID(work.config["project"])
    response = setup.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}/projects/{project}/overview",
        headers=setup.headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["actions"]["items"]


def waiting(items):
    return [item for item in items if item["type"] == "verification_handoff_offered"]


def test_offered_handoff_waits_on_quality_in_the_project_overview(handoff_work):
    work = handoff_work
    assert waiting(overview(work)) == []  # still a draft: nothing to receive yet
    methods(work)
    offered(work)
    [item] = waiting(overview(work))
    assert item["kind"] == "receive" and item["title"].startswith("交样待品质接收：")
    assert item["responsible"] == {"id": None, "name": "品质（有交样接收授权的人）"}
    assert item["target"] == {"view": "builds", "panel": "handoff"}
    row = current(work)
    assert item["source"] == {
        "type": "verification_request",
        "id": work.request_id,
        "revision": row["revision"],
    }
