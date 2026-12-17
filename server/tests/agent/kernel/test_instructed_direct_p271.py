"""Instructed direct handling: the closed list (P276 / D930), rule scope, tiered D885 taint."""

from types import SimpleNamespace
from uuid import uuid4

from pdos_next.agent.domain_bindings import generic_candidates, instructed_direct
from pdos_next.agent.domain_bindings.tools import HUMAN_ONLY, default_registry
from pdos_next.core.command_handlers import tier_of


def _direct_in_conversation(op, payload=None):
    return instructed_direct._operation_allowed(op, {"payload": payload or {}}, rule=False)


def test_conversation_direct_set_is_exactly_the_closed_list():
    # P276 / D930: fail-closed. Of all generic candidate operations, only the closed list
    # may be done at once; a new generic operation stays a card until it is listed here.
    direct = {op for op in generic_candidates.OPERATIONS if _direct_in_conversation(op)}
    assert direct == set(instructed_direct.INSTRUCTED_DIRECT_OPERATIONS)
    # P292: an issue or risk joins with its reverse ``work.issue.withdraw`` (the reporter
    # takes it back while nobody has followed it up; it leaves every list and count).
    assert direct == {"scope_note.save", "work.task.accept", "work.task.start", "work.issue.record"}
    assert instructed_direct.OPERATIONS == instructed_direct.INSTRUCTED_DIRECT_OPERATIONS


def test_every_listed_operation_is_reachable_and_says_how_to_undo_it():
    # AGENTS.md non-negotiable 1 / P250: a direct operation is a T1 tool 小Pai can draft
    # (``eligible`` refuses any other spec tier, e.g. the NPI pre-baseline T0 elevation of
    # ``work.task.assign``/``revise`` that left P271's entries dead) and carries undo text.
    registry = default_registry()
    for op in instructed_direct.INSTRUCTED_DIRECT_OPERATIONS:
        assert op in generic_candidates.OPERATIONS, op
        assert op not in HUMAN_ONLY, op
        assert tier_of(op) == "T1", op
        spec = registry.get(op)
        assert spec.tier == "T1" and not spec.prepare_only, op
        assert op in instructed_direct.UNDO_HINTS, op
    listed = instructed_direct.INSTRUCTED_DIRECT_OPERATIONS
    # P292: rules do the same list except issue recording (no dedupe across rule runs yet).
    assert instructed_direct.RULE_DIRECT_OPERATIONS == listed - {"work.issue.record"}


def test_conversation_closed_list_keeps_everything_without_a_reverse_as_a_card():
    # Memo save (withdrawn by scope_note.retire) and own accept/start (step back).
    for op, payload in (
        ("scope_note.save", {"title": "备忘"}),
        ("work.task.accept", {"reason": "我来接"}),
        ("work.task.start", {"reason": "开工"}),
        ("work.issue.record", {"description": "样件外壳划伤"}),
    ):
        assert _direct_in_conversation(op, payload), op
    # The reverse itself is terminal for the issue: it stays a card.
    assert not _direct_in_conversation("work.issue.withdraw", {"reason": "记错了"})

    # No verified reverse command: forward re-edits, terminal withdrawals, recorded facts and
    # decisions (D930), and destructive, heavy-gate and cross-party operations (P271).
    for op, payload in (
        ("work.task.assign", {"assignee_id": str(uuid4())}),
        ("work.task.revise", {"action": "edit", "due_at": "2026-12-20T18:00:00+08:00"}),
        ("work.task.revise", {"action": "step_back"}),
        ("scope_note.retire", {"action": "withdraw"}),
        ("work.task.review", {"decision": "accept"}),
        ("test.results.import", {"rows": []}),
        ("quality.capa.actions.complete", {}),
        ("quality.issue.triage", {"severity": "major"}),
        ("cost.inputs.record", {"currency": "CNY"}),
        ("engineering.bom.revise", {}),
        ("product.definition.update", {}),
        ("build.create", {"name": "EVT2"}),
        ("build.output.record", {}),
        ("npi.pilot.result.record", {}),
        ("change.implementation.record", {}),
        ("work.task.change.decide", {}),
        ("work.task.revise", {"action": "cancel"}),
        ("work.task.revise", {"action": "split"}),
        ("work.task.revise", {"action": "merge"}),
        ("scope_note.retire", {"action": "retire"}),
        ("quality.issue.merge", {}),
        ("build.start", {}),
        ("test.run.start", {}),
        ("work.plan.apply", {}),
        ("work.stage.review.submit", {}),
        ("verification.handoff.offer", {}),
        ("evidence.original.withdraw", {}),
        ("product.variant.rebase", {}),
        ("change.order.prepare", {}),
    ):
        assert not _direct_in_conversation(op, payload), op


