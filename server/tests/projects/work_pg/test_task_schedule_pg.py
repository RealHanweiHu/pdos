"""P258 / D858 step 2a on real PostgreSQL: a task carries its own place in the plan.

`schedule` (discipline, predecessors, duration bounds with their estimate source, not-before,
stage and role) is set when the task is created, changed only by an ordinary task edit, kept
by every other action, and refused by the database when another action tries to slip it in.
Predecessors are other, not cancelled tasks of the same project, without a cycle.
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import event
from sqlalchemy.engine import Engine

from pdos_next.agent.domain_bindings.project_current_context import _link
from pdos_next.agent.domain_bindings.project_work_task_context import collect
from pdos_next.core.safety import verify_test_target
from pdos_next.domain.projects.work import owner, rules
from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, CREATE, REVISE, START, SUBMIT
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401

OUTCOMES = [{"key": "report", "text": "评审记录", "required": True}]


def _refused(work, operation, value, message):
    """The command is refused with 422, wherever validation stops it (inputs, preview, send)."""
    command = flow.cmd(work.setup, operation, value)
    response = work.setup.client.post(
        flow.root(work) + "/project-work/inputs", headers=flow.headers(work, None), json=command
    )
    if response.status_code == 200:
        result = response.json()
        command["payload"], command["source_read_set"] = (
            result["payload"],
            result["required_source_read_set"],
        )
        if operation != CREATE:
            response = flow.send(work, command, preview=True)
            if response.status_code == 200:
                command = response.json()["command"]
        if response.status_code == 200:
            response = flow.send(work, command)
    assert response.status_code == 422, response.text
    assert message in response.text, response.text


def _create(work, title, schedule=None, *, status=200, message=""):
    values = dict(title=title, goal="交付可核对的记录", outcomes=OUTCOMES, plan_task=None)
    if schedule is not None:
        values["schedule"] = schedule
    if status != 200:
        return _refused(work, CREATE, flow.payload(work, **values), message)
    created = flow.execute(work, CREATE, flow.payload(work, **values))[1]
    work.task_id = UUID(created["result"]["task_id"])
    return flow.task(work, "proposed")


def _row(work, task_id=None):
    wanted = str(task_id or work.task_id)
    [row] = [r for r in flow.workspace(work)["tasks"] if r["id"] == wanted]
    return row


def _edit(work, task, schedule, *, status=200, message=""):
    value = flow.payload(work, task=task, action="edit", schedule=schedule, reason="调整排期")
    if status != 200:
        return _refused(work, REVISE, value, message)
    flow.execute(work, REVISE, value)


def test_schedule_is_set_on_create_changed_by_edit_and_kept_by_other_actions(work):
    verify_test_target(work.setup.admin)
    first = _create(work, "结构评审")
    first_id = work.task_id
    second = _create(
        work,
        "样机组装",
        {
            "discipline": "engineering",
            "depends_on": [str(first_id)],
            "duration_min_minutes": 480,
            "duration_max_minutes": 960,
            "estimate_source": "人工估计：上一代样机组装用时",
            "stage_key": "evt",
            "role": "mechanical",
        },
    )
    second_id = work.task_id
    assert _row(work)["schedule"] == {
        "discipline": "engineering",
        "depends_on": [str(first_id)],
        "duration_min_minutes": 480,
        "duration_max_minutes": 960,
        "estimate_source": "人工估计：上一代样机组装用时",
        "stage_key": "evt",
        "role": "mechanical",
    }
    # A task without a schedule keeps a body without the key.
    assert _row(work, first_id)["schedule"] is None

    # Assigning keeps the schedule.
    assigned = flow.execute(
        work,
        ASSIGN,
        flow.payload(
            work,
            task=second,
            assignee_id=str(work.setup.human),
            recipient_id=str(work.setup.human),
            reason="分派",
        ),
    )
    assert assigned
    second = flow.task(work, "assigned")
    assert _row(work)["schedule"]["depends_on"] == [str(first_id)]

    # An edit changes it; the earlier version keeps the old one.
    _edit(work, second, {"discipline": "engineering", "depends_on": [], "stage_key": "dvt"})
    assert _row(work)["schedule"] == {"discipline": "engineering", "stage_key": "dvt"}
    assert first and second_id


def test_predecessors_must_be_other_live_tasks_of_the_project_without_a_cycle(work):
    verify_test_target(work.setup.admin)
    first = _create(work, "需求确认")
    first_id = work.task_id
    _create(work, "方案设计", {"depends_on": [str(first_id)]})
    second_id = work.task_id
    second = flow.task(work, "proposed")
    # Unknown task, and durations without their estimate source.
    _create(
        work,
        "未知前置",
        {"depends_on": [str(uuid4())]},
        status=422,
        message="前置任务须是本项目里未取消的任务",
    )
    _create(
        work, "缺估计依据", {"duration_min_minutes": 60}, status=422, message="VALIDATION_FAILED"
    )
    # A task cannot wait for itself, and a cycle is refused.
    _edit(
        work,
        second,
        {"depends_on": [str(second_id)]},
        status=422,
        message="任务不能把自己设为前置任务",
    )
    work.task_id = first_id
    _edit(work, first, {"depends_on": [str(second_id)]}, status=422, message="前置任务形成了循环")
    assert _row(work, first_id)["schedule"] is None


def test_database_refuses_a_schedule_slipped_into_another_action(work, monkeypatch):
    verify_test_target(work.setup.admin)
    proposed = _create(work, "认证测试", {"discipline": "npi"})
    flow.execute(
        work,
        ASSIGN,
        flow.payload(
            work,
            task=proposed,
            assignee_id=str(work.setup.human),
            recipient_id=str(work.setup.human),
            reason="分派",
        ),
    )
    assigned = flow.task(work, "assigned")
    original = rules.transition

    def slipped(operation, payload, **kwargs):
        snapshot = original(operation, payload, **kwargs)
        if operation == ACCEPT:
            return snapshot.model_copy(
                update={"schedule": snapshot.schedule.model_copy(update={"stage_key": "pvt"})}
            )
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
    assert _row(work)["schedule"] == {"discipline": "npi"}


def _at(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_dates_are_computed_from_the_tasks_and_follow_actual_finish(work):
    """Step 2b: planned dates come from the tasks' own schedules; the forecast follows facts."""
    verify_test_target(work.setup.admin)
    basis = "人工估计：合成工期"
    first = _create(
        work,
        "结构设计",
        {"duration_min_minutes": 480, "duration_max_minutes": 480, "estimate_source": basis},
    )
    first_id = work.task_id
    _create(
        work,
        "样机组装",
        {
            "depends_on": [str(first_id)],
            "duration_min_minutes": 240,
            "duration_max_minutes": 240,
            "estimate_source": basis,
        },
    )
    second_id = work.task_id
    _create(work, "不在计划里的杂项")  # no schedule: not part of the plan
    loose_id = work.task_id
    data = flow.workspace(work)
    assert data["schedule"]["status"] == "complete"
    rows = {row["id"]: row for row in data["tasks"]}
    a, b = rows[str(first_id)]["time_basis"], rows[str(second_id)]["time_basis"]
    assert a["schedule_source"] == b["schedule_source"] == "task"
    assert a["planned_start"] and a["planned_finish"] and b["planned_finish"]
    assert _at(b["planned_start"]) >= _at(a["planned_finish"])
    assert _at(data["schedule"]["project_finish"]) == _at(b["forecast_finish"])
    assert set(data["schedule"]["critical_path"]) == {str(first_id), str(second_id)}
    assert (rows[str(loose_id)]["time_basis"] or {}).get("schedule_source") is None

    # The first task really finishes now: the second's forecast starts from that finish.
    work.task_id = first_id
    flow.execute(
        work,
        ASSIGN,
        flow.payload(
            work,
            task=first,
            assignee_id=str(work.setup.human),
            recipient_id=str(work.setup.human),
            reason="分派",
        ),
    )
    flow.execute(
        work, START, flow.payload(work, task=flow.task(work, "assigned"), **flow.clock_fields())
    )
    flow.execute(
        work,
        SUBMIT,
        flow.payload(
            work,
            task=flow.task(work, "in_progress"),
            **flow.clock_fields(),
            results=[
                {"key": "report", "text": "结构图", "status": "present", "sources": [work.source]}
            ],
        ),
    )
    after = {row["id"]: row for row in flow.workspace(work)["tasks"]}
    done, next_ = after[str(first_id)], after[str(second_id)]["time_basis"]
    finished = _at(done["submission"]["at"])
    assert _at(done["time_basis"]["forecast_finish"]) == finished
    # Planned dates stay as planned; the forecast for the successor moves to the real finish.
    assert next_["planned_start"] == b["planned_start"]
    assert _at(next_["forecast_finish"]) > finished


