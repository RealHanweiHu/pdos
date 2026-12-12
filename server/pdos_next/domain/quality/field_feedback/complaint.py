"""Create a native quality issue from a model-bound field report and its actual originals."""

from uuid import uuid5

from sqlalchemy import select

from pdos_next.core.models import now
from pdos_next.core.service import command_scope, digest
from pdos_next.domain.builds.professional_authority import service as professional
from pdos_next.domain.categories.preproject.access import human
from pdos_next.domain.knowledge.provenance import sources_current
from pdos_next.domain.projects.lifecycle import home
from pdos_next.domain.projects.lifecycle_schemas import Complaint
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.work.rules import require
from pdos_next.domain.quality.execution.evidence import merge_reads, source_basis
from pdos_next.domain.quality.execution.models import QualityIssueCurrent, QualityIssueVersion
from pdos_next.schemas.quality_issues.contracts import Issue

from .owner import current


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token"})


def material(s, ctx, product, payload):
    human(s, ctx)
    row, _ = current(s, ctx, payload.feedback.id, payload.feedback.revision, lock=True)
    require(
        row.product_id == product.id,
        "现场反馈须登记在当前型号。",
        "MISSING_REQUIRED_EVIDENCE",
        422,
    )
    sources_current(s, ctx, row.source_basis)
    project = s.get(Project, row.project_id) if row.project_id else None
    if project is None or project.status == "closed":
        project = home(s, ctx, product.id)
    require(project is not None, "请先开启型号持续工程容器。")
    purpose = row.body["purpose"]
    auth = professional.assess(
        s, ctx, product.id, project.id, "quality.issue.create", purpose, now(), write=True
    )
    require(
        auth["authorized"] and auth["qualified"],
        "须有当前品质职责与资格。",
        "QUALIFICATION_REQUIRED",
        403,
    )
    reads = merge_reads(row.reads, auth["required_source_read_set"])
    basis, private = source_basis(s, ctx, product.id, reads)
    issue_id = uuid5(row.feedback_id, "field-quality-issue")
    require(
        not s.scalar(
            select(QualityIssueCurrent.id).where(
                QualityIssueCurrent.tenant_id == ctx.tenant_id,
                QualityIssueCurrent.issue_id == issue_id,
            )
        ),
        "此反馈已立质量问题。",
        "VERSION_CONFLICT",
    )
    return row, project, auth, reads, basis, private


def inputs(s, ctx, pid, command):
    product = command_scope(s, ctx, command, lock=True)
    require(product.id == pid, "型号范围不一致。", "FORBIDDEN_SCOPE", 403)
    payload = Complaint.model_validate(command.payload)
    _, project, _, reads, _, _ = material(s, ctx, product, payload)
    return {
        "payload": semantic(payload),
        "required_source_read_set": reads,
        "review": {"project_id": str(project.id)},
    }


def validate(s, ctx, command, product, payload):
    require(product.revision == command.expected_revision, "型号版本已变化。", "VERSION_CONFLICT")
    bound = material(s, ctx, product, payload)
    require(
        merge_reads(command.source_read_set) == bound[3],
        "须包含现场原件与职责依据。",
        "MISSING_REQUIRED_EVIDENCE",
        422,
    )
    return bound


def confirmation_subject(s, ctx, command, product, payload):
    return "product", product


def preview_view(s, ctx, command, product, payload):
    row, project, _, _, _, _ = validate(s, ctx, command, product, payload)
    return {
        "before": {"feedback": str(row.id)},
        "after": {"title": row.body["title"], "project_id": str(project.id)},
        "effect": "从本型号的现场反馈立质量问题",
    }


def apply_validated(s, ctx, command, product, payload, value):
    row, project, auth, reads, basis, private = value
    identity = uuid5(row.feedback_id, "field-quality-issue")
    visibility = "private" if private or project.visibility != "category" else row.visibility
    issue = Issue.model_validate(
        {
            "id": identity,
            "revision": 1,
            "scope": {
                "tenant_id": ctx.tenant_id,
                "product_id": product.id,
                "project_id": project.id,
            },
            "title": row.body["title"],
            "audience": [
                f"private:{ctx.actor_id}"
                if visibility == "private"
                else f"category:{ctx.category_id}"
            ],
            "failures": [],
            "field_feedback": {
                "id": row.feedback_id,
                "revision": row.revision,
                "version_id": row.id,
                "sources": row.sources,
            },
        }
    )
    snapshot = issue.model_dump(mode="json")
    version = QualityIssueVersion(
        id=uuid5(command.command_id, "issue-version"),
        tenant_id=ctx.tenant_id,
        product_id=product.id,
        project_id=project.id,
        issue_id=identity,
        revision=1,
        owner_id=ctx.actor_id,
        writer_id=ctx.actor_id,
        visibility=visibility,
        purpose=row.body["purpose"],
        status="open",
        operation=command.operation,
        issue_snapshot=snapshot,
        snapshot_sha256=digest(snapshot),
        input_snapshot=semantic(payload),
        authority_snapshot=auth,
        policy_snapshot=None,
        sources=row.sources,
        required_source_read_set=reads,
        source_basis={"artifact_sources": basis, "result_proofs": []},
        intent_digest=digest(semantic(payload)),
        reason=payload.reason,
    )
    s.add(version)
    s.flush([version])
    s.add(
        QualityIssueCurrent(
            tenant_id=ctx.tenant_id,
            product_id=product.id,
            project_id=project.id,
            issue_id=identity,
            issue_version_id=version.id,
            issue_revision=1,
        )
    )
    version.action_result = {
        "issue_id": str(identity),
        "project_id": str(project.id),
        "feedback_id": str(row.feedback_id),
    }
    return version, "quality_issue", visibility