def test_change_dispositions_require_confirmation_or_named_human_approval():
    from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
    from pdos_next.domain.change.command_schemas import LIFECYCLE_PAYLOADS

    loaded = SkillCatalog().load("change_control", None, lambda *_: True)
    registry = default_registry()
    for operation in LIFECYCLE_PAYLOADS:
        spec = registry.get(operation)
        if operation in {"change.order.void", "change.order.rescope"}:
            assert tier_of(operation) == "T2"
            assert spec.tier == "T2-prepare-only" and spec.exposure == "human_only"
            assert spec.operation_key is None
            assert operation not in loaded.operations
            assert operation not in generic_candidates.OPERATION_LABELS
        else:
            assert operation in loaded.operations
            assert operation in generic_candidates.OPERATION_LABELS
            assert spec.tier == tier_of(operation) == "T1"
        assert not _direct_in_conversation(operation)
        assert not instructed_direct._operation_allowed(operation, {"payload": {}}, rule=True)


def test_unattended_rule_scope_is_the_p267_closed_list():
    assert instructed_direct._operation_allowed("scope_note.save", {"payload": {}}, rule=True)
    assert instructed_direct._operation_allowed("work.task.start", {"payload": {}}, rule=True)
    # P292: a rule run keeps the card for an issue; the requester's own conversation does not.
    assert not instructed_direct._operation_allowed("work.issue.record", {"payload": {}}, rule=True)
    assert instructed_direct._operation_allowed("work.issue.record", {"payload": {}}, rule=False)
    # P267: task assignment and edits stay cards until ai.run.revert covers work.task.*.
    assert not instructed_direct._operation_allowed("work.task.assign", {"payload": {}}, rule=True)
    assert not instructed_direct._operation_allowed(
        "work.task.revise", {"payload": {"action": "edit"}}, rule=True
    )
    assert not instructed_direct._operation_allowed(
        "cost.inputs.record", {"payload": {}}, rule=True
    )
    assert not instructed_direct._operation_allowed("build.create", {"payload": {}}, rule=True)


class _FakeSession:
    def __init__(self, rows):
        self._rows = rows

    def execute(self, _query):
        return SimpleNamespace(all=lambda: self._rows)


def test_p271_tiered_taint_blocks_external_always_and_allows_explicit_later_turn_after_internal():
    run_id = uuid4()
    earlier_id = uuid4()
    base_run = SimpleNamespace(
        id=run_id,
        tenant_id=uuid4(),
        session_id=uuid4(),
        requester_id=uuid4(),
        continued_from_id=earlier_id,
        goal="把任务截止日期改到下周五并分派给张三",
    )

    # 1. External untrusted source (research/mcp/dingtalk) ALWAYS blocks across turns.
    for tool in ("research.read", "mcp.slack.read", "dingtalk.todos.read"):
        s = _FakeSession([(earlier_id, tool)])
        assert instructed_direct._taint_blocks(s, base_run, "work.task.revise")

    # 2. Internal extraction in the SAME Run always blocks.
    same_turn = _FakeSession([(run_id, "evidence.extract")])
    assert instructed_direct._taint_blocks(same_turn, base_run, "work.task.revise")

    # 3. Internal extraction in an EARLIER turn:
    earlier_internal = _FakeSession([(earlier_id, "evidence.extract")])
    #   a) Explicit user instruction + low-risk reversible internal op -> ALLOWED!
    assert not instructed_direct._taint_blocks(earlier_internal, base_run, "work.task.accept")
    assert not instructed_direct._taint_blocks(earlier_internal, base_run, "scope_note.save")
    #   b) Higher-impact T1 op -> still BLOCKED (stays confirmation card).
    assert instructed_direct._taint_blocks(earlier_internal, base_run, "cost.inputs.record")
    assert instructed_direct._taint_blocks(earlier_internal, base_run, "engineering.bom.revise")
    #   c) Bare/ambiguous continuation ("继续", "好的", "ok") -> still BLOCKED!
    for bare in ("继续", "好的。", "ok", "办吧", "行"):
        bare_run = SimpleNamespace(**{**base_run.__dict__, "goal": bare})
        assert instructed_direct._taint_blocks(earlier_internal, bare_run, "work.task.accept"), bare


def test_p271_undo_hint_always_returns_text():
    assert "撤回" in instructed_direct.undo_hint("scope_note.save")
    assert "按你的规则" in instructed_direct.undo_hint("work.task.accept", rule=True)
    assert instructed_direct.undo_hint("cost.inputs.record") == instructed_direct.DEFAULT_UNDO_HINT
