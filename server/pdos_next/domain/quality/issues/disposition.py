"""Named reassignment and false-positive closure append a version to the issue."""

from dataclasses import dataclass
from uuid import uuid4

from pdos_next.core.models import now
from pdos_next.core.service import digest
from pdos_next.domain.categories.preproject.access import member
from pdos_next.domain.my_work.notifications import service as notifications
from pdos_next.domain.named_records import service as records
from pdos_next.domain.projects.work.rules import require
from pdos_next.domain.quality.capa_effectiveness.service import _current
from pdos_next.domain.quality.execution.models import QualityIssueVersion
from pdos_next.schemas.quality_issues.contracts import History, NamedConclusion

from .disposition_schemas import CLOSE, REASSIGN


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token", "approval_token"})


@dataclass
class Disposition:
    pointer: object
    row: QualityIssueVersion
    issue: object
    held: list
    review: dict


def validate(s, ctx, command, product, payload):
    records.human_only(s, ctx)
    require(command.expected_revision == product.revision, "型号版本已变。", "VERSION_CONFLICT")
    pointer, row, issue = _current(s, ctx, product.id, payload.issue_id)
    project = records.project(s, ctx, product.id, row.project_id)
    require(
        row.visibility != "private" or row.owner_id == ctx.requester_id,
        "问题不在当前受众内。",
        "FORBIDDEN_SCOPE",
        403,
    )
    require(
        issue.revision == payload.expected_issue_revision, "问题已有新版本。", "VERSION_CONFLICT"
    )
    require(
        issue.status not in {"closed", "merged"} and not issue.merged_into,
        "已关闭或已归并的问题不能再次处置。",
    )
    if command.operation == REASSIGN and project.owner_id == ctx.requester_id:
        held = ["project_owner"]
    else:
        held = records.require_role(
            s,
            ctx,
            product.id,
            row.project_id,
            command.operation,
            row.purpose,
            {"quality"},
            now(),
            write=True,
        )
    review = {"issue_id": str(issue.id), "revision": issue.revision, "reason": payload.reason}
    if command.operation == REASSIGN:
        action = (
            next((a for a in issue.capa.actions if a.id == payload.action_id), None)
            if issue.capa
            else None
        )
        require(
            issue.status == "actioning" and action is not None and action.completion is None,
            "只可改派本轮尚未完成的措施。",
        )
        require(action.executor_id != payload.executor_id, "措施执行人未改变。", "NO_CHANGES")
        require(
            member(s, ctx, payload.executor_id).can_write
            and (row.visibility != "private" or row.owner_id == payload.executor_id),
            "新执行人须能读取此问题并在品类内办理。",
            "FORBIDDEN_SCOPE",
            403,
        )
        review.update(
            action_id=str(action.id),
            previous_executor_id=str(action.executor_id),
            executor_id=str(payload.executor_id),
        )
    else:
        review.update(outcome="no_action_needed", write_tier="T2")
    return Disposition(pointer, row, issue, held, review)


def preview_view(s, ctx, command, product, payload):
    return validate(s, ctx, command, product, payload).review


def apply_validated(s, ctx, command, product, payload, value):
    issue, prior = value.issue, value.row
    at = now()
    history = History(
        command_id=command.command_id,
        operation=command.operation,
        actor_id=ctx.requester_id,
        actor_kind="human",
        at=at,
        note=payload.reason,
    )
    updates = {"revision": issue.revision + 1, "history": (*issue.history, history)}
    if command.operation == CLOSE:
        updates.update(
            status="closed",
            closure=NamedConclusion(
                text=payload.reason,
                actor_id=ctx.requester_id,
                at=at,
                sources=tuple(f.source for f in issue.failures),
            ),
        )
    else:
        actions = tuple(
            a.model_copy(update={"executor_id": payload.executor_id})
            if a.id == payload.action_id
            else a
            for a in issue.capa.actions
        )
        updates["capa"] = issue.capa.model_copy(update={"actions": actions})
    after = issue.model_copy(update=updates)
    raw = after.model_dump(mode="json")
    row = QualityIssueVersion(
        id=uuid4(),
        tenant_id=ctx.tenant_id,
        category_id=ctx.category_id,
        product_id=product.id,
        project_id=prior.project_id,
        issue_id=issue.id,
        revision=after.revision,
        previous_issue_version_id=prior.id,
        previous_revision=issue.revision,
        owner_id=prior.owner_id,
        writer_id=ctx.requester_id,
        visibility=prior.visibility,
        purpose=prior.purpose,
        status=after.status,
        operation=command.operation,
        issue_snapshot=raw,
        snapshot_sha256=digest(raw),
        input_snapshot=semantic(payload),
        authority_snapshot={
            "operation": command.operation,
            "roles": value.held,
            "actor_id": str(ctx.requester_id),
        },
        policy_snapshot=prior.policy_snapshot,
        sources=prior.sources,
        required_source_read_set=prior.required_source_read_set,
        source_basis=prior.source_basis,
        intent_digest=digest(
            {
                "actor": ctx.requester_id,
                "operation": command.operation,
                "product": product.id,
                "payload": semantic(payload),
            }
        ),
        reason=payload.reason,
    )
    s.add(row)
    s.flush([row])
    value.pointer.issue_version_id = row.id
    value.pointer.issue_revision = row.revision
    value.pointer.epoch += 1
    row.action_result = value.review | {"status": row.status}
    return row, "quality_issue", row.visibility


def finalize_receipt(s, ctx, command, product, payload, subject, receipt):
    if command.operation != REASSIGN:
        return
    from uuid import UUID

    for person in (UUID(subject.action_result["previous_executor_id"]), payload.executor_id):
        notifications.emit(
            s,
            ctx,
            person,
            "assigned",
            "capa.action_reassigned",
            project_id=subject.project_id,
            kind="project",
            subject_id=subject.project_id,
            latest={"receipt_id": str(receipt.id)},
        )
