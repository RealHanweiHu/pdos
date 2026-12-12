"""Category member revocation, the member list and the 小Pai access reading (确认稿 P125、P136).

Granting stays in ``category_scope.grant_member``. Both are the category owner's own
named T2 decision; 小Pai can never grant or revoke.
"""

from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import func, select

from pdos_next.core.accounts.management import named_administrator
from pdos_next.core.category_scope import active_xiaopai_id, advance_member_revision, category_scope
from pdos_next.core.contracts import StrictModel
from pdos_next.core.models import (
    Audit,
    Category,
    Grant,
    Outbox,
    Principal,
    Receipt,
    RequestKey,
    now,
)
from pdos_next.core.service import digest, receipt_view
from pdos_next.errors import DomainError


class MemberRevoke(StrictModel):
    principal_id: UUID
    expected_revision: int = Field(gt=0)
    idempotency_key: str = Field(min_length=8, max_length=160)
    decision: Literal["批准"]


def _owner(s, ctx):
    from pdos_next.core.database import require_context

    require_context(s, ctx)
    category = s.get(Category, ctx.category_id)
    actor = s.get(Principal, ctx.actor_id)
    if (
        not category
        or not actor
        or actor.kind != "human"
        or not actor.active
        or (category.owner_id != actor.id and not named_administrator(s, ctx))
        or ctx.run_id
        or ctx.agent_run_id
        or ctx.actor_id != ctx.requester_id
    ):
        raise DomainError(
            "NAMED_DECISION_REQUIRED", "须品类负责人或租户管理员本人办理成员授权。", 403
        )
    return category


def revoke_member(s, ctx, data):
    """Expire a member's grant now; the row stays as history and can be granted again."""
    category = _owner(s, ctx)
    semantic = digest(data.model_dump(mode="json"))
    prior = s.scalar(
        select(RequestKey).where(
            RequestKey.actor_id == ctx.actor_id, RequestKey.key == data.idempotency_key
        )
    )
    if prior:
        if prior.digest != semantic:
            raise DomainError("DUPLICATE_INTENT_CONFLICT", "请求编号已绑定其他内容。")
        return receipt_view(s.get(Receipt, prior.receipt_id))
    category = s.scalar(select(Category).where(Category.id == category.id).with_for_update())
    if category.revision != data.expected_revision:
        raise DomainError("VERSION_CONFLICT", "品类成员范围已变化，请刷新后再收回。")
    if data.principal_id == category.owner_id:
        raise DomainError("VALIDATION_FAILED", "不能收回品类负责人本人的授权。", 422)
    at = now()
    grant = s.scalar(
        select(Grant)
        .where(Grant.category_id == category.id, Grant.principal_id == data.principal_id)
        .with_for_update()
    )
    if grant is None or (grant.expires_at is not None and grant.expires_at <= at):
        raise DomainError("NOT_FOUND", "该成员在本品类没有有效授权。", 404)
    grant.expires_at = at
    grant.access_epoch += 1
    advance_member_revision(s, ctx, category)
    receipt = Receipt(
        tenant_id=ctx.tenant_id,
        category_id=category.id,
        product_id=None,
        command_id=uuid4(),
        actor_id=ctx.actor_id,
        requester_id=ctx.requester_id,
        operation="category.member.revoke",
        subject_type="category",
        subject_id=category.id,
        subject_revision=category.revision,
        visibility="category",
        request_digest=semantic,
        intent_digest=digest(["category.member.revoke", category.id, semantic]),
        result={
            "member_id": str(data.principal_id),
            "revoked_at": at.isoformat(),
            "decision": "批准",
            "decided_by": str(ctx.actor_id),
            "tier": "T2",
        },
    )
    s.add(receipt)
    s.flush()
    s.add_all(
        [
            Audit(
                tenant_id=ctx.tenant_id,
                category_id=category.id,
                receipt_id=receipt.id,
                actor_id=ctx.actor_id,
                operation=receipt.operation,
            ),
            Outbox(
                tenant_id=ctx.tenant_id,
                category_id=category.id,
                receipt_id=receipt.id,
                actor_id=ctx.actor_id,
                type="category.member_revoked",
                subject_id=category.id,
                subject_revision=category.revision,
                correlation_id=receipt.command_id,
            ),
            RequestKey(
                tenant_id=ctx.tenant_id,
                category_id=category.id,
                actor_id=ctx.actor_id,
                key=data.idempotency_key,
                digest=semantic,
                receipt_id=receipt.id,
            ),
        ]
    )
    s.flush()
    return receipt_view(receipt)


