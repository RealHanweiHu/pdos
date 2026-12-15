"""Single-project overview and manager cockpit over real G0 projects (D37 ⑦, D76, D41).

Read-only projections: every fact comes from public commands; nothing is inserted
directly. Covers reader-scoped filtering (outsider, removed member, other tenant),
named owners on 需要办理, same-source health between list and cockpit, comparison by
exit conditions instead of tasks, and the honest "阶段节点未建" placeholder.
"""

# ruff: noqa: F811 -- pytest imports fixtures by name
import json
from uuid import UUID, uuid4

from g0_fixture import add_category_human, create_g0_project
from team_fixture import remove_member

from projects.test_project_first_plan import accepted, definition, project  # noqa: F401
from projects.test_project_governance import command
from projects.work_pg.test_workflow import (  # noqa: F401
    ASSIGN,
    CREATE,
    execute,
    original_security_work,
    payload,
    task,
    work,
)

COCKPIT = "/v1/personal/project-cockpit"


def auth(setup, person):
    return {"Authorization": f"Bearer {setup.tokens[person]}"}


def overview_path(setup, product, project_id):
    return f"/v1/categories/{setup.category}/products/{product}/projects/{project_id}/overview"


def read_overview(setup, product, project_id, person, *, expect=200):
    response = setup.client.get(
        overview_path(setup, product, project_id), headers=auth(setup, person)
    )
    assert response.status_code == expect, response.text
    return response.json()


def read_cockpit(setup, person):
    response = setup.client.get(COCKPIT, headers=auth(setup, person))
    assert response.status_code == 200, response.text
    return response.json()


def row_for(cockpit, project_id):
    return next((row for row in cockpit["items"] if row["project"]["id"] == str(project_id)), None)


def test_overview_names_owners_of_open_work_and_admits_missing_stage_nodes(work):
    setup = work.setup
    created = execute(
        work,
        CREATE,
        payload(
            work,
            title="Synthetic drawing delivery",
            goal="Deliver a reviewable drawing",
            outcomes=[{"key": "drawing", "text": "Fixed drawing outcome", "required": True}],
            plan_task=None,
        ),
    )[1]
    work.task_id = UUID(created["result"]["task_id"])
    execute(
        work,
        ASSIGN,
        payload(
            work,
            task=task(work, "proposed"),
            assignee_id=str(setup.peer),
            recipient_id=str(setup.human),
        ),
    )

    view = read_overview(setup, setup.product, work.project_id, setup.human)
    assert view["version"] == "project-overview/v1"
    assert view["project"]["owner"]["id"] == str(setup.human)
    # No stage template: health is the rule's 待核对, never 正常, and it names its rule.
    assert view["stage"]["available"] is False and view["stage"]["reason"] == "尚未采用阶段模板"
    assert (view["health"]["label"], view["health"]["rule"]["id"]) == (
        "待核对",
        "project.health.unknown",
    )
    assert view["health"]["basis"]["stage_adopted"] is False
    # Exit outcomes depend on stage nodes that do not exist yet: said, not invented.
    outcomes = view["next_node"]["exit_outcomes"]
    assert outcomes == {
        "available": False,
        "label": "阶段节点未建",
        "reason": outcomes["reason"],
    }
    assert "固定框架阶段" in outcomes["reason"]
    # 需要办理: the assigned task waits for its named assignee.
    items = view["actions"]["items"]
    receive = [item for item in items if item["type"] == "task_assigned"]
    assert len(receive) == 1
    assert receive[0]["kind_label"] == "待接收"
    assert receive[0]["responsible"] == {"id": str(setup.peer), "name": "Synthetic peer"}
    assert receive[0]["source"]["id"] == str(work.task_id)
    assert receive[0]["target"]["view"] == "tasks"
    # Team load counts the open task for its assignee; hours are never summed.
    members = {m["principal_id"]: m for m in view["team"]["members"]}
    assert members[str(setup.human)]["is_owner"] is True
    assert "工时未知" in view["team"]["load_note"]
    # Read-only duty summary; the update cycle is connected but not configured (D444).
    assert view["agent_duty"]["counts_as_todo"] is False
    assert view["agent_duty"]["revocable"] is False
    assert view["status_update"]["cycle"] == {
        "available": True, "configured": False, "cadence": None,
    }
    # Rule exceptions are connected (D401): an accepted-but-unpromised task has none.
    assert view["agent_exceptions"]["available"] is True
    assert view["agent_exceptions"]["count"] == 0 and view["agent_exceptions"]["items"] == []
    assert {rule["id"] for rule in view["rules"]} >= {
        "cockpit.actions",
        "cockpit.slip",
        "cockpit.due_soon",
        "project.health.unknown",
    }

    # The assignee reads the same item under their own scope; another tenant reads nothing.
    peer_view = read_overview(setup, setup.product, work.project_id, setup.peer)
    assert [i["source"]["id"] for i in peer_view["actions"]["items"]] == [
        i["source"]["id"] for i in items
    ]
    response = setup.client.get(
        overview_path(setup, setup.product, work.project_id), headers=auth(setup, setup.other_human)
    )
    assert response.status_code in {403, 404}


