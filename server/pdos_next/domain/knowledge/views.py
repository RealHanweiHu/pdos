"""Readable current knowledge, fixed version history and explicit new-use status."""

from uuid import UUID

from sqlalchemy import or_, select

from pdos_next.core.models import Category, Principal, Receipt, now
from pdos_next.core.request_proof import batch_read
from pdos_next.core.service import require_access
from pdos_next.domain.builds.configurations.models import EngineeringConfiguration, ProcessRevision
from pdos_next.domain.builds.professional_authority import service as authority
from pdos_next.domain.projects.models import Project
from pdos_next.errors import DomainError

from . import owner, provenance, rules
from .models import (
    DesignRuleCurrent,
    DesignRuleVersion,
    KnowledgeCandidateCurrent,
    KnowledgeCandidateVersion,
)
from .schemas import RULE_OP, TargetConfiguration


def _history(rows):
    return [
        {
            "id": str(row.id),
            "revision": row.revision,
            "actor_id": str(row.actor_id),
            "created_at": row.created_at.isoformat(),
            "receipt_id": str(row.receipt_id),
        }
        for row in rows
    ]


def _usability(s, ctx, row, at):
    reasons = []
    for check in (provenance.sources_current, provenance.results_current):
        try:
            check(s, ctx, row.source_basis)
        except DomainError as failure:
            reasons.append(failure.code)
    try:
        target = TargetConfiguration.model_validate(row.body["applicability"]["target"])
        owner.target(s, ctx, row.product_id, row.project_id, target)
    except DomainError as failure:
        reasons.append(failure.code)
    checked = authority.recheck_snapshot(
        s,
        ctx,
        row.product_id,
        UUID(row.source_basis["professional"]["scope"]["project_id"]),
        row.source_basis["professional"],
        at,
    )
    if not checked["current"]:
        reasons.extend(checked["reason_codes"])
    return rules.usability(at, row.valid_from, row.valid_until, reasons)


def workspace(s, ctx, pid, project_id=None):
    product = require_access(s, ctx, pid)
    if project_id is not None:
        owner.project(s, ctx, pid, project_id)
    at = now()
    candidates, published = [], []
    for pointer_model, version_model, key, output in (
        (KnowledgeCandidateCurrent, KnowledgeCandidateVersion, "candidate_id", candidates),
        (DesignRuleCurrent, DesignRuleVersion, "rule_id", published),
    ):
        query = select(pointer_model).where(
            pointer_model.tenant_id == ctx.tenant_id, pointer_model.category_id == ctx.category_id
        )
        if pid is None:
            query = query.where(pointer_model.product_id.is_(None))
        elif key == "candidate_id":
            query = query.where(
                or_(pointer_model.product_id == pid, pointer_model.product_id.is_(None))
            )
        else:
            query = query.where(pointer_model.product_id == pid)
        if project_id is not None:
            query = query.where(
                or_(pointer_model.project_id == project_id, pointer_model.project_id.is_(None))
            )
        pointers = list(
            s.scalars(query.order_by(pointer_model.created_at.desc(), pointer_model.id).limit(100))
        )
        from .assistant_models import KnowledgeAnswerReview
        from .assistant_reviews import status

        annotations = (
            {
                entry.subject_id: entry
                for entry in s.scalars(
                    select(KnowledgeAnswerReview).where(
                        KnowledgeAnswerReview.subject_kind
                        == ("candidate" if key == "candidate_id" else "rule"),
                        KnowledgeAnswerReview.subject_id.in_(
                            [pointer.version_id for pointer in pointers]
                        ),
                    )
                )
            }
            if pointers
            else {}
        )
        versions_by_id = (
            {
                ver.id: ver
                for ver in s.scalars(
                    select(version_model).where(
                        version_model.tenant_id == ctx.tenant_id,
                        version_model.category_id == ctx.category_id,
                        version_model.id.in_([pointer.version_id for pointer in pointers]),
                    )
                )
            }
            if pointers
            else {}
        )
        key_col = getattr(version_model, key)
        key_ids = [getattr(ver, key) for ver in versions_by_id.values()]
        histories_by_key: dict = {}
        if key_ids:
            for ver in s.scalars(
                select(version_model)
                .where(
                    version_model.tenant_id == ctx.tenant_id,
                    version_model.category_id == ctx.category_id,
                    key_col.in_(key_ids),
                )
                .order_by(key_col, version_model.revision)
            ):
                histories_by_key.setdefault(getattr(ver, key), []).append(ver)
        actor_ids = {ver.actor_id for ver in versions_by_id.values()}
        authors_by_id = (
            {
                person.id: person
                for person in s.scalars(
                    select(Principal).where(
                        Principal.tenant_id == ctx.tenant_id, Principal.id.in_(actor_ids)
                    )
                )
            }
            if actor_ids
            else {}
        )
        from pdos_next.core.run_revert import reverted_receipt_ids

        reverted = (
            reverted_receipt_ids(s, ctx.tenant_id, operations=("knowledge.candidate.create",))
            if key == "candidate_id"
            else frozenset()
        )
        if versions_by_id and s.info.get("read_snapshot"):
            # The pointer query caps each page at 100. Keep only raw, ordinary RLS rows.
            rows = versions_by_id.values()
            batch_read(s, Category, [ctx.category_id])
            batch_read(s, Receipt, [row.receipt_id for row in rows])
            if key == "rule_id":
                projects = {row.project_id for row in rows if row.project_id}
                batch_read(s, Project, projects)
                owner.preload_target_links(s, ctx, pid, projects)
                provenance.preload_page_artifacts(s, ctx, rows)
        for pointer in pointers:
            row = owner.retained(s, ctx, versions_by_id.get(pointer.version_id))
            if row.receipt_id in reverted:
                continue
            histories = histories_by_key.get(getattr(row, key), [])
            author = authors_by_id.get(row.actor_id)
            value = {
                **row.body,
                "id": str(getattr(row, key)),
                "version_id": str(row.id),
                "project_id": str(row.project_id) if row.project_id else None,
                "owner_id": str(row.owner_id),
                "visibility": row.visibility,
                "author_id": str(row.actor_id),
                "origin": "ai" if author and author.kind == "agent" else "human",
                "created_at": row.created_at.isoformat(),
                "sources": row.sources,
                "history": _history(histories),
            }
            annotation = annotations.get(row.id)
            if annotation:
                value["knowledge_review"] = {
                    **status(annotation),
                    "basis_count": annotation.basis_count,
                }
            if key == "candidate_id":
                value["can_revise"] = row.owner_id == ctx.requester_id and row.product_id == pid
            else:
                assessed = authority.assess(
                    s,
                    ctx,
                    row.product_id,
                    UUID(row.source_basis["professional"]["scope"]["project_id"]),
                    RULE_OP,
                    row.body["applicability"]["purpose"],
                    at,
                )
                value["can_revise"] = assessed["authorized"] and assessed["qualified"]
                value["usability"] = _usability(s, ctx, row, at)
            output.append(value)
    projects, configurations = [], []
    if pid is not None:
        projects = [
            {
                "id": str(row.id),
                "revision": row.revision,
                "name": row.name,
                "owner_id": str(row.owner_id),
                "visibility": row.visibility,
            }
            for row in s.scalars(
                select(Project)
                .where(Project.tenant_id == ctx.tenant_id, Project.product_id == pid)
                .order_by(Project.created_at.desc(), Project.id)
                .limit(100)
            )
        ]
        for kind, model in (
            ("engineering_configuration", EngineeringConfiguration),
            ("process_revision", ProcessRevision),
        ):
            configurations.extend(
                {"kind": kind, "id": str(row.id), "revision": row.revision, "name": row.name}
                for row in s.scalars(
                    select(model)
                    .where(model.tenant_id == ctx.tenant_id, model.product_id == pid)
                    .order_by(model.created_at.desc(), model.id)
                    .limit(100)
                )
            )
    return {
        "product_revision": product.revision,
        "projects": projects,
        "configurations": configurations,
        "candidates": candidates,
        "rules": published,
        "as_of": at.isoformat(),
    }


