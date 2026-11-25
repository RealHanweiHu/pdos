"""Resolve a committed input under its original requester and run scope."""

from uuid import UUID

from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context, digest
from pdos_next.errors import DomainError

from .models import AgentInput, AgentRun


def resolve(engine, scope, input_ref, verifiers):
    """Open the committed input under the requester's identity and original run scope."""
    ctx = Context(
        scope.tenant_id, scope.requester_id, scope.requester_id, category_id=scope.category_id
    )
    with tenant_session(
        engine,
        ctx.tenant_id,
        actor_id=ctx.actor_id,
        requester_id=ctx.requester_id,
        category_id=ctx.category_id,
    ) as session:
        return _resolve(session, ctx, scope, input_ref, lock_scope=True, verifiers=verifiers)


def _resolve(session, ctx, scope, input_ref, *, lock_scope, verifiers):
    entry = session.get(AgentInput, UUID(str(input_ref)))
    run = session.get(AgentRun, scope.run_id)
    if (
        not entry
        or not run
        or entry.tenant_id != scope.tenant_id
        or entry.run_id != run.id
        or entry.requester_id != scope.requester_id
        or run.requester_id != scope.requester_id
        or run.writer_id != scope.writer_id
        or run.cancel_epoch != scope.cancel_epoch
        or run.reverted_at
        or run.state in {"failed", "cancelled"}
        or digest(entry.answers) != entry.payload_digest
    ):
        raise DomainError("FORBIDDEN_SCOPE", "答复引用与当前本人运行不一致。")
    kind = entry.answers.get("type") if isinstance(entry.answers, dict) else None
    verifier = verifiers.get(kind) if isinstance(kind, str) else None
    if verifier is None:
        from .run_store import answer_wait

        event = answer_wait(session, run)
        if (event is None or event.body["type"] != "needs_input"
                or entry.waiting_turn_id != event.sequence):
            raise DomainError("VERSION_CONFLICT", "答复引用不属于当前待答问题。")
        return entry.answers
    return verifier.verify(session, ctx, scope, run, entry, lock_scope=lock_scope)