def test_private_project_overview_and_cockpit_follow_the_readers_audience(setup):
    project = create_g0_project(setup, visibility="private", name="Synthetic private cockpit")
    outsider = add_category_human(setup, name="合成品类成员")

    owner_cockpit = read_cockpit(setup, setup.human)
    assert row_for(owner_cockpit, project.project_id) is not None
    # A category member outside the private project sees neither view.
    read_overview(setup, project.product_id, project.project_id, outsider, expect=403)
    assert row_for(read_cockpit(setup, outsider), project.project_id) is None

    # The G0 reviewer is a member; once removed, both views drop the project at once.
    assert row_for(read_cockpit(setup, setup.peer), project.project_id) is not None
    remove_member(setup, project.project_id, setup.peer)
    read_overview(setup, project.product_id, project.project_id, setup.peer, expect=403)
    assert row_for(read_cockpit(setup, setup.peer), project.project_id) is None


def test_cockpit_compares_exit_conditions_from_the_list_source(setup, definition, project):
    adopted, _ = accepted(
        setup, command(setup, definition, project, "work.stage.adopt", 0, template="standard@1")
    )
    governance = setup.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}/projects/{project}/governance",
        headers=setup.headers,
    ).json()
    accepted(
        setup,
        command(
            setup,
            definition,
            project,
            "work.stage.review.submit",
            1,
            stage_id=governance["current_stage"]["id"],
        ),
    )
    listed = setup.client.get(f"/v1/personal/projects/{project}", headers=setup.headers).json()
    list_governance = listed["items"][0]["project"]["governance"]

    cockpit = read_cockpit(setup, setup.human)
    row = row_for(cockpit, project)
    # Same source as the project list: identical health, stage and exit conditions.
    assert row["health"] == list_governance["health"]
    assert row["health"]["label"] == "待批准"
    assert row["health"]["rule"] == {"id": "project.health.pending_approval", "version": 1}
    assert row["stage"]["current"] == list_governance["current_stage"]["name"]
    assert [(c["key"], c["state"]) for c in row["exit_conditions"]] == [
        (c["key"], c["state"]) for c in list_governance["exit_conditions"]
    ]
    assert row["exit_conditions"] and all(c["state_label"] for c in row["exit_conditions"])
    assert row["exit_outcomes"] == {"available": False, "label": "阶段节点未建",
                                    "reason": "当前项目尚未采用带出口成果的固定框架阶段。"}
    # Compared by exit outcome, never by tasks or ratios (D76, P61-3).
    text = json.dumps(row, ensure_ascii=False)
    assert "task" not in json.dumps(list(row)) and "%" not in text
    # Only the project owner decides a stage: it is "my decision" for the owner alone.
    assert row["review_pending"] is True and row["my_decision"] is True
    assert cockpit["summary"]["my_stage_decisions"] == 1
    pending = next(h for h in cockpit["summary"]["health"] if h["state"] == "pending_approval")
    assert pending["count"] >= 1
    # All three summary counts are connected (D402, D444, D401); none is a placeholder.
    for metric in ("resource_conflicts", "status_updates_missing", "agent_exceptions"):
        assert cockpit["summary"][metric]["available"] is True
        assert isinstance(cockpit["summary"][metric]["count"], int)
    assert row["agent_exceptions"] == 0
    peer = read_cockpit(setup, setup.peer)
    assert row_for(peer, project)["my_decision"] is False
    assert peer["summary"]["my_stage_decisions"] == 0

    # The overview lists the pending stage decision under its named owner.
    view = read_overview(setup, setup.product, project, setup.human)
    decide = [i for i in view["actions"]["items"] if i["type"] == "stage_review"]
    assert len(decide) == 1
    assert decide[0]["kind_label"] == "待决定" and decide[0]["responsible"]["id"] == str(
        setup.human
    )
    assert view["health"]["basis"]["review_pending"] is True
    assert view["stage"]["available"] is True
    assert [s["status"] for s in view["stage"]["stages"]][0] == "current"

    # Moving the project into a set shows on the cockpit row (filter by set).
    saved = setup.client.post(
        "/v1/project-sets",
        headers=setup.headers,
        json={
            "name": "合成驾驶舱项目集",
            "description": "",
            "expected_revision": 0,
            "request_key": str(uuid4()),
        },
    )
    assert saved.status_code == 200, saved.text
    moved = setup.client.post(
        "/v1/project-sets/move",
        headers=setup.headers,
        json={
            "set_id": saved.json()["id"],
            "projects": [{"project_id": str(project), "expected_revision": 0}],
            "request_key": str(uuid4()),
        },
    )
    assert moved.status_code == 200, moved.text
    assert row_for(read_cockpit(setup, setup.human), project)["project"]["set"] == {
        "id": saved.json()["id"],
        "name": "合成驾驶舱项目集",
    }


