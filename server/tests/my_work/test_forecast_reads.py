"""The directory and manager cockpit fetch the current task versions once per project group."""

from copy import copy

from g0_fixture import create_g0_project
from projects.test_project_first_plan import accepted, application, post, proposal_command
from sqlalchemy import event


def test_portfolio_and_cockpit_batch_current_forecast_inputs(setup):
    project_ids = set()
    for name in ("First forecast", "Second forecast"):
        owner = copy(setup)
        project = create_g0_project(owner, name=name, visibility="category")
        definition = (None, project.definition_id)
        proposal = post(owner, proposal_command(owner, definition, project.project_id))
        assert proposal.status_code == 200, proposal.text
        accepted(
            owner, application(owner, definition, project.project_id, proposal.json()["subject_id"])
        )
        project_ids.add(project.project_id)

    current_versions = []

    def capture(_conn, _cursor, statement, *_args):
        if statement.startswith("WITH project_work_current AS MATERIALIZED"):
            current_versions.append(statement)

    event.listen(setup.engine, "before_cursor_execute", capture)
    try:
        for route, expected in (("projects", 1), ("project-cockpit", 2)):
            current_versions.clear()
            result = setup.client.get("/v1/personal/" + route, headers=setup.headers)
            assert result.status_code == 200, result.text
            assert {row["project"]["id"] for row in result.json()["items"]} == project_ids
            # The cockpit also reads task dates for the category's role-capacity projection.
            assert len(current_versions) == expected, (route, len(current_versions))
    finally:
        event.remove(setup.engine, "before_cursor_execute", capture)
