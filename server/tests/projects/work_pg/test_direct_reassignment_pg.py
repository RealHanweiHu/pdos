"""P253 step 4 on real PostgreSQL: the project owner reassigns a started task directly.

No change request round trip: the owner's assignment on an in-progress task takes effect at
once, clears the previous execution start, keeps the due date, and the person it left is told.
Anyone else still cannot reassign, and the database refuses a direct reassignment that is not
the owner's own.
"""

from datetime import timedelta

from sqlalchemy import event
from sqlalchemy.engine import Engine

from pdos_next.core.models import now
from pdos_next.core.safety import verify_test_target
from pdos_next.domain.projects.work import rules
from pdos_next.domain.projects.work.constants import ASSIGN, START
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_due_dates_pg import _assign, _create, _row, _same
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401


def _notes(work, person):
    response = work.setup.client.get(
        "/v1/personal/notifications", headers=flow.headers(work, person)
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    return [item for item in items if item["subject_id"] == str(work.task_id)]


def _started(work, due):
    peer = work.setup.peer
    assigned = _assign(work, _create(work, due), peer)
    flow.execute(work, START, flow.payload(work, task=assigned, **flow.clock_fields()), actor=peer)
    return flow.task(work, "in_progress")


def test_owner_reassigns_a_started_task_at_once_and_the_previous_executor_is_told(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    due = (now() + timedelta(days=6)).replace(microsecond=0)
    started = _started(work, due)
    flow.execute(work, ASSIGN, flow.payload(
        work, task=started, assignee_id=str(setup.human), recipient_id=str(setup.human),
        reason="工程师调去支援另一个项目",
    ))
    row = _row(work)
    assert row["state"] == "assigned" and row["assignee_id"] == str(setup.human)
    assert row["actual_start"] is None and _same(row["due_at"], due.isoformat())
    told = [item for item in _notes(work, setup.peer) if item["reason"] == "task.reassigned"]
    assert len(told) == 1 and told[0]["category"] == "follow"
    assert not [item for item in _notes(work, setup.human) if item["reason"] == "task.reassigned"]


def test_only_the_owner_reassigns_and_the_database_holds_that_line(work, monkeypatch):
    verify_test_target(work.setup.admin)
    setup = work.setup
    started = _started(work, (now() + timedelta(days=4)).replace(microsecond=0))
    flow.refused(work, ASSIGN, flow.payload(
        work, task=started, assignee_id=str(setup.human), recipient_id=str(setup.human),
        reason="不是负责人",
    ), actor=setup.peer)
    # The owner's direct path is decided by the server: a reassignment proven by neither an
    # approved change request nor the owner's own act is refused by the database too.
    original = rules.transition

    def unconsented(operation, payload, **kwargs):
        if operation == ASSIGN:
            kwargs["consented"] = True
        return original(operation, payload, **kwargs)

    monkeypatch.setattr(rules, "transition", unconsented)
    from pdos_next.domain.projects.work import service

    def lenient(test, message, code="INVALID_STATE", status=409):
        if message != "责任分派由本项目负责人确认。":
            original_require(test, message, code, status)

    monkeypatch.setattr(service.rules, "require", lenient)
    raised = []

    def capture(context):
        raised.append(str(context.original_exception))

    command, _ = flow.inputs(work, ASSIGN, flow.payload(
        work, task=started, assignee_id=str(setup.peer), recipient_id=str(setup.human),
        reason="绕过负责人检查",
    ), actor=setup.peer)
    command = flow.preview(work, command, actor=setup.peer)
    event.listen(Engine, "handle_error", capture)
    try:
        response = flow.send(work, command, actor=setup.peer)
    finally:
        event.remove(Engine, "handle_error", capture)
    assert response.status_code == 422, response.text
    assert any("Invalid task transition" in message for message in raised), raised
    assert flow.task(work, "in_progress")


original_require = rules.require
