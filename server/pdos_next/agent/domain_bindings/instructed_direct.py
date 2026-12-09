"""Instructed direct handling of a T1 candidate (P250 item 1, D816).

When the requester asks 小Pai in their own conversation to do something they could do
themselves on the page, the one confirmation T1 needs is that instruction. This module
decides, from stored facts only, whether a just-recorded generic candidate may be
adopted at once, and adopts it exactly as the requester's own click would: the frozen
command is sent through the ordinary command path as the requester (core ``execute``
mints and consumes the P241 one-step confirmation, ``generic_candidates.check_command``
re-verifies the frozen candidate against its Run), so permissions, sources, receipts,
audit and request keys are the page's own. Nothing here reads a model argument as a
policy fact (non-negotiable 2).

Eligible only when every fact holds; otherwise the candidate card stays as before:
- the operation is in the closed list below (since D853 an acceptance carries no promise,
  so its reverse takes back everything it wrote);
- the Run is the requester's own interactive conversation in the main scope: not
  DingTalk, an answer to a follow-up action, or a shared discussion thread; or, since P267
  (D825), a Run of the requester's own rule, admitted on the version that is still active
  (activating the rule was the one confirmation; the server's status-update template and
  deterministic summaries are not such rules);
- the requester is an active human;
- no Run of this conversation has read outside content (research, MCP, DingTalk,
  extracted originals, another conversation's history), so content read in an earlier turn
  cannot steer a direct write after a bare "继续" (indirect injection, D885);
- fewer than ``LIMIT`` candidates were already adopted this way in the Run;
- the loaded skill is enabled, not revoked, not on a quality hold and under its
  withdrawal threshold (the same gate as the P165 exemption).

The closed list (P250 implementation note, D816): an operation enters only once it has a
reverse the requester can run alone for that one write.
- ``scope_note.save``: a team memo; ``scope_note.retire`` (``withdraw``) takes it back.
- ``work.task.accept`` / ``work.task.start`` on a task assigned to the requester: only the
  assignee may do these at all; ``work.task.revise`` with action ``step_back`` (migration
  ``s0_0970``) returns the task exactly to the step before, while it is still the newest one.
Adding an operation needs a P250 note with its reason and a test.
"""

from sqlalchemy import func, select

from pdos_next.agent.session.models import AgentEvent, AgentRun, AgentToolCall
from pdos_next.core.contracts import Command
from pdos_next.core.models import Principal, RequestKey
from pdos_next.errors import DomainError

OPERATIONS = frozenset({"scope_note.save", "work.task.accept", "work.task.start"})
RULE_TRIGGERS = frozenset({"automation_manual", "automation_service"})
LIMIT = 5
ADOPTED = "adopted"
OUTSIDE_PREFIXES = ("research.", "mcp.", "dingtalk.")
OUTSIDE_TOOLS = frozenset({"evidence.extract", "assistant.extract", "conversation.history"})
UNDO_HINTS = {
    "scope_note.save": "要撤回这条备忘，告诉小Pai“撤回刚才的备忘”，或在备忘上停用。",
    "work.task.accept": "已按你的指示承接。要撤回，点这条记录上的“撤回这一项”，任务回到待承接。",
    "work.task.start": "已按你的指示登记开工。要撤回，点这条记录上的“撤回这一项”，回到开工之前。",
}


def _outside_content_read(session, run):
    """D885: outside content read anywhere in this conversation, not only in this Run.

    Earlier turns reach the model through conversation memory, so a page read by research in
    turn 1 could steer a direct write in turn 3 after the requester only says "继续". Every Run
    of the conversation (and the Run this one continues) counts; ``conversation.history`` can
    carry another conversation's research rows, so reading it counts too.
    """
    lineage = select(AgentRun.id).where(
        AgentRun.tenant_id == run.tenant_id,
        AgentRun.session_id == run.session_id,
        AgentRun.requester_id == run.requester_id,
    )
    runs = [run.id] + ([run.continued_from_id] if run.continued_from_id else [])
    tools = session.scalars(
        select(AgentToolCall.tool).where(
            AgentToolCall.tenant_id == run.tenant_id,
            AgentToolCall.run_id.in_(runs) | AgentToolCall.run_id.in_(lineage),
        )
    ).all()
    return any(tool in OUTSIDE_TOOLS or tool.startswith(OUTSIDE_PREFIXES) for tool in tools)


def adopted_count(session, run):
    """Generic candidates of this Run already adopted by the requester's own command.

    A T1 candidate has no tool-call ledger row (only reads and T0 writes do), so the count
    comes from the Run's candidate events: one is adopted once the requester's request key
    for its frozen command has a receipt, the same lookup the candidate projection uses. A
    card the requester confirmed on the page while the Run was still going counts too, which
    only keeps the cap tighter.
    """
    from .generic_candidates import KIND

    keys = session.scalars(
        select(AgentEvent.body["command"]["idempotency_key"].astext).where(
            AgentEvent.tenant_id == run.tenant_id,
            AgentEvent.run_id == run.id,
            AgentEvent.body["type"].astext == "domain_candidate",
            AgentEvent.body["kind"].astext == KIND,
        )
    ).all()
    keys = [key for key in keys if key]
    if not keys:
        return 0
    return session.scalar(
        select(func.count()).select_from(RequestKey).where(
            RequestKey.tenant_id == run.tenant_id,
            RequestKey.actor_id == run.requester_id,
            RequestKey.key.in_(keys),
        )
    )


