"""P271 unit tests: instructed_direct exclusion list, rule scope, and tiered D885 taint."""

from types import SimpleNamespace
from uuid import uuid4

from pdos_next.agent.domain_bindings import instructed_direct


def test_p271_conversation_exclusion_list_allows_everyday_t1_and_blocks_destructive():
    # Everyday internal T1 writes are allowed in live conversation.
    for op, payload in (
        ("scope_note.save", {"title": "备忘"}),
        ("scope_note.retire", {"action": "withdraw"}),
        ("work.task.accept", {"reason": "我来接"}),
        ("work.task.start", {"reason": "开工"}),
        ("work.task.assign", {"assignee_id": str(uuid4())}),
        ("work.task.revise", {"action": "edit", "due_at": "2026-12-20T18:00:00+08:00"}),
        ("work.task.revise", {"action": "step_back"}),
        ("quality.issue.triage", {"severity": "major"}),
        ("cost.inputs.record", {"currency": "CNY"}),
        ("build.create", {"name": "EVT2"}),
        ("test.results.import", {"rows": []}),
    ):
        assert instructed_direct._operation_allowed(op, {"payload": payload}, rule=False), op

    # Destructive, irreversible, heavy-gate, or cross-party operations stay confirmation cards.
    for op, payload in (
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
        assert not instructed_direct._operation_allowed(op, {"payload": payload}, rule=False), op


def test_p271_unattended_rule_scope_stays_narrow():
    assert instructed_direct._operation_allowed("scope_note.save", {"payload": {}}, rule=True)
    assert instructed_direct._operation_allowed("work.task.assign", {"payload": {}}, rule=True)
    assert instructed_direct._operation_allowed(
        "work.task.revise", {"payload": {"action": "edit"}}, rule=True
    )
    assert not instructed_direct._operation_allowed(
        "work.task.revise", {"payload": {"action": "step_back"}}, rule=True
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
    assert not instructed_direct._taint_blocks(earlier_internal, base_run, "work.task.revise")
    assert not instructed_direct._taint_blocks(earlier_internal, base_run, "scope_note.save")
    #   b) Higher-impact T1 op -> still BLOCKED (stays confirmation card).
    assert instructed_direct._taint_blocks(earlier_internal, base_run, "cost.inputs.record")
    assert instructed_direct._taint_blocks(earlier_internal, base_run, "engineering.bom.revise")
    #   c) Bare/ambiguous continuation ("继续", "好的", "ok") -> still BLOCKED!
    for bare in ("继续", "好的。", "ok", "办吧", "行"):
        bare_run = SimpleNamespace(**{**base_run.__dict__, "goal": bare})
        assert instructed_direct._taint_blocks(earlier_internal, bare_run, "work.task.revise"), bare


def test_p271_undo_hint_always_returns_text():
    assert "撤回" in instructed_direct.undo_hint("scope_note.save")
    assert "按你的规则" in instructed_direct.undo_hint("work.task.assign", rule=True)
    assert instructed_direct.undo_hint("cost.inputs.record") == instructed_direct.DEFAULT_UNDO_HINT
