"""D814 ④: 小Pai's Build cost read is the cost page's own estimate view, on real PG rows."""

# ruff: noqa: F811 - pytest fixtures are imported by name
from decimal import Decimal
from uuid import UUID

from builds.test_build_demand import demand_work  # noqa: F401
from builds.test_builds import configuration, definition, project  # noqa: F401
from security_fixture import ensure_scanned, secured_runtime  # noqa: F401

from manufacturing.test_cost_execution import (  # noqa: F401
    capture_input,
    cost_work,
    estimated,
    listed,
)
from pdos_next.core.database import tenant_session
from pdos_next.domain.builds.models import Build
from pdos_next.domain.manufacturing.cost_execution import project_cost


def cost_view(setup, build_id, *, include_private=True):
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=setup.human,
        requester_id=setup.human,
        category_id=setup.category,
        read_snapshot=True,
    ) as session:
        build = session.get(Build, UUID(build_id))
        return build.visibility, project_cost.read(
            session, setup.ctx, setup.product, build.project_id, include_private=include_private
        )


def test_each_build_reads_its_newest_estimate_as_the_cost_page_shows_it(setup, cost_work):
    _capture, _inputs, receipt, _command = estimated(setup, cost_work, capture_input(cost_work))
    (page,) = [row for row in listed(setup)["estimates"] if row["id"] == receipt["subject_id"]]
    visibility, view = cost_view(setup, cost_work["build_id"])
    (build,) = [row for row in view["builds"] if row["build_id"] == cost_work["build_id"]]
    estimate = build["estimate"]
    assert build["estimate_count"] == 1 and estimate["id"] == page["id"]
    assert estimate["freshness"] == page["freshness"] == "current"
    assert estimate["freshness_reasons"] == page["freshness_reasons"]
    for key in project_cost.FIGURES:
        assert estimate[key] == page["result"][key], key
    # The engine's own caveats travel with the figures: an incomplete scope and its gaps.
    assert Decimal(estimate["known_build_subtotal"]) == Decimal("2.2")
    assert estimate["complete_in_selected_scope"] is False and estimate["build_candidate"] is None
    assert "unpriced_bom_item" in {issue["code"] for issue in estimate["issues"]}
    assert estimate["notice"] == page["result"]["notice"]
    assert view["with_current_estimate"] >= 1 and view["unavailable_count"] == 0
    # The fixture's Build is private: without private project material bound to the run,
    # neither it nor its estimate leaves.
    assert visibility == "private"
    _, unbound = cost_view(setup, cost_work["build_id"], include_private=False)
    assert cost_work["build_id"] not in {row["build_id"] for row in unbound["builds"]}
