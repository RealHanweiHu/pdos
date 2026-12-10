"""Instructed direct handling of a T1 candidate (P250 item 1 / D816 / P271).

When the requester asks 小Pai in their own interactive conversation to do an everyday
internal T1 action they could already click in one step on the page, that explicit
instruction is the one confirmation T1 needs. This module decides, from stored facts only,
whether a just-recorded generic candidate may be adopted at once, and adopts it exactly
as the requester's own click would: the frozen command is sent through the ordinary command
path as the requester (core ``execute`` mints and consumes the P241 one-step confirmation,
``generic_candidates.check_command`` re-verifies the frozen candidate against its Run), so
permissions, sources, receipts, audit and request keys are the page's own. Nothing here
reads a model argument as a policy fact (non-negotiable 2).

P271 policy (exclusion list + tiered D885 taint):
- Live interactive conversation (``trigger == "conversation"``): every T1 operation in
  ``generic_candidates.OPERATIONS`` is eligible EXCEPT explicit destructive, irreversible,
  cross-party-handoff, or heavy-gate operations in ``CONVERSATION_EXCLUDED_OPERATIONS``
  (and ``work.task.revise`` actions other than ``edit`` / ``step_back``; ``scope_note.retire``
  actions other than ``withdraw``).
- Unattended personal automation rules (``automation_manual`` / ``automation_service``, P267):
  stay scoped to ``RULE_DIRECT_OPERATIONS`` (reversible team memos and safe task updates),
  admitted on the rule version that is still active.
- Tiered indirect-injection taint (D885 + P271):
  - Hard external untrusted content (``research.*``, ``mcp.*``, ``dingtalk.*``) taints the
    ENTIRE conversation (all turns stay confirmation cards).
  - Internal workspace reads (``evidence.extract``, ``assistant.extract``,
    ``conversation.history``) always taint the SAME Run; in a LATER turn, a bare/ambiguous
    continuation ("继续", "好的", "ok", etc.) still stays a card, while a fresh explicit
    instruction may directly execute ``LOW_RISK_INTERNAL_OPERATIONS``.
"""

import re

from sqlalchemy import func, select

from pdos_next.agent.session.models import AgentEvent, AgentRun, AgentToolCall
from pdos_next.core.contracts import Command
from pdos_next.core.models import Principal, RequestKey
from pdos_next.errors import DomainError

# P271: destructive, irreversible, cross-party, or heavy-gate T1 operations that ALWAYS
# require an explicit confirmation card even in live interactive conversation.
CONVERSATION_EXCLUDED_OPERATIONS = frozenset(
    {
        "evidence.claim.withdraw",
        "evidence.original.withdraw",
        "evidence.lifecycle.cancel",
        "evidence.lifecycle.protection.record",
        "evidence.lifecycle.quarantine",
        "evidence.lifecycle.restore",
        "evidence.lifecycle.upload.abandon",
        "quality.issue.merge",
        "product.variant.rebase",
        "work.stage.review.submit",
        "work.plan.apply",
        "build.start",
        "test.run.start",
        "change.order.prepare",
        "change.effectivity.record",
        "npi.manufacturing_baseline.record",
        "verification.handoff.offer",
        "verification.handoff.accept",
        "verification.handoff.return",
    }
)

# P267 / P271: unattended personal automation rules stay scoped to easily reversible memos
# and safe task updates (never bulk BOM/cost/test writes).
RULE_DIRECT_OPERATIONS = frozenset(
    {
        "scope_note.save",
        "work.task.accept",
        "work.task.start",
        "work.task.assign",
        "work.task.revise",
    }
)

# P271: low-risk reversible internal operations allowed on a fresh explicit instruction in
# later turns after an earlier turn read internal workspace documents or chat history.
LOW_RISK_INTERNAL_OPERATIONS = frozenset(
    {
        "scope_note.save",
        "scope_note.retire",
        "work.task.accept",
        "work.task.start",
        "work.task.assign",
        "work.task.revise",
    }
)

# Backward-compatible export of the original core reversible operations.
OPERATIONS = frozenset({"scope_note.save", "work.task.accept", "work.task.start"})

RULE_TRIGGERS = frozenset({"automation_manual", "automation_service"})
LIMIT = 5
ADOPTED = "adopted"

# Tier 1 taint: untrusted external content — blocks direct execution across the whole conversation.
OUTSIDE_PREFIXES = ("research.", "mcp.", "dingtalk.")
# Tier 2 taint: internal workspace extraction / chat history — blocks same Run and bare follow-ups.
OUTSIDE_TOOLS = frozenset({"evidence.extract", "assistant.extract", "conversation.history"})

_BARE_CONTINUATIONS = frozenset(
    {
        "继续",
        "好",
        "好的",
        "好吧",
        "行",
        "可以",
        "确定",
        "确认",
        "执行",
        "办吧",
        "开始",
        "ok",
        "yes",
        "y",
        "go",
        "continue",
        "proceed",
    }
)
_PUNCT = re.compile(r"[\s，。！？,.!?；;：:、~～]+")

