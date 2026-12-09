"""Actual current Task/G0 actions drive a side-effect-free personal inbox."""

# ruff: noqa: F811 - imported fixtures intentionally register their dependency tree

from uuid import UUID

from g0_fixture import read_proposal, run_command
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import (
    original_security_work,  # noqa: F401
    work,  # noqa: F401
)
from sqlalchemy import event

from pdos_next.domain.projects.work.constants import (
    ACCEPT,
    ASSIGN,
    CREATE,
    REVIEW,
    START,
    SUBMIT,
)


def board(work, person):
    from pdos_next.core.service import Context
    from pdos_next.domain.my_work import boards

    before = flow.snapshots(work)
    ctx = Context(work.setup.tenant, person, person)
    value = boards.read(work.setup.engine, ctx)
    # D902: the badge's count-only read gives the same number in every state these tests reach.
    reminder = boards.reminder(work.setup.engine, ctx)
    assert reminder["counts"] == {"reminder": value["counts"]["reminder"]}
    assert reminder["principal_id"] == value["principal_id"]
    assert flow.snapshots(work) == before
    return value


def page(work, queue, *, actor=None, cursor=None, size=20, status=200):
    before, statements = flow.snapshots(work), []

    def capture(_connection, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(work.setup.engine, "before_cursor_execute", capture)
    try:
        params = {"queue": queue, "page_size": size}
        if cursor:
            params["cursor"] = cursor
        response = work.setup.client.get(
            "/v1/personal/attention",
            params=params,
            headers=flow.headers(work, actor),
        )
    finally:
        event.remove(work.setup.engine, "before_cursor_execute", capture)
    assert response.status_code == status, response.text
    assert flow.snapshots(work) == before
    assert not any(
        s.lstrip().upper().startswith(("INSERT ", "UPDATE ", "DELETE ")) for s in statements
    )
    if status != 200:
        return response.json()
    value = response.json()
    assert value["principal_id"] == str(actor or work.setup.human)
    assert value["queue"] == queue and value["total_records"] >= len(value["items"])
    assert all(item["responsible"]["id"] == value["principal_id"] for item in value["items"])
    return value


def test_actual_task_receipt_and_review_leave_the_queues_in_turn(work):
    def step(operation, *, actor=None, **fields):
        return flow.execute(work, operation, flow.payload(work, **fields), actor=actor)[1]

    created = step(
        CREATE,
        title="Synthetic attention work",
        goal="Deliver named traceable drawing",
        outcomes=[{"key": "drawing", "text": "Actual drawing", "required": True}],
        plan_task=None,
    )
    work.task_id = UUID(created["result"]["task_id"])
    assigned = step(
        ASSIGN,
        task=flow.task_ref(created),
        assignee_id=str(work.setup.peer),
        recipient_id=str(work.setup.human),
    )
    first = page(work, "receive", actor=work.setup.peer, size=1)
    assert first["total_records"] == 1 and first["items"][0]["source"]["id"] == str(work.task_id)
    assert page(work, "receive")["total_records"] == 0
    accepted = step(ACCEPT, task=flow.task_ref(assigned), actor=work.setup.peer)
    assert page(work, "receive", actor=work.setup.peer)["total_records"] == 0
    assert page(work, "verify")["total_records"] == 0
    started = step(
        START, task=flow.task_ref(accepted), actor=work.setup.peer, **flow.clock_fields()
    )
    # P236: a started task is one row of 要我干活 (D853: there is no promise kind any more).
    doing = board(work, work.setup.peer)
    assert doing["counts"]["do"] == 1 and "commitment" not in doing["kinds"]
    assert [row["kind"] for row in doing["boards"]["do"]] == ["task"]
    assert doing["boards"]["do"][0]["key"].startswith("task:")
    waiting = board(work, work.setup.human)
    assert "received" not in waiting["kinds"] and waiting["counts"]["wait"] == 0
    # A second submitted task keeps two things in the recipient's queue for the cursor checks.
    other = step(
        CREATE,
        title="Synthetic second attention work",
        goal="Deliver a second traceable drawing",
        outcomes=[{"key": "drawing", "text": "Second drawing", "required": True}],
        plan_task=None,
    )
    other = step(
        ASSIGN,
        task=flow.task_ref(other),
        assignee_id=str(work.setup.peer),
        recipient_id=str(work.setup.human),
    )
    other = step(ACCEPT, task=flow.task_ref(other), actor=work.setup.peer)
    other = step(START, task=flow.task_ref(other), actor=work.setup.peer, **flow.clock_fields())
    step(
        SUBMIT,
        task=flow.task_ref(other),
        actor=work.setup.peer,
        **flow.clock_fields(),
        results=[
            {
                "key": "drawing",
                "text": "Second drawing",
                "status": "present",
                "sources": [work.source],
            }
        ],
    )
    submitted = step(
        SUBMIT,
        task=flow.task_ref(started),
        actor=work.setup.peer,
        **flow.clock_fields(),
        results=[
            {
                "key": "drawing",
                "text": "Actual drawing",
                "status": "present",
                "sources": [work.source],
            }
        ],
    )
    # P236: each submitted task is one thing waiting on its recipient.
    both = page(work, "verify")
    assert [item["kind"] for item in both["items"]] == ["task", "task"]
    handed_in = board(work, work.setup.peer)
    assert handed_in["counts"]["do"] == 0 and handed_in["counts"]["wait"] == 2
    assert {row["kind"] for row in handed_in["boards"]["wait"]} == {"submitted"}
    assert handed_in["counts"]["late"] == 0
    reviewing = board(work, work.setup.human)
    assert reviewing["kinds"]["verify"] == 2
    assert reviewing["counts"]["do"] == 2 and reviewing["counts"]["wait"] == 0
    current = page(work, "verify", size=1)
    assert current["total_records"] == 2 and current["next_cursor"]
    rest = page(work, "verify", cursor=current["next_cursor"], size=1)
    assert rest["total_records"] == 2 and rest["next_cursor"] is None
    assert len({current["items"][0]["id"], rest["items"][0]["id"]}) == 2
    page(work, "receive", cursor=current["next_cursor"], status=422)
    step(
        REVIEW,
        task=flow.task_ref(submitted),
        decision="accepted",
        **flow.clock_fields(),
        checks=flow.checks("drawing"),
    )
    # Once one task is decided only the other remains to review.
    pending = page(work, "verify")
    assert [item["kind"] for item in pending["items"]] == ["task"]
    assert [item["kind"] for item in page(work, "verify")["items"]] == ["task"]
    page(work, "verify", cursor=current["next_cursor"], status=403)


def test_named_current_g0_review_joins_and_leaves_with_original_decision(work):
    setup = work.setup
    created, _ = run_command(
        setup,
        "proposal.create",
        {
            "title": "Synthetic attention G0",
            "entry_kind": "new_product",
            "brief": "Named decision inbox",
            "groups": {
                "items": [
                    {"kind": "section", "content": {"key": "worth_it", "text": "Actual review"}},
                    {"kind": "option", "content": {"name": "Develop", "kind": "new"}},
                    {"kind": "option", "content": {"name": "Keep current", "kind": "do_nothing"}},
                ]
            },
        },
    )
    identity = created["subject_id"]
    before = read_proposal(setup, identity)
    run_command(
        setup,
        "proposal.g0.submit",
        {
            "proposal_id": identity,
            "expected_revision": before["revision"],
            "reviewer_id": str(setup.peer),
            "missing_inputs_reason": "合成概念阶段评审，规格与依据在首轮设计评审补齐。",
        },
        revision=before["revision"],
    )
    pending = page(work, "decide", actor=setup.peer)
    assert pending["total_records"] == 1
    item = pending["items"][0]
    source = read_proposal(setup, identity, actor=setup.peer)
    assert item["source"]["id"] == identity
    assert item["source"]["version_id"] == source["submission"]["id"]
    assert item["project"] is item["product"] is None
    assert page(work, "decide")["total_records"] == 0
    run_command(
        setup,
        "proposal.g0.decide",
        {
            "proposal_id": identity,
            "submission_id": source["submission"]["id"],
            "expected_revision": source["revision"],
            "outcome": "returned",
            "rationale": "Named reviewer requires a more complete option basis",
            "dispositions": [],
        },
        actor=setup.peer,
        revision=source["revision"],
    )
    assert page(work, "decide", actor=setup.peer)["total_records"] == 0


def test_boards_route_adds_projects_only_when_asked(work):
    """D795 (P237): the welcome status card reads the boards and the person's projects at once."""
    plain = work.setup.client.get("/v1/personal/boards", headers=flow.headers(work))
    assert plain.status_code == 200, plain.text
    assert "projects" not in plain.json()
    asked = work.setup.client.get(
        "/v1/personal/boards", params={"projects": "true"}, headers=flow.headers(work)
    )
    assert asked.status_code == 200, asked.text
    value = asked.json()
    assert value["counts"] == plain.json()["counts"]
    assert [item["id"] for item in value["projects"]] == [str(work.project_id)]
    assert {"name", "stage", "health", "health_reason", "next_gate", "forecast_finish"} <= set(
        value["projects"][0]
    )
    assert value["unavailable_projects"] == 0
    # D902: the sidebar badge reads only its count, the same number as the boards.
    only = work.setup.client.get(
        "/v1/personal/boards", params={"only": "reminder"}, headers=flow.headers(work)
    )
    assert only.status_code == 200, only.text
    assert only.json()["counts"] == {"reminder": plain.json()["counts"]["reminder"]}
    assert "boards" not in only.json() and "run_decisions" not in only.json()
    for params in ({"only": "reminder", "projects": "true"}, {"only": "boards"}):
        refused = work.setup.client.get(
            "/v1/personal/boards", params=params, headers=flow.headers(work)
        )
        assert refused.status_code == 422, (params, refused.text)