def test_npi_exit_outcomes_use_the_same_current_gate_in_overview_and_cockpit(setup):
    from tests.projects.npi.test_automatic_pg import planning

    project, root, _ = planning(setup)
    from tests.projects.test_project_first_plan import cmd

    accepted(setup, cmd(setup, "work.stage.adopt", {
        "project_id": project.project_id, "expected_project_revision": 2,
        "expected_governance_revision": 0, "template": "framework",
        "reason": "Synthetic named framework adoption",
    }))
    governance = setup.client.get(root + "/governance", headers=setup.headers).json()
    view = read_overview(setup, setup.product, project.project_id, setup.human)
    output = view["next_node"]["exit_outcomes"]
    assert output["available"] is True
    assert output["framework"] == governance["template"]["framework"]
    checks = {item["key"]: item for item in governance["gate"]["checks"]}
    assert output["items"]
    for item in output["items"]:
        assert item["state"] == checks[item["key"]]["state"]
        assert item["ref"] == checks[item["key"]]["ref"]
        assert item["role"] and item["state_label"]
    assert output["review_metrics"] == governance["gate"].get("review_metrics", [])
    cockpit = row_for(read_cockpit(setup, setup.human), project.project_id)
    assert cockpit["exit_outcomes"] == output
    # D981: 小Pai's status read reports the same review metrics as the page and the cockpit.
    from pdos_next.domain import figures
    from projects.cockpit_pg.test_project_status_pg import read_status

    status = read_status(setup, setup.product, project.project_id, setup.human,
                         include_private=True)
    read = figures.agree("project", {
        "page.project_overview": view, "page.project_cockpit": cockpit,
        "xiaopai.project_status": status,
    })
    assert read["project.review_metrics"]["xiaopai.project_status"] == output["review_metrics"]
    assert cockpit["health"] == governance["health"]
    assert any(item["type"] == "specification_freeze" for item in view["actions"]["items"])


def test_concept_stage_issue_and_cost_follow_the_reader_and_survive_retries(setup):
    created = create_g0_project(
        setup,
        extra_items=[
            {
                "kind": "commercial_target",
                "content": {
                    "cost": {"amount": "39.50", "currency": "CNY"},
                    "target_price": {"amount": "99", "currency": "CNY"},
                    "tooling": {"amount": "35000", "currency": "CNY"},
                    "volume": {"amount": "10000"},
                },
            },
            {"kind": "section", "content": {"key": "launch_window", "text": "2027-06-01"}},
        ],
    )
    root = overview_path(setup, created.product_id, created.project_id).removesuffix("/overview")
    headers = auth(setup, setup.human)
    before = read_overview(setup, created.product_id, created.project_id, setup.human)
    initial = before["concept_cost"]
    assert initial["target"] == {"amount": "39.50", "currency": "CNY"}
    assert initial["estimate"] is None and initial["delta"] is None
    assert initial["goals"]["tooling"]["amount"] == "35000"
    assert initial["goals"]["launch_window"] == "2027-06-01"

    def post(body, status, person=None):
        response = setup.client.post(
            root + "/tracking", json=body, headers=auth(setup, person or setup.human)
        )
        assert response.status_code == status, response.text
        return response.json()

    issue = {
        "kind": "issue",
        "source": "tool_trial",
        "description": "T1 泵筒合模线需复核",
        "request_key": str(uuid4()),
    }
    saved = post(issue, 201)
    assert post(issue, 201)["id"] == saved["id"]
    post(issue | {"description": "其他问题"}, 409)
    assert [
        r["description"]
        for r in setup.client.get(root + "/tracking", headers=headers).json()["items"]
    ] == [issue["description"]]
    cost = {
        "kind": "cost",
        "expected_revision": 0,
        "currency": "CNY",
        "estimate": "42.20",
        "basis": "预估电芯、机芯与装配",
        "request_key": str(uuid4()),
    }
    post(cost, 403, setup.peer)
    post(cost, 201)
    post(cost, 201)
    post(cost | {"request_key": str(uuid4()), "estimate": "41.00"}, 409)
    view = read_overview(setup, created.product_id, created.project_id, setup.human)
    row = row_for(read_cockpit(setup, setup.human), created.project_id)
    assert row["metrics"]["open_issues"] == len(view["risks"]["issues"]) == 1
    assert row["metrics"]["cost_delta"] == view["concept_cost"]["delta"] == "2.70"
    close = {
        "kind": "close",
        "issue_id": saved["id"],
        "resolution": "样件已复核",
        "request_key": str(uuid4()),
    }
    post(close, 201)
    post(close, 201)
    assert (
        row_for(read_cockpit(setup, setup.human), created.project_id)["metrics"]["open_issues"] == 0
    )
    # P225: the list is where a closed issue is read, so it names who reported and who closed.
    (listed,) = setup.client.get(root + "/tracking", headers=headers).json()["items"]
    assert listed["resolution"] == "样件已复核" and listed["closed_at"] >= listed["created_at"]
    assert listed["reporter"]["id"] == listed["closed_by"]["id"] == str(setup.human)
    assert listed["reporter"]["name"] and listed["closed_by"]["name"]
    outsider = add_category_human(setup, name="未加入私有项目的成员")
    assert setup.client.get(root + "/tracking", headers=auth(setup, outsider)).status_code == 403
