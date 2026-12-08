"""D338: the members page reads every team of a category in one request."""

# ruff: noqa: F811 -- imported marked database fixtures
from g0_fixture import add_category_human, create_g0_project

from projects.team_pg.test_project_team import headers, read
from projects.work_pg.test_workflow import original_security_work, work  # noqa: F401


def teams(setup, person):
    response = setup.client.get(
        f"/v1/categories/{setup.category}/project-teams", headers=headers(setup, person)
    )
    assert response.status_code == 200, response.text
    return response.json()


def people(value, project):
    [team] = [t for t in value["teams"] if t["project"]["id"] == str(project.project_id)]
    return {member["principal_id"] for member in team["members"]}


def test_one_read_returns_the_teams_each_person_can_open(setup):
    private = create_g0_project(setup, visibility="private")
    newcomer = add_category_human(setup, name="合成测试工程师")

    mine = teams(setup, setup.human)
    by_project = {team["project"]["id"]: team for team in mine["teams"]}
    # The same reading as the project's own team page, nothing added or dropped.
    assert by_project[str(private.project_id)] == read(setup, private)
    assert mine["truncated"] is False

    # A category member outside the private project's audience never sees its team.
    theirs = teams(setup, newcomer)
    assert str(private.project_id) not in {team["project"]["id"] for team in theirs["teams"]}
    # The reviewer is in the audience and sees the same people on the team.
    assert people(teams(setup, setup.peer), private) == people(mine, private)

    # Another tenant's person reads nothing here.
    outsider = setup.client.get(
        f"/v1/categories/{setup.category}/project-teams",
        headers=headers(setup, setup.other_human),
    )
    assert outsider.status_code in {403, 404}