def _rule_still_active(session, run):
    """P267 (D825): the Run's own rule is still active on the version that admitted it."""
    from pdos_next.domain.automations.models import AutomationRuleCurrent
    from pdos_next.domain.automations.runtime import binding

    try:
        bound = binding(session, run)
    except DomainError:
        return False
    if bound is None:
        return False
    admission, spec = bound
    if spec.personal_summary is not None or spec.template is not None:
        return False
    current = session.scalar(
        select(AutomationRuleCurrent).where(
            AutomationRuleCurrent.tenant_id == run.tenant_id,
            AutomationRuleCurrent.rule_id == admission.rule_id,
        )
    )
    return (
        current is not None
        and current.state == "active"
        and current.owner_id == run.requester_id
        and current.published_version_id == admission.published_version_id
    )


def _rule_run(session, scope):
    run = session.get(AgentRun, scope.run_id)
    return run is not None and run.trigger in RULE_TRIGGERS


def undo_hint(operation, *, rule=False):
    hint = UNDO_HINTS.get(operation)
    return hint.replace("按你的指示", "按你的规则") if hint and rule else hint


def eligible(owner, session, scope, spec, intent_key, command=None):
    """True when this generic candidate may be adopted at once. Fails closed."""
    if (
        spec.name not in OPERATIONS
        or spec.tier != "T1"
        or spec.prepare_only
        or scope.isolation != "main"
        or getattr(owner, "engine", None) is None
    ):
        return False
    run = session.get(AgentRun, scope.run_id)
    versions = (run.versions or {}) if run is not None else {}
    rule = run is not None and run.trigger in RULE_TRIGGERS
    if (
        run is None
        or (run.trigger != "conversation" and not rule)
        or versions.get("dingtalk")
        or versions.get("work_followup_action") is not None
        or run.reverted_at
        or run.state == "cancelled"
    ):
        return False
    person = session.get(Principal, run.requester_id)
    if person is None or person.kind != "human" or not getattr(person, "active", True):
        return False
    if rule and not _rule_still_active(session, run):
        return False
    from pdos_next.core.service import Context

    from .generic_candidates import _shared_thread, _source

    ctx = Context(run.tenant_id, run.requester_id, run.requester_id, category_id=run.category_id)
    if _shared_thread(session, ctx, run):
        return False
    if _outside_content_read(session, run) or adopted_count(session, run) >= LIMIT:
        return False
    source = _source(session, scope, run, spec.name, intent_key, catalog=owner.catalog)
    if source is None:
        return False
    from .private_drafts import _skill_gate_ok

    # The model version is the one bound to the model call that proposed this write.
    call = session.get(AgentToolCall, source.model_call_id)
    model_version = (call.execution_binding or {}).get("model_version") if call else None
    return _skill_gate_ok(session, scope, source.skill, model_version=model_version, lock=False)


def _record_adoption(session, scope, candidate, command, receipt):
    """D886: the Run keeps that 小Pai adopted this candidate on the requester's instruction.

    The receipt and request key are the requester's own, exactly as a click on the card; this
    event, written in the same transaction, is what tells the two apart afterwards. Its id
    follows the candidate, so a retried adoption (same receipt) does not add a second one.
    """
    from uuid import NAMESPACE_URL, uuid5

    event_id = uuid5(NAMESPACE_URL, f"pdos-next:instructed-adoption:{candidate.get('event_id')}")
    if session.get(AgentEvent, event_id) is not None:
        return
    session.add(
        AgentEvent(
            id=event_id,
            tenant_id=scope.tenant_id,
            run_id=scope.run_id,
            sequence=session.scalar(
                select(func.coalesce(func.max(AgentEvent.sequence), 0)).where(
                    AgentEvent.run_id == scope.run_id
                )
            )
            + 1,
            body={
                "type": "domain_candidate_adopted",
                "by": "rule" if _rule_run(session, scope) else "instruction",
                "candidate_event_id": candidate.get("event_id"),
                "operation": command.operation,
                "idempotency_key": command.idempotency_key,
                "receipt_id": str(receipt["id"]),
            },
        )
    )
    session.flush()


def adopt(owner, scope, candidate):
    """Send the frozen candidate as the requester's own command; on refusal keep the card."""
    from pdos_next.core.database import category_transaction
    from pdos_next.core.service import Context, execute

    command = Command.model_validate(candidate["command"])
    ctx = Context(
        scope.tenant_id, scope.requester_id, scope.requester_id, category_id=scope.category_id
    )
    rule = []

    def adopt_and_record(s):
        receipt = execute(s, ctx, command)
        _record_adoption(s, scope, candidate, command, receipt)
        rule[:] = [_rule_run(s, scope)]
        return receipt

    try:
        receipt = category_transaction(owner.engine, ctx, adopt_and_record)
    except DomainError:
        # The page path refused (permission, version, state): the person decides on the card.
        return candidate
    return {
        "state": ADOPTED,
        "requires_human": False,
        "write_tier": "T1",
        "adopted_by_instruction": True,
        "event_id": candidate.get("event_id"),
        "operation": command.operation,
        "receipt": {
            "id": receipt["id"],
            "subject_id": receipt.get("subject_id"),
            "subject_revision": receipt.get("subject_revision"),
        },
        "undo": undo_hint(command.operation, rule=bool(rule and rule[0])),
    }
