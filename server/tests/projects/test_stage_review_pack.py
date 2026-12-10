# ruff: noqa: F811 -- pytest imports fixtures by name
"""P252 item 4 (D823): the current stage's review pack is assembled before the owner asks.

The 阶段与门禁 read carries the prepared review (gate state, ready and open checks, the bound
release package and the stage's baseline date) while no review waits; the owner's 要我决定
gets an item once the stage's milestone task is completed or its baseline date is two working
days away. Submitting is still one confirmation, and the item leaves with the submission.
"""

from projects.test_project_first_plan import (  # noqa: F401
    accepted,
    cmd,
    definition,
    post,
    project,
    proposal_command,
)
from projects.test_project_governance import get
from projects.test_stage_conditions import _change, _plan


def _due(setup):
    response = setup.client.get("/v1/personal/attention?queue=decide", headers=setup.headers)
    assert response.status_code == 200, response.text
    return [item for item in response.json()["items"] if item["kind"] == "stage_review_due"]


def test_review_pack_is_ready_before_the_owner_asks_and_leaves_with_the_submission(
    setup, definition, project
):
    plan = _plan(setup, definition, project)
    accepted(
        setup,
        _change(setup, definition, project, 2, "work.stage.adopt", 0, template="small-change@1"),
    )
    current = get(setup, project)
    pack = current["review_pack"]
    assert pack["stage_id"] == current["current_stage"]["id"]
    assert pack["gate_state"] == current["gate"]["state"]
    assert pack["total"] == len(current["gate"]["checks"])
    assert {gap["key"] for gap in pack["gaps"]} == {
        check["key"]
        for check in current["gate"]["checks"]
        if check["state"] in {"BLOCKED", "UNKNOWN"}
    }
    # No milestone and no baseline date yet: nothing tells the owner it is time.
    assert pack["trigger"] in {None, "ready"} and pack["review_date"] is None
    assert not _due(setup)

    # Bind the stage's milestone and approve the baseline: the stage now has a date, and the
    # plan's short synthetic tasks finish within two working days.
    milestone = current["plan_tasks"][-1]["key"]
    accepted(
        setup,
        _change(
            setup,
            definition,
            project,
            2,
            "work.stage.milestone.bind",
            1,
            stage_id=current["current_stage"]["id"],
            task_key=milestone,
        ),
    )
    accepted(setup, _change(setup, definition, project, 2, "work.baseline.approve", 2, plan=plan))
    current = get(setup, project)
    pack = current["review_pack"]
    assert pack["review_date"] is not None
    assert pack["trigger"] in {"ready", "date"}
    [item] = _due(setup)
    assert item["details"]["view"] == "gates"
    assert item["details"]["stage_id"] == current["current_stage"]["id"]
    assert item["details"]["model_calls"] is False
    assert item["title"].endswith("评审包已备好")
    assert item["project"]["id"] == project

    # Someone else sees neither the pack nor the item.
    other = setup.client.get(
        "/v1/personal/attention?queue=decide",
        headers={"Authorization": f"Bearer {setup.tokens[setup.peer]}"},
    )
    assert other.status_code == 200, other.text
    assert not [i for i in other.json()["items"] if i["kind"] == "stage_review_due"]

    # One confirmation submits it; the pack and the item leave with the submission.
    accepted(
        setup,
        _change(
            setup,
            definition,
            project,
            2,
            "work.stage.review.submit",
            3,
            stage_id=current["current_stage"]["id"],
        ),
    )
    after = get(setup, project)
    assert "review_pack" not in after and after["review"]
    assert not _due(setup)
