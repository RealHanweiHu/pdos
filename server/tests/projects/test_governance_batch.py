"""The portfolio reads each adopted project's live stage within a single category snapshot."""

from copy import copy

from g0_fixture import create_g0_project
from sqlalchemy import event

from projects.test_project_first_plan import accepted
from projects.test_project_governance import command, get


def test_directory_batches_adopted_project_governance(setup):
    current_stages = {}
    for name in ("First adopted project", "Second adopted project"):
        owner = copy(setup)
        project = create_g0_project(owner, name=name, visibility="category")
        accepted(
            owner,
            command(
                owner,
                (None, project.definition_id),
                project.project_id,
                "work.stage.adopt",
                0,
                template="standard@1",
            ),
        )
        current_stages[project.project_id] = get(owner, project.project_id)["current_stage"]["id"]

    reads = []

    def capture(_conn, _cursor, sql, *_args):
        if sql.startswith("SELECT project_governance_events.product_id,"):
            reads.append(sql)

    event.listen(setup.engine, "before_cursor_execute", capture)
    try:
        response = setup.client.get("/v1/personal/projects", headers=setup.headers)
        assert response.status_code == 200, response.text
        rows = response.json()["items"]
        assert {
            row["project"]["id"]: row["project"]["governance"]["current_stage"]["id"]
            for row in rows
        } == current_stages
        assert len(reads) == 1
    finally:
        event.remove(setup.engine, "before_cursor_execute", capture)
