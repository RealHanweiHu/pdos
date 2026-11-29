"""D788 (P219): Unified WorkingState drives both tail progress note and process-tree projection."""

import json

from pdos_next.agent.kernel.context_budget import estimate_tokens
from pdos_next.agent.kernel.context_runtime import progress_message
from pdos_next.agent.kernel.working_state import build_working_state
from pdos_next.agent.session.process_view import public_working_state


def test_working_state_tail_and_process_projection_share_single_source():
    envelope = {
        "goal": "核对规格差异并准备任务",
        "context_ref": "ctx-rev-7",
        "context": {
            "work_state": {
                "revision": 7,
                "current_goal": "核对 EVT 样件差异",
                "unfinished": ["确认电池容量变更", "补充测试报告"],
            }
        },
    }
    messages = [{"role": "user", "content": json.dumps(envelope, ensure_ascii=False)}]
    tool_results = [
        {"tool": "assistant.search", "value": {"items": [{"id": "1"}]}},
        {"tool": "category.read", "value": {"error": {"code": "FORBIDDEN_SCOPE"}}},
    ]
    pending = [{"tool": "work.task.create", "kind": "domain_candidate"}]

    ws = build_working_state(
        messages=messages,
        goal="fallback",
        turn=4,
        tools_used=2,
        model_limit=12,
        tool_limit=40,
        token_remaining=25000,
        zero_gain_rounds=2,
        tool_results=tool_results,
        pending_resolutions=pending,
    )
    tail = ws.to_tail_message()
    tail_body = json.loads(tail["content"])
    proj = public_working_state(ws.to_process_projection())

    assert tail_body["type"] == "server_progress"
    assert tail_body["working_state_version"] == 1
    assert tail_body["turn"] == proj["turn"] == 4
    assert tail_body["remaining_budget"] == proj["remaining_budget"] == {
        "model_turns": 8,
        "tool_calls": 38,
        "tokens": 25000,
    }
    assert tail_body["carried_unfinished_count"] == proj["carried_unfinished_count"] == 2
    assert proj["work_state_revision"] == 7
    assert [(s["tool"], s["status"]) for s in proj["plan_steps"]] == [
        ("assistant.search", "done"),
        ("category.read", "failed"),
        ("work.task.create", "pending"),
    ]
    assert tail_body["plan_steps"] == [
        {"tool": "assistant.search", "status": "done"},
        {"tool": "category.read", "status": "failed"},
        {"tool": "work.task.create", "status": "pending"},
    ]
    assert "retrieval_hint" in tail_body
    assert estimate_tokens(tail["content"]) <= 300


def test_progress_message_delegates_to_working_state_and_bounds_long_goals():
    long_goal = "核对长目标" * 300
    messages = [{"role": "user", "content": json.dumps({"goal": long_goal}, ensure_ascii=False)}]
    assert progress_message(
        messages=messages, goal=long_goal, turn=2, tools_used=1, model_limit=12, tool_limit=40
    ) is None
    msg = progress_message(
        messages=messages, goal=long_goal, turn=4, tools_used=3, model_limit=12, tool_limit=40,
        tool_results=[{"tool": "demo.read", "value": {"ok": True}}],
    )
    assert msg is not None
    assert estimate_tokens(msg["content"]) <= 300
    parsed = json.loads(msg["content"])
    assert parsed["goal_quote_truncated"] is True
    assert parsed["plan_steps"] == [{"tool": "demo.read", "status": "done"}]


def test_public_working_state_strips_private_or_malformed_fields():
    projected = public_working_state({
        "work_state_revision": 3,
        "turn": 5,
        "tools_used": 4,
        "carried_unfinished_count": 1,
        "private_secret": "do-not-expose",
        "remaining_budget": {"model_turns": 7, "tool_calls": 36, "tokens": None},
        "plan_steps": [
            {"step_id": "step-1", "tool": "assistant.search", "status": "done", "turn": 5,
             "arguments": {"secret": "hidden"}},
            {"step_id": "bad id with spaces", "tool": "x", "status": "done", "turn": 5},
            {"step_id": "step-2", "tool": "y", "status": "bogus", "turn": 5},
        ],
    })
    assert "private_secret" not in projected
    assert projected["plan_steps"] == [
        {"step_id": "step-1", "tool": "assistant.search", "status": "done", "turn": 5}
    ]
