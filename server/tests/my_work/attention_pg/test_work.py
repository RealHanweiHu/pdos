"""Actual current Task/Promise/G0 actions drive a side-effect-free personal inbox."""

# ruff: noqa: F811 - imported fixtures intentionally register their dependency tree

from uuid import UUID

from g0_fixture import read_proposal, run_command
from projects.fulfillment_pg import test_workflow as fulfillment
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import (
    original_security_work,  # noqa: F401
    work,  # noqa: F401
)
from sqlalchemy import event

from pdos_next.domain.projects.work.constants import (
    ACCEPT,
    ASSIGN,
    COMMIT,
    CREATE,
    REVIEW,
    START,
    SUBMIT,
)


def board(work, person):
    from pdos_next.core.service import Context
    from pdos_next.domain.my_work import boards

    before = fulfillment.snapshots(work)
    value = boards.read(work.setup.engine, Context(work.setup.tenant, person, person))
    assert fulfillment.snapshots(work) == before
    return value


def page(work, queue, *, actor=None, cursor=None, size=20, status=200):
    before, statements = fulfillment.snapshots(work), []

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
    assert fulfillment.snapshots(work) == before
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


def test_actual_task_receipt_and_promise_fulfillment_disappear_independently(work):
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
        task=fulfillment._task_ref(created),
        assignee_id=str(work.setup.peer),
        recipient_id=str(work.setup.human),
    )
    first = page(work, "receive", actor=work.setup.peer, size=1)
    assert first["total_records"] == 1 and first["items"][0]["source"]["id"] == str(work.task_id)
    assert page(work, "receive")["total_records"] == 0
    accepted = step(ACCEPT, task=fulfillment._task_ref(assigned), actor=work.setup.peer)
    assert page(work, "receive", actor=work.setup.peer)["total_records"] == 0
    promised = step(
        COMMIT,
        task=fulfillment._task_ref(accepted),
        actor=work.setup.peer,
        recipient_id=str(work.setup.human),
        outcome_keys=["drawing"],
        promised_at=None,
        original_timezone="Asia/Shanghai",
        calendar_id=None,
        replaces=None,
    )
    assert page(work, "verify")["total_records"] == 0
    started = step(
        START, task=fulfillment._task_ref(accepted), actor=work.setup.peer, **flow.clock_fields()
    )
    # P236: a task and my promise on it are one row of 要我干活, not two.
    doing = board(work, work.setup.peer)
    assert doing["counts"]["do"] == 1 and doing["kinds"]["commitment"] == 0
    assert [row["kind"] for row in doing["boards"]["do"]] == ["task"]
    assert doing["boards"]["do"][0]["key"].startswith("task:")
    waiting = board(work, work.setup.human)
    assert waiting["kinds"]["received"] == 1 and waiting["counts"]["wait"] == 1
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
        task=fulfillment._task_ref(other),
        assignee_id=str(work.setup.peer),
        recipient_id=str(work.setup.human),
    )
    other = step(ACCEPT, task=fulfillment._task_ref(other), actor=work.setup.peer)
    other = step(
        START, task=fulfillment._task_ref(other), actor=work.setup.peer, **flow.clock_fields()
    )
    step(
        SUBMIT,
        task=fulfillment._task_ref(other),
        actor=work.setup.peer,
        **flow.clock_fields(),
        results=[
            {"key": "drawing", "text": "Second drawing", "status": "present",
             "sources": [work.source]}
        ],
    )
    submitted = step(
        SUBMIT,
        task=fulfillment._task_ref(started),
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
    # P236: the submitted task is the one thing waiting on its recipient; the promise on the
    # same task is not a second item while the task itself is still to be reviewed.
    both = page(work, "verify")
    assert [item["kind"] for item in both["items"]] == ["task", "task"]
    handed_in = board(work, work.setup.peer)
    assert handed_in["counts"]["do"] == 0 and handed_in["counts"]["wait"] == 2
    assert {row["kind"] for row in handed_in["boards"]["wait"]} == {"submitted"}
    assert handed_in["counts"]["late"] == 0
    reviewing = board(work, work.setup.human)
    assert reviewing["kinds"]["verify"] == 2 and reviewing["kinds"]["received"] == 0
    assert reviewing["counts"]["do"] == 2 and reviewing["counts"]["wait"] == 0
    current = page(work, "verify", size=1)
    assert current["total_records"] == 2 and current["next_cursor"]
    rest = page(work, "verify", cursor=current["next_cursor"], size=1)
    assert rest["total_records"] == 2 and rest["next_cursor"] is None
    assert len({current["items"][0]["id"], rest["items"][0]["id"]}) == 2
    page(work, "receive", cursor=current["next_cursor"], status=422)
    completed = step(
        REVIEW,
        task=fulfillment._task_ref(submitted),
        decision="accepted",
        **flow.clock_fields(),
        checks=fulfillment._checks("drawing"),
    )
    # Once the task is decided, the promise on it is what remains to be reviewed.
    pending = page(work, "verify")
    assert pending["total_records"] == 2
    (review,) = [item for item in pending["items"] if item["kind"] == "promise_review"]
    assert review["source"]["version_id"] == promised["subject_id"]
    assert review["due_at"] is None
    # The promise is mine to review, so it is not also something I wait on.
    assert board(work, work.setup.human)["kinds"]["received"] == 0
    fulfillment._save(
        work,
        fulfillment._declaration(
            work,
            fulfillment._ref(promised),
            fulfillment._task_ref(completed),
            fulfillment._ref(submitted),
            checks=fulfillment._checks("drawing"),
        ),
    )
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
