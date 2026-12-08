"""P252 item 5 / P265 (D824): each person's working-day morning summary card.

Derived on every read from the person's own read-only snapshot: nothing is stored, sent,
counted as a to-do or used to chase anyone, and no model is called. It appears from
08:00 on a working day of the tenant's factory calendar (P261; Monday to Friday in
Asia/Shanghai without one) and answers four questions:

- what 小Pai did for you since the start of the previous working day (each run can be
  opened and reverted where it still allows it);
- your tasks due today, or already overdue;
- what needs you (the personal summary's "action" group);
- what you are waiting on, and on whom (its "waiting" group).

Followed-project changes are left out: the timed personal summary already carries the
unread follow digest (D370), so the same change is not counted twice.
"""

from datetime import UTC, datetime, time, timedelta

from sqlalchemy import DateTime, cast, func, select

from pdos_next.agent.session.models import AgentRun
from pdos_next.core.models import Receipt
from pdos_next.domain.my_work import summary as personal_summary
from pdos_next.domain.my_work.summary_schemas import Selection
from pdos_next.domain.my_work.views import _personal
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion
from pdos_next.domain.work_calendar import rules as calendar_rules
from pdos_next.domain.work_calendar import service as calendar_service
from pdos_next.errors import DomainError

VERSION = "personal-daily/v1"
START = time(8, 0)
LIMIT = 20
OPEN_TASK_STATES = ("assigned", "accepted", "in_progress")
RUN_STATES = ("completed", "partial")


def _deny():
    raise DomainError("FORBIDDEN_SCOPE", "今日摘要须在本人只读快照中读取。", 403)


def window(calendar, now):
    """Today's local date, whether the card is out yet, and since when 小Pai's work counts."""
    zone = calendar_rules._zone(calendar_rules._definition(calendar).timezone)
    local = now.astimezone(zone)
    today = local.date()
    working = calendar_rules.is_working_day(calendar, today)
    previous = today - timedelta(days=1)
    for _ in range(calendar_rules.MAX_SEARCH_DAYS):
        if calendar_rules.is_working_day(calendar, previous):
            break
        previous -= timedelta(days=1)
    since = datetime.combine(previous, time()).replace(tzinfo=zone).astimezone(UTC)
    if working and local.time() >= START:
        next_day = None
    elif working:
        next_day = today
    else:
        next_day = calendar_rules._next_working_day(calendar, today)
    next_at = (
        datetime.combine(next_day, START).replace(tzinfo=zone).astimezone(UTC)
        if next_day is not None
        else None
    )
    return {
        "day": today.isoformat(),
        "timezone": zone.key,
        "ready": next_at is None,
        "since": since,
        "next_at": next_at,
        "end_of_today": datetime.combine(today + timedelta(days=1), time())
        .replace(tzinfo=zone)
        .astimezone(UTC),
    }


def _done_by_xiaopai(s, ctx, since):
    receipts = (
        select(
            Receipt.agent_run_id.label("run_id"),
            func.count().label("writes"),
            func.max(Receipt.created_at).label("at"),
            func.array_agg(func.distinct(Receipt.operation)).label("operations"),
        )
        .where(Receipt.tenant_id == ctx.tenant_id, Receipt.agent_run_id.is_not(None))
        .group_by(Receipt.agent_run_id)
        .subquery("daily_run_writes")
    )
    rows = s.execute(
        select(AgentRun, receipts.c.writes, receipts.c.operations, receipts.c.at)
        .join(receipts, receipts.c.run_id == AgentRun.id)
        .where(
            AgentRun.tenant_id == ctx.tenant_id,
            AgentRun.requester_id == ctx.requester_id,
            AgentRun.writer_id != ctx.requester_id,
            AgentRun.state.in_(RUN_STATES),
            receipts.c.at >= since,
        )
        .order_by(receipts.c.at.desc(), AgentRun.id.desc())
        .limit(LIMIT + 1)
    ).all()
    return [
        {
            "run_id": str(run.id),
            "category_id": str(run.category_id) if run.category_id else None,
            "project_id": str(run.project_id) if run.project_id else None,
            "goal": run.goal[:160],
            "trigger": run.trigger,
            "at": at.isoformat(),
            "writes": writes,
            "operations": sorted(operations or ()),
            "reverted": run.reverted_at is not None,
        }
        for run, writes, operations, at in rows[:LIMIT]
    ], len(rows) > LIMIT


def _due_today(s, ctx, end_of_today, now):
    task, current = WorkTaskVersion, WorkTaskCurrent
    due = cast(task.body["due_at"].astext, DateTime(timezone=True))
    rows = s.execute(
        select(task, Project.name, due.label("due"))
        .join(
            current,
            (current.tenant_id == task.tenant_id)
            & (current.task_id == task.task_id)
            & (current.version_id == task.id),
        )
        .join(Project, (Project.tenant_id == task.tenant_id) & (Project.id == task.project_id))
        .where(
            task.tenant_id == ctx.tenant_id,
            task.state.in_(OPEN_TASK_STATES),
            task.body["assignee_id"].astext == str(ctx.requester_id),
            task.body["due_at"].astext.is_not(None),
            due < end_of_today,
        )
        .order_by(due, task.task_id)
        .limit(LIMIT + 1)
    ).all()
    return [
        {
            "task_id": str(row.task_id),
            "title": row.body.get("title") or "",
            "category_id": str(row.category_id),
            "product_id": str(row.product_id),
            "project_id": str(row.project_id),
            "project_name": name,
            "due_at": at.isoformat(),
            "overdue": at < now,
        }
        for row, name, at in rows[:LIMIT]
    ], len(rows) > LIMIT


def read(s, ctx, *, now=None):
    _personal(s, ctx)
    if (
        s.info.get("read_snapshot") is not True
        or s.info.get("scope") != (ctx.tenant_id, ctx.actor_id, ctx.requester_id, None)
        or ctx.actor_id != ctx.requester_id
        or ctx.agent_run_id is not None
        or ctx.run_id is not None
    ):
        _deny()
    now = now or s.scalar(select(func.transaction_timestamp()))
    calendar = calendar_service.factory(s, ctx.tenant_id)
    span = window(calendar, now)
    body = {
        "version": VERSION,
        "principal_id": str(ctx.requester_id),
        "day": span["day"],
        "timezone": span["timezone"],
        "calendar": calendar_rules.basis(calendar),
        "ready": span["ready"],
        "next_at": span["next_at"].isoformat() if span["next_at"] else None,
        "since": span["since"].isoformat(),
        "as_of": now.isoformat(),
        "model_used": False,
        "done_by_xiaopai": [],
        "done_more": False,
        "due_today": [],
        "due_more": False,
        "summary": None,
    }
    if not span["ready"]:
        return body
    body["done_by_xiaopai"], body["done_more"] = _done_by_xiaopai(s, ctx, span["since"])
    body["due_today"], body["due_more"] = _due_today(s, ctx, span["end_of_today"], now)
    body["summary"] = personal_summary.read(
        s, ctx, Selection(groups=("action", "waiting"), max_items=60)
    ).model_dump(mode="json")
    return body
