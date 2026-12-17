"""P290 / D1010: withdraw a published weekly report.

The person who published it, or the project's current owner, withdraws it in person with a
reason. The withdrawal is its own receipted fact; the database marks the report in the same
transaction (``project_status_updates.withdrawn_at``) and no reader treats it as the latest
report afterwards. The text stays in the project's history, marked as withdrawn. A report a
rule published on schedule is withdrawn the same way.
"""

from uuid import UUID

from sqlalchemy import select

from pdos_next.domain.categories.preproject.access import human
from pdos_next.errors import DomainError

from . import owner, rules
from .models import ProjectStatusUpdate, ProjectStatusWithdrawal
from .schemas import StatusWithdrawPayload

OPERATION = "work.status_update.withdraw"
category_lifecycle_fence = True


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token"})


def may_withdraw(actor_id, update, project):
    return actor_id in {update.actor_id, project.owner_id}


def validate(s, ctx, command, product, payload: StatusWithdrawPayload):
    human(s, ctx)
    project = owner.project(s, ctx, product.id, payload.project_id, lock=True)
    update = s.scalar(
        select(ProjectStatusUpdate).where(
            ProjectStatusUpdate.tenant_id == ctx.tenant_id,
            ProjectStatusUpdate.product_id == product.id,
            ProjectStatusUpdate.project_id == project.id,
            ProjectStatusUpdate.id == payload.status_update_id,
        )
    )
    rules.require(update is not None, "这份周报不存在或当前不可读。", "FORBIDDEN_SCOPE", 403)
    rules.require(
        may_withdraw(ctx.requester_id, update, project),
        "周报由发布人本人或当前项目负责人撤回。",
        "FORBIDDEN_SCOPE",
        403,
    )
    rules.require(
        project.status != "closed", "项目已关闭，历史周报不再改动。", "INVALID_STATE"
    )
    rules.require(
        update.withdrawn_at is None, "这份周报已经撤回，请刷新。", "VERSION_CONFLICT"
    )
    rules.require(
        command.expected_revision == product.revision, "型号范围版本已变化。", "VERSION_CONFLICT"
    )
    return project, update


def preview_view(s, ctx, command, product, payload):
    project, update = validate(s, ctx, command, product, payload)
    return {
        "operation": command.operation,
        **semantic(payload),
        "project_name": project.name,
        "published_at": update.created_at.isoformat(),
        "published_by": str(update.actor_id),
        "effect": (
            "撤回这份周报：原文留在历史里并标明已撤回，"
            "项目概览、看板、收件箱和小Pai 不再把它当作最近一次周报。"
        ),
    }


def apply_validated(s, ctx, command, product, payload, validated):
    project, update = validated
    row = ProjectStatusWithdrawal(
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=product.id,
        project_id=project.id,
        status_update_id=update.id,
        actor_id=ctx.requester_id,
        visibility=update.visibility,
        reason=payload.reason,
    )
    s.add(row)
    s.flush([row])
    # The mark is written by the database, not by this session.
    s.expire(update)
    row.action_result = {"project_id": str(project.id), "status_update_id": str(update.id)}
    return row, "project_status_withdrawal", update.visibility


def refuse_replay(s, receipt):
    """Neither the original request nor the same text again hands back a withdrawn report."""
    if receipt.operation != "work.status_update.create":
        return
    update = s.get(ProjectStatusUpdate, UUID(str(receipt.subject_id)))
    if update is not None and update.withdrawn_at is not None:
        raise DomainError(
            "VERSION_CONFLICT", "这份周报已经撤回，不能原样再发。请修改内容后发布。"
        )
