"""Connect a specification revision to its project's registered CR and approved ECN."""

from sqlalchemy import select, text

from pdos_next.domain.categories.preproject.access import fail
from pdos_next.domain.categories.products.models import DefinitionRevision


def frozen_basis(s, tenant_id, product_id, variant_id, revision):
    return s.scalar(
        select(DefinitionRevision)
        .where(
            DefinitionRevision.tenant_id == tenant_id,
            DefinitionRevision.product_id == product_id,
            DefinitionRevision.variant_id == variant_id,
            DefinitionRevision.status == "published",
            DefinitionRevision.revision <= revision,
        )
        .order_by(DefinitionRevision.revision.desc())
        .limit(1)
    )


def change_controlled(s, tenant_id, product_id, variant_id):
    """P280 / D987: change control starts once an engineering configuration used this line.

    Counted by the database as definer, so a configuration the drafter cannot read
    still counts. Before that, a frozen specification is revised by an ordinary named
    review and freeze, without a change request or change order.
    """
    return bool(
        s.scalar(
            text("SELECT definition_change_controlled(:tenant,:product,:variant)"),
            dict(tenant=tenant_id, product=product_id, variant=variant_id),
        )
    )


def draft_request(s, parent, requested_id):
    base = (
        parent
        if parent.status == "published"
        else frozen_basis(
            s, parent.tenant_id, parent.product_id, parent.variant_id, parent.revision
        )
    )
    if base is None:
        if requested_id is not None:
            fail(
                "VALIDATION_FAILED",
                "definition_not_frozen",
                "首次规格冻结前无需关联变更请求。",
                422,
            )
        return None
    change_id = requested_id or (parent.change_request_id if parent.id != base.id else None)
    if change_id is None and not change_controlled(
        s, parent.tenant_id, parent.product_id, parent.variant_id
    ):
        return None
    if change_id is None:
        fail(
            "MISSING_REQUIRED_EVIDENCE",
            "definition_change_request_required",
            (
                "这条型号线已有工程配置（含尚未共享的私有配置）用过定义，请先登记本项目的变更请求，"
                "再据此起草冻结规格的修订。还没有实物失败时，可在“现场与客户反馈”登记客户变更要求"
                "或内部设计评审意见，定位到所用的工程配置后发起变更请求（P293）。"
            ),
            422,
        )
    project_id = s.scalar(
        text("SELECT definition_change_project(:tenant,:product,:change,:base)"),
        dict(tenant=parent.tenant_id, product=parent.product_id, change=change_id, base=base.id),
    )
    if project_id is None:
        fail(
            "FORBIDDEN_SCOPE",
            "definition_change_request_unavailable",
            "变更请求须属于采用此冻结规格的项目，且仍可办理。",
            403,
        )
    return change_id


def publication_change(s, row, link):
    if row.status == "published":
        return None
    base = frozen_basis(s, row.tenant_id, row.product_id, row.variant_id, row.revision)
    if base is None:
        return None
    if row.change_request_id is None and not change_controlled(
        s, row.tenant_id, row.product_id, row.variant_id
    ):
        return None
    order_id = None
    if row.change_request_id:
        order_id = s.scalar(
            text(
                "SELECT definition_change_order(:tenant,:product,:project,:change,:base,:revision)"
            ),
            dict(
                tenant=row.tenant_id,
                product=row.product_id,
                project=link.project_id,
                change=row.change_request_id,
                base=base.id,
                revision=base.revision,
            ),
        )
    return {
        "change_request_id": str(row.change_request_id) if row.change_request_id else None,
        "order_id": str(order_id) if order_id else None,
        "definition": {"id": str(base.id), "revision": base.revision},
    }


def published_output(s, ctx, pid, request, order, item, fact, ref, obj):
    """Use the signed publication as the ECN output. Drafting can precede approval."""
    from pdos_next.core.models import Receipt
    from pdos_next.errors import DomainError

    receipt = (
        s.get(Receipt, obj.view["publication_receipt_id"])
        if obj.view["publication_receipt_id"]
        else None
    )
    if receipt:
        result = receipt.result
        change = result.get("change_control", {})
        previous = change.get("definition")
        covered = any(
            old.kind == "spec"
            and old.key is None
            and old in item.selection.objects
            and previous == {"id": str(old.id), "revision": old.revision}
            for old in item.intent.basis
        )
        if (
            covered
            and ref.key is None
            and obj.view["status"] == "published"
            and receipt.tenant_id == ctx.tenant_id
            and receipt.product_id == pid
            and receipt.operation == "product.definition.publish"
            and receipt.subject_id == ref.id
            and receipt.subject_revision == ref.revision
            and receipt.actor_id == receipt.requester_id == fact.executor_id
            and result.get("project_id") == str(request.scope.project_id)
            and change.get("change_request_id") == str(request.id)
            and change.get("order_id") == str(order.id)
            and order.approvals
            and max(a.at for a in order.approvals) <= receipt.created_at <= fact.occurred_at
        ):
            return {
                "ref": ref.model_dump(mode="json"),
                "object": obj.view,
                "publication_receipt_id": str(receipt.id),
            }
    raise DomainError("IMPLEMENTATION_OWNER_MISMATCH", "实施产出须为本变更单批准后的具名规格发布。")
