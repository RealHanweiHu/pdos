"""Confirmation cards inside a shared thread, by the current reader's own access (D394, P64).

When 小Pai, asked in a shared thread, prepares a one-confirmation candidate for somebody,
the people in the thread see that card where it was asked instead of only the
requester's private 小Pai session:

- only runs started in a shared thread without "只给自己看" have thread cards; a run in
  a personal 小Pai session stays its requester's own (v1.1 §05.4, P64 第 3 项);
- a reader sees a card only while they can read the thread and every source that run
  read; otherwise the card is not listed at all — only a count says some are hidden
  (P64 第 1 项 “候选引用的全部来源须对确认人可见”);
- a card shows who it is for: the named actor its operation requires (the assignee
  accepts, the recipient reviews, the project owner assigns). That is a display hint;
  the server rechecks everything again under the confirmer's own access when they
  preview and confirm, through the ordinary command path (P64 第 1 项);
- an adopted card shows both the requester and the confirmer (P64 第 2 项);
- the T0 writes the run made are listed for covered readers, and only the requester
  may revert the run (the run-revert command is the requester's own, DC-11 §11.1).

Only generic durable candidates (D712) are listed: their frozen command, run binding and
model output are rechecked here and again at preview and execution. Other candidate
kinds keep their own entries in the requester's session. Nothing here writes; T2 named
decisions never become thread cards.
"""

from uuid import UUID

from sqlalchemy import select

from pdos_next.agent.domain_bindings import generic_candidates as generic
from pdos_next.agent.session.models import AgentEvent, AgentRun
from pdos_next.core.command_handlers import tier_of
from pdos_next.core.models import Receipt
from pdos_next.core.service import receipt_view, require_access, source_for
from pdos_next.errors import DomainError

from .models import DiscussionAgentRequest

EVENT_LIMIT = 200
RECEIPT_LIMIT = 50
CARD_TIERS = frozenset({"T0", "T1"})
OWNER_OPERATIONS = frozenset(
    {
        "work.task.assign",
        "work.task.revise",
        "work.plan.apply",
        "work.stage.adopt",
        "work.stage.milestone.bind",
        "work.stage.review.submit",
    }
)
ASSIGNEE_OPERATIONS = frozenset({"work.task.accept", "work.commitment.accept"})
RECIPIENT_OPERATIONS = frozenset({"work.task.review"})
HANDLER_LABELS = {
    "owner": "项目负责人",
    "assignee": "受派人",
    "recipient": "成果接收人",
    "writer": "有写入权限的成员",
}
NOTE = (
    "确认时服务器按确认人本人的当前权限重新核对对象与操作；"
    "看不到其中任何一条来源的人看不到这张卡，也不能确认。"
)


def shared_request(s, ctx, run):
    """The thread request behind this run when it was asked in a shared thread."""
    if run is None or run.tenant_id != ctx.tenant_id:
        return None
    row = s.scalar(
        select(DiscussionAgentRequest).where(
            DiscussionAgentRequest.tenant_id == ctx.tenant_id,
            DiscussionAgentRequest.run_id == run.id,
        )
    )
    if row is None or row.private_only:
        return None
    return row


def may_confirm_for_requester(s, ctx, run):
    """P64: may this human confirm a candidate prepared in somebody else's run?

    Called by the generic candidate guard before preview and execution, in the
    confirmer's own transaction. True only for a shared-thread run whose project the
    confirmer still reads and whose every frozen source they can read now; the command
    itself is then checked as theirs by the ordinary command path.
    """
    from .agent import covered
    from .service import _full

    if ctx.agent_run_id or getattr(ctx, "run_id", None):
        return False
    row = shared_request(s, ctx, run)
    if row is None or row.category_id != ctx.category_id or row.product_id != run.product_id:
        return False
    from pdos_next.domain.projects.models import Project

    project = s.scalar(
        select(Project).where(
            Project.tenant_id == ctx.tenant_id,
            Project.id == row.project_id,
            Project.product_id == row.product_id,
        )
    )
    if project is None or not _full(s, ctx, project):
        return False
    return covered(s, row.manifest)


def _people(s, ctx, ids):
    from .service import _people as names

    return names(s, ctx, {value for value in ids if value is not None})


def _task(s, ctx, project, task_id):
    from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion

    pointer = s.scalar(
        select(WorkTaskCurrent).where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.project_id == project.id,
            WorkTaskCurrent.task_id == task_id,
        )
    )
    if pointer is None:
        return None
    version = s.get(WorkTaskVersion, pointer.version_id)
    return (version.body or {}) if version is not None else None


