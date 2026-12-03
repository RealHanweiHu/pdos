"""P123 same-content professional review and owner-signed T2 specification freeze."""

import logging
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select, text

from pdos_next.domain.categories.preproject.access import human
from pdos_next.domain.categories.preproject.baseline import publication_digest, validate_sources
from pdos_next.domain.categories.preproject.proposal_views import maturity
from pdos_next.domain.projects.npi.models import FrameworkRevision
from pdos_next.domain.projects.npi.planning import assignments, current_definition
from pdos_next.domain.projects.npi.rules import Framework
from pdos_next.domain.projects.service import _project
from pdos_next.domain.projects.work.rules import require
from pdos_next.errors import DomainError

from .freeze_models import DefinitionSignoff
from .freeze_schemas import PublishPayload, ReviewPayload  # noqa: F401

logger = logging.getLogger(__name__)

REVIEW = "product.definition.review"
PUBLISH = "product.definition.publish"
category_lifecycle_fence = True


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token", "approval_token"})


def material(s, ctx, product_id, project_id, *, lock=False):
    if lock:
        from pdos_next.domain.projects.work.owner import project as lock_project

        lock_project(s, ctx, product_id, project_id, lock=True)
    project, link, _ = _project(s, ctx, product_id, project_id)
    row, view = current_definition(s, ctx, product_id, link.variant_id)
    validate_sources(s, ctx, view)
    framework = s.get(FrameworkRevision, project.framework_id) if project.framework_id else None
    require(framework is not None, "项目须先固定适用框架。", "SOURCE_UNAVAILABLE")
    roles = Framework.model_validate(framework.document).definition_review_roles
    digest = publication_digest(view)
    reviews = list(
        s.scalars(
            select(DefinitionSignoff)
            .where(
                DefinitionSignoff.tenant_id == ctx.tenant_id,
                DefinitionSignoff.project_id == project.id,
                DefinitionSignoff.definition_id == row.id,
                DefinitionSignoff.operation == REVIEW,
            )
            .order_by(DefinitionSignoff.revision)
        )
    )
    latest = {}
    for review in reviews:
        if review.body["definition_digest"] == digest and review.framework_id == framework.id:
            latest[review.body["declaration"]["role_key"]] = review
    blockers = maturity(
        {
            "items": [
                {
                    "kind": "spec",
                    "item_id": item.get("item_id") or item.get("id") or item.get("key") or "",
                    "content": item,
                }
                for item in view["specs"]
            ]
        }
    )["freeze_blockers"]
    people = assignments(s, ctx, project)
    from pdos_next.domain.projects.team.roles import names

    role_names = names(s, ctx.tenant_id)
    authors = {str(row.owner_id), *(item.get("writer_id") for item in view["specs"])}
    allowed = [
        key
        for key in roles or ()
        if str(ctx.requester_id) in people.get(key, ()) and str(ctx.requester_id) not in authors
    ]
    checks = [
        {
            "role_key": role,
            "role_name": role_names.get(role, role),
            "state": latest[role].body["declaration"]["decision"] if role in latest else "pending",
            "review": review_view(latest[role]) if role in latest else None,
            "candidates": people.get(role, ()),
        }
        for role in roles or ()
    ]
    return (
        project,
        row,
        {
            "definition": {"id": str(row.id), "revision": row.revision, "title": row.title},
            "definition_digest": digest,
            "framework": {"id": str(framework.id), "revision": framework.revision},
            "review_revision": reviews[-1].revision if reviews else 0,
            "workflow_state": "published"
            if row.status == "published"
            else "in_review"
            if reviews
            else "draft",
            "review_policy_configured": roles is not None,
            "checks": checks,
            "blockers": blockers,
            "can_review_roles": allowed if row.status != "published" else [],
            "can_publish": ctx.requester_id == project.owner_id
            and row.status != "published"
            and roles is not None
            and not blockers
            and all(item["state"] in {"accepted", "not_applicable"} for item in checks),
            "receipt_id": str(row.publication_receipt_id) if row.publication_receipt_id else None,
            "required_source_read_set": sorted(
                [
                    {
                        "artifact_id": ref["artifact_id"],
                        "expected_revision": ref["expected_revision"],
                    }
                    for ref in {ref["artifact_id"]: ref for ref in view["sources"]}.values()
                ],
                key=lambda item: item["artifact_id"],
            ),
        },
    )


