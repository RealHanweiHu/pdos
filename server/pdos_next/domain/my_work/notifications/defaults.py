"""The tenant's notification defaults (P41-9, D391).

Two values a tenant may change from the P41-9 defaults: the merge window (changes to the
same subject within it become one notification, 10 minutes by default) and 小Pai's
mention cooldown (the same object and reason reaches a person once per that many
working days of the tenant's factory calendar, 1 by default). Everyone in the tenant
reads them through ``notification_defaults()``; only an active human tenant
administrator acting for themself saves a new version, as with the working calendar.
This is tenant configuration, not a business command, so it carries no AI write tier.
"""

from uuid import UUID, uuid4

from pydantic import Field
from sqlalchemy import select, text

from pdos_next.core.models import Principal, now
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from .models import TenantNotificationDefault

_CACHE = "notification_defaults"


class NotificationDefaultsSave(StrictModel):
    merge_window_minutes: int = Field(ge=1, le=1440, strict=True)
    mention_cooldown_days: int = Field(ge=1, le=5, strict=True)
    reason: str = Field(min_length=1, max_length=200)
    expected_revision: int = Field(ge=0, strict=True)
    request_key: UUID


def current(s, tenant_id) -> dict:
    """The tenant's current values, read once per transaction."""
    cached = s.info.get(_CACHE)
    if cached and cached[0] == tenant_id:
        return cached[1]
    row = (
        s.execute(text("SELECT * FROM notification_defaults(:t)"), {"t": tenant_id})
        .mappings()
        .one()
    )
    value = {
        "merge_window_seconds": row["merge_window_seconds"],
        "mention_cooldown_days": row["mention_cooldown_days"],
        "revision": row["revision"],
    }
    s.info[_CACHE] = (tenant_id, value)
    return value


def merge_window_seconds(s, tenant_id) -> int:
    return current(s, tenant_id)["merge_window_seconds"]


def _can_manage(s) -> bool:
    return bool(s.scalar(text("SELECT public.account_administrator()")))


def view(s, ctx) -> dict:
    value = current(s, ctx.tenant_id)
    latest = s.scalar(
        select(TenantNotificationDefault)
        .where(TenantNotificationDefault.tenant_id == ctx.tenant_id)
        .order_by(TenantNotificationDefault.revision.desc())
        .limit(1)
    )
    author = (
        s.scalar(
            select(Principal.name).where(
                Principal.tenant_id == ctx.tenant_id, Principal.id == latest.author_id
            )
        )
        if latest
        else None
    )
    return {
        "merge_window_minutes": value["merge_window_seconds"] // 60,
        "mention_cooldown_days": value["mention_cooldown_days"],
        "revision": value["revision"],
        "is_default": latest is None,
        "reason": latest.reason if latest else None,
        "updated_at": latest.created_at.isoformat() if latest else None,
        "updated_by": (
            {"id": str(latest.author_id), "name": author} if latest else None
        ),
        "can_manage": _can_manage(s) and not (ctx.run_id or ctx.agent_run_id)
        and ctx.actor_id == ctx.requester_id,
        "cooldown_basis": "按租户工厂日历的工作日计算；未设日历时按周一至周五（北京时间）估算",
    }


def save(s, ctx, data: NotificationDefaultsSave) -> dict:
    s.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"notification_defaults:{ctx.tenant_id}"},
    )
    if ctx.run_id or ctx.agent_run_id or ctx.actor_id != ctx.requester_id or not _can_manage(s):
        raise DomainError("ADMINISTRATOR_REQUIRED", "通知缺省值须由租户管理员本人维护。", 403)
    reason = data.reason.strip()
    if not reason:
        raise DomainError("VALIDATION_FAILED", "请写明修改原因。", 422)
    fingerprint = digest(
        {
            "merge_window_minutes": data.merge_window_minutes,
            "mention_cooldown_days": data.mention_cooldown_days,
            "reason": reason,
            "expected_revision": data.expected_revision,
        }
    )
    existing = s.scalar(
        select(TenantNotificationDefault).where(
            TenantNotificationDefault.tenant_id == ctx.tenant_id,
            TenantNotificationDefault.request_key == data.request_key,
        )
    )
    if existing is not None:
        if existing.request_sha256 != fingerprint or existing.author_id != ctx.actor_id:
            raise DomainError("IDEMPOTENCY_CONFLICT", "同一请求编号已用于不同的修改。", 409)
        return view(s, ctx)
    if current(s, ctx.tenant_id)["revision"] != data.expected_revision:
        raise DomainError("VERSION_CONFLICT", "通知缺省值已被别人修改，请刷新后再改。", 409)
    s.add(
        TenantNotificationDefault(
            id=uuid4(),
            tenant_id=ctx.tenant_id,
            created_at=now(),
            revision=data.expected_revision + 1,
            merge_window_minutes=data.merge_window_minutes,
            mention_cooldown_days=data.mention_cooldown_days,
            reason=reason,
            author_id=ctx.actor_id,
            request_key=data.request_key,
            request_sha256=fingerprint,
        )
    )
    s.flush()
    s.info.pop(_CACHE, None)
    return view(s, ctx)