def _uuid(value):
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def handler(s, ctx, project, command):
    """Who this card is for, and whether the reader is that person (a display hint)."""
    operation = command.operation
    payload = command.payload or {}
    if operation in OWNER_OPERATIONS:
        return "owner", project.owner_id
    if operation in ASSIGNEE_OPERATIONS | RECIPIENT_OPERATIONS:
        task_ref = payload.get("task") if isinstance(payload.get("task"), dict) else None
        task_id = _uuid((task_ref or {}).get("id") or payload.get("task_id"))
        body = _task(s, ctx, project, task_id) if task_id else None
        if body is None:
            return "writer", None
        key = "recipient_id" if operation in RECIPIENT_OPERATIONS else "assignee_id"
        return ("recipient" if key == "recipient_id" else "assignee"), _uuid(body.get(key))
    return "writer", None


def named_actor(s, ctx, run, command):
    """The other person a shared-thread card is for, when its operation names one.

    Only for runs asked in a shared thread (not 只给自己看), only for operations whose
    rule names one actor (the assignee accepts, the recipient reviews), and only when
    that person is not the requester. Read under the requester's own access.
    """
    if command.operation not in ASSIGNEE_OPERATIONS | RECIPIENT_OPERATIONS:
        return None
    row = shared_request(s, ctx, run)
    if row is None:
        return None
    from pdos_next.domain.projects.models import Project

    project = s.scalar(
        select(Project).where(
            Project.tenant_id == ctx.tenant_id,
            Project.id == row.project_id,
            Project.product_id == row.product_id,
        )
    )
    if project is None:
        return None
    _, person = handler(s, ctx, project, command)
    return person if person is not None and person != run.requester_id else None


def _can_write(s, ctx, product_id):
    try:
        require_access(s, ctx, product_id, write=True)
    except DomainError:
        return False
    return True


def _sources_readable(s, ctx, run, command):
    try:
        for reference in command.source_read_set:
            source_for(s, ctx, run.product_id, reference.artifact_id, reference.expected_revision)
    except DomainError:
        return False
    return True


def _receipt_for(s, ctx, run, command):
    """Whoever confirmed it: the receipt of this exact frozen command, if readable."""
    receipt = s.scalar(
        select(Receipt)
        .where(
            Receipt.tenant_id == ctx.tenant_id,
            Receipt.command_id == command.command_id,
            Receipt.operation == command.operation,
        )
        .order_by(Receipt.created_at)
        .limit(1)
    )
    if (
        receipt is None
        or receipt.category_id != run.category_id
        or receipt.product_id != run.product_id
    ):
        return None
    return receipt


def _verified(rs, run, event):
    """In the requester's read session: the frozen command, or None when it no longer holds."""
    from pydantic import ValidationError

    from pdos_next.agent.domain_bindings.execution import check_run_binding, scope_for_run

    try:
        check_run_binding(run, scope_for_run(run), for_write=False)
        command = generic.read_bound(rs, run, event)
        tier = tier_of(command.operation)
    except (DomainError, KeyError, TypeError, ValueError, ValidationError):
        return None
    return command if tier in CARD_TIERS else False  # False: T2 is never a thread card


def _candidate(s, ctx, project, run, event, command, writable):
    """One card for this reader, or None when the reader may not see it (hidden)."""
    body = event["body"]
    label = body.get("label") or generic.OPERATION_LABELS.get(
        (body.get("command") or {}).get("operation", ""), "领域候选"
    )
    card = {
        "event_id": str(event["id"]),
        "sequence": event["sequence"],
        "operation": (body.get("command") or {}).get("operation"),
        "label": label,
        "title": body.get("title") or label,
        "state": "unavailable",
        "command": None,
        "receipt": None,
        "requested_by": None,
        "confirmed_by": None,
        "confirmed_by_other": False,
        "handler": None,
        "handler_label": None,
        "handler_id": None,
        "handler_name": None,
        "can_confirm": False,
        "blocked_reason": None,
    }
    if run.reverted_at or run.state == "cancelled" or body.get("cancel_epoch") != run.cancel_epoch:
        return {**card, "state": "cancelled"}
    if command is False:
        return None
    if command is None:
        return card
    if not _sources_readable(s, ctx, run, command):
        return None
    receipt = _receipt_for(s, ctx, run, command)
    if receipt is not None:
        card.update(
            state="adopted",
            receipt=receipt_view(receipt),
            confirmed_by=str(receipt.requester_id),
            confirmed_by_other=receipt.requester_id != run.requester_id,
        )
        return card
    kind, person = handler(s, ctx, project, command)
    mine = person is None or person == ctx.requester_id
    card.update(
        state="pending",
        command=command.model_dump(mode="json"),
        handler=kind,
        handler_label=HANDLER_LABELS[kind],
        handler_id=str(person) if person else None,
        can_confirm=bool(writable and mine),
        blocked_reason=None
        if writable and mine
        else "当前只有读取权限。"
        if not writable
        else f"由{HANDLER_LABELS[kind]}本人确认。",
    )
    return card


