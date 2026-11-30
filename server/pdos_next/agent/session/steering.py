"""Messages a person adds to their own Run while it is still working (P180).

A mid-run message is a committed human input like an answer, but nothing waits for it:
the main graph's model node reads the unread ones at the start of its next turn. One the
Run never reached stays ``pending`` on the closed Run, and the page offers it as the
next message of the conversation.
"""

from sqlalchemy import Text, cast, select

from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from .models import AgentEvent, AgentInput, AgentRun

KIND = "steer"
KEY_PREFIX = "steer:"
APPLIED = "steer_applied"
WORKING = frozenset({"queued", "running"})
# A Run reads these within a bounded context; more belongs in a new message afterwards.
LIMIT = 20


def _rows(session, run_id):
    return session.scalars(
        select(AgentInput)
        .where(AgentInput.run_id == run_id, AgentInput.answers["type"].astext == KIND)
        .order_by(AgentInput.created_at, AgentInput.id)
    ).all()


def record_steer(session, ctx, run_id, *, text, idempotency_key):
    from pdos_next.core.database import require_context

    require_context(session, ctx)
    run = session.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
    if (
        not run
        or run.requester_id != ctx.actor_id
        or ctx.run_id
        or getattr(ctx, "agent_run_id", None)
        or ctx.actor_id != ctx.requester_id
        or run.trigger != "conversation"
    ):
        raise DomainError("FORBIDDEN_SCOPE", "只能给本人正在进行的对话补充消息。")
    if run.reverted_at:
        raise DomainError("CANCELLED_RUN", "运行已整次撤回，不能继续补充。")
    body = {"type": KIND, "text": text.strip()}
    if not body["text"]:
        raise DomainError("INVALID_PAYLOAD", "补充的消息不能为空。", 422)
    key, fingerprint = KEY_PREFIX + idempotency_key, digest(body)
    prior = session.scalar(
        select(AgentInput).where(AgentInput.run_id == run.id, AgentInput.idempotency_key == key)
    )
    if prior:
        if prior.payload_digest != fingerprint:
            raise DomainError("DUPLICATE_INTENT_CONFLICT", "原消息编号绑定了不同内容。")
        return prior
    if run.state not in WORKING:
        # The page sends it as the next message of the conversation instead.
        raise DomainError(
            "VERSION_CONFLICT", "小Pai 这一轮已经停下，请作为新消息发送。",
            detail={"reason_key": "run_not_working", "status": run.state},
        )
    if len(_rows(session, run.id)) >= LIMIT:
        raise DomainError(
            "VERSION_CONFLICT", "这一轮补充的消息已经很多，请等小Pai 回复后再继续。",
            detail={"reason_key": "steer_limit"},
        )
    row = AgentInput(
        tenant_id=ctx.tenant_id,
        run_id=run.id,
        requester_id=ctx.requester_id,
        idempotency_key=key,
        payload_digest=fingerprint,
        answers=body,
    )
    session.add(row)
    session.flush()
    return row


def unread(session, run_id, seen):
    """The Run's mid-run messages not yet in its context, oldest first."""
    seen = {str(value) for value in seen}
    return [
        {"id": str(row.id), "text": row.answers["text"]}
        for row in _rows(session, run_id)
        if str(row.id) not in seen
        and isinstance(row.answers.get("text"), str)
        and digest(row.answers) == row.payload_digest
    ]


def applied_inputs(session, run_ids):
    """Read committed human messages that this same run actually consumed, once per input."""
    applied = select(AgentEvent.id).where(
        AgentEvent.run_id == AgentInput.run_id,
        AgentEvent.body["type"].astext == APPLIED,
        AgentEvent.body["input_ids"].bool_op("?")(cast(AgentInput.id, Text)),
    ).exists()
    rows = session.scalars(select(AgentInput).where(
        AgentInput.run_id.in_(run_ids), AgentInput.answers["type"].astext == KIND, applied,
    ).order_by(AgentInput.created_at, AgentInput.id))
    return [row for row in rows if isinstance(row.answers.get("text"), str)
            and digest(row.answers) == row.payload_digest]


def view(session, run):
    """What the person sent during this Run and whether 小Pai read each one."""
    rows = _rows(session, run.id)
    if not rows:
        return []
    applied = {
        value
        for ids in session.scalars(
            select(AgentEvent.body["input_ids"]).where(
                AgentEvent.run_id == run.id, AgentEvent.body["type"].astext == APPLIED
            )
        )
        if isinstance(ids, list)
        for value in ids
    }
    return [
        {
            "id": str(row.id),
            "text": row.answers.get("text", ""),
            "created_at": row.created_at.isoformat(),
            "state": "applied" if str(row.id) in applied else "pending",
        }
        for row in rows
    ]