UNDO_HINTS = {
    "scope_note.save": "要撤回这条备忘，告诉小Pai“撤回刚才的备忘”，或在备忘上停用。",
    "scope_note.retire": "已按你的指示撤回备忘，记录仍保留在历史中。",
    "work.task.accept": "已按你的指示承接。要撤回，点这条记录上的“撤回这一项”，任务回到待承接。",
    "work.task.start": "已按你的指示登记开工。要撤回，点这条记录上的“撤回这一项”，回到开工之前。",
    "work.task.assign": "已按你的指示分派任务。如需调整，可直接告诉小Pai 或在任务页改派。",
    "work.task.revise": "已按你的指示更新任务。如需恢复，可告诉小Pai 改回或在任务页修改。",
}
DEFAULT_UNDO_HINT = "已按你的指示直接保存。如有偏差，可在对应页面修改或告诉小Pai 调整。"


def _payload_of(command):
    if command is None:
        return {}
    if isinstance(command, dict):
        payload = command.get("payload")
        return payload if isinstance(payload, dict) else {}
    payload = getattr(command, "payload", None)
    return payload if isinstance(payload, dict) else {}


def _operation_allowed(operation, command, *, rule):
    """True when this T1 operation (and its payload action) is permitted for direct execution."""
    from .generic_candidates import OPERATIONS as GENERIC_OPERATIONS
    from .tools import HUMAN_ONLY

    if operation not in GENERIC_OPERATIONS or operation in HUMAN_ONLY:
        return False
    if operation in CONVERSATION_EXCLUDED_OPERATIONS:
        return False
    if rule and operation not in RULE_DIRECT_OPERATIONS:
        return False
    payload = _payload_of(command)
    if operation == "work.task.revise":
        allowed_actions = ("edit",) if rule else ("edit", "step_back")
        return payload.get("action") in allowed_actions
    if operation == "scope_note.retire":
        return payload.get("action") == "withdraw"
    return True


def _is_bare_continuation(goal):
    """True when the turn's user message is too short or generic to override earlier extraction."""
    if not isinstance(goal, str):
        return True
    cleaned = _PUNCT.sub("", goal.strip().casefold())
    return len(cleaned) < 4 or cleaned in _BARE_CONTINUATIONS


def _taint_blocks(session, run, operation):
    """Tiered D885 taint check.

    - External untrusted sources (research.*, mcp.*, dingtalk.*): block across the entire
      conversation (same Run and any earlier Run of the conversation).
    - Internal workspace extraction / chat history (evidence.extract, assistant.extract,
      conversation.history): always block in the SAME Run; in a LATER turn, block unless
      the user wrote a fresh explicit instruction (not bare "继续"/"ok") AND the operation
      is in LOW_RISK_INTERNAL_OPERATIONS.
    """
    lineage = select(AgentRun.id).where(
        AgentRun.tenant_id == run.tenant_id,
        AgentRun.session_id == run.session_id,
        AgentRun.requester_id == run.requester_id,
    )
    earlier_runs = [run.continued_from_id] if run.continued_from_id else []
    rows = session.execute(
        select(AgentToolCall.run_id, AgentToolCall.tool).where(
            AgentToolCall.tenant_id == run.tenant_id,
            AgentToolCall.run_id.in_([run.id, *earlier_runs])
            | AgentToolCall.run_id.in_(lineage),
        )
    ).all()
    earlier_internal = False
    for call_run_id, tool in rows:
        if tool.startswith(OUTSIDE_PREFIXES):
            return True
        if tool in OUTSIDE_TOOLS:
            if call_run_id == run.id:
                return True
            earlier_internal = True
    if not earlier_internal:
        return False
    if operation not in LOW_RISK_INTERNAL_OPERATIONS:
        return True
    return _is_bare_continuation(getattr(run, "goal", None))


def _outside_content_read(session, run, *, operation=None):
    """Compatibility helper retained for callers/tests inspecting taint directly."""
    return _taint_blocks(session, run, operation)


def adopted_count(session, run):
    """Generic candidates of this Run already adopted by the requester's own command."""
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
    hint = UNDO_HINTS.get(operation, DEFAULT_UNDO_HINT)
    return hint.replace("按你的指示", "按你的规则") if rule else hint


def eligible(owner, session, scope, spec, intent_key, command=None):
    """True when this generic candidate may be adopted at once. Fails closed."""
    if (
        spec.tier != "T1"
        or spec.prepare_only
        or scope.isolation != "main"
        or getattr(owner, "engine", None) is None
        or not _operation_allowed(spec.name, command, rule=False)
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
    if rule and not _operation_allowed(spec.name, command, rule=True):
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
    if _taint_blocks(session, run, spec.name) or adopted_count(session, run) >= LIMIT:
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
    """D886: the Run keeps that 小Pai adopted this candidate on the requester's instruction."""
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
