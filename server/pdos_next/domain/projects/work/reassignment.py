"""A named reassignment releases the old personal promise without rewriting its date."""

from sqlalchemy import select

from .models import WorkTaskVersion


def after_promise(tenant, project, task, revision):
    return select(WorkTaskVersion).where(
        WorkTaskVersion.tenant_id == tenant,
        WorkTaskVersion.project_id == project,
        WorkTaskVersion.task_id == task,
        WorkTaskVersion.revision > revision,
        WorkTaskVersion.action == "assign",
    )


def _release_payload(row):
    if row is None:
        return None
    reason = getattr(row, "reason", None)
    if reason is None:
        reason = row.command["envelope"]["payload"]["reason"]
    return {
        "reason": reason,
        "actor_id": str(row.actor_id),
        "recorded_at": row.created_at.isoformat(),
        "receipt_id": str(row.receipt_id),
    }


def release_from_history(history, promise):
    """Find the earliest reassignment after ``promise`` from an already-loaded task history."""
    for row in history:
        if row.revision > promise.task_revision and row.action == "assign":
            return _release_payload(row)
    return None


def release(s, promise):
    row = s.scalar(
        after_promise(promise.tenant_id, promise.project_id, promise.task_id, promise.task_revision)
        .order_by(WorkTaskVersion.revision)
        .limit(1)
    )
    return _release_payload(row)
