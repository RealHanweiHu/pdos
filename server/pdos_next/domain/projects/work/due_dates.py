"""Reminders from a task's own due date (P253 step 1).

The person holding the task hears first, the project owner only if it stays late (P252 item 1):
- `my_task_due` to the assignee: the task is due within one working day, or already past due,
  and is not yet handed in;
- `task_overdue` to the project owner: still not handed in two working days after the due
  date. The owner's own tasks are skipped there: they already have them as `my_task_due`.

A deterministic rule over recorded facts, never a model, and nothing is written: an item
appears when the time has come and leaves as soon as the task is handed in, finished,
cancelled or given a later date. Working days are the Monday-to-Friday estimate (P41-10).
The date is the task's own `due_at` (`effective_due`); internal commitments were removed
in D853, so there is no other source.
"""

from sqlalchemy import String, and_, case, cast, func, literal, select

from pdos_next.core import models as registered_models  # noqa: F401 -- registry first
from pdos_next.domain.my_work.attention_common import columns

from . import business_days, effective_due
from .followup import ESCALATION_WORKDAYS, QUEUE, WORKDAYS, blocked, grant_join, weekday_add
from .models import BINDING, WorkTaskCurrent, WorkTaskVersion

MINE = "my_task_due"
OVERDUE = "task_overdue"
OPEN = ("assigned", "accepted", "in_progress")
BASIS_NOTE = "按周一至周五估算，未扣节假日与停线"


def due_at(task=WorkTaskVersion):
    return effective_due.due_at(task)


def _current(query, task=WorkTaskVersion, current=WorkTaskCurrent):
    from pdos_next.domain.projects.models import Project

    return (
        query.where(task.project_id.in_(select(Project.id).where(Project.status == "active")))
        .select_from(current)
        .join(
            task,
            and_(
                *(
                    getattr(task, key) == getattr(current, key)
                    for key in (*BINDING, "task_id", "revision", "state")
                ),
                task.id == current.version_id,
            ),
        )
    )


def _details(kind, label, phase, zone, workdays, task=WorkTaskVersion):
    return func.jsonb_build_object(
        "view", "tasks",
        "rule", kind,
        "rule_label", label,
        "due_prompt", True,
        "prompt_kind", "task_due",
        "phase", phase,
        "work_task_id", task.task_id,
        "assignee_id", task.body["assignee_id"].astext,
        "task_due_at", due_at(task),
        "workdays", workdays,
        "basis", business_days.BASIS,
        "basis_label", business_days.BASIS_LABEL,
        "timezone", zone,
        "model_calls", False,
    )


def _common(kind, task, at, reason, responsibility, details, ctx):
    return columns(
        key=literal(kind + ":") + cast(task.task_id, String),
        kind=kind,
        queue=QUEUE,
        tenant_id=task.tenant_id,
        source_id=task.task_id,
        version_id=task.id,
        revision=task.revision,
        category_id=task.category_id,
        product_id=task.product_id,
        project_id=task.project_id,
        owner_id=task.owner_id,
        visibility=task.visibility,
        recorded_at=at,
        title=task.body["title"].astext,
        reason=reason,
        state=task.state,
        responsible_id=ctx.requester_id,
        responsibility=responsibility,
        target="project",
        due_at=at,
        details=details,
        **blocked(),
    )


def _mine(ctx):
    task = WorkTaskVersion
    zone = business_days.DEFAULT_TIMEZONE
    now = func.transaction_timestamp()
    due = due_at(task)
    overdue = due <= now
    reason = case(
        (overdue, f"这项任务已过截止日期，还没有提交（{BASIS_NOTE}）。贴一句进展、提交成果，"
                  "或改一个新的截止日期并写明原因。确定性提醒，未经模型。"),
        else_=f"这项任务 1 个工作日内到截止日期，还没有提交（{BASIS_NOTE}）。"
              "确定性提醒，未经模型。",
    )
    phase = case((overdue, "overdue"), else_="due_soon")
    query = _current(select(*_common(
        MINE, task, due, reason, "assignee_due_date",
        _details(MINE, "任务到期提醒", phase, zone, WORKDAYS), ctx,
    ))).where(
        task.tenant_id == ctx.tenant_id,
        task.state.in_(OPEN),
        task.body["assignee_id"].astext == str(ctx.requester_id),
        due.is_not(None),
        due <= weekday_add(now, WORKDAYS, zone),
    )
    return grant_join(query, task, ctx)


def _overdue(ctx):
    task = WorkTaskVersion
    zone = business_days.DEFAULT_TIMEZONE
    escalated = weekday_add(due_at(task), ESCALATION_WORKDAYS, zone)
    reason = (
        f"任务过了截止日期 2 个工作日仍未提交（{BASIS_NOTE}），执行人已先收到提醒。"
        "可询问进展、协助排除阻塞或调整截止日期。确定性提醒，未经模型。"
    )
    query = _current(select(*_common(
        OVERDUE, task, escalated, reason, "project_owner_due_date",
        _details(OVERDUE, "任务逾期", literal("overdue"), zone, ESCALATION_WORKDAYS), ctx,
    ))).where(
        task.tenant_id == ctx.tenant_id,
        task.owner_id == ctx.requester_id,
        task.state.in_(OPEN),
        task.body["assignee_id"].astext != cast(task.owner_id, String),
        due_at(task).is_not(None),
        escalated <= func.transaction_timestamp(),
    )
    return grant_join(query, task, ctx)


EXCEPTION = "task_due"


def exceptions(ctx, project_ids=None):
    """Cockpit rule exceptions (D401): open tasks due within a working day or past due.

    Read under the reader's own access in the given projects, whoever holds the task; the
    count the project cockpit shows next to the owner's and assignee's own reminders.
    """
    task = WorkTaskVersion
    zone = business_days.DEFAULT_TIMEZONE
    now = func.transaction_timestamp()
    due = due_at(task)
    phase = case((due <= now, "overdue"), else_="due_soon")
    query = _current(select(*_common(
        EXCEPTION, task, due, "任务快到或已过截止日期，仍未提交。确定性规则，未经模型。",
        "project_task_due", _details(EXCEPTION, "任务到期", phase, zone, WORKDAYS), ctx,
    ))).where(
        task.tenant_id == ctx.tenant_id,
        task.state.in_(OPEN),
        due.is_not(None),
        due <= weekday_add(now, WORKDAYS, zone),
    )
    if project_ids is not None:
        query = query.where(task.project_id.in_(list(project_ids)))
    return grant_join(query, task, ctx)


def queries(ctx, queue=None):
    """Due-date reminders for this caller, in `decide`."""
    if queue is not None and queue != QUEUE:
        return ()
    return (_mine(ctx), _overdue(ctx))
