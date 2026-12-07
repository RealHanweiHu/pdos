"""P250 / D816 on real PostgreSQL: the assignee takes back their own latest accept or start.

`work.task.revise` with action `step_back` is the one-step reverse of `work.task.accept` and
`work.task.start`, sent exactly as the chat's “撤回这一项” sends it (candidate-undo.tsx): no
sources, the product revision from the project-work view, straight to the command route with
the P241 one-step confirmation. The task returns exactly to the step before; anything else
(a later step, another person, chaining step-backs) is refused, and the database guard
(migration s0_0970) refuses it even if the service check is skipped.
"""

from uuid import uuid4

from sqlalchemy import event
from sqlalchemy.engine import Engine

from pdos_next.core.safety import verify_test_target
from pdos_next.domain.projects.work import service
from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, START
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401
from tests.agent.kernel.test_generic_candidates_batch2_pg import _created


def _assigned(work):
    setup = work.setup
    proposed = _created(work)
    flow.execute(work, ASSIGN, flow.payload(
        work, task=proposed, assignee_id=str(setup.human), recipient_id=str(setup.peer),
        reason="分派给本人",
    ))
    return flow.task(work, "assigned")


def _row(work):
    [row] = [row for row in flow.workspace(work)["tasks"] if row["id"] == str(work.task_id)]
    return row


def _step_back(work, task, *, actor=None):
    """What the chat's undo button sends."""
    view = flow.workspace(work, actor=actor)
    command = {
        "command_id": str(uuid4()), "idempotency_key": str(uuid4()),
        "category_id": str(work.setup.category), "product_id": str(work.setup.product),
        "operation": "work.task.revise", "expected_revision": view["product_revision"],
        "source_read_set": [],
        "payload": {
            "project_id": str(work.project_id),
            "task": {"id": task["id"], "revision": task["revision"]},
            "action": "step_back", "reason": "保存后本人就地撤回",
        },
    }
    return flow.send(work, command, actor=actor)


def test_accept_then_start_step_back_one_at_a_time(work):
    verify_test_target(work.setup.admin)
    _assigned(work)
    assigned = flow.task(work, "assigned")
    flow.execute(work, ACCEPT, flow.payload(work, task=assigned, reason="我来接"))
    accepted = flow.task(work, "accepted")
    flow.execute(work, START, flow.payload(work, task=accepted, **flow.clock_fields()))
    started = flow.task(work, "in_progress")
    assert _row(work)["actual_start"]

    response = _step_back(work, started)
    assert response.status_code == 200, response.text
    assert response.json()["operation"] == "work.task.revise"
    back = flow.task(work, "accepted")
    assert _row(work)["actual_start"] is None and back["revision"] == started["revision"] + 1

    # The newest step is now the step-back itself: it cannot be chained further back.
    again = _step_back(work, back)
    assert again.status_code == 409, again.text
    assert flow.task(work, "accepted")


def test_accept_steps_back_to_assigned_and_direct_start_to_assigned(work):
    verify_test_target(work.setup.admin)
    assigned = _assigned(work)
    flow.execute(work, ACCEPT, flow.payload(work, task=assigned, reason="我来接"))
    response = _step_back(work, flow.task(work, "accepted"))
    assert response.status_code == 200, response.text
    reassigned = flow.task(work, "assigned")
    # P245 direct start from assigned steps back to assigned with no actual start.
    flow.execute(work, START, flow.payload(work, task=reassigned, **flow.clock_fields()))
    response = _step_back(work, flow.task(work, "in_progress"))
    assert response.status_code == 200, response.text
    assert flow.task(work, "assigned") and _row(work)["actual_start"] is None


def test_someone_else_cannot_step_back_the_assignees_acceptance(work):
    verify_test_target(work.setup.admin)
    assigned = _assigned(work)
    flow.execute(work, ACCEPT, flow.payload(work, task=assigned, reason="我来接"))
    response = _step_back(work, flow.task(work, "accepted"), actor=work.setup.peer)
    assert response.status_code in {403, 409}, response.text
    assert flow.task(work, "accepted")


def test_database_refuses_the_step_back_even_when_the_service_check_is_skipped(work, monkeypatch):
    """A step-back of a step-back passes a lenient service check but not the database."""
    verify_test_target(work.setup.admin)
    assigned = _assigned(work)
    flow.execute(work, ACCEPT, flow.payload(work, task=assigned, reason="我来接"))
    response = _step_back(work, flow.task(work, "accepted"))
    assert response.status_code == 200, response.text
    back = flow.task(work, "assigned")

    def as_if_an_acceptance(s, ctx, task_row):
        before = s.get(service.WorkTaskVersion, task_row.previous_id)
        return (ACCEPT, task_row.actor_id, before.body) if before else None

    monkeypatch.setattr(service, "_last_step", as_if_an_acceptance)
    raised = []

    def capture(context):
        raised.append(str(context.original_exception))

    event.listen(Engine, "handle_error", capture)
    try:
        response = _step_back(work, back)
    finally:
        event.remove(Engine, "handle_error", capture)
    assert response.status_code == 422, response.text
    assert any("Step back restores the actor" in message for message in raised), raised
    assert flow.task(work, "assigned")
