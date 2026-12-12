"""Named dispositions for an exact CR/ECN version, including expired versions."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import JSONB

from pdos_next.core.models import now
from pdos_next.domain.change import controlled_owner
from pdos_next.domain.change.command_schemas import SIGNED_DISPOSITIONS
from pdos_next.domain.change.control.rules import digest
from pdos_next.domain.change.execution.models import ChangeCurrent, ChangeRequestVersion
from pdos_next.domain.change.execution.service import _history_sources
from pdos_next.domain.change.order_service import current_fixed, snapshot
from pdos_next.domain.change.order_store import ChangeOrderRecord
from pdos_next.errors import DomainError
from pdos_next.schemas.change_control.contracts import ChangeRequest, History

TRANSITION = text(
    "SELECT public.change_lifecycle_transition("
    ":prior, :operation, :material, :at, CAST(:policy_until AS timestamptz))"
).bindparams(bindparam("prior", type_=JSONB), bindparam("material", type_=JSONB))

ERRORS = {
    "IMPLEMENTATION_RECORDED": "本单已有实施记录，无法作废。",
    "DEFINITION_ALREADY_PUBLISHED": "规格修订已按本单正式发布，请发起新的变更请求。",
    "APPROVAL_ALREADY_RECORDED": "本单已有具名批准。如需重新评估，请先作废本单，再发起变更请求。",
    "RENEWAL_NOT_DUE": "计划、批准及政策均有效，且没有新增的客户或法规复签要求。",
    "INVALID_STATE": "当前变更状态不允许此操作。",
    "EFFECTIVITY_RECORDED": "已有生效回执，须先处理实际生效记录。",
    "INVALID_EFFECTIVITY_SCOPE": "请选择原计划内尚未登记采用的范围，并至少保留一个生效对象。",
}


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token", "approval_token"})


@dataclass
class Transition:
    pointer: ChangeCurrent
    previous: ChangeRequestVersion
    after: ChangeRequest
    confirmation_id: UUID | None = None


def validate(s, ctx, command, product, payload):
    controlled_owner._caller(s, ctx, product.id, write=True)
    pointer, row = current_fixed(s, ctx, product.id, payload.change_id, lock=True)
    if (
        command.expected_revision != product.revision
        or pointer.revision != payload.expected_change_revision
    ):
        raise DomainError("VERSION_CONFLICT", "变更或型号已更新，请重新核对。")
    request = snapshot(row)
    project, _ = controlled_owner._project(s, ctx, request.scope)
    if command.operation in SIGNED_DISPOSITIONS:
        approvers = {a.actor_id for a in request.orders[-1].approvals} if request.orders else set()
        authorized = ctx.actor_id == project.owner_id or ctx.actor_id in approvers
        refusal = "请由可见此变更的项目负责人或本单已签批人办理。"
    else:
        authorized = ctx.actor_id in (row.owner_id, project.owner_id)
        refusal = "请由可见此变更的提出人或项目负责人办理。"
    if (
        ctx.agent_run_id
        or not authorized
        or payload.visibility != row.visibility
    ):
        raise DomainError("FORBIDDEN_SCOPE", refusal, 403)
    # Retained source ACLs still apply. Staleness is a reason to stop or reopen
    # work and does not give a previous authority or decision a new lifetime.
    _history_sources(s, ctx, product.id, row.required_source_read_set)
    policy_until = None
    if command.operation == "change.order.renew" and request.orders:
        policy = s.scalar(
            select(ChangeOrderRecord.policy_snapshot).where(
                ChangeOrderRecord.tenant_id == row.tenant_id,
                ChangeOrderRecord.product_id == row.product_id,
                ChangeOrderRecord.project_id == row.project_id,
                ChangeOrderRecord.change_id == row.change_id,
                ChangeOrderRecord.order_id == request.orders[-1].id,
            )
        )
        policy_until = policy.get("valid_until") if policy else None
    result = s.scalar(
        TRANSITION,
        dict(
            prior=row.request_snapshot,
            operation=command.operation,
            material=semantic(payload),
            at=now(),
            policy_until=policy_until,
        ),
    )
    if "error" in result:
        raise DomainError(result["error"], ERRORS[result["error"]])
    return Transition(pointer, row, ChangeRequest.model_validate(result))


def preview_view(s, ctx, command, product, payload):
    phase = validate(s, ctx, command, product, payload)
    return {
        "operation": command.operation,
        "command_id": str(command.command_id),
        "previous_version_id": str(phase.previous.id),
        "before": phase.previous.status,
        "after": phase.after.status,
        "material": semantic(payload),
    }


def apply_validated(s, ctx, command, product, payload, phase):
    at = now()
    prior = phase.previous
    request = phase.after
    history = History(
        command_id=command.command_id,
        operation=command.operation,
        actor_id=ctx.actor_id,
        at=at,
        from_state=prior.status,
        to_state=request.status,
        note=payload.reason,
    )
    request = request.model_copy(
        update={"revision": prior.revision + 1, "history": (*request.history, history)}
    )
    row = ChangeRequestVersion(
        id=uuid4(),
        tenant_id=prior.tenant_id,
        product_id=product.id,
        project_id=prior.project_id,
        change_id=request.id,
        revision=request.revision,
        previous_revision=prior.revision,
        previous_version_id=prior.id,
        owner_id=prior.owner_id,
        visibility=prior.visibility,
        operation=command.operation,
        status=request.status,
        request_snapshot=request.model_dump(mode="json"),
        request_sha256=digest(request),
        intent_digest=digest([str(prior.id), command.operation, semantic(payload)]),
        sources=prior.sources,
        required_source_read_set=prior.required_source_read_set,
        source_basis=prior.source_basis,
        authority_snapshot={"subject_id": str(ctx.actor_id)},
        created_at=at,
    )
    row.confirmation_id = phase.confirmation_id
    row.action_result = {"change_id": str(request.id), "reason": payload.reason}
    s.add(row)
    s.flush([row])
    phase.pointer.version_id, phase.pointer.revision = row.id, row.revision
    return row, "change_request", row.visibility