class _RunFacts:
    """Plain copy of the run fields a card needs; the ORM row stays in its own session."""

    def __init__(self, run):
        for key in (
            "id", "tenant_id", "requester_id", "category_id", "product_id", "project_id",
            "state", "cancel_epoch", "reverted_at",
        ):
            setattr(self, key, getattr(run, key))


def _requester_read(s, row):
    """Read the run and its generic candidate events as the run's own requester.

    Same pattern as the thread delivery (`agent_delivery.deliver`): the reader has
    already been checked against the thread and every source the run read; the run
    row itself stays unreadable to them and is never returned.
    """
    from pdos_next.core.database import tenant_session

    with tenant_session(
        s.get_bind(),
        row.tenant_id,
        actor_id=row.requester_id,
        requester_id=row.requester_id,
        category_id=row.category_id,
        read_snapshot=True,
    ) as rs:
        run = rs.get(AgentRun, row.run_id)
        if run is None or run.tenant_id != row.tenant_id:
            return None, []
        events = list(
            rs.scalars(
                select(AgentEvent)
                .where(
                    AgentEvent.tenant_id == row.tenant_id,
                    AgentEvent.run_id == run.id,
                    AgentEvent.body["type"].astext == "domain_candidate",
                    AgentEvent.body["kind"].astext == generic.KIND,
                )
                .order_by(AgentEvent.sequence)
                .limit(EVENT_LIMIT)
            )
        )
        checked = [
            ({"id": event.id, "sequence": event.sequence, "body": dict(event.body)},
             _verified(rs, run, event))
            for event in events
        ]
        return _RunFacts(run), checked


def _t0_receipts(s, ctx, run):
    rows = list(
        s.scalars(
            select(Receipt)
            .where(Receipt.tenant_id == ctx.tenant_id, Receipt.agent_run_id == run.id)
            .order_by(Receipt.created_at, Receipt.id)
            .limit(RECEIPT_LIMIT + 1)
        )
    )
    items = []
    for row in rows[:RECEIPT_LIMIT]:
        try:
            tier = tier_of(row.operation)
        except DomainError:
            continue
        if tier != "T0":
            continue
        items.append(
            {
                **receipt_view(row),
                "label": generic.OPERATION_LABELS.get(row.operation, row.operation),
            }
        )
    return items, len(rows) > RECEIPT_LIMIT


def cards(s, ctx, project, thread, request_id):
    """`GET …/agent-requests/{id}/candidates`: the cards this reader may see now."""
    from .agent import _request, covered

    row = _request(s, ctx, thread, request_id)
    own = row.requester_id == ctx.requester_id
    if row.private_only and not own:
        raise DomainError("FORBIDDEN_SCOPE", "这次请求只给发起人看。", 403)
    base = {
        "request_id": str(row.id),
        "run_id": str(row.run_id) if own else None,
        "own": own,
        "note": NOTE,
        "items": [],
        "hidden_count": 0,
        "t0_receipts": [],
        "t0_more": False,
        "can_revert": False,
        "revert": None,
    }
    if not own and not covered(s, row.manifest):
        # The reader cannot read every source this run read: nothing is shown or confirmable.
        return {**base, "covered": False, "hidden_count": None}
    run, events = _requester_read(s, row)
    if run is None:
        raise DomainError("FORBIDDEN_SCOPE", "这次运行已不可读。", 403)
    writable = _can_write(s, ctx, run.product_id)
    items, hidden = [], 0
    for event, command in events:
        card = _candidate(s, ctx, project, run, event, command, writable)
        if card is None:
            hidden += 1
            continue
        items.append(card)
    names = _people(
        s,
        ctx,
        {run.requester_id}
        | {_uuid(item["confirmed_by"]) for item in items}
        | {_uuid(item.get("handler_id")) for item in items},
    )
    requester = names.get(run.requester_id, "成员")
    for item in items:
        item["requested_by"] = requester
        if item["confirmed_by"]:
            item["confirmed_by_name"] = names.get(_uuid(item["confirmed_by"]), "成员")
        if item.get("handler_id"):
            item["handler_name"] = names.get(_uuid(item["handler_id"]), "成员")
    receipts, more = _t0_receipts(s, ctx, run)
    revertible = own and bool(receipts) and run.reverted_at is None
    return {
        **base,
        "covered": True,
        "reverted": run.reverted_at is not None,
        "requested_by": requester,
        "items": items,
        "hidden_count": hidden,
        "t0_receipts": receipts,
        "t0_more": more,
        "can_revert": revertible,
        "revert": {
            "operation": "ai.run.revert",
            "product_id": str(run.product_id) if run.product_id else None,
            "expected_revision": run.cancel_epoch + 1,
        }
        if revertible
        else None,
    }
