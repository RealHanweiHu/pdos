"""七天内到期与外部等待超期: one definition for the overview, 小Pai and the weekly draft (D981).

The overview's risk block used to compute both lists inline from the whole task and wait
workspaces, so 小Pai's `project.status.read` had no way to report the same numbers without
loading those pages. Both now come from here:

- 七天内到期 (`rules.due_soon`): a task held by someone (`OVERDUE_STATES`) whose own due date
  falls between now and `rules.DUE_SOON_DAYS` days on, and an open 立项待办 whose due date
  does. A task closed with its project (cancelled by the close decision) is not due.
- 外部等待超期 (`rules.wait_overdue`): an open wait whose clock says the counterparty's
  stated time or the internal check point has passed (`external_wait.rules.OVERDUE_ESCALATIONS`).

The task read is one column-only query; the waits come from the wait workspace's own clocked
reading (`external_wait.views.clocked_waits`), so their clock is never computed twice.
"""

from datetime import timedelta

from sqlalchemy import func, select

from . import rules

CLOSED_G0_STATES = {"done", "closed", "cancelled"}


def _tasks_due_soon(s, ctx, product_id, project, at, *, include_private):
    from pdos_next.domain.projects.lifecycle import closed_item_dispositions
    from pdos_next.domain.projects.work.effective_due import OVERDUE_STATES, due_at
    from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion

    due = due_at(WorkTaskVersion)
    query = (
        select(
            WorkTaskVersion.task_id,
            WorkTaskVersion.body["title"].astext,
            WorkTaskVersion.body["assignee_id"].astext,
            due,
        )
        .select_from(WorkTaskCurrent)
        .join(
            WorkTaskVersion,
            (WorkTaskVersion.tenant_id == WorkTaskCurrent.tenant_id)
            & (WorkTaskVersion.id == WorkTaskCurrent.version_id),
        )
        .where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.product_id == product_id,
            WorkTaskCurrent.project_id == project.id,
            WorkTaskCurrent.state.in_(OVERDUE_STATES),
            # A coarse bound for the index; `rules.due_soon` below is the definition.
            due >= func.transaction_timestamp() - timedelta(days=1),
            due <= func.transaction_timestamp() + timedelta(days=rules.DUE_SOON_DAYS + 1),
        )
        .order_by(due, WorkTaskVersion.task_id)
    )
    if not include_private:
        query = query.where(WorkTaskVersion.visibility != "private")
    cancelled = {
        key for key, decision in closed_item_dispositions(s, ctx, project, "task").items()
        if decision["action"] == "cancel"
    }
    return [
        {"kind": "task", "id": str(task_id), "title": title or "未命名任务",
         "responsible_id": assignee, "due_at": when}
        for task_id, title, assignee, when in s.execute(query)
        if str(task_id) not in cancelled and rules.due_soon(at, when)
    ]


def due_soon(s, ctx, product_id, project, people, *, at, g0_items=None, include_private=True):
    """Tasks and 立项待办 falling due within `rules.DUE_SOON_DAYS` days, earliest first.

    `g0_items` is the project's 立项待办 list when the caller already read it
    (`work.g0_sources.workspace_items`, the same reading); otherwise it is read here.
    """
    if g0_items is None:
        from pdos_next.domain.projects.work.g0_sources import workspace_items

        g0_items = workspace_items(s, ctx, product_id, project.id)
    found = _tasks_due_soon(s, ctx, product_id, project, at, include_private=include_private)
    found.extend(
        {"kind": "g0_task", "id": item["id"], "title": item["title"],
         "responsible_id": item.get("owner_id"), "due_at": item["due_date"]}
        for item in g0_items
        if item["kind"] == "task" and item.get("status") not in CLOSED_G0_STATES
        and rules.due_soon(at, item.get("due_date"))
    )
    found.sort(key=lambda value: (rules.aware(value["due_at"]), value["id"]))
    return [
        {
            "kind": item["kind"],
            "id": item["id"],
            "title": item["title"],
            "responsible": people(item["responsible_id"]),
            "due_at": item["due_at"].isoformat()
            if hasattr(item["due_at"], "isoformat") else item["due_at"],
        }
        for item in found
    ]


def overdue_waits(wait_rows, people, *, include_private=True):
    """Open waits whose clock has passed the stated time or the internal check point."""
    return [
        {
            "id": wait["id"],
            "title": wait["title"],
            "target": wait["target"],
            "responsible": people(wait["responsible_id"]),
            "escalation": wait["clock"]["escalation"],
            "reason": (wait["clock"].get("reasons") or [None])[-1],
            "blocking": wait["blocking"],
        }
        for wait in wait_rows
        if wait["state"] == "open" and rules.wait_overdue(wait.get("clock"))
        and (include_private or wait.get("visibility") != "private")
    ]


def read_waits(s, ctx, product_id, project):
    """The wait workspace's clocked rows, on the same clock the wait page uses."""
    from pdos_next.core.clock import now
    from pdos_next.domain.projects.external_wait.views import clocked_waits

    return clocked_waits(s, ctx, product_id, project, at=now())
