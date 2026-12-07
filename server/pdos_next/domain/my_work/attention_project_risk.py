"""Open G0 risks the reader now follows up, projected without business writes (P258).

A G0 risk is one item of the project's issue list: its state and current assignee come from
the list's own ``update``/``close``/``reopen`` events. A linked task's progress is independent
of the risk's state. The G0 arrangement date remains a date; no promise or timezone is invented.
"""

from sqlalchemy import String, and_, case, cast, exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import aliased

from pdos_next.core import models as registered_models  # noqa: F401 -- ordinary native registry
from pdos_next.core.models import Grant
from pdos_next.domain.categories.preproject.models import ProjectOpenItem
from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.projects.models import Project, ProjectTrackingEntry


def queries(ctx, queue=None, *, project=Project):
    """Read the open G0 risks this reader is responsible for, in the decide queue."""
    if queue is not None and queue != "decide":
        return ()

    item = ProjectOpenItem
    event = aliased(ProjectTrackingEntry, name="risk_event")
    reassigned = aliased(ProjectTrackingEntry, name="risk_reassigned")

    def latest(alias, *where):
        return (
            select(alias)
            .where(alias.tenant_id == item.tenant_id, alias.open_item_id == item.id, *where)
            .order_by(alias.created_at.desc(), alias.id.desc())
            .limit(1)
        )

    last_state = (
        latest(event, event.kind.in_(("close", "reopen")))
        .with_only_columns(event.kind)
        .scalar_subquery()
    )
    with_assignee = (reassigned.kind == "update", reassigned.body.has_key("assignee_id"))
    assignee = cast(
        latest(reassigned, *with_assignee)
        .with_only_columns(reassigned.body["assignee_id"].astext)
        .scalar_subquery(),
        PgUUID(as_uuid=True),
    )
    was_reassigned = exists(latest(reassigned, *with_assignee).with_only_columns(reassigned.id))
    responsible = case((was_reassigned, assignee), else_=item.owner_id)
    query = (
        select(
            *columns(
                key=literal("project_risk:") + cast(item.id, String),
                kind="project_risk",
                queue="decide",
                tenant_id=item.tenant_id,
                source_id=item.id,
                version_id=item.id,
                revision=None,
                category_id=item.category_id,
                product_id=item.product_id,
                project_id=item.project_id,
                owner_id=project.owner_id,
                visibility=project.visibility,
                recorded_at=item.created_at,
                title=item.title,
                reason="立项时定下的风险由你跟进；处理完在项目的“问题”里关闭。",
                state=literal("open"),
                responsible_id=responsible,
                responsibility="g0_risk_followup",
                target="project",
                due_at=None,
                details=func.jsonb_build_object(
                    "view",
                    "issues",
                    "g0_due_date",
                    cast(item.due_date, String),
                    "decision_id",
                    cast(item.g0_decision_id, String),
                ),
                blocked_code=case((Grant.can_write.is_(True), None), else_="READ_ONLY"),
                blocked_message=case(
                    (Grant.can_write.is_(True), None),
                    else_="当前只有读取权限；请在原项目核对办理权限。",
                ),
                valid_until=Grant.expires_at,
            )
        )
        .select_from(item)
        .join(
            project,
            and_(
                project.tenant_id == item.tenant_id,
                project.category_id == item.category_id,
                project.product_id == item.product_id,
                project.id == item.project_id,
                project.g0_decision_id == item.g0_decision_id,
            ),
        )
        .outerjoin(
            Grant,
            and_(
                Grant.tenant_id == item.tenant_id,
                Grant.category_id == item.category_id,
                Grant.principal_id == ctx.requester_id,
                or_(
                    Grant.expires_at.is_(None),
                    Grant.expires_at > func.transaction_timestamp(),
                ),
            ),
        )
        .where(
            item.tenant_id == ctx.tenant_id,
            item.kind == "risk",
            responsible == ctx.requester_id,
            func.coalesce(last_state, "reopen") != "close",
        )
    )
    return (query,)
