"""P290 item 4 on real PostgreSQL: a later run's card closes the earlier card for one thing."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings import generic_candidates, superseding
from pdos_next.agent.session.models import AgentRun
from pdos_next.core.contracts import PAYLOADS
from pdos_next.core.safety import verify_test_target
from pdos_next.domain.my_work import run_decisions
from pdos_next.domain.projects.work.constants import ASSIGN, CREATE
from tests.agent.kernel.test_generic_candidates_batch2_pg import _created, _feed, _prepare, _run


def _assign(work, task, reason):
    f = _run(work, ASSIGN)
    setup = work.setup
    return f, _prepare(work, f, ASSIGN, flow.payload(
        work, task=task, assignee_id=str(setup.human), recipient_id=str(setup.peer),
        reason=reason,
    ))


def _decisions(work):
    response = work.setup.client.get(
        "/v1/personal/run-decisions", headers=flow.headers(work)
    )
    assert response.status_code == 200, response.text
    return {
        candidate["event_id"]
        for run in response.json()["runs"]
        for candidate in run["candidates"]
    }


def test_the_later_card_stays_and_the_earlier_one_is_refused_until_the_later_run_is_cancelled(
    work,
):
    verify_test_target(work.setup.admin)
    task = _created(work)
    first, old = _assign(work, task, "第一次准备")
    assert _decisions(work) == {old["event_id"]}
    confirmed = flow.preview(work, old["command"])  # previewed before the later card exists
    second, new = _assign(work, task, "第二次准备")

    [closed] = _feed(work, first)
    assert closed["state"] == "superseded" and closed["command"] is None
    assert closed["superseded_by_run"] == str(second.scope.run_id)
    [current] = _feed(work, second)
    assert current["state"] == "pending"
    assert _decisions(work) == {new["event_id"]}

    for response in (
        flow.send(work, confirmed),
        flow.send(work, old["command"], preview=True),
    ):
        assert response.status_code == 409, response.text
        assert response.json()["message"] == superseding.MESSAGE
    assert flow.task(work, "proposed")

    # Nothing was stored about the earlier card: cancelling the later run gives it back.
    with Session(work.setup.admin) as session, session.begin():
        session.get(AgentRun, second.scope.run_id).state = "cancelled"
    assert _decisions(work) == {old["event_id"]}
    assert flow.send(work, flow.preview(work, old["command"])).status_code == 200
    assert flow.task(work, "assigned")


def test_a_confirmed_later_card_also_closes_the_earlier_one(work):
    verify_test_target(work.setup.admin)
    task = _created(work)
    first, _ = _assign(work, task, "第一次准备")
    _, new = _assign(work, task, "第二次准备")
    assert flow.send(work, flow.preview(work, new["command"])).status_code == 200
    [closed] = _feed(work, first)
    assert closed["state"] == "superseded"
    assert _decisions(work) == set()


def test_replaced_cards_never_hide_the_older_runs_behind_them(work, monkeypatch):
    verify_test_target(work.setup.admin)
    other = _created(work)
    receipt = flow.execute(work, CREATE, flow.payload(
        work, title="噪音报告", goal="交付噪音数据",
        outcomes=[{"key": "report", "text": "噪音报告", "required": True}], plan_task=None,
    ))[1]
    work.task_id = UUID(receipt["result"]["task_id"])
    task = flow.task(work, "proposed")
    _, oldest = _assign(work, other, "另一项任务")
    _assign(work, task, "第一次准备")
    _assign(work, task, "第二次准备")
    _, last = _assign(work, task, "第三次准备")
    monkeypatch.setattr(run_decisions, "RUN_LIMIT", 1)

    def walk():
        seen, before = [], None
        for _ in range(6):
            response = work.setup.client.get(
                "/v1/personal/run-decisions",
                headers=flow.headers(work),
                params={"before": before} if before else {},
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["truncated"] is (body["next_before"] is not None)
            seen += [c["event_id"] for run in body["runs"] for c in run["candidates"]]
            before = body["next_before"]
            if before is None:
                return seen
        raise AssertionError("paging did not end")

    assert walk() == [last["event_id"], oldest["event_id"]]
    # A page may hold nothing to decide and still say where the older runs go on.
    monkeypatch.setattr(run_decisions, "WINDOW_READS", 1)
    assert walk() == [last["event_id"], oldest["event_id"]]


def test_only_operations_that_name_one_object_are_listed():
    for operation, path in superseding.OBJECTS.items():
        schema = PAYLOADS[operation].model_json_schema()
        assert path[0] in schema["properties"], operation
        assert operation in generic_candidates.OPERATIONS | {"work.status_update.create"}
    task = str(uuid4())
    body = {
        "type": "domain_candidate",
        "kind": "generic",
        "command": {"operation": ASSIGN, "payload": {"task": {"id": task, "revision": 1}}},
    }
    assert superseding.subject(body) == (ASSIGN, task, "")
    # A cancel and an edit of one task are two decisions; neither closes the other.
    revise = [
        superseding.subject({**body, "command": {
            "operation": "work.task.revise",
            "payload": {"task": {"id": task}, "action": action},
        }})
        for action in ("edit", "cancel")
    ]
    assert len(set(revise)) == 2 and all(key[1] == task for key in revise)
    # Intake cards keep their own cited facts; an unlisted operation names no object here.
    assert superseding.subject({**body, "kind": "progress_intake"}) is None
    assert superseding.subject({**body, "command": {"operation": "scope_note.save"}}) is None


@pytest.mark.parametrize(("trigger", "depth", "expected"), [
    ("automation_service", 0, False),
    ("automation_service", 1, True),
    ("automation_service", None, True),
    ("conversation", None, False),
    ("automation_manual", None, False),
])
def test_a_run_another_automatic_run_caused_only_prepares(trigger, depth, expected):
    from pdos_next.domain.automations.runtime import cascaded

    session = SimpleNamespace(scalar=lambda query: depth)
    run = SimpleNamespace(id=UUID(int=1), trigger=trigger)
    assert cascaded(session, run) is expected
