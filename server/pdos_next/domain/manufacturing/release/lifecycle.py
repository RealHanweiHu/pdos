"""Retain the signed version and append one named terminal disposition."""

from uuid import uuid4

from sqlalchemy import select

from pdos_next.core.models import now
from pdos_next.domain.builds.professional_authority import service as professional
from pdos_next.domain.manufacturing.baseline.models import PreparationCurrent, PreparationVersion
from pdos_next.domain.manufacturing.baseline.publication_models import (
    ManufacturingBaselinePublication,
    ManufacturingBaselinePublicationCurrent,
)
from pdos_next.domain.named_records import service as records
from pdos_next.domain.projects.work.rules import require

from .models import ReleaseDecision, ReleaseDisposition, ReleasePackage, ReleasePackageCurrent

TARGETS = {
    "release_package": (ReleasePackage, ReleasePackageCurrent),
    "release_decision": (ReleaseDecision, None),
    "manufacturing_baseline": (PreparationVersion, PreparationCurrent),
    "manufacturing_publication": (
        ManufacturingBaselinePublication,
        ManufacturingBaselinePublicationCurrent,
    ),
}


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"approval_token"})


def disposition(s, ctx, pid, kind, identity):
    return s.scalar(
        select(ReleaseDisposition).where(
            ReleaseDisposition.tenant_id == ctx.tenant_id,
            ReleaseDisposition.product_id == pid,
            ReleaseDisposition.target_kind == kind,
            ReleaseDisposition.target_id == identity,
        )
    )


def view(entry):
    return {
        "state": entry.status,
        "actor_id": str(entry.actor_id),
        "reason": entry.reason,
        "receipt_id": str(entry.receipt_id),
        "recorded_at": entry.created_at.isoformat(),
    }


def require_active(s, ctx, pid, kind, identity):
    require(
        disposition(s, ctx, pid, kind, identity) is None,
        "该固定版本已撤回或退役，请选择有效版本。",
        "INVALID_STATE",
    )


def validate(s, ctx, command, product, payload):
    records.human_only(s, ctx)
    require(product.revision == command.expected_revision, "型号版本已变。", "VERSION_CONFLICT")
    project = records.project(s, ctx, product.id, payload.project_id)
    model, pointer = TARGETS[payload.kind]
    # Immutable target rows grant SELECT only. command_scope holds the product write lock.
    row = s.scalar(
        select(model).filter_by(
            tenant_id=ctx.tenant_id, product_id=product.id, project_id=project.id, id=payload.id
        )
    )
    require(
        row is not None
        and (payload.kind != "manufacturing_baseline" or row.kind == payload.kind)
        and (row.visibility != "private" or row.owner_id == ctx.requester_id),
        "固定记录不在当前可读范围。",
        "FORBIDDEN_SCOPE",
        403,
    )
    require(row.revision == payload.revision, "固定版本不符。", "VERSION_CONFLICT")
    authority = None
    if ctx.requester_id != getattr(row, "actor_id", row.owner_id):
        if payload.kind in {"release_decision", "manufacturing_publication"}:
            authority = professional.assess(
                s,
                ctx,
                product.id,
                project.id,
                row.operation,
                row.purpose,
                now(),
                write=True,
            )
            require(
                authority["authorized"]
                and getattr(row, "discipline", "manufacturing") in authority["roles"],
                "已发布记录须由原签署人或同专业有资格的人员处置。",
                "QUALIFICATION_REQUIRED",
                403,
            )
        else:
            require(
                ctx.requester_id == project.owner_id,
                "须由项目负责人或原办理人处置。",
                "FORBIDDEN_SCOPE",
                403,
            )
    if pointer is not None:
        current = s.scalar(
            select(pointer)
            .filter_by(
                tenant_id=ctx.tenant_id,
                product_id=product.id,
                project_id=project.id,
                version_id=row.id,
                revision=row.revision,
            )
            .with_for_update()
        )
        require(current is not None, "须对系列的当前版本办理。", "VERSION_CONFLICT")
    require_active(s, ctx, product.id, payload.kind, row.id)
    return row, authority


def preview_view(s, ctx, command, product, payload):
    _, authority = validate(s, ctx, command, product, payload)
    return {
        **semantic(payload),
        "write_tier": "T2",
        "state": "withdrawn" if payload.action == "withdraw" else "retired",
        **({"authority": authority} if authority else {}),
    }


def apply_validated(s, ctx, command, product, payload, validated):
    target, _ = validated
    row = ReleaseDisposition(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        project_id=target.project_id,
        product_id=product.id,
        target_kind=payload.kind,
        target_id=target.id,
        target_revision=target.revision,
        visibility=target.visibility,
        owner_id=target.owner_id,
        actor_id=ctx.requester_id,
        reason=payload.reason,
        status="withdrawn" if payload.action == "withdraw" else "retired",
        receipt_id=uuid4(),
    )
    row.prepared_receipt_id = row.receipt_id
    row.action_result = {
        "target_id": str(target.id),
        "target_revision": target.revision,
        "kind": payload.kind,
        "state": row.status,
        "reason": payload.reason,
    }
    s.add(row)
    return row, "release_disposition", target.visibility
