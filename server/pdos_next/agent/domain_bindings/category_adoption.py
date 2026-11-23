"""A Human T1 receipt is the authority to resume its original personal candidate."""

import re
from uuid import UUID, uuid4

from sqlalchemy import func, select, text

from pdos_next.agent.kernel.bindings import VerifiedResolution
from pdos_next.agent.session.models import AgentEvent, AgentInput
from pdos_next.core.category_scope import category_scope
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Category, Receipt
from pdos_next.core.service import Context, digest
from pdos_next.errors import DomainError

ADOPTION = "category_adoption"
ADOPTED = "category_adopted"


def record(session, candidate, receipt):
    """Called after real candidate validation, within the creation transaction."""
    run, event = candidate.run, candidate.event
    answers = {
        "type": ADOPTION,
        "proof_version": 1,
        "candidate_event_id": str(event.id),
        "candidate_digest": event.body["candidate_digest"],
        "receipt_id": str(receipt.id),
        "category_id": str(receipt.category_id),
        "run_id": str(run.id),
        "cancel_epoch": run.cancel_epoch,
    }
    entry = AgentInput(
        id=uuid4(),
        tenant_id=run.tenant_id,
        run_id=run.id,
        requester_id=run.requester_id,
        idempotency_key="category-adoption:" + str(event.id),
        payload_digest=digest(answers),
        answers=answers,
    )
    sequence = (
        session.scalar(
            select(func.max(AgentEvent.sequence)).where(
                AgentEvent.tenant_id == run.tenant_id,
                AgentEvent.run_id == run.id,
            )
        )
        or 0
    )
    adopted = AgentEvent(
        tenant_id=run.tenant_id,
        run_id=run.id,
        sequence=sequence + 1,
        body={**answers, "type": ADOPTED, "input_ref": str(entry.id)},
    )
    receipt.result = {**receipt.result, "adoption_input_ref": str(entry.id)}
    session.add_all([entry, adopted])
    return entry


def resolve(engine, scope, input_ref):
    from pdos_next.agent.session.resolution_inputs import resolve as resolve_input

    return resolve_input(engine, scope, input_ref, {ADOPTION: CategoryResolution()})


def _resolve(session, ctx, scope, input_ref, *, lock_scope):
    from pdos_next.agent.session.resolution_inputs import _resolve as resolve_input

    return resolve_input(session, ctx, scope, input_ref, lock_scope=lock_scope,
                         verifiers={ADOPTION: CategoryResolution()})