def xiaopai_access(s, ctx):
    """Whether 小Pai may work in this category, and whether the reader may change that."""
    scope = category_scope(s, ctx)
    writer = active_xiaopai_id(s, ctx.tenant_id)
    grant = (
        s.scalar(
            select(Grant).where(
                Grant.category_id == scope.category_id, Grant.principal_id == writer
            )
        )
        if writer
        else None
    )
    at = now()
    granted = bool(grant and (grant.expires_at is None or grant.expires_at > at))
    actor = s.get(Principal, ctx.actor_id)
    return {
        "xiaopai_id": str(writer) if writer else None,
        "granted": granted,
        "can_write": bool(granted and grant.can_write),
        "expires_at": grant.expires_at.isoformat() if granted and grant.expires_at else None,
        "category_revision": scope.revision,
        "can_manage": bool(
            writer
            and actor
            and actor.kind == "human"
            and (scope.owner_id == actor.id or named_administrator(s, ctx))
            and not ctx.run_id
            and not ctx.agent_run_id
            and ctx.actor_id == ctx.requester_id
        ),
    }


def members(s, ctx):
    """Current category members and candidates available to a named manager (P136, P277).

    Reading needs a current category grant. The category owner and named tenant administrators
    can choose from other active people in the tenant.
    """
    scope = category_scope(s, ctx)
    at = now()
    actor = s.get(Principal, ctx.actor_id)
    can_manage = bool(
        actor
        and actor.kind == "human"
        and (scope.owner_id == actor.id or named_administrator(s, ctx))
        and not ctx.run_id
        and not ctx.agent_run_id
        and ctx.actor_id == ctx.requester_id
    )
    rows = s.execute(
        select(Principal, Grant)
        .join(
            Grant,
            (Grant.tenant_id == Principal.tenant_id) & (Grant.principal_id == Principal.id),
        )
        .where(
            Principal.tenant_id == ctx.tenant_id,
            Principal.kind == "human",
            Principal.active.is_(True),
            Grant.category_id == scope.category_id,
        )
        .order_by(Principal.name, Principal.id)
    ).all()
    current = [
        (person, grant)
        for person, grant in rows
        if grant.expires_at is None or grant.expires_at > at
    ]
    held = {person.id for person, _ in current}
    candidates = (
        s.scalars(
            select(Principal)
            .where(
                Principal.tenant_id == ctx.tenant_id,
                Principal.kind == "human",
                Principal.active.is_(True),
                Principal.id.notin_(held) if held else Principal.id.is_not(None),
            )
            .order_by(Principal.name, Principal.id)
        ).all()
        if can_manage
        else []
    )
    return {
        "category_revision": scope.revision,
        "can_manage": can_manage,
        "members": [
            {
                "id": str(person.id),
                "name": person.name,
                "owner": person.id == scope.owner_id,
                "can_write": grant.can_write,
                "product_manager": grant.product_manager,
                "expires_at": grant.expires_at.isoformat() if grant.expires_at else None,
            }
            for person, grant in sorted(
                current, key=lambda row: (row[0].id != scope.owner_id, row[0].name)
            )
        ],
        "candidates": [{"id": str(person.id), "name": person.name} for person in candidates],
    }


