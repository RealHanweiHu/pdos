"""D806: 小Pai's tooling progress read is the page's own composition on real PG rows."""

# ruff: noqa: F811 - pytest fixtures are imported by name

from uuid import UUID

from builds.test_build_execution import actual, lot, planned  # noqa: F401
from builds.test_builds import configuration, definition, project  # noqa: F401
from verification.preparation.fixtures import front_work  # noqa: F401
from verification.test_verification_execution import verification_work  # noqa: F401

from manufacturing.test_tool_trials_pg import manufacturing_work, trial, trials_view  # noqa: F401
from pdos_next.core.database import tenant_session
from pdos_next.domain import figures
from pdos_next.domain.projects import tooling_progress
from tests.d47_support import confirmed
from tests.manufacturing.test_tooling_progress_pg import progress


def agent_view(work, *, include_private):
    setup = work.setup
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=setup.human,
        requester_id=setup.human,
        category_id=setup.category,
        read_snapshot=True,
    ) as session:
        return tooling_progress.read(
            session, setup.ctx, setup.product, UUID(work.preparation["project_id"]),
            include_private=include_private,
        )


def test_a_bound_run_reads_the_page_and_an_unbound_read_leaves_private_rows_out(
    manufacturing_work,
):
    """The fixture's project, build, tooling and trials are private: a run reaches them only
    with private project material bound, and then reads exactly what the page shows."""
    work, setup = manufacturing_work, manufacturing_work.setup
    confirmed(setup, trial(work))
    tooling = trials_view(work)["tooling"][0]
    confirmed(
        setup,
        trial(
            work,
            tooling={"id": tooling["id"], "revision": 1, "changes": {"version": "A1"}},
            round_label="T1",
        ),
    )
    page = progress(work)
    (mold,) = page["molds"]
    assert mold["rework_count"] == 1 and [item["round"] for item in mold["rounds"]] == ["T0", "T1"]
    bound = agent_view(work, include_private=True)
    assert {**bound, "as_of": None} == {**page, "as_of": None}
    read = figures.agree("tooling", {"page.tooling": page, "xiaopai.tooling": bound})
    assert read["tooling.rounds"]["xiaopai.tooling"] == 2
    unbound = agent_view(work, include_private=False)
    assert unbound["molds"] == [] and unbound["summary"]["rework_count"] is None
    assert unbound["summary"]["t0"]["at"] is None and unbound["summary"]["t1"]["at"] is None
    assert unbound["project"] == page["project"]