def test_team_load_and_xiaopai_context_read_the_tasks_own_schedule(work):
    """D859 part 1: role load and 小Pai's task dates follow the task, with or without a plan."""
    verify_test_target(work.setup.admin)
    basis = "人工估计：合成工期"
    task = _create(
        work,
        "结构评审",
        {
            "duration_min_minutes": 480,
            "duration_max_minutes": 480,
            "estimate_source": basis,
            "role": "mechanical",
        },
    )

    def load():
        response = work.setup.client.get(
            f"/v1/categories/{work.setup.category}/role-capacity", headers=flow.headers(work, None)
        )
        assert response.status_code == 200, response.text
        rows = {row["role"]: row for row in response.json()["roles"]}
        return sum(cell["planned_hours"] for cell in rows["mechanical"]["weeks"])

    assert load() == 8.0
    before = _row(work)["time_basis"]["forecast_finish"]
    _edit(
        work,
        task,
        {
            "duration_min_minutes": 960,
            "duration_max_minutes": 960,
            "estimate_source": basis,
            "role": "mechanical",
        },
    )
    after = _row(work)["time_basis"]["forecast_finish"]
    assert _at(after) > _at(before)
    assert load() == 16.0
    # 小Pai's task context carries the same date as the task page, without any plan item.
    with flow.scoped(work) as session:
        project = owner.project(session, work.setup.ctx, work.setup.product, work.project_id)
        tasks, *_ = collect(
            session,
            work.setup.ctx,
            project,
            link=lambda *args: _link(project, *args, tab="work").model_dump(),
        )
    [seen] = [item for item in tasks if item.task_id == str(work.task_id)]
    assert seen.plan.state == "available" and _at(seen.plan.latest_finish) == _at(after)


