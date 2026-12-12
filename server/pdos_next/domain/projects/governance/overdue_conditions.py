"""Named, overdue stage conditions awaiting closure in the current stage."""

from sqlalchemy import Date, DateTime, Integer, String, cast, column, func, literal, select, true
from sqlalchemy.dialects.postgresql import JSONB

from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.work.followup import blocked, grant_join

from .models import GovernanceEvent


def queries(ctx, queue=None):
    if queue not in (None, "decide"):
        return ()
    event = GovernanceEvent
    latest = (
        select(func.max(event.revision))
        .where(event.tenant_id == Project.tenant_id, event.project_id == Project.id)
        .correlate(Project)
        .scalar_subquery()
    )
    current = event.body.op("->")("stages").op("->")(cast(event.body["position"].astext, Integer))
    rows = func.jsonb_array_elements(event.body["conditions"]).table_valued(column("value", JSONB))
    item = rows.c.value
    due = cast(item["due_date"].astext, Date)
    query = (
        select(
            *columns(
                key=literal("stage_condition_due:")
                + cast(Project.id, String)
                + ":"
                + item["id"].astext,
                kind="stage_condition_due",
                queue="decide",
                tenant_id=Project.tenant_id,
                source_id=Project.id,
                revision=event.revision,
                category_id=Project.category_id,
                product_id=Project.product_id,
                project_id=Project.id,
                owner_id=Project.owner_id,
                visibility=Project.visibility,
                recorded_at=event.created_at,
                title=item["label"].astext,
                reason="阶段遗留条件已过期限，请核对依据并跟进关闭。",
                state="overdue",
                responsible_id=ctx.requester_id,
                responsibility="stage_condition_owner",
                target="project",
                due_at=cast(due, DateTime(timezone=True)),
                details=func.jsonb_build_object("view", "gates", "condition_id", item["id"].astext),
                **blocked(),
            )
        )
        .select_from(Project)
        .join(
            event,
            (event.project_id == Project.id)
            & (event.tenant_id == Project.tenant_id)
            & (event.revision == latest),
        )
        .join(rows, true())
        .where(
            Project.tenant_id == ctx.tenant_id,
            Project.status == "active",
            item["owner_id"].astext == str(ctx.requester_id),
            item["next_stage_id"].astext == current.op("->>")("id"),
            item["resolution"].astext.is_(None),
            due < func.current_date(),
        )
    )
    return (grant_join(query, Project, ctx),)
