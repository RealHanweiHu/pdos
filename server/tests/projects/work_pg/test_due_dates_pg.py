"""P253 step 1 on real PostgreSQL: a task carries its own due date.

Set when created or assigned, changed by an ordinary task edit by whoever may maintain the
task, kept by every other action, refused by the database when an action tries to slip it in.
The assignee is reminded from one working day before or once it is past due; the project
owner only two working days after the date; the weekly-report draft says “截止”.
"""

from datetime import timedelta

from my_work.attention_pg.test_work import page
from sqlalchemy import event
from sqlalchemy.engine import Engine

from pdos_next.core.models import now
from pdos_next.core.safety import verify_test_target
from pdos_next.domain.projects.work import rules
from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, CREATE, REVISE, START
from pdos_next.domain.projects.work.status_draft import compose
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401


def _day(days):
    return (now() + timedelta(days=days)).replace(microsecond=0)


def _row(work):
    [row] = [r for r in flow.workspace(work)["tasks"] if r["id"] == str(work.task_id)]
    return row


def _create(work, due=None):
    values = dict(
        title="泵测报告", goal="交付可核对的泵测报告",
        outcomes=[{"key": "report", "text": "泵测报告", "required": True}], plan_task=None,
    )
    if due is not None:
        values["due_at"] = due.isoformat()
    created = flow.execute(work, CREATE, flow.payload(work, **values))[1]
    from uuid import UUID

    work.task_id = UUID(created["result"]["task_id"])
    return flow.task(work, "proposed")


def _assign(work, task, assignee, due=None):
    values = dict(task=task, assignee_id=str(assignee), recipient_id=str(work.setup.human),
                  reason="分派")
    if due is not None:
        values["due_at"] = due.isoformat()
    flow.execute(work, ASSIGN, flow.payload(work, **values))
    return flow.task(work, "assigned")


def _same(left, right):
    from datetime import datetime

    parse = lambda value: datetime.fromisoformat(value.replace("Z", "+00:00"))  # noqa: E731
    return parse(left) == parse(right)


def test_due_date_is_set_on_create_and_assign_and_kept_by_other_actions(work):
    verify_test_target(work.setup.admin)
    first, second = _day(5), _day(7)
    proposed = _create(work, first)
    assert _same(_row(work)["due_at"], first.isoformat())
    # Assigning without a date keeps it; with a date replaces it.
    assigned = _assign(work, proposed, work.setup.human)
    assert _same(_row(work)["due_at"], first.isoformat())
    flow.execute(work, ASSIGN, flow.payload(
        work, task=assigned, assignee_id=str(work.setup.human),
        recipient_id=str(work.setup.peer), due_at=second.isoformat(), reason="改期",
    ))
    assert _same(_row(work)["due_at"], second.isoformat())
    flow.execute(work, ACCEPT, flow.payload(work, task=flow.task(work, "assigned")))
    flow.execute(work, START, flow.payload(
        work, task=flow.task(work, "accepted"), **flow.clock_fields()
    ))
    assert _same(_row(work)["due_at"], second.isoformat())


def test_task_without_a_due_date_keeps_its_body_unchanged(work):
    verify_test_target(work.setup.admin)
    proposed = _create(work)
    _assign(work, proposed, work.setup.human)
    assert _row(work)["due_at"] is None


