"""Feedback history and fresh native choices in the caller's current scope."""

from sqlalchemy import or_, select

from pdos_next.core.models import Artifact
from pdos_next.core.service import require_access
from pdos_next.domain.builds.configurations.models import EngineeringConfiguration, ProcessRevision
from pdos_next.domain.builds.execution.models import BuildLot
from pdos_next.domain.projects.models import Project

from . import owner
from .models import FieldFeedbackCurrent, FieldFeedbackVersion, FieldResponseRecord


def workspace(s, ctx, pid, project_id=None):
    require_access(s, ctx, pid)
    if project_id is not None:
        owner.project(s, ctx, pid, project_id)
    query = select(FieldFeedbackCurrent).where(
        FieldFeedbackCurrent.tenant_id == ctx.tenant_id,
        FieldFeedbackCurrent.category_id == ctx.category_id,
        or_(FieldFeedbackCurrent.product_id == pid, FieldFeedbackCurrent.product_id.is_(None)),
    )
    if project_id:
        query = query.where(
            or_(
                FieldFeedbackCurrent.project_id == project_id,
                FieldFeedbackCurrent.project_id.is_(None),
            )
        )
    pointers = list(
        s.scalars(
            query.order_by(FieldFeedbackCurrent.created_at.desc(), FieldFeedbackCurrent.id).limit(
                50
            )
        )
    )
    version_ids = [pointer.version_id for pointer in pointers]
    versions_by_id = (
        {
            ver.id: ver
            for ver in s.scalars(
                select(FieldFeedbackVersion).where(
                    FieldFeedbackVersion.tenant_id == ctx.tenant_id,
                    FieldFeedbackVersion.category_id == ctx.category_id,
                    FieldFeedbackVersion.id.in_(version_ids),
                )
            )
        }
        if version_ids
        else {}
    )
    feedback_ids = [ver.feedback_id for ver in versions_by_id.values()]
    history_by_feedback: dict = {}
    responses_by_feedback: dict = {}
    if feedback_ids:
        for version in s.execute(
            select(
                FieldFeedbackVersion.id,
                FieldFeedbackVersion.feedback_id,
                FieldFeedbackVersion.revision,
                FieldFeedbackVersion.receipt_id,
                FieldFeedbackVersion.created_at,
            )
            .where(
                FieldFeedbackVersion.tenant_id == ctx.tenant_id,
                FieldFeedbackVersion.category_id == ctx.category_id,
                FieldFeedbackVersion.feedback_id.in_(feedback_ids),
            )
            .order_by(FieldFeedbackVersion.feedback_id, FieldFeedbackVersion.revision)
        ).all():
            history_by_feedback.setdefault(version.feedback_id, []).append(version)
        for response in s.scalars(
            select(FieldResponseRecord)
            .where(
                FieldResponseRecord.tenant_id == ctx.tenant_id,
                FieldResponseRecord.category_id == ctx.category_id,
                FieldResponseRecord.feedback_id.in_(feedback_ids),
            )
            .order_by(
                FieldResponseRecord.feedback_id,
                FieldResponseRecord.created_at,
                FieldResponseRecord.id,
            )
        ):
            responses_by_feedback.setdefault(response.feedback_id, []).append(response)
    from pdos_next.core.run_revert import reverted_receipt_ids

    reverted = reverted_receipt_ids(s, ctx.tenant_id, operations=("field.feedback.create",))
    feedbacks = []
    for pointer in pointers:
        row = owner.retained(s, ctx, versions_by_id.get(pointer.version_id))
        if row.receipt_id in reverted:
            continue
        value = owner.view(s, ctx, row)
        value["history"] = [
            {
                "version_id": str(version.id),
                "revision": version.revision,
                "receipt_id": str(version.receipt_id),
                "created_at": version.created_at.isoformat(),
            }
            for version in history_by_feedback.get(row.feedback_id, ())
        ]
        value["responses"] = [
            {
                **response.body,
                "id": str(response.id),
                "revision": response.revision,
                "receipt_id": str(response.receipt_id),
                "visibility": response.visibility,
                "created_at": response.created_at.isoformat(),
            }
            for response in responses_by_feedback.get(row.feedback_id, ())
        ]
        feedbacks.append(value)
    choices = {}
    for key, model, label in (
        ("engineering_configurations", EngineeringConfiguration, "name"),
        ("manufacturing_configurations", ProcessRevision, "name"),
        ("batches", BuildLot, "lot_label"),
        ("projects", Project, "name"),
    ):
        query = select(model).where(model.tenant_id == ctx.tenant_id, model.product_id == pid)
        choices[key] = (
            [
                {
                    "id": str(row.id),
                    "revision": row.revision,
                    label: getattr(row, label),
                    **(
                        {"engineering_configuration_id": str(row.engineering_configuration_id)}
                        if key == "manufacturing_configurations"
                        else {}
                    ),
                }
                for row in s.scalars(query.order_by(model.created_at.desc(), model.id).limit(100))
            ]
            if pid
            else []
        )
    choices["sources"] = [
        {
            "id": str(row.id),
            "revision": row.revision,
            "title": row.title,
            "content": row.content,
            "visibility": row.visibility,
            "status": row.status,
        }
        for row in s.scalars(
            select(Artifact)
            .where(
                Artifact.tenant_id == ctx.tenant_id,
                Artifact.category_id == ctx.category_id,
                or_(Artifact.product_id == pid, Artifact.product_id.is_(None)),
            )
            .order_by(Artifact.created_at.desc(), Artifact.id)
            .limit(100)
        )
    ]
    return {"feedbacks": feedbacks, "options": choices}
