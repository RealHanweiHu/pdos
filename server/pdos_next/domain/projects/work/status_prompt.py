"""Weekly status update by default: a prompt to the project owner (P252 item 2).

Every project the reader owns gets a `status_update_due` item in “要我决定” once five
working days have passed since its last named status update (or since the project was
created, when there is none). The item opens the status-update editor already filled
from recorded facts by the P239 rule draft, so publishing is one confirmation.

A deterministic system rule, never a model, and nothing is written: the item appears
when the time has passed and disappears as soon as an update is published. A project
whose owner has set an explicit cadence (`status_update_draft` rule, P65) is left to that
cadence and its "项目周报缺失" view, so the owner never gets the same reminder twice.
Working days are the Monday-to-Friday estimate (P41-10); the item says so.
"""

from sqlalchemy import String, and_, cast, func, literal, select

from pdos_next.core import models as registered_models  # noqa: F401 -- registry first
from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.projects.models import Project

from . import business_days
from .followup import QUEUE, blocked, grant_join, weekday_add
from .models import ProjectStatusUpdate

KIND = "status_update_due"
WORKDAYS = 5
REASON = (
    "距上次项目周报已超过 5 个工作日（没有更新时从项目建立算起；按周一至周五估算，"
    "未扣节假日与停线）。打开后草稿已按登记的事实填好，核对后确认一次即可发布。"
    "每周项目周报提醒，未经模型；设了项目周报周期的项目按周期办理。"
)


def queries(ctx, queue=None):
    """This caller's own projects that are due a status update; empty outside `decide`."""
    if queue is not None and queue != QUEUE:
        return ()
    zone = business_days.DEFAULT_TIMEZONE
    latest = (
        select(func.max(ProjectStatusUpdate.created_at))
        .where(
            ProjectStatusUpdate.tenant_id == Project.tenant_id,
            ProjectStatusUpdate.project_id == Project.id,
        )
        .scalar_subquery()
    )
    since = func.coalesce(latest, Project.created_at)
    due = weekday_add(since, WORKDAYS, zone)
    cadence = (
        select(literal(1))
        .select_from(
            func.public.project_status_cadence(Project.tenant_id, Project.id).table_valued(
                "rule_id"
            )
        )
        .exists()
    )
    query = select(
        *columns(
            key=literal(KIND + ":") + cast(Project.id, String),
            kind=KIND,
            queue=QUEUE,
            tenant_id=Project.tenant_id,
            source_id=Project.id,
            revision=Project.revision,
            category_id=Project.category_id,
            product_id=Project.product_id,
            project_id=Project.id,
            owner_id=Project.owner_id,
            visibility=Project.visibility,
            recorded_at=due,
            title="本周项目周报",
            reason=REASON,
            state="due",
            responsible_id=ctx.requester_id,
            responsibility="project_owner_status",
            target="project",
            due_at=due,
            details=func.jsonb_build_object(
                "view",
                "updates",
                "rule",
                KIND,
                "rule_label",
                "每周项目周报",
                "since_at",
                since,
                "workdays",
                WORKDAYS,
                "basis",
                business_days.BASIS,
                "basis_label",
                business_days.BASIS_LABEL,
                "timezone",
                zone,
                "model_calls",
                False,
            ),
            **blocked(),
        )
    ).where(
        and_(
            Project.tenant_id == ctx.tenant_id,
            # P251 item 9 (D821): to the weekly-report delegate instead, when one is named.
            func.coalesce(
                func.public.project_status_delegate(Project.tenant_id, Project.id),
                Project.owner_id,
            )
            == ctx.requester_id,
            Project.status == "active",
            due <= func.transaction_timestamp(),
            ~cadence,
        )
    )
    return (grant_join(query, Project, ctx),)