class CategoryResolution:
    result_state = "adopted"

    def pending(self, scope, value):
        try:
            event_id = value["event_id"]
            payload = value["payload"]
            fingerprint = payload["candidate_digest"]
            if (
                str(UUID(event_id)) != event_id
                or payload["prepared_by_run_id"] != str(scope.run_id)
                or re.fullmatch(r"[a-f0-9]{64}", fingerprint) is None
            ):
                raise ValueError
        except (KeyError, TypeError, AttributeError, ValueError):
            raise DomainError("SOURCE_UNAVAILABLE", "品类候选缺少服务器等待引用。") from None
        return {"event_id": event_id, "run_id": str(scope.run_id), "candidate_digest": fingerprint}

    def key(self, reference):
        return reference["event_id"]

    def matches(self, scope, pending, witness):
        adoption = witness.receipt_envelope
        try:
            return (
                set(adoption)
                == {
                    "candidate_event_id",
                    "candidate_digest",
                    "run_id",
                    "receipt_id",
                    "category_id",
                    "cancel_epoch",
                }
                and all(
                    str(UUID(value)) == value
                    for value in (
                        witness.input_ref,
                        adoption["category_id"],
                        adoption["receipt_id"],
                    )
                )
                and adoption["candidate_event_id"] == pending["event_id"]
                and adoption["candidate_digest"] == pending["candidate_digest"]
                and adoption["run_id"] == pending["run_id"] == str(scope.run_id)
                and type(adoption["cancel_epoch"]) is int
                and adoption["cancel_epoch"] == scope.cancel_epoch
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            return False

    def verify(self, session, ctx, scope, run, entry, *, lock_scope):
        # The private SQL proof is deliberately not executable by the app role.
        # Read only the actual RLS-visible immutable ledger and receipt here.
        body = entry.answers
        try:
            category_id = UUID(body["category_id"])
            category_scope(
                session,
                Context(ctx.tenant_id, ctx.actor_id, ctx.requester_id, category_id=category_id),
                lock=lock_scope,
            )
            receipt = session.get(Receipt, UUID(body["receipt_id"]))
            category = session.get(Category, category_id)
            candidate = session.get(AgentEvent, UUID(body["candidate_event_id"]))
            adopted = session.scalars(
                select(AgentEvent).where(
                    AgentEvent.tenant_id == ctx.tenant_id,
                    AgentEvent.run_id == run.id,
                    AgentEvent.body["type"].astext == ADOPTED,
                    AgentEvent.body["input_ref"].astext == str(entry.id),
                )
            ).all()
            expected = {**body, "type": ADOPTED, "input_ref": str(entry.id)}
            if (
                set(body)
                != {
                    "type",
                    "proof_version",
                    "candidate_event_id",
                    "candidate_digest",
                    "receipt_id",
                    "category_id",
                    "run_id",
                    "cancel_epoch",
                }
                or type(body["proof_version"]) is not int
                or body["proof_version"] != 1
                or type(body["cancel_epoch"]) is not int
                or body["cancel_epoch"] != run.cancel_epoch
                or body["run_id"] != str(run.id)
                or run.category_id is not None
                or not category
                or category.created_by_run_id != run.id
                or category.owner_id != ctx.requester_id
                or not receipt
                or receipt.actor_id != ctx.requester_id
                or receipt.requester_id != ctx.requester_id
                or receipt.operation != "category.create"
                or receipt.category_id != category_id
                or receipt.subject_id != category_id
                or receipt.subject_type != "category"
                or receipt.agent_run_id is not None
                or receipt.result.get("origin") != "ai_draft"
                or receipt.result.get("prepared_by_run_id") != str(run.id)
                or receipt.result.get("category_candidate_event_id") != body["candidate_event_id"]
                or receipt.result.get("candidate_digest") != body["candidate_digest"]
                or receipt.result.get("adoption_input_ref") != str(entry.id)
                or not candidate
                or candidate.run_id != run.id
                or candidate.body.get("type") != "category_candidate"
                or candidate.body.get("candidate_digest") != body["candidate_digest"]
                or candidate.body.get("cancel_epoch") != run.cancel_epoch
                or len(adopted) != 1
                or adopted[0].body != expected
                or entry.idempotency_key != "category-adoption:" + str(candidate.id)
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            raise DomainError(
                "FORBIDDEN_SCOPE", "采用输入缺少实际候选、本人回执或采用记录。"
            ) from None
        return VerifiedResolution(
            ADOPTION,
            str(entry.id),
            {
                key: body[key]
                for key in (
                    "candidate_event_id",
                    "candidate_digest",
                    "run_id",
                    "receipt_id",
                    "category_id",
                    "cancel_epoch",
                )
            },
        )


def read_metadata(session, ctx, run, event):
    """Only a real native receipt/adoption input can mark an owned candidate adopted."""
    from pdos_next.core.database import require_context

    from .execution import scope_for_run

    require_context(session, ctx)
    if (ctx.actor_id != ctx.requester_id or ctx.requester_id != run.requester_id
            or ctx.tenant_id != run.tenant_id or event.tenant_id != run.tenant_id
            or event.run_id != run.id or event.body.get("type") != "category_candidate"):
        raise DomainError("FORBIDDEN_SCOPE", "候选不在本人当前运行范围。", 403)
    entry = session.scalar(select(AgentInput).where(
        AgentInput.tenant_id == run.tenant_id,
        AgentInput.run_id == run.id,
        AgentInput.requester_id == run.requester_id,
        AgentInput.idempotency_key == "category-adoption:" + str(event.id),
    ))
    if entry is None:
        return None
    verified = _resolve(session, ctx, scope_for_run(run), entry.id, lock_scope=False)
    if not isinstance(verified, VerifiedResolution):
        raise DomainError("FORBIDDEN_SCOPE", "采用输入缺少实际本人回执。", 403)
    return {
        "operation": "category.create", "state": "adopted",
        "receipt_id": verified.receipt_envelope["receipt_id"],
    }


def dispatch_reference(engine, event):
    """Technical role receives three UUIDs after actual Outbox/receipt proof."""
    with tenant_session(engine, UUID(event.tenant_id)) as session:
        row = (
            session.execute(
                text("SELECT * FROM kernel_category_adoption_dispatch(:event)"),
                {"event": UUID(event.event_id)},
            )
            .mappings()
            .one_or_none()
        )
    return dict(row) if row else None
