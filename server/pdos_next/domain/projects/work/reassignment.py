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


def release(s, promise):
    row = s.scalar(
        after_promise(promise.tenant_id, promise.project_id, promise.task_id, promise.task_revision)
        .order_by(WorkTaskVersion.revision)
        .limit(1)
    )
    if row is None:
        return None
    return {
        "reason": row.command["envelope"]["payload"]["reason"],
        "actor_id": str(row.actor_id),
        "recorded_at": row.created_at.isoformat(),
        "receipt_id": str(row.receipt_id),
    }
