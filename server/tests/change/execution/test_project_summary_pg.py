"""D814 ③: 小Pai's change-record read lists what the change page lists, on real PG rows."""

# ruff: noqa: F811 - imported fixtures register the shared dependency tree
from uuid import UUID

from quality.execution.fixtures import (  # noqa: F401
    accepted_work,
    create_issue,
    draft_capa,
    known_configuration,
    launch_work,
    operational_work,
    publish_policy,
    quality_work,
    ready_work,
    results_work,
)

from change.execution.test_transactions import change_work, created  # noqa: F401
from pdos_next.core.database import tenant_session
from pdos_next.domain.change.execution import project_summary


def summary(work, member, **options):
    setup = work.setup
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=member.ctx.actor_id,
        requester_id=member.ctx.requester_id,
        category_id=setup.category,
        read_snapshot=True,
    ) as session:
        return project_summary.read(
            session, member.ctx, setup.product, UUID(work.config["project"]), **options
        )


def page(work, member):
    setup = work.setup
    response = member.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}/change-execution",
        headers=member.headers,
        params={"project_id": work.config["project"]},
    )
    assert response.status_code == 200, response.text
    return [item for item in response.json()["changes"] if item["current"]]


def test_the_owner_reads_the_page_changes_and_private_ones_stay_out_unbound(change_work):
    work = change_work
    _receipt, value, change_id = created(work)  # A private change owned by the quality member.
    shown = page(work, work.quality)
    view = summary(work, work.quality)
    assert [item["change_id"] for item in view["items"]] == [item["change_id"] for item in shown]
    (item,) = view["items"]
    assert item["change_id"] == str(change_id) and item["revision"] == 1
    assert item["title"] == value["payload"]["title"] and item["status"] == "draft"
    assert item["visibility"] == "private" and item["order"] is None
    assert {"kind": item["roots"][0]["kind"], "id": item["roots"][0]["id"]} == {
        "kind": value["payload"]["roots"][0]["kind"],
        "id": value["payload"]["roots"][0]["id"],
    }
    assert view["counts"]["draft"] == 1 and view["open_count"] == 1 and view["total"] == 1
    assert summary(work, work.quality, status="open")["total"] == 1
    closed = summary(work, work.quality, status="closed")
    assert closed["total"] == 0 and closed["items"] == []
    # Without private project material bound to the run, the private change does not leave.
    unbound = summary(work, work.quality, include_private=False)
    assert unbound["items"] == [] and unbound["total"] == 0 and unbound["open_count"] == 0
    # Another member reads neither on the page nor here: a private change is its owner's.
    assert page(work, work.engineer) == []
    assert summary(work, work.engineer)["items"] == []