def test_xiaopai_plan_read_takes_the_dates_of_the_tasks_the_items_became(work):
    """D881 (P264): 小Pai's `work.plan.read` shows the task page's dates for the current plan."""
    from plan_task_fixture import applied_plan

    from pdos_next.agent.domain_bindings.project_work_reads import PlanReadInput, ProjectWorkReads
    from pdos_next.core.models import Product

    verify_test_target(work.setup.admin)
    applied_plan(work)

    def read():
        with flow.scoped(work) as session:
            project = owner.project(session, work.setup.ctx, work.setup.product, work.project_id)
            product = session.get(Product, work.setup.product)
            return ProjectWorkReads._read_plan(
                None, session, work.setup.ctx, project, product, PlanReadInput(), True
            )

    first = read()
    assert first["is_current"]
    linked = [
        item
        for item in first["items"]
        if item["date_basis"] == "task" and item["forecast"].get("latest_finish")
    ]
    assert linked, first["items"]
    item = linked[0]
    page = {row["id"]: row for row in flow.workspace(work)["tasks"]}
    row = page[item["task_id"]]
    assert _at(item["forecast"]["latest_finish"]) == _at(row["time_basis"]["forecast_finish"])
    assert first["plan_forecast"]["latest_finish"] == flow.workspace(work)["schedule"][
        "project_finish"
    ]

    # Lengthen that task: the plan read follows it.
    work.task_id = UUID(item["task_id"])
    schedule = dict(row["schedule"])
    longer = (schedule.get("duration_max_minutes") or 480) + 4800
    schedule.update(
        duration_min_minutes=longer,
        duration_max_minutes=longer,
        estimate_source=schedule.get("estimate_source") or "人工估计：合成工期",
    )
    _edit(work, flow.task(work, row["state"]), schedule)
    again = {entry["key"]: entry for entry in read()["items"]}[item["key"]]
    assert _at(again["forecast"]["latest_finish"]) > _at(item["forecast"]["latest_finish"])
