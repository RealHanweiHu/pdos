"""Category-scoped personnel decisions through the named command bus (P277)."""

from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import case, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import aliased

from pdos_next.core.category_scope import category_scope
from pdos_next.core.models import Grant, Principal, UploadedOriginal, now
from pdos_next.errors import DomainError

from .models import ProfessionalGrant, ProfessionalGrantCurrent
from .schemas import RecordGrant, RevokeGrant
from .service import OPERATION_ROLES


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"approval_token"})


def requires_category_write(command):
    # Management authority comes from the category owner or tenant administrator.
    return False


def can_manage(s, ctx, scope):
    return (
        not ctx.run_id
        and not ctx.agent_run_id
        and ctx.actor_id == ctx.requester_id
        and s.scalar(
            text("SELECT public.professional_grant_manager(:tenant, :category)"),
            {"tenant": ctx.tenant_id, "category": scope.category_id},
        )
    )


def current_query():
    return (
        select(ProfessionalGrant)
        .select_from(ProfessionalGrant)
        .join(ProfessionalGrantCurrent, ProfessionalGrantCurrent.version_id == ProfessionalGrant.id)
    )


def validate(s, ctx, command, scope, payload):
    if scope.id is not None or not can_manage(s, ctx, scope):
        raise DomainError("FORBIDDEN_SCOPE", "仅租户管理员或本品类负责人本人可办理专业授权。", 403)
    if command.expected_revision != scope.revision:
        raise DomainError("VERSION_CONFLICT", "品类范围已变化，请刷新。")
    if isinstance(payload, RevokeGrant):
        row = s.scalar(
            current_query().where(
                ProfessionalGrant.tenant_id == ctx.tenant_id,
                ProfessionalGrant.category_id == ctx.category_id,
                ProfessionalGrant.series_id == payload.grant_id,
            )
        )
        if not row or row.state != "active" or row.revision != payload.expected_revision:
            raise DomainError("VERSION_CONFLICT", "授权版本已变化，请刷新。")
        return row
    if any(payload.role not in OPERATION_ROLES.get(op, ()) for op in payload.operations):
        raise DomainError("FORBIDDEN_SCOPE", "不能授予超出该专业的操作。", 403)
    if ctx.actor_id == payload.subject_id and not s.scalar(
        text("SELECT public.professional_grant_sole_manager(:tenant, :category)"),
        {"tenant": ctx.tenant_id, "category": scope.category_id},
    ):
        raise DomainError("FORBIDDEN_SCOPE", "本品类另有可办理授权的人员，请由其办理。", 403)
    member = s.execute(
        select(Grant, Principal)
        .join(Principal, Grant.principal_id == Principal.id)
        .where(
            Grant.tenant_id == ctx.tenant_id,
            Grant.category_id == scope.category_id,
            Principal.tenant_id == ctx.tenant_id,
            Principal.id == payload.subject_id,
            Principal.active,
            Principal.kind == "human",
        )
        .with_for_update(read=True)
    ).first()
    if not member or member.Grant.expires_at and member.Grant.expires_at <= now():
        raise DomainError("FORBIDDEN_SCOPE", "被授权人须为本品类的有效成员。", 403)
    if payload.evidence_ref:
        original = s.get(UploadedOriginal, payload.evidence_ref)
        if (
            not original
            or original.tenant_id != ctx.tenant_id
            or original.category_id != scope.category_id
            or original.visibility != "category"
        ):
            raise DomainError("SOURCE_UNAVAILABLE", "凭证原件须在本品类共享。", 403)


def preview_view(s, ctx, command, scope, payload):
    if isinstance(payload, RecordGrant):
        subject = payload.subject_id
        self_granted = subject == ctx.actor_id
    else:
        row = validate(s, ctx, command, scope, payload)
        subject = row.subject_id
        self_granted = row.self_granted
    return {
        "operation": command.operation,
        "subject_name": s.get(Principal, subject).name,
        "subject_id": str(subject),
        "decision": semantic(payload),
        "self_granted": self_granted,
    }


def apply_validated(s, ctx, command, scope, payload, previous):
    return (
        SimpleNamespace(
            id=previous.series_id if previous else uuid4(),
            revision=previous.revision + 1 if previous else 1,
            status="revoked" if previous else "active",
            action_result={
                "self_granted": previous.self_granted
                if previous
                else ctx.actor_id == payload.subject_id
            },
        ),
        "professional_grant",
        "category",
    )


def finalize_receipt(s, ctx, command, scope, payload, subject, receipt):
    try:
        s.execute(text("SELECT public.apply_professional_grant(:receipt)"), {"receipt": receipt.id})
    except ProgrammingError as exc:
        if getattr(exc.orig, "sqlstate", None) != "42501":
            raise
        raise DomainError("FORBIDDEN_SCOPE", "专业授权管理权限已变化，请刷新。", 403) from exc


def listing(s, ctx):
    scope = category_scope(s, ctx)
    version = ProfessionalGrant
    issued = aliased(ProfessionalGrant)
    grantor, signer = aliased(Principal), aliased(Principal)
    rows = (
        s.execute(
            current_query()
            .join(issued, issued.id == version.series_id)
            .join(Principal, Principal.id == version.subject_id)
            .join(grantor, grantor.id == issued.granted_by)
            .join(signer, signer.id == version.granted_by)
            .with_only_columns(
                version.series_id.label("id"),
                version.revision,
                version.subject_id,
                Principal.name.label("subject_name"),
                version.role,
                version.kind,
                version.operations,
                version.purposes,
                version.valid_from,
                version.valid_until,
                version.state,
                issued.granted_by,
                issued.self_granted,
                grantor.name.label("granted_by_name"),
                issued.created_at.label("granted_at"),
                issued.reason,
                version.evidence_ref,
                version.receipt_id,
                case((version.state == "revoked", signer.name)).label("revoked_by_name"),
                case((version.state == "revoked", version.created_at)).label("revoked_at"),
                case((version.state == "revoked", version.reason)).label("revoked_reason"),
            )
            .where(version.tenant_id == ctx.tenant_id, version.category_id == scope.category_id)
            .order_by(Principal.name, version.role, version.kind, version.series_id)
        )
        .mappings()
        .all()
    )
    return {
        "category_revision": scope.revision,
        "can_manage": can_manage(s, ctx, scope),
        "grants": rows,
    }
