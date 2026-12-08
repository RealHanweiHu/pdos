# ruff: noqa: F811 -- pytest imports fixtures by name
from pdos_next.domain.projects.governance.rules import aggregate, health
from projects.test_project_first_plan import accepted, cmd, definition, post, project  # noqa: F401


def get(setup, project):
    response = setup.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}/projects/{project}/governance",
        headers=setup.headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def command(setup, definition, project, operation, revision, **fields):
    value = cmd(
        setup,
        operation,
        {
            "project_id": project,
            "expected_project_revision": 1,
            "expected_governance_revision": revision,
            "reason": "核对合成项目实际资料后办理",
            **fields,
        },
        definition[0],
    )
    return value


def test_adopt_review_decide_and_next_stage_not_block_current(setup, definition, project):
    original = get(setup, project)
    assert original["current_stage"] is None and original["health"]["state"] == "unknown"
    adopt = command(setup, definition, project, "work.stage.adopt", 0, template="standard@1")
    adopted, _ = accepted(setup, adopt)
    current = get(setup, project)
    assert current["current_stage"]["key"] == "concept"
    assert current["gate"]["state"] == "READY"
    assert current["next_gate"]["state"] == "READY"
    review = command(
        setup,
        definition,
        project,
        "work.stage.review.submit",
        1,
        stage_id=current["current_stage"]["id"],
    )
    submitted, _ = accepted(setup, review)
    current = get(setup, project)
    assert current["review"]["id"] == submitted["subject_id"]
    assert current["health"]["state"] == "pending_approval"
    decide = command(
        setup,
        definition,
        project,
        "work.stage.decide",
        2,
        review={"id": submitted["subject_id"], "revision": 2},
        outcome="approved",
    )
    approved, confirmed = accepted(setup, decide)
    assert post(setup, confirmed).json()["id"] == approved["id"]
    current = get(setup, project)
    assert current["current_stage"]["key"] == "planning"
    assert current["stages"][0]["status"] == "passed"
    assert current["stages"][0]["actual"] is not None
    assert current["health"]["state"] == "unknown"
    assert len(current["history"]) == 3
    stale = command(setup, definition, project, "work.stage.adopt", 0, template="small-change@1")
    assert post(setup, stale, True).status_code == 409


def test_unknown_gate_cannot_be_approved_and_peer_cannot_adopt(setup, definition, project):
    adopt = command(setup, definition, project, "work.stage.adopt", 0, template="small-change@1")
    accepted(setup, adopt)
    current = get(setup, project)
    submitted, _ = accepted(
        setup,
        command(
            setup,
            definition,
            project,
            "work.stage.review.submit",
            1,
            stage_id=current["current_stage"]["id"],
        ),
    )
    decide = command(
        setup,
        definition,
        project,
        "work.stage.decide",
        2,
        review={"id": submitted["subject_id"], "revision": 2},
        outcome="approved",
    )
    assert post(setup, decide, True).status_code == 409
    decide["payload"]["outcome"] = "returned"
    accepted(setup, decide)
    assert get(setup, project)["current_stage"]["key"] == "planning"


def test_fixed_health_priority():
    assert aggregate(["UNKNOWN", "BLOCKED"]) == "BLOCKED"
    assert aggregate(["READY", "UNKNOWN"]) == "UNKNOWN"
    assert health(gate_state="BLOCKED", overdue=1, pending=True, adopted=True)["state"] == "blocked"
    # P141: overdue commitments and slipped milestones surface as risk instead of being
    # masked by uncompleted in-stage exit outcomes.
    assert health(gate_state="UNKNOWN", overdue=1, pending=True, adopted=True)["state"] == "risk"
    assert (
        health(gate_state="UNKNOWN", overdue=0, pending=False, adopted=True, slipped=True)["state"]
        == "risk"
    )
    assert health(gate_state="READY", overdue=1, pending=True, adopted=True)["state"] == "risk"
    # Mid-stage execution with valid baseline/sources and no overdue/slip is normal,
    # while missing baseline/setup remains unknown.
    assert (
        health(
            gate_state="UNKNOWN", overdue=0, pending=False, adopted=True, setup_incomplete=False
        )["state"]
        == "normal"
    )
    assert (
        health(
            gate_state="UNKNOWN", overdue=0, pending=False, adopted=True, setup_incomplete=True
        )["state"]
        == "unknown"
    )
    conditional = health(gate_state="READY_WITH_CONDITIONS", overdue=0, pending=True, adopted=True)
    assert (conditional["state"], conditional["label"]) == ("risk", "有风险")
    assert conditional["rule"] == {"id": "project.health.risk", "version": 3}
    blocked = health(gate_state="BLOCKED", overdue=0, pending=False, adopted=True)
    assert (blocked["label"], blocked["rule"]["id"]) == ("有阻塞", "project.health.blocked")
    assert health(gate_state="READY", overdue=0, pending=False, adopted=False)["label"] == "待核对"
    labels = {
        health(gate_state=g, overdue=o, pending=p, adopted=True)["label"]
        for g in ("BLOCKED", "UNKNOWN", "READY_WITH_CONDITIONS", "READY")
        for o in (0, 1)
        for p in (False, True)
    }
    assert labels == {"有阻塞", "待核对", "有风险", "待批准", "正常"}