def readable_material(s, ctx, product_id, project_id, *, lock=False):
    """Read specification freeze status; degrade unexpected errors to a recoverable 503 (P245)."""
    try:
        return material(s, ctx, product_id, project_id, lock=lock)
    except DomainError:
        raise
    except Exception:
        logger.exception(
            "Unexpected error reading specification material for project %s", project_id
        )
        raise DomainError(
            "SOURCE_UNAVAILABLE",
            "规格核对信息暂时读不出来，已记录给管理员；项目其余信息不受影响。",
            503,
        ) from None


def review_view(row):
    return {
        "id": str(row.id),
        "revision": row.revision,
        "actor_id": str(row.actor_id),
        "receipt_id": str(row.receipt_id),
        **{
            key: row.body[key]
            for key in ("declaration", "definition_digest", "definition", "framework")
        },
        "at": row.created_at.isoformat(),
    }


@dataclass
class Validated:
    project: object
    definition: object
    review: dict
    confirmation_id: UUID | None = None


def validate(s, ctx, command, product, payload):
    human(s, ctx)
    project, row, value = material(s, ctx, product.id, payload.project_id, lock=True)
    require(
        command.expected_revision == product.revision, "型号范围版本已变化。", "VERSION_CONFLICT"
    )
    require(
        row.id == payload.definition_id
        and row.revision == payload.expected_definition_revision
        and value["review_revision"] == payload.expected_review_revision,
        "定义或专业核对记录已变化，请刷新。",
        "VERSION_CONFLICT",
    )
    require(row.status != "published", "该版规格已冻结，请读取原发布回执。", "VERSION_CONFLICT")
    if command.operation == REVIEW:
        require(
            payload.role_key in value["can_review_roles"],
            "协审须由项目内对应专业人员本人办理，作者不得自审。",
            "FORBIDDEN_SCOPE",
            403,
        )
    else:
        require(
            ctx.requester_id == project.owner_id,
            "规格冻结由项目负责人本人签署。",
            "FORBIDDEN_SCOPE",
            403,
        )
        require(
            value["can_publish"],
            "尚缺当前版专业核对或规格完整性依据。",
            "MISSING_REQUIRED_EVIDENCE",
            422,
        )
    return Validated(project, row, value)


def confirmation_subject(s, ctx, command, product, payload):
    value = validate(s, ctx, command, product, payload)
    return "definition_revision", value.definition


def preview_view(s, ctx, command, product, payload):
    value = validate(s, ctx, command, product, payload)
    return {"operation": command.operation, "declaration": semantic(payload), **value.review}


def apply_validated(s, ctx, command, product, payload, value):
    review = preview_view(s, ctx, command, product, payload)
    publication = command.operation == PUBLISH
    row = DefinitionSignoff(
        id=value.definition.id if publication else uuid4(),
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=product.id,
        project_id=value.project.id,
        definition_id=value.definition.id,
        revision=value.definition.revision if publication else value.review["review_revision"] + 1,
        operation=command.operation,
        actor_id=ctx.actor_id,
        framework_id=value.project.framework_id,
        body=review,
        command={
            **command.model_dump(mode="json", exclude={"idempotency_key"}),
            "payload": semantic(payload),
        },
        confirmation_id=value.confirmation_id,
        receipt_id=uuid4(),
    )
    row.prepared_receipt_id = row.receipt_id
    row.action_result = {
        "definition_digest": value.review["definition_digest"],
        "project_id": str(value.project.id),
    }
    s.add(row)
    return (
        row,
        "definition_revision" if publication else "definition_review",
        value.project.visibility,
    )


def finalize_receipt(s, ctx, command, product, payload, subject, receipt):
    if command.operation == PUBLISH:
        s.execute(
            text("SELECT publish_named_definition(:tenant,:identity)"),
            {"tenant": ctx.tenant_id, "identity": subject.id},
        )
        s.expire_all()