def model_experience(s, ctx, product_ids):
    """Shared, currently usable model rules and open field issues for proposal/plan readers."""
    from pdos_next.core.models import Product
    from pdos_next.domain.quality.execution.models import QualityIssueCurrent, QualityIssueVersion

    visible = select(Product.id).where(
        Product.tenant_id == ctx.tenant_id,
        Product.category_id == ctx.category_id,
        Product.id.in_(product_ids),
        Product.visibility == "category",
    )
    result = []
    at = now()
    rows = s.scalars(
        select(DesignRuleVersion)
        .join(DesignRuleCurrent, DesignRuleCurrent.version_id == DesignRuleVersion.id)
        .where(
            DesignRuleVersion.tenant_id == ctx.tenant_id,
            DesignRuleVersion.product_id.in_(visible),
            DesignRuleVersion.project_id.is_(None),
            DesignRuleVersion.visibility == "category",
        )
        .order_by(DesignRuleVersion.id)
    )
    for row in rows:
        if _usability(s, ctx, row, at)["state"] == "current":
            result.append(
                {
                    "kind": "design_rule",
                    "id": str(row.rule_id),
                    "revision": row.revision,
                    "product_id": str(row.product_id),
                    "title": row.body["title"],
                    "rule_text": row.body["rule_text"],
                    "applicability": row.body["applicability"],
                }
            )
    issues = s.execute(
        select(QualityIssueVersion, Project)
        .join(Project, Project.id == QualityIssueVersion.project_id)
        .join(QualityIssueCurrent, QualityIssueCurrent.issue_version_id == QualityIssueVersion.id)
        .where(
            QualityIssueVersion.tenant_id == ctx.tenant_id,
            QualityIssueVersion.product_id.in_(visible),
            QualityIssueVersion.visibility == "category",
            Project.visibility == "category",
            QualityIssueVersion.status != "closed",
            QualityIssueVersion.issue_snapshot.has_key("field_feedback"),
        )
        .order_by(QualityIssueVersion.id)
    )
    from pdos_next.domain.projects.lifecycle import close_receipt

    for row, project in issues:
        if project.status == "closed":
            receipt = close_receipt(s, ctx, project)
            if not receipt or not any(
                d["kind"] == "quality_issue"
                and d["id"] == str(row.issue_id)
                and d["action"] != "cancel"
                for d in receipt.result["dispositions"]
            ):
                continue
        if not row.issue_snapshot.get("merged_into"):
            result.append(
                {
                    "kind": "field_quality_issue",
                    "id": str(row.issue_id),
                    "revision": row.revision,
                    "product_id": str(row.product_id),
                    "title": row.issue_snapshot["title"],
                    "status": row.status,
                }
            )
    return result