def member_impact(s, ctx, principal_id):
    """What removing or narrowing one member's grant would disturb (D674).

    Owner-only read, shown in the confirmation before the named decision. Scan
    receipts are bound to the requester's grant (id, write flag, expiry, access
    epoch), so revoking a member, or changing their write flag, leaves every file
    whose current scan they requested unusable as a source for everyone until it
    is scanned again; re-granting does not restore it. Counts follow the owner's own
    visibility: a member's private originals are theirs alone and not counted.
    """
    from pdos_next.core.models import OriginalScanRequest, OriginalSecurity, UploadedOriginal
    from pdos_next.domain.projects.models import Project
    from pdos_next.domain.projects.team.models import ProjectMember
    from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion

    category = _owner(s, ctx)
    files = s.scalars(
        select(UploadedOriginal.filename)
        .join(
            OriginalSecurity,
            (OriginalSecurity.original_id == UploadedOriginal.id)
            & (OriginalSecurity.tenant_id == UploadedOriginal.tenant_id),
        )
        .join(OriginalScanRequest, OriginalScanRequest.id == OriginalSecurity.current_request_id)
        .where(
            UploadedOriginal.tenant_id == ctx.tenant_id,
            UploadedOriginal.category_id == category.id,
            UploadedOriginal.visibility != "private",
            OriginalSecurity.source_state == "active",
            OriginalSecurity.disposition == "active",
            OriginalScanRequest.requester_id == principal_id,
        )
        .order_by(UploadedOriginal.filename)
    ).all()
    projects = s.scalars(
        select(Project.name)
        .join(ProjectMember, ProjectMember.project_id == Project.id)
        .where(
            Project.tenant_id == ctx.tenant_id,
            Project.category_id == category.id,
            ProjectMember.principal_id == principal_id,
            ProjectMember.left_at.is_(None),
        )
        .order_by(Project.name)
    ).all()
    open_tasks = s.scalar(
        select(func.count())
        .select_from(WorkTaskCurrent)
        .join(WorkTaskVersion, WorkTaskVersion.id == WorkTaskCurrent.version_id)
        .where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.category_id == category.id,
            WorkTaskCurrent.state.in_(("assigned", "accepted", "in_progress", "submitted")),
            WorkTaskVersion.body["assignee_id"].astext == str(principal_id),
        )
    )
    return {
        "principal_id": str(principal_id),
        "shared_originals": list(files),
        "projects": list(dict.fromkeys(projects)),
        "open_tasks": int(open_tasks or 0),
    }


RECENT_ACCESS_DAYS = 14


def recent_access_for(s, ctx, grant):
    """D667: who gave me this category, when and with what, if it happened lately.

    Read inside the category's own scope; nothing here is a notification row, since a
    category grant has no project to hang one on. Old or expired grants return None.
    """
    from datetime import timedelta

    from pdos_next.core.models import Receipt

    at = now()
    if grant.expires_at is not None and grant.expires_at <= at:
        return None
    receipt = s.scalar(
        select(Receipt)
        .where(
            Receipt.tenant_id == ctx.tenant_id,
            Receipt.category_id == grant.category_id,
            Receipt.operation == "category.member.grant",
            Receipt.result["member_id"].astext == str(ctx.requester_id),
            Receipt.created_at >= at - timedelta(days=RECENT_ACCESS_DAYS),
        )
        .order_by(Receipt.created_at.desc())
        .limit(1)
    )
    category = s.get(Category, grant.category_id)
    if receipt is None or category is None or receipt.actor_id == ctx.requester_id:
        return None
    by = s.get(Principal, receipt.actor_id)
    return {
        "category_id": str(category.id),
        "category_name": category.name,
        "granted_by": by.name if by else None,
        "granted_at": receipt.created_at.isoformat(),
        "can_write": grant.can_write,
        "product_manager": grant.product_manager,
    }