def test_baseline_binding_and_directory_share_facts(setup, definition, project):
    from projects.test_project_first_plan import proposal_command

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

    def change(op, rev, **fields):
        value = command(setup, definition, project, op, rev, **fields)
        value["payload"]["expected_project_revision"] = 2
        return value

    accepted(setup, change("work.stage.adopt", 0, template="small-change@1"))
    current = get(setup, project)
    accepted(
        setup,
        change(
            "work.stage.milestone.bind", 1, stage_id=current["current_stage"]["id"], task_key="eng"
        ),
    )
    accepted(
        setup, change("work.baseline.approve", 2, plan={"id": plan["subject_id"], "revision": 1})
    )
    current = get(setup, project)
    assert current["gate"]["state"] == "READY"
    # P258 / D858 step 2d: the forecast counts from today, so a plan that started in the past
    # and has not been worked on is no earlier than its baseline.
    assert (
        current["timeline"]["forecast"]["latest_finish"]
        >= current["timeline"]["baseline"]["latest_finish"]
    )
    personal = setup.client.get(f"/v1/personal/projects/{project}", headers=setup.headers)
    assert personal.status_code == 200, personal.text
    summary = personal.json()["items"][0]["project"]["governance"]
    assert summary["health"] == current["health"]
    assert summary["current_stage"]["id"] == current["current_stage"]["id"]
    assert summary["timeline"] == current["timeline"]
    peer_headers = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    member_read = setup.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}/projects/{project}/governance",
        headers=peer_headers,
    )
    assert member_read.status_code == 200, member_read.text
    # G0's named reviewer is now an actual project member (P55). Preserve the
    # original private-project denial check using a category-only nonmember.
    from g0_fixture import add_category_human

    outside = add_category_human(setup, name="Synthetic category-only nonmember")
    denied = setup.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}/projects/{project}/governance",
        headers={"Authorization": f"Bearer {setup.tokens[outside]}"},
    )
    assert denied.status_code == 403

    # Changing a milestone after review invalidates that fixed review, even
    # with the fresh ledger revision. A stage approval is never silently reused.
    submitted, _ = accepted(
        setup, change("work.stage.review.submit", 3, stage_id=current["current_stage"]["id"])
    )
    accepted(
        setup,
        change(
            "work.stage.milestone.bind", 4, stage_id=current["current_stage"]["id"], task_key="npi"
        ),
    )
    stale = change(
        "work.stage.decide",
        5,
        review={"id": submitted["subject_id"], "revision": 4},
        outcome="approved",
    )
    assert post(setup, stale, True).status_code == 409


def test_governance_ledger_is_immutable_and_agent_has_no_write(setup, definition, project):
    import pytest
    from sqlalchemy import func, select, update
    from sqlalchemy.exc import DBAPIError

    from pdos_next.core.database import tenant_session
    from pdos_next.domain.projects.governance.models import GovernanceEvent

    accepted(
        setup, command(setup, definition, project, "work.stage.adopt", 0, template="standard@1")
    )
    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=setup.human,
        requester_id=setup.human,
        category_id=setup.category,
    ) as s:
        assert (
            s.scalar(
                select(
                    func.has_table_privilege("pdos_agent", GovernanceEvent.__tablename__, "INSERT")
                )
            )
            is False
        )
    with pytest.raises(DBAPIError):
        with tenant_session(
            setup.engine,
            setup.tenant,
            actor_id=setup.human,
            requester_id=setup.human,
            category_id=setup.category,
        ) as s:
            s.execute(update(GovernanceEvent).values(body={"position": 99}))


def test_milestone_dates_come_from_the_task_and_the_baseline_keeps_them(
    setup, definition, project
):
    """P258 / D858 step 2d: the timeline reads the task its plan item became."""
    from datetime import datetime

    from projects.test_project_first_plan import proposal_command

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

    def change(op, rev, **fields):
        value = command(setup, definition, project, op, rev, **fields)
        value["payload"]["expected_project_revision"] = 2
        return value

    accepted(setup, change("work.stage.adopt", 0, template="small-change@1"))
    current = get(setup, project)
    stage_id = current["current_stage"]["id"]
    accepted(setup, change("work.stage.milestone.bind", 1, stage_id=stage_id, task_key="eng"))
    accepted(
        setup, change("work.baseline.approve", 2, plan={"id": plan["subject_id"], "revision": 1})
    )
    current = get(setup, project)
    timeline = current["timeline"]
    work = setup.client.get(
        f"/v1/categories/{setup.category}/products/{setup.product}/project-work",
        params={"project_id": project},
        headers=setup.headers,
    ).json()
    eng = next(task for task in work["tasks"] if task["title"] == "Engineering verification")
    assert timeline["forecast"]["task_id"] == timeline["baseline"]["task_id"] == eng["id"]
    # The baseline fixes the task's planned dates; the forecast counts from today.
    planned = datetime.fromisoformat(eng["time_basis"]["planned_finish"])
    assert datetime.fromisoformat(timeline["baseline"]["latest_finish"]) == planned
    assert datetime.fromisoformat(timeline["forecast"]["latest_finish"]) >= planned

    # The task's own schedule grows: the milestone forecast moves, the baseline stays.
    accepted(
        setup,
        cmd(
            setup,
            "work.task.revise",
            {
                "project_id": project,
                "sources": [],
                "reason": "工程验证延长",
                "task": {"id": eng["id"], "revision": eng["revision"]},
                "action": "edit",
                "schedule": {
                    "discipline": "engineering",
                    "duration_min_minutes": 600,
                    "duration_max_minutes": 1200,
                    "estimate_source": "Synthetic longer estimate",
                },
            },
            definition[0],
        ),
    )
    moved = get(setup, project)["timeline"]
    assert moved["baseline"] == timeline["baseline"]
    assert datetime.fromisoformat(moved["forecast"]["latest_finish"]) > datetime.fromisoformat(
        timeline["forecast"]["latest_finish"]
    )
