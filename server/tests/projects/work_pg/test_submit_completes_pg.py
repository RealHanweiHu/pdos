"""P253 step 2 on real PostgreSQL: submitting is finishing, unless someone else checks it.

A task whose recipient is its own assignee goes straight from 进行中 to 已完成 on submit, with
every required outcome present; a task that names a different recipient still waits for that
person's review. The database holds the same line when the service is bypassed. Starting
straight from an assigned task (accept folded into start) is the ordinary path. An open
blocking external wait pinned to a task's plan step shows the task as blocked.
"""

from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import event
from sqlalchemy.engine import Engine

from pdos_next.core.safety import verify_test_target
from pdos_next.domain.projects.work import rules
from pdos_next.domain.projects.work.constants import REVIEW, START, SUBMIT
from pdos_next.domain.projects.work.views import match_blocked, pinned_waits
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_due_dates_pg import _create, _row
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401


def _assign_to(work, assignee, recipient):
    proposed = _create(work)
    flow.execute(work, "work.task.assign", flow.payload(
        work, task=proposed, assignee_id=str(assignee), recipient_id=str(recipient),
        reason="分派",
    ))
    return flow.task(work, "assigned")


def _start(work, assigned, actor):
    # Accept is folded into start: straight from assigned.
    flow.execute(work, START, flow.payload(work, task=assigned, **flow.clock_fields()),
                 actor=actor)
    return flow.task(work, "in_progress")


def _results(status="present"):
    return [{"key": "report", "text": "泵测报告已归档", "status": status, "sources": []}]


def test_own_task_completes_on_submit_without_a_review(work):
    verify_test_target(work.setup.admin)
    peer = work.setup.peer
    started = _start(work, _assign_to(work, peer, peer), peer)
    flow.execute(work, SUBMIT, flow.payload(
        work, task=started, **flow.clock_fields(), results=_results(),
    ), actor=peer)
    row = _row(work)
    assert row["state"] == "completed" and row["review"] is None
    assert row["submission"]["results"][0]["status"] == "present"
    assert [entry["action"] for entry in row["history"]][-2:] == ["start", "submit"]


def test_own_task_needs_every_required_outcome_present(work):
    verify_test_target(work.setup.admin)
    peer = work.setup.peer
    started = _start(work, _assign_to(work, peer, peer), peer)
    flow.refused(work, SUBMIT, flow.payload(
        work, task=started, **flow.clock_fields(), results=_results("partial"),
    ), actor=peer)
    assert flow.task(work, "in_progress")


def test_task_with_a_different_recipient_still_waits_for_review(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    started = _start(work, _assign_to(work, setup.peer, setup.human), setup.peer)
    flow.execute(work, SUBMIT, flow.payload(
        work, task=started, **flow.clock_fields(), results=_results(),
    ), actor=setup.peer)
    submitted = flow.task(work, "submitted")
    flow.execute(work, REVIEW, flow.payload(
        work, task=submitted, decision="accepted", **flow.clock_fields(),
        checks=[{"key": "report", "decision": "accepted", "reason": "已核对"}],
    ))
    assert _row(work)["state"] == "completed"


def _bypassed(work, monkeypatch, state, actor):
    original = rules.transition

    def forced(operation, payload, **kwargs):
        snapshot = original(operation, payload, **kwargs)
        if operation == SUBMIT:
            return snapshot.model_copy(update={"state": state})
        return snapshot

    monkeypatch.setattr(rules, "transition", forced)
    raised = []

    def capture(context):
        raised.append(str(context.original_exception))

    started = flow.task(work, "in_progress")
    command, _ = flow.inputs(work, SUBMIT, flow.payload(
        work, task=started, **flow.clock_fields(), results=_results(),
    ), actor=actor)
    command = flow.preview(work, command, actor=actor)
    event.listen(Engine, "handle_error", capture)
    try:
        response = flow.send(work, command, actor=actor)
    finally:
        event.remove(Engine, "handle_error", capture)
    return response, raised


def test_database_refuses_skipping_the_named_check(work, monkeypatch):
    verify_test_target(work.setup.admin)
    setup = work.setup
    _start(work, _assign_to(work, setup.peer, setup.human), setup.peer)
    response, raised = _bypassed(work, monkeypatch, "completed", setup.peer)
    assert response.status_code == 422, response.text
    assert any("Invalid task transition" in message for message in raised), raised
    assert flow.task(work, "in_progress")


def test_database_refuses_a_pointless_self_review_wait(work, monkeypatch):
    verify_test_target(work.setup.admin)
    peer = work.setup.peer
    _start(work, _assign_to(work, peer, peer), peer)
    response, raised = _bypassed(work, monkeypatch, "submitted", peer)
    assert response.status_code == 422, response.text
    assert any("Invalid task transition" in message for message in raised), raised


def test_blocked_follows_open_blocking_waits_pinned_to_the_plan_step():
    step, other = str(uuid4()), str(uuid4())
    wait = uuid4()
    pinned, linked = pinned_waits([
        (wait, {"blocking": True, "title": "等模具厂回复 T1", "milestone": {"id": step}}),
        (uuid4(), {"blocking": False, "title": "不阻塞", "milestone": {"id": other}}),
        (uuid4(), {"blocking": True, "title": "未关联计划", "milestone": None}),
    ])
    assert list(pinned) == [step] and linked == {}

    def row(state, plan_task=None, key=None):
        return SimpleNamespace(
            task_id=uuid4(), state=state,
            body={"plan_task": {"id": plan_task, "revision": 1} if plan_task else None},
            source_basis={"npi_plan_task": {"key": key}} if key else {},
        )

    by_id, by_key = row("assigned", plan_task=step), row("in_progress", key="t1-sample")
    done, unrelated = row("completed", plan_task=step), row("in_progress", plan_task=other)
    blocked = match_blocked(pinned, {step: "t1-sample"}, [by_id, by_key, done, unrelated, None])
    assert set(blocked) == {str(by_id.task_id), str(by_key.task_id)}
    assert blocked[str(by_id.task_id)] == {"wait_id": str(wait), "title": "等模具厂回复 T1"}
