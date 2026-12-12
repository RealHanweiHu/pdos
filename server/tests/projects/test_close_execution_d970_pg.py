"""Project closure must release physical work through its own named commands."""

from types import SimpleNamespace

from builds.test_build_lifecycle_pg import end
from builds.test_builds import build_command, configuration, definition, project  # noqa: F401
from d47_support import headers_for
from sqlalchemy import event
from verification.launch import fixtures as launch
from verification.launch.fixtures import (  # noqa: F401 - PostgreSQL fixture chain
    accepted_work,
    known_configuration,
    launch_work,
    operational_work,
    ready_work,
)
from verification.test_run_lifecycle_pg import void

from pdos_next.domain.projects import lifecycle as owner
from projects.test_lifecycle_d962_pg import lifecycle, path
from projects.test_project_first_plan import accepted, post


def review(setup, project_id):
    result = setup.client.get(
        path(setup) + f"/projects/{project_id}/close-review", headers=setup.headers
    )
    assert result.status_code == 200, result.text
    return result.json()


def close(setup, project_id):
    current = review(setup, project_id)
    return lifecycle(
        setup,
        "project.close",
        project_id=project_id,
        expected_project_revision=current["revision"],
        dispositions=[
            {key: item[key] for key in ("kind", "id", "revision")} | {"action": "sustaining"}
            for item in current["items"]
        ],
    )


def refused(response, *markers):
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["reason"] == "INVALID_STATE"
    for marker in markers:
        assert marker in response.json()["message"]


def assert_database_refuses(setup, command, monkeypatch):
    # The signed receipt, project update and deferred trigger still run on PostgreSQL.
    # Suppress only the Python precondition so the DB must independently reject the close.
    constraints = []

    def record(error):
        constraints.append(error.original_exception.diag.constraint_name)

    with monkeypatch.context() as m:
        m.setattr(
            owner,
            "validate",
            lambda s, ctx, cmd, product, payload: owner.scoped_project(
                s, ctx, product.id, payload.project_id, lock=True
            ),
        )
        prepared = post(setup, command, True)
        assert prepared.status_code == 200, prepared.text
        event.listen(setup.engine, "handle_error", record)
        try:
            rejected = post(setup, prepared.json()["command"])
        finally:
            event.remove(setup.engine, "handle_error", record)
    assert rejected.status_code == 422, rejected.text
    assert "project_close_open_execution" in constraints
    assert review(setup, command["payload"]["project_id"])["closure"] is None


def test_open_build_blocks_preview_and_prepared_close_until_ended(setup, configuration):  # noqa: F811
    pid = configuration["project"]
    command = close(setup, pid)
    prepared = post(setup, command, True)
    assert prepared.status_code == 200, prepared.text
    names = ["EVT first article", "EVT second article"]
    builds = [
        accepted(setup, build_command(setup, configuration, name=name))[0]["subject_id"]
        for name in names
    ]
    refused(post(setup, command, True), *names, "结束试制")
    refused(post(setup, prepared.json()["command"]), *names, "结束试制")
    rows = review(setup, pid)["blockers"]
    assert {(b["kind"], b["id"], b["title"]) for b in rows} == {
        ("build", bid, name) for bid, name in zip(builds, names, strict=True)
    }
    for bid in builds:
        accepted(setup, end(SimpleNamespace(setup=setup, build_id=bid), "cancelled"))
    assert review(setup, pid)["blockers"] == []
    assert accepted(setup, close(setup, pid))[0]["result"]["status"] == "closed"


def test_db_refuses_open_build_with_python_check_bypassed(setup, configuration, monkeypatch):  # noqa: F811
    accepted(setup, build_command(setup, configuration))
    assert_database_refuses(setup, close(setup, configuration["project"]), monkeypatch)


def test_handover_succeeds_and_new_owner_sees_only_a_restricted_blocker(setup, configuration):  # noqa: F811
    pid = configuration["project"]
    build, _ = accepted(setup, build_command(setup, configuration, name="Private trial title"))
    accepted(
        setup,
        lifecycle(
            setup,
            "project.owner.transfer",
            project_id=pid,
            expected_project_revision=1,
            new_owner_id=str(setup.peer),
        ),
    )
    successor = SimpleNamespace(**{**vars(setup), "headers": headers_for(setup, setup.peer)})
    current = review(successor, pid)
    assert current["blockers"] == [{"kind": "restricted"}]
    response = post(successor, close(successor, pid), True)
    refused(response, "相关负责人")
    assert build["subject_id"] not in response.text and "Private trial title" not in response.text


def test_current_run_blocks_until_void_even_after_build_completed(launch_work, monkeypatch):  # noqa: F811
    w = launch_work
    pid = w.config["project"]
    launch.planned(w)
    command = close(w.setup, pid)
    run_id = str(w.binding.run_id)
    planned_response = post(w.setup, command, True)
    planned_review = review(w.setup, pid)
    launch.advance_clock(w, monkeypatch)
    accepted(w.quality, launch.command(w, "test.run.start"))
    accepted(w.setup, end(w, "completed"))
    refused(post(w.setup, command, True), run_id, "作废测试")
    refused(planned_response, "结束试制", run_id, "作废测试")
    assert {b["kind"] for b in planned_review["blockers"]} == {"build", "test_run"}
    (run,) = review(w.setup, pid)["blockers"]
    assert (run["id"], run["build_id"], run["request_id"], run["status"]) == (
        run_id,
        w.build_id,
        str(w.binding.request_id),
        "running",
    )
    assert_database_refuses(w.setup, close(w.setup, pid), monkeypatch)
    accepted(w.quality, void(w, 2))
    assert review(w.setup, pid)["blockers"] == []
    assert accepted(w.setup, close(w.setup, pid))[0]["result"]["status"] == "closed"
