from uuid import uuid4

from sqlalchemy import select

from pdos_next.core.models import Artifact, now
from pdos_next.core.source_current import direct_source_basis
from pdos_next.domain.builds.configurations.models import EngineeringConfiguration
from pdos_next.domain.named_records import service as records
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.work.rules import require

from .models import CertificateCurrent, CertificateVersion


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token"})


def validate(s, ctx, command, product, payload):
    records.human_only(s, ctx)
    require(command.expected_revision == product.revision, "型号版本已变化。", "VERSION_CONFLICT")
    project = records.project(s, ctx, product.id, payload.project_id)
    require(project.status == "active", "请选择本型号的在办项目登记或续登证书。")
    pointer = previous = None
    if payload.certificate:
        pointer, previous = records.current(
            s,
            ctx,
            product.id,
            payload.certificate.id,
            CertificateVersion,
            CertificateCurrent,
            lock=True,
        )
        records.expect(previous, payload.certificate.revision, "证书")
        require(
            (previous.market, previous.scheme) == (payload.market, payload.scheme),
            "证书的市场或认证方案已变化。",
            "FIXED_REFERENCE_MISMATCH",
        )

    private = project.visibility != "category"
    for ref in payload.configurations:
        row = s.get(EngineeringConfiguration, ref.id)
        require(
            row is not None
            and row.tenant_id == ctx.tenant_id
            and row.product_id == product.id
            and row.revision == ref.revision,
            "请固定本型号的工程配置版本。",
            "FIXED_REFERENCE_MISMATCH",
        )
        private |= row.visibility != "category"
    for ref in payload.reports:
        row = s.get(Artifact, ref.id)
        require(
            row is not None and row.original_id is not None,
            "检测报告须为已上传的原件。",
            "VALIDATION_FAILED",
        )
        private |= row.visibility != "category"
    basis, _ = direct_source_basis(s, ctx, product, payload.reports, command.source_read_set)
    visibility = previous.visibility if previous else ("private" if private else "category")
    require(
        not private or visibility == "private", "共享证书不能引用受限资料。", "FORBIDDEN_SCOPE", 403
    )
    body = semantic(payload)
    body.pop("certificate")
    body.update(
        model_revision=product.revision,
        revision=previous.revision + 1 if previous else 1,
        source_basis=basis,
    )
    scope = dict(
        project_id=project.id,
        market=payload.market,
        scheme=payload.scheme,
        owner_id=previous.owner_id if previous else ctx.actor_id,
        visibility=visibility,
    )
    return pointer, previous, scope, body


def preview_view(s, ctx, command, product, payload):
    _, previous, _, body = validate(s, ctx, command, product, payload)
    return {
        "operation": command.operation,
        "before": previous.body if previous else None,
        "after": body,
    }


def apply_validated(s, ctx, command, product, payload, value):
    pointer, previous, scope, body = value
    review = {
        "operation": command.operation,
        "before": previous.body if previous else None,
        "after": body,
    }
    if pointer is not None:
        pointer.project_id = scope["project_id"]
    row = records.write(
        s,
        ctx,
        command,
        product,
        payload,
        versions=CertificateVersion,
        currents=CertificateCurrent,
        scope=scope,
        previous=previous,
        pointer=pointer,
        action="revise" if previous else "create",
        body={**body, "record_id": str(previous.record_id if previous else uuid4())},
        at=now(),
        review=review,
        semantic=semantic,
        sources=body["reports"],
        extra={"valid_until": payload.valid_until},
    )
    row.action_result = {"certificate_id": str(row.record_id), "state": row.state}
    return row, "product_certificate", row.visibility


def finalize_receipt(s, ctx, command, product, payload, subject, receipt):
    records.bind(subject, receipt, "证书")


def listing(s, ctx, pid):
    rows = s.scalars(
        select(CertificateVersion)
        .join(CertificateCurrent, CertificateCurrent.version_id == CertificateVersion.id)
        .where(CertificateVersion.tenant_id == ctx.tenant_id, CertificateVersion.product_id == pid)
        .order_by(
            CertificateVersion.market, CertificateVersion.scheme, CertificateVersion.record_id
        )
    )
    active = s.execute(
        select(Project.id, Project.name)
        .where(
            Project.tenant_id == ctx.tenant_id,
            Project.product_id == pid,
            Project.status == "active",
        )
        .order_by(Project.name, Project.id)
    )
    at = now()
    return {
        "active_projects": [{"id": str(identity), "name": name} for identity, name in active],
        "items": [
            {
                **{k: v for k, v in row.body.items() if k != "source_basis"},
                "id": str(row.record_id),
                "version_id": str(row.id),
                "receipt_id": str(row.receipt_id),
                "recorded_at": row.created_at.isoformat(),
                "effective_state": "expired"
                if row.state == "granted" and row.valid_until <= at
                else row.state,
            }
            for row in rows
        ],
    }
