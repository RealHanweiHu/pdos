"""P180: a message added while the run works joins the next model turn once."""

import json
from uuid import uuid4

from pdos_agent_runtime.graph import registered_graph_context

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.graph import STEERED, AgentKernel, Budget
from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from tests.agent.kernel import pure_graph
from tests.agent.kernel.test_graph import Host, final, scope


class SteerHooks(pure_graph.NodeHooks):
    def __init__(self, pending):
        self.pending, self.asked = pending, []

    def steers(self, scope, seen):
        self.asked.append(list(seen))
        return [item for item in self.pending if item["id"] not in seen]


def _text(message):
    try:
        value = json.loads(message["content"])
    except ValueError:
        return message["content"]
    return json.dumps(value, ensure_ascii=False)


def _nodes(host, hooks, run_scope):
    kernel = AgentKernel(host, default_registry(), budget=Budget())
    return kernel.nodes(run_scope, hooks=hooks)


def test_mid_run_message_joins_the_next_turn_and_is_not_read_twice():
    first, second = {"id": str(uuid4()), "text": "只看华东的数据"}, {
        "id": str(uuid4()), "text": "顺便列出负责人"}
    hooks = SteerHooks([first])
    host = Host([
        ModelTurn(calls=(ToolCall(id="load", name="skill.load",
                                  arguments={"name": "proposal_drafting"}),)),
        final(),
    ])
    with registered_graph_context("xiaopai"):
        nodes = _nodes(host, hooks, scope())
        state = {"goal": "Synthetic goal", **nodes["prepare_context"]({"goal": "Synthetic goal"})}
        state = {**state, **nodes["model"](state)}
        assert state["steered"] == [first["id"]]
        sent = [_text(message) for message in host.captured_model_messages[0]]
        assert first["text"] in sent[-2] and STEERED in sent[-1]
        assert {"type": "steer_applied", "input_ids": [first["id"]]} in host.events
        # The message stays in the run's own transcript for every later turn.
        kept = [_text(message) for message in state["messages"]]
        assert sum(first["text"] in text for text in kept) == 1

        state = {**state, **nodes["tools"](state)}
        hooks.pending.append(second)
        update = nodes["model"](state)
        assert hooks.asked == [[], [first["id"]]]
        assert update["steered"] == [first["id"], second["id"]]
        sent = [_text(message) for message in host.captured_model_messages[1]]
        assert sum(first["text"] in text for text in sent) == 1
        assert second["text"] in sent[-2] and STEERED in sent[-1]


def test_no_new_message_leaves_the_turn_and_the_state_alone():
    hooks = SteerHooks([])
    host = Host([final()])
    with registered_graph_context("xiaopai"):
        nodes = _nodes(host, hooks, scope())
        state = {"goal": "Synthetic goal", **nodes["prepare_context"]({"goal": "Synthetic goal"})}
        update = nodes["model"](state)
    assert "steered" not in update
    assert not any(event["type"] == "steer_applied" for event in host.events)
    assert all(STEERED not in _text(m) for m in host.captured_model_messages[0])


def test_isolated_children_never_read_mid_run_messages():
    hooks = SteerHooks([{"id": str(uuid4()), "text": "Synthetic steer"}])
    host = Host([final()])
    with registered_graph_context("xiaopai"):
        nodes = _nodes(host, hooks, scope(isolation="research"))
        state = {"goal": "Synthetic goal", **nodes["prepare_context"]({"goal": "Synthetic goal"})}
        nodes["model"](state)
    assert hooks.asked == []
