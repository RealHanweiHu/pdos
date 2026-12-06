"""“品类还没有研发流程模板” for tenant administrators (P254 item 3).

A category in which no new-product process template was ever published (or retired) leaves
G0-approved projects without a framework, so 小Pai cannot draft their plans. Each active
tenant administrator who may write in that category sees one item in “要我决定”; it opens that
category's template settings, which lead with the template the category's own name and purpose
point to (`recommend`), and one click publishes it. Read only, no model; it leaves as soon as a
version is published. A retired template is a deliberate choice and is not nagged about.
"""

from sqlalchemy import String, and_, cast, exists, func, literal, or_, select

from pdos_next.agent.session.models import TenantAdministrator
from pdos_next.core import models as registered_models  # noqa: F401 -- registry first
from pdos_next.core.models import Category, Grant
from pdos_next.domain.my_work.attention_common import columns

from .models import FrameworkRevision

KIND = "process_template_missing"
QUEUE = "decide"
REASON = (
    "这个品类还没有发布研发流程模板：立项批准后的项目不会固定流程，小Pai 也不会为它生成计划。"
    "打开后可以一键启用小Pai 按品类推荐的模板，之后随时可以调整。确定性提醒，未经模型。"
)


def queries(ctx, queue=None):
    if queue is not None and queue != QUEUE:
        return ()
    published = exists().where(
        FrameworkRevision.tenant_id == Category.tenant_id,
        FrameworkRevision.category_id == Category.id,
        FrameworkRevision.project_type == "new_product",
        FrameworkRevision.state != "draft",
    )
    administrator = exists().where(
        TenantAdministrator.tenant_id == ctx.tenant_id,
        TenantAdministrator.principal_id == ctx.requester_id,
        TenantAdministrator.active.is_(True),
    )
    query = (
        select(
            *columns(
                key=literal(KIND + ":") + cast(Category.id, String),
                kind=KIND,
                queue=QUEUE,
                tenant_id=Category.tenant_id,
                source_id=Category.id,
                revision=Category.revision,
                category_id=Category.id,
                recorded_at=Category.created_at,
                title=literal("启用研发流程模板：") + Category.name,
                reason=REASON,
                state="missing",
                responsible_id=ctx.requester_id,
                responsibility="tenant_administrator",
                target="category",
                details=func.jsonb_build_object(
                    "view", "process_template",
                    "rule", KIND,
                    "rule_label", "研发流程模板缺失",
                    "model_calls", False,
                ),
            )
        )
        .join(
            Grant,
            and_(
                Grant.tenant_id == Category.tenant_id,
                Grant.category_id == Category.id,
                Grant.principal_id == ctx.requester_id,
                Grant.can_write.is_(True),
                or_(Grant.expires_at.is_(None), Grant.expires_at > func.transaction_timestamp()),
            ),
        )
        .where(
            Category.tenant_id == ctx.tenant_id,
            Category.status == "active",
            administrator,
            ~published,
        )
    )
    return (query,)
