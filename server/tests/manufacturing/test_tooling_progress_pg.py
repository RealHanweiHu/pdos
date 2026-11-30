"""D806 B3 / P232: the tooling progress view reads the tool trials actually recorded."""

# ruff: noqa: F811 - pytest fixtures are imported by name

from uuid import uuid4

from builds.test_build_execution import actual, lot, planned  # noqa: F401
from builds.test_builds import configuration, definition, project  # noqa: F401
from verification.preparation.fixtures import front_work  # noqa: F401
from verification.test_verification_execution import verification_work  # noqa: F401

from manufacturing.test_tool_trials_pg import manufacturing_work, trial, trials_view  # noqa: F401
from tests.d47_support import confirmed


def progress(work, project_id=None, *, expected=200):
    setup = work.setup
    project_id = project_id or work.preparation["project_id"]
    response = setup.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}"
        f"/projects/{project_id}/tooling-progress",
        headers=setup.headers,
    )
    assert response.status_code == expected, response.text
    return response.json()


def test_recorded_rounds_show_on_the_mold_and_count_reworks(manufacturing_work):
    work, setup = manufacturing_work, manufacturing_work.setup
    empty = progress(work)
    assert empty["molds"] == [] and empty["summary"]["rework_count"] is None
    assert empty["summary"]["t0"]["at"] is None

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
    view = progress(work)
    assert view["version"] == "tooling-progress/v1"
    (mold,) = view["molds"]
    assert (mold["part"], mold["version"], mold["supplier_ref"], mold["cavities"]) == (
        "SYN-HOUSING", "A1", "SUP-TOOL-001", 2,
    )
    assert mold["rework_count"] == 1 and mold["version_changes"] == 1
    assert [item["round"] for item in mold["rounds"]] == ["T0", "T1"]
    # Each round keeps the tooling version it actually used.
    assert [item["tooling_version"] for item in mold["rounds"]] == ["A0", "A1"]
    first = mold["rounds"][0]
    assert first["issues"] == ["Synthetic flash at the gate"]
    assert first["corrective_actions"] == ["Synthetic tool rework before the next round"]
    assert first["recorded_by"]["id"] == str(setup.human) and first["build"]["name"]
    # No named disposition yet, so the round is not called accepted.
    assert first["result"] == "unknown"
    summary = view["summary"]
    assert summary["t0"] == {
        "at": first["recorded_at"], "basis": "trial", "planned": None, "state": None,
    }
    assert summary["t1"]["at"] == mold["rounds"][1]["recorded_at"]
    assert summary["rework_count"] == 1 and summary["trial_rounds"] == 2
    assert summary["expected_arrival"] is None


def test_a_project_outside_the_readable_scope_is_refused(manufacturing_work):
    refused = progress(manufacturing_work, uuid4(), expected=403)
    assert refused["code"] == "FORBIDDEN_SCOPE"