def test_owner_and_then_assignee_change_the_date_with_history_and_others_cannot(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    proposed = _create(work, _day(5))
    assigned = _assign(work, proposed, setup.peer)
    later = _day(9)
    # Before acceptance the project owner maintains the task.
    flow.execute(work, REVISE, flow.payload(
        work, task=assigned, action="edit", due_at=later.isoformat(), reason="供方推迟一周",
    ))
    row = _row(work)
    assert _same(row["due_at"], later.isoformat())
    assert row["history"][-1]["action"] == "revise"
    # After acceptance the assignee maintains it, and (P251 item 7, D821) the project owner
    # still may directly; anyone else may not.
    flow.execute(work, ACCEPT, flow.payload(work, task=flow.task(work, "assigned")),
                 actor=setup.peer)
    accepted = flow.task(work, "accepted")
    from projects.work_pg.test_owner_task_relief_pg import _person

    outsider = _person(work, "Synthetic outsider")
    command = flow.cmd(work.setup, REVISE, flow.payload(
        work, task=accepted, action="edit", due_at=_day(3).isoformat(), reason="提前",
    ))
    refused = setup.client.post(
        flow.root(work) + "/project-work/inputs", headers=flow.headers(work, outsider),
        json=command,
    )
    assert refused.status_code == 403, refused.text
    assert "执行人本人或项目负责人" in refused.text
    flow.execute(work, REVISE, flow.payload(
        work, task=accepted, action="edit", due_at=_day(3).isoformat(), reason="提前",
    ))
    accepted = flow.task(work, "accepted")
    latest = _day(12)
    flow.execute(work, REVISE, flow.payload(
        work, task=accepted, action="edit", due_at=latest.isoformat(), reason="样件晚到",
    ), actor=setup.peer)
    assert _same(_row(work)["due_at"], latest.isoformat())


def test_database_refuses_a_due_date_slipped_into_another_action(work, monkeypatch):
    verify_test_target(work.setup.admin)
    proposed = _create(work, _day(5))
    assigned = _assign(work, proposed, work.setup.human)
    original = rules.transition
    # One fixed value: preview and send must slip the same date, or the confirmation (not the
    # database guard this test is about) refuses it when the two straddle a second.
    smuggled = _day(30)

    def slipped(operation, payload, **kwargs):
        snapshot = original(operation, payload, **kwargs)
        if operation == ACCEPT:
            return snapshot.model_copy(update={"due_at": smuggled})
        return snapshot

    monkeypatch.setattr(rules, "transition", slipped)
    raised = []

    def capture(context):
        raised.append(str(context.original_exception))

    command, _ = flow.inputs(work, ACCEPT, flow.payload(work, task=assigned))
    command = flow.preview(work, command)
    event.listen(Engine, "handle_error", capture)
    try:
        response = flow.send(work, command)
    finally:
        event.remove(Engine, "handle_error", capture)
    assert response.status_code == 422, response.text
    assert any("cannot replace fixed base" in message for message in raised), raised
    assert flow.task(work, "assigned")


def _decide(work, actor=None):
    return {item["kind"]: item for item in page(work, "decide", actor=actor)["items"]
            if item["kind"] in {"my_task_due", "task_overdue"}}


def test_assignee_is_reminded_first_and_owner_only_two_working_days_late(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    # Due tomorrow-ish: only the assignee hears.
    proposed = _create(work, now() + timedelta(hours=6))
    _assign(work, proposed, setup.peer)
    mine = _decide(work, actor=setup.peer)
    assert mine["my_task_due"]["details"]["phase"] == "due_soon"
    assert "task_overdue" not in _decide(work)
    # Well past due: the assignee sees overdue, the owner is told.
    flow.execute(work, REVISE, flow.payload(
        work, task=flow.task(work, "assigned"), action="edit",
        due_at=_day(-10).isoformat(), reason="按原计划日期补登",
    ))
    assert _decide(work, actor=setup.peer)["my_task_due"]["details"]["phase"] == "overdue"
    owner = _decide(work)
    assert owner["task_overdue"]["details"]["model_calls"] is False
    assert "截止日期 2 个工作日" in owner["task_overdue"]["reason"]


def test_owner_is_not_told_about_their_own_task_and_far_dates_are_quiet(work):
    verify_test_target(work.setup.admin)
    proposed = _create(work, _day(-10))
    _assign(work, proposed, work.setup.human)
    seen = _decide(work)
    assert "task_overdue" not in seen and seen["my_task_due"]
    other = _create(work, _day(20))
    _assign(work, other, work.setup.peer)
    assert "my_task_due" not in _decide(work, actor=work.setup.peer)


def test_weekly_draft_says_due_and_lists_overdue_by_due_date():
    facts = {
        "since": "2026-12-01T00:00:00+00:00", "as_of": "2026-12-05T00:00:00+00:00",
        "tasks": {
            "accepted": [], "submitted": [], "started": [], "assigned": [], "returned": [],
            "unassigned": [],
            "ongoing": [{"id": "a", "revision": 3, "title": "泵测报告",
                         "promised_at": "2026-12-08T00:00:00+00:00", "date_label": "截止",
                         "due_soon": True}],
        },
        "overdue": [{"id": "b", "title": "噪音测试", "promised_at": "2026-12-01T00:00:00+00:00",
                     "promisor": {"name": "小王"}, "date_label": "截止"}],
    }
    draft = compose(facts)
    assert "泵测报告（截止 12月8日）" in draft["fact_summary"]
    assert "噪音测试（截止 12月1日，执行人 小王）" in draft["fact_summary"]
    assert "调整截止日期" in draft["next_steps"]


def test_daily_card_lists_own_due_task_reads_nothing_into_storage(work, monkeypatch):
    """P265 (D824): the morning card is derived on read; the task shows for its assignee."""
    from datetime import time

    from pdos_next.domain.my_work import daily_summary
    from pdos_next.domain.work_calendar.rules import Calendar, Definition

    verify_test_target(work.setup.admin)
    every_day = Calendar(
        calendar_id="synthetic", kind="factory", name="Synthetic", revision=1,
        definition=Definition(working_weekdays=(1, 2, 3, 4, 5, 6, 7)),
    )
    monkeypatch.setattr(daily_summary, "START", time(0, 0))
    monkeypatch.setattr(daily_summary.calendar_service, "factory", lambda *_: every_day)
    proposed = _create(work, _day(-1))
    _assign(work, proposed, work.setup.peer)
    before = flow.snapshots(work)
    response = work.setup.client.get(
        "/v1/personal/inbox/daily-summary", headers=flow.headers(work, work.setup.peer)
    )
    assert response.status_code == 200, response.text
    card = response.json()
    assert flow.snapshots(work) == before
    assert card["ready"] is True and card["model_used"] is False
    assert card["calendar"]["basis"] == "tenant_calendar"
    [due] = [row for row in card["due_today"] if row["task_id"] == str(work.task_id)]
    assert due["overdue"] is True and due["title"] == "泵测报告"
    assert isinstance(card["done_by_xiaopai"], list)
    assert {group["id"] for group in card["summary"]["groups"]} <= {"action", "waiting"}
    # The task belongs to the peer: the project owner's card does not list it.
    owner = work.setup.client.get(
        "/v1/personal/inbox/daily-summary", headers=flow.headers(work)
    ).json()
    assert str(work.task_id) not in {row["task_id"] for row in owner["due_today"]}
