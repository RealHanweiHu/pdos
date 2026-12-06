"""A task's effective due date (P253 step 3).

Internal commitments are retired: nobody makes a new one, and the date an assignee once
promised lives on as the task's due date. History is never rewritten, so this is read time:
the task's own `due_at` when it has one, otherwise the earliest date of a current, not yet
fulfilled commitment that the task's current assignee made on it (a commitment left behind by
a reassignment is not theirs). The first task edit carries that date into `due_at` itself.

One rule, used by the task view, the due-date reminders, the weekly draft and project health.
"""

from sqlalchemy import DateTime, and_, cast, func, select

from pdos_next.domain.projects.fulfillment.models import WorkCommitmentReviewCurrent

from .models import WorkCommitmentCurrent, WorkCommitmentVersion, WorkTaskVersion


def _fulfilled(promise):
    return (
        select(WorkCommitmentReviewCurrent.commitment_id)
        .where(
            WorkCommitmentReviewCurrent.tenant_id == promise.tenant_id,
            WorkCommitmentReviewCurrent.commitment_id == promise.id,
            WorkCommitmentReviewCurrent.state == "fulfilled",
        )
        .exists()
    )


def promised(task=WorkTaskVersion):
    """Correlated SQL: the fallback date for `task` from its assignee's open commitment."""
    promise, current = WorkCommitmentVersion, WorkCommitmentCurrent
    return (
        select(func.min(promise.promised_at))
        .select_from(current)
        .join(
            promise,
            and_(promise.tenant_id == current.tenant_id, promise.id == current.version_id),
        )
        .where(
            current.tenant_id == task.tenant_id,
            current.product_id == task.product_id,
            current.task_id == task.task_id,
            promise.promisor_id == cast(task.body["assignee_id"].astext, promise.promisor_id.type),
            promise.promised_at.is_not(None),
            ~_fulfilled(promise),
        )
        .correlate(task)
        .scalar_subquery()
    )


def due_at(task=WorkTaskVersion):
    """Correlated SQL: the task's own due date, else the fallback from its open commitment."""
    return func.coalesce(cast(task.body["due_at"].astext, DateTime(timezone=True)), promised(task))


def fallback_dates(s, ctx, pid, project_id, rows):
    """For tasks without their own due date: task_id -> promised datetime (Python reads)."""
    wanted = {
        row.task_id: (row.body or {}).get("assignee_id")
        for row in rows
        if row is not None and not (row.body or {}).get("due_at")
        and (row.body or {}).get("assignee_id")
    }
    if not wanted:
        return {}
    promise, current = WorkCommitmentVersion, WorkCommitmentCurrent
    found = {}
    for task_id, promisor_id, at in s.execute(
        select(promise.task_id, promise.promisor_id, promise.promised_at)
        .join(
            current,
            and_(current.tenant_id == promise.tenant_id, current.version_id == promise.id),
        )
        .where(
            current.tenant_id == ctx.tenant_id,
            current.product_id == pid,
            current.project_id == project_id,
            current.task_id.in_(list(wanted)),
            promise.promised_at.is_not(None),
            ~_fulfilled(promise),
        )
    ):
        if str(promisor_id) == str(wanted[task_id]) and (
            task_id not in found or at < found[task_id]
        ):
            found[task_id] = at
    return found
