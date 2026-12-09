# ruff: noqa: F811 -- pytest imports fixtures by name
"""P251 decisions 4–6 (D820): pass with conditions, decide on the current basis,
and approve the baseline within the planning stage's decision."""

from projects.test_project_first_plan import (  # noqa: F401
    accepted,
    cmd,
    definition,
    post,
    project,
    proposal_command,
)
from projects.test_project_governance import command, get


def _plan(setup, definition, project):
    proposed = proposal_command(setup, definition, project)
    for task in proposed["payload"]["schedule"]["tasks"]:
        task.update(
            duration_min_minutes=60,
            duration_max_minutes=120,
            estimate_source="Synthetic bounded estimate",
        )
    candidate = post(setup, proposed)
    assert candidate.status_code == 200, candidate.text
    plan, _ = accepted(
        setup,
        cmd(
            setup,
            "work.plan.apply",
            {
                "project_id": project,
                "proposal_id": candidate.json()["subject_id"],
                "expected_project_revision": 1,
            },
            definition[0],
        ),
    )
    return {"id": plan["subject_id"], "revision": 1}


def _change(setup, definition, project, revision, operation, governance, **fields):
    value = command(setup, definition, project, operation, governance, **fields)
    value["payload"]["expected_project_revision"] = revision
    return value


def _submitted(setup, definition, project, revision=1):
    accepted(
        setup,
        _change(
            setup, definition, project, revision, "work.stage.adopt", 0, template="small-change@1"
        ),
    )
    current = get(setup, project)
    submitted, _ = accepted(
        setup,
        _change(
            setup,
            definition,
            project,
            revision,
            "work.stage.review.submit",
            1,
            stage_id=current["current_stage"]["id"],
        ),
    )
    return submitted["subject_id"]


def test_open_checks_pass_as_named_conditions_and_are_rechecked_next_stage(
    setup, definition, project
):
    review = _submitted(setup, definition, project)
    current = get(setup, project)
    assert current["gate"]["state"] == "UNKNOWN"
    decision = current["decision"]
    assert decision["open_checks"] == 1 and decision["next_stage_name"] == "设计"
    assert decision["baseline_plan"] is None  # no plan yet, nothing to approve with it
    [suggested] = decision["conditions"]
    assert suggested["check_key"] == "baseline"
    assert suggested["owner_id"] == str(setup.human)
    assert decision["people"][0]["id"] == str(setup.human)

    def decide(**fields):
        return command(
            setup,
            definition,
            project,
            "work.stage.decide",
            2,
            review={"id": review, "revision": 2},
            outcome="approved",
            **fields,
        )

    # Every open check must be carried; the gate is a prompt, not a lock.
    assert post(setup, decide(), True).status_code == 409
    wrong = decide(
        conditions=[
            {"check_key": "g0", "owner_id": str(setup.human), "due_date": suggested["due_date"]}
        ]
    )
    assert post(setup, wrong, True).status_code == 409
    returned = command(
        setup,
        definition,
        project,
        "work.stage.decide",
        2,
        review={"id": review, "revision": 2},
        outcome="returned",
        conditions=[
            {
                "check_key": "baseline",
                "owner_id": str(setup.human),
                "due_date": suggested["due_date"],
            }
        ],
    )
    assert post(setup, returned, True).status_code == 422

    condition = {
        "check_key": "baseline",
        "owner_id": str(setup.peer),
        "due_date": suggested["due_date"],
    }
    receipt, _ = accepted(setup, decide(conditions=[condition]))
    after = get(setup, project)
    assert after["current_stage"]["key"] == "design"
    carried = [c for c in after["gate"]["checks"] if c["key"].startswith("condition:")]
    assert [(c["label"], c["state"]) for c in carried] == [("当前计划的具名批准基线", "UNKNOWN")]
    assert carried[0]["ref"]["owner_id"] == str(setup.peer)
    assert after["gate"]["state"] == "UNKNOWN"
    [decided] = [h for h in after["history"] if h["operation"] == "work.stage.decide"]
    assert decided["conditions"][0]["check_key"] == "baseline"
    assert decided["outcome"] == "approved"

    # The peer is told; the decider is not told about their own decision.
    peer = setup.client.get(
        "/v1/personal/notifications",
        headers={"Authorization": f"Bearer {setup.tokens[setup.peer]}"},
    )
    assert peer.status_code == 200, peer.text
    reasons = [item["reason"] for item in peer.json()["items"]]
    assert "stage.condition.assigned" in reasons
    assert receipt["subject_id"]

    # Meeting the original check in the next stage satisfies the carried condition.
    plan = _plan(setup, definition, project)
    accepted(setup, _change(setup, definition, project, 2, "work.baseline.approve", 3, plan=plan))
    carried = [
        c for c in get(setup, project)["gate"]["checks"] if c["key"].startswith("condition:")
    ]
    assert [c["state"] for c in carried] == ["READY"]


def test_planning_decision_approves_the_baseline_and_basis_can_be_refixed(
    setup, definition, project
):
    plan = _plan(setup, definition, project)
    review = _submitted(setup, definition, project, revision=2)
    decision = get(setup, project)["decision"]
    assert decision["baseline_plan"] == plan
    # The baseline approved with the decision is not a condition to carry.
    assert decision["conditions"] == [] and decision["open_checks"] == 0

    # A mid-stage baseline approval changes the basis without withdrawing the review.
    accepted(setup, _change(setup, definition, project, 2, "work.baseline.approve", 2, plan=plan))
    current = get(setup, project)
    assert current["gate"]["review_current"] is False
    changes = current["decision"]["basis_changes"]
    assert {
        "key": "baseline",
        "label": "当前计划的具名批准基线",
        "before": "UNKNOWN",
        "after": "READY",
    } in changes
    assert current["decision"]["baseline_plan"] is None

    def decide(**fields):
        return _change(
            setup,
            definition,
            project,
            2,
            "work.stage.decide",
            3,
            review={"id": review, "revision": 2},
            outcome="approved",
            **fields,
        )

    assert post(setup, decide(), True).status_code == 409
    accepted(setup, decide(basis_digest=current["decision"]["basis_digest"]))
    after = get(setup, project)
    assert after["current_stage"]["key"] == "design"
    [decided] = [h for h in after["history"] if h["operation"] == "work.stage.decide"]
    assert decided["basis_refixed"] is True


def test_planning_decision_with_plan_fixes_the_baseline_once(setup, definition, project):
    plan = _plan(setup, definition, project)
    review = _submitted(setup, definition, project, revision=2)
    accepted(
        setup,
        _change(
            setup,
            definition,
            project,
            2,
            "work.stage.decide",
            2,
            review={"id": review, "revision": 2},
            outcome="approved",
            plan=plan,
        ),
    )
    after = get(setup, project)
    assert after["current_stage"]["key"] == "design"
    assert after["baseline"]["plan"] == plan and after["baseline"]["stage_decision"] is True
    [decided] = [h for h in after["history"] if h["operation"] == "work.stage.decide"]
    assert decided["baseline_plan"] == plan
    # A later stage decision cannot approve a baseline; replanning keeps its own approval.
    review = after["current_stage"]["id"]
    submitted, _ = accepted(
        setup,
        _change(setup, definition, project, 2, "work.stage.review.submit", 3, stage_id=review),
    )
    late = _change(
        setup,
        definition,
        project,
        2,
        "work.stage.decide",
        4,
        review={"id": submitted["subject_id"], "revision": 4},
        outcome="approved",
        plan=plan,
    )
    assert post(setup, late, True).status_code in {409, 422}
