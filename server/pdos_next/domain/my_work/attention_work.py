"""Current assigned tasks and submitted results to review, without writes."""

from sqlalchemy import String, and_, case, cast, func, literal, or_, select

from pdos_next.core import (
    models as registered_models,  # noqa: F401 -- registry before domain children
)
from pdos_next.core.models import Grant
from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.projects.work.models import (
    BINDING,
    WorkTaskCurrent,
    WorkTaskVersion,
)


def _same(left, right, keys):
    return and_(*(getattr(left, key) == getattr(right, key) for key in keys))


def _grant(query, source, ctx):
    return query.outerjoin(
        Grant,
        and_(
            Grant.tenant_id == source.tenant_id,
            Grant.category_id == source.category_id,
            Grant.principal_id == ctx.requester_id,
            or_(Grant.expires_at.is_(None), Grant.expires_at > func.transaction_timestamp()),
        ),
    )


def _blocked():
    return {
        "blocked_code": case((Grant.can_write.is_(True), None), else_="READ_ONLY"),
        "blocked_message": case(
            (Grant.can_write.is_(True), None), else_="当前只有读取权限；请在原项目核对办理权限。"
        ),
        "valid_until": Grant.expires_at,
    }


def queries(ctx, queue=None):
    task, current = WorkTaskVersion, WorkTaskCurrent
    base = and_(
        _same(task, current, (*BINDING, "task_id", "revision", "state")),
        task.id == current.version_id,
    )
    queries = []
    for task_queue, state, person, reason in (
        ("receive", "assigned", "assignee_id", "你是这项任务当前指定的执行人。"),
        ("verify", "submitted", "recipient_id", "你是当前已提交成果的接收人。"),
    ):
        if queue is not None and queue != task_queue:
            continue
        query = (
            select(
                *columns(
                    key=literal("task:") + cast(task.task_id, String),
                    kind="task",
                    queue=task_queue,
                    tenant_id=task.tenant_id,
                    source_id=task.task_id,
                    version_id=task.id,
                    revision=task.revision,
                    category_id=task.category_id,
                    product_id=task.product_id,
                    project_id=task.project_id,
                    owner_id=task.owner_id,
                    visibility=task.visibility,
                    recorded_at=task.created_at,
                    title=task.body["title"].astext,
                    reason=reason,
                    state=task.state,
                    responsible_id=ctx.requester_id,
                    responsibility="named_assignee"
                    if task_queue == "receive"
                    else "named_recipient",
                    target="project",
                    **_blocked(),
                )
            )
            .select_from(current)
            .join(task, base)
            .where(
                current.tenant_id == ctx.tenant_id,
                current.state == state,
                task.tenant_id == ctx.tenant_id,
                task.state == state,
                task.body[person].astext == str(ctx.requester_id),
            )
        )
        queries.append(_grant(query, task, ctx))

    # P253 step 3: internal commitments are retired, so there is no promise to review here
    # any more; a submitted result is reviewed as the task itself (`verify`, above).
    return tuple(queries)
