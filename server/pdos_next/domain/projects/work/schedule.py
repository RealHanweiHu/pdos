"""P258 / D858: a task's place in the plan is checked against the project's other tasks."""

from graphlib import CycleError, TopologicalSorter
from uuid import UUID

from sqlalchemy import String, func, select

from . import rules
from .models import WorkTaskCurrent, WorkTaskVersion


def current_schedules(s, ctx, project_id):
    """Each task of the project with its current state and schedule (absent → None)."""
    rows = s.execute(
        select(WorkTaskCurrent.task_id, WorkTaskCurrent.state, WorkTaskVersion.body["schedule"])
        .join(WorkTaskVersion, WorkTaskVersion.id == WorkTaskCurrent.version_id)
        .where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.project_id == project_id,
        )
    ).all()
    return {task_id: (state, schedule) for task_id, state, schedule in rows}


def check(s, ctx, project_id, task_id, schedule):
    """Predecessors are other, not cancelled tasks of the same project, without a cycle."""
    if schedule is None or not schedule.depends_on:
        return
    tasks = current_schedules(s, ctx, project_id)
    for ref in schedule.depends_on:
        rules.require(ref != task_id, "任务不能把自己设为前置任务。", "VALIDATION_FAILED", 422)
        rules.require(
            ref in tasks and tasks[ref][0] != "cancelled",
            "前置任务须是本项目里未取消的任务。",
            "VALIDATION_FAILED",
            422,
        )
    graph = {
        other: {UUID(str(ref)) for ref in ((value or {}).get("depends_on") or ())}
        for other, (_, value) in tasks.items()
    }
    graph[task_id] = set(schedule.depends_on)
    try:
        tuple(TopologicalSorter(graph).static_order())
    except CycleError:
        rules.require(False, "前置任务形成了循环，请调整。", "VALIDATION_FAILED", 422)


def live_task_for_plan_key(s, ctx, project_id, key):
    """The project's not cancelled task made from the plan item with this key, if any."""
    from pdos_next.domain.projects.models import ProjectTask

    items = select(func.cast(ProjectTask.id, String)).where(
        ProjectTask.tenant_id == ctx.tenant_id,
        ProjectTask.project_id == project_id,
        ProjectTask.key == key,
    )
    return s.scalar(
        select(WorkTaskVersion.task_id)
        .join(WorkTaskCurrent, WorkTaskCurrent.version_id == WorkTaskVersion.id)
        .where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.project_id == project_id,
            WorkTaskCurrent.state != "cancelled",
            WorkTaskVersion.body["plan_task"]["id"].astext.in_(items),
        )
        .limit(1)
    )
