"""The real-model runner reads a refused call's reason back from the workflow history.

The graph keeps a tool's error in two shapes (kernel/graph.py): a tool message
``{"role": "tool", "tool_call_id": id, "content": "<json>"}`` in the state's messages, and
the node's answers keyed by call id. Both reach the history as base64 JSON payloads.
"""

import base64
import json

from tests.agent.kernel.intake_refusals import refusals

ERROR = {"code": "FORBIDDEN_SCOPE", "message": "任务不存在或不在当前范围。",
         "detail": {"reason_key": "task_missing"}}


class History:
    """What ``refusals`` reads from a Temporal history: its JSON with base64 payload data."""

    def __init__(self, *payloads):
        self.payloads = payloads

    def to_json(self):
        return json.dumps({"events": [{"result": {"payloads": [{"data": base64.b64encode(
            json.dumps(payload, ensure_ascii=False).encode()).decode()}]}}
            for payload in self.payloads]})


def test_a_tool_message_and_a_keyed_answer_both_give_the_reason():
    message = {"langgraph_command": None, "result": {"messages": [
        {"role": "assistant", "content": "", "tool_calls": [{"id": "call_a"}]},
        {"role": "tool", "tool_call_id": "call_a",
         "content": json.dumps({"error": ERROR, "next": "改用读到的 task_id"},
                               ensure_ascii=False)},
        {"role": "tool", "tool_call_id": "call_ok", "content": json.dumps({"id": "x"})},
    ]}}
    keyed = {"result": {"batch_answers": {"call_b": {"tool": "work.task.start", "tier": "T1",
                                                     "value": {"error": ERROR}}}}}
    found = refusals([History(message, keyed)], ["call_a", "call_b", "call_ok", "call_none"])
    assert found == {"call_a": ERROR, "call_b": ERROR}


def test_errors_of_other_calls_and_unreadable_payloads_are_ignored():
    other = {"messages": [{"role": "tool", "tool_call_id": "call_other",
                           "content": json.dumps({"error": ERROR})}]}

    class Broken(History):
        def to_json(self):
            return json.dumps({"payload": {"data": base64.b64encode(b"\x00not json").decode()}})

    assert refusals([History(other), Broken()], ["call_a"]) == {}
