"""P290 item 4: a later run's card replaces the earlier card for the same thing.

Rules and repeated questions prepare the same decision again and again. For the same person,
the same operation and the same object, only the newest card that can still be decided stays
open; the server hides the earlier ones and refuses their confirmation. Nothing is stored:
the answer is read from the stored candidates each time, so a cancelled or reverted run gives
the place back. Only operations that name one object are listed. Progress-intake cards are
left out on purpose: each carries its own cited facts, and two may concern one task.
"""

from uuid import UUID, uuid5

from sqlalchemy import String, and_, cast, or_, select, tuple_

from pdos_next.agent.session.models import AgentEvent, AgentRun
from pdos_next.errors import DomainError

# operation -> path of the object's id inside the command payload
OBJECTS = {
    "work.status_update.create": ("project_id",),
    "work.task.accept": ("task", "id"),
    "work.task.start": ("task", "id"),
    "work.task.assign": ("task", "id"),
    "work.task.revise": ("task", "id"),
    "work.task.review": ("task", "id"),
}
# These differ by what they do to the object: a cancel never replaces an edit.
ACTIONS = {"work.task.revise": "action"}
KINDS = ("generic", "status_update")
DECIDABLE = frozenset({"pending", "adopted"})
STATE = "superseded"
MESSAGE = "小Pai 后来又为同一件事准备了新的确认卡，这张已被取代。请看最新的一张。"


def subject(body):
    """(operation, object id, action) when this candidate names one listed object, else None."""
    command = body.get("command")
    if (
        body.get("type") != "domain_candidate"
        or body.get("kind") not in KINDS
        or not isinstance(command, dict)
    ):
        return None
    path = OBJECTS.get(command.get("operation"))
    value = command.get("payload")
    for part in path or (None,):
        value = value.get(part) if part is not None and isinstance(value, dict) else None
    if not isinstance(value, str):
        return None
    action = ACTIONS.get(command["operation"])
    action = command["payload"].get(action) if action is not None else None
    return (command["operation"], value, action if isinstance(action, str) else "")


def _order(run):
    return (run.created_at, str(run.id))


def _newer_rows(session, requester_id, tenant_id, category_id, subjects, oldest):
    """Current candidates for these subjects from this person's later runs, newest first."""
    body = AgentEvent.body
    payload = body["command"]["payload"]
    matches = [
        and_(
            body["command"]["operation"].astext == operation,
            payload[OBJECTS[operation]].astext == identity,
        )
        for operation, identity in sorted({key[:2] for key in subjects})
    ]
    return session.execute(
        select(AgentEvent, AgentRun)
        .join(
            AgentRun,
            (AgentRun.tenant_id == AgentEvent.tenant_id) & (AgentRun.id == AgentEvent.run_id),
        )
        .where(
            AgentEvent.tenant_id == tenant_id,
            AgentRun.requester_id == requester_id,
            AgentRun.category_id == category_id,
            AgentRun.reverted_at.is_(None),
            AgentRun.state != "cancelled",
            tuple_(AgentRun.created_at, AgentRun.id) > oldest,
            body["type"].astext == "domain_candidate",
            body["kind"].astext.in_(KINDS),
            body["cancel_epoch"].astext == cast(AgentRun.cancel_epoch, String),
            or_(*matches),
        )
        .order_by(AgentRun.created_at.desc(), AgentRun.id.desc(), AgentEvent.sequence.desc())
    ).all()


def newest(session, ctx, pairs):
    """{(operation, object, action): the newest run with a card that can be decided}.

    ``pairs`` are (event, run) of one person in one category. A newer card that can no longer
    be decided (its source is gone, its command changed) replaces nothing.
    """
    from .domain_candidates import project_rows

    wanted = {}
    for event, run in pairs:
        key = subject(event.body)
        if key is not None:
            first = wanted.get(key)
            if first is None or _order(run) < _order(first):
                wanted[key] = run
    if not wanted:
        return {}
    earliest = min(wanted.values(), key=_order)
    found = {}
    for event, run in _newer_rows(
        session,
        earliest.requester_id,
        earliest.tenant_id,
        earliest.category_id,
        wanted,
        (earliest.created_at, earliest.id),
    ):
        key = subject(event.body)
        if key not in wanted or key in found or _order(run) <= _order(wanted[key]):
            continue
        try:
            [value] = project_rows(session, ctx, run, [event], superseding=False)
        except DomainError:
            continue
        if value.get("state") in DECIDABLE:
            found[key] = run
    return found


def replaced_by(found, event, run):
    """The later run that replaced this card, or None."""
    later = found.get(subject(event.body))
    return later if later is not None and _order(later) > _order(run) else None


def check_command(session, ctx, command):
    """Preview and execute: an earlier card for the same thing can no longer be confirmed."""
    if (
        ctx.agent_run_id
        or command.operation not in OBJECTS
        or not command.idempotency_key.startswith("agent:")
    ):
        return
    for suffix in ("generic", command.operation):
        event = session.get(AgentEvent, uuid5(UUID(str(command.command_id)), suffix))
        if event is not None:
            break
    else:
        return
    run = session.get(AgentRun, event.run_id)
    if (
        run is None
        or run.tenant_id != ctx.tenant_id
        or run.requester_id != ctx.requester_id
        or run.category_id != ctx.category_id
    ):
        return  # The candidate's own checks answer for another person's run.
    later = replaced_by(newest(session, ctx, [(event, run)]), event, run)
    if later is not None:
        raise DomainError(
            "VERSION_CONFLICT",
            MESSAGE,
            detail={"reason_key": "candidate_superseded", "superseded_by_run": str(later.id)},
        )
