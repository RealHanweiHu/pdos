"""The gateway sends message layout 2 only for a prompt version that describes it.

Real ledger and run rows; the provider client is a stub.
"""

import json

import pytest
from pdos_agent_runtime.graph import registered_graph_context

from pdos_next.agent.governance.gateway import AgentGateway
from pdos_next.agent.kernel.prompts import NATIVE_OUTPUT_VERSIONS, PromptCatalog
from pdos_next.agent.kernel.types import ModelTurn
from pdos_next.agent.kernel.wire_layout import OPENING_REPLY
from pdos_next.providers.types import ProviderUsage
from tests.agent.kernel.test_gateway import Client, configured_route
from tests.agent.kernel.test_transactions import run

SCHEMA = {"type": "object"}


def gateway_for(store, seen):
    def reply(kwargs):
        seen.append(kwargs["messages"])
        return ModelTurn("done", usage=ProviderUsage(40, 3, 20), structured={"ok": True})

    client = Client(reply)
    return client, AgentGateway(store, cost_required=False,
                                route_for=lambda _: configured_route(), client=client)


def envelope(goal):
    return [{"role": "user", "content": json.dumps({"goal": goal, "context": {}},
                                                   ensure_ascii=False)}]


@pytest.mark.parametrize("version", ["1.2.0-layout-draft", PromptCatalog().active_version])
def test_layout_2_is_sent_and_recorded_for_layout_prompts(setup, version):
    system, identity = PromptCatalog().version(version).compose([])
    store, scope = run(setup)
    seen = []
    client, gateway = gateway_for(store, seen)
    messages = envelope("合成题：核对缺口")
    with registered_graph_context("xiaopai"):
        first = gateway.turn(scope, system=system, messages=messages, tools=[],
                             output_schema=SCHEMA, prompt_identity=identity)
        again = gateway.turn(scope, system=system, messages=messages, tools=[],
                             output_schema=SCHEMA, prompt_identity=identity)
    sent = seen[0]
    if version in NATIVE_OUTPUT_VERSIONS:
        # Native-output prompts send fixed scope data as a user block, not the separator (D775).
        assert [message["role"] for message in sent] == ["user", "user", "user"]
        assert json.loads(sent[1]["content"])["type"] == "run_context"
    else:
        assert [message["role"] for message in sent] == ["user", "assistant", "user"]
        assert sent[1] == {"role": "assistant", "content": OPENING_REPLY}
    assert json.loads(sent[0]["content"])["type"] == "skill_body"
    wire = json.loads(sent[2]["content"])
    assert wire["type"] == "run_envelope" and list(wire)[-1] == "goal"
    assert wire["goal"] == "合成题：核对缺口"
    # The same admitted messages are the same ledger call: replayed, not sent twice.
    assert client.calls == 1 and again.ledger_call_id == first.ledger_call_id
    assert messages == envelope("合成题：核对缺口")  # The caller's messages are untouched.


def test_the_previous_prompt_still_sends_the_messages_as_given(setup):
    system, identity = PromptCatalog().version("1.1.0").compose([])
    store, scope = run(setup)
    seen = []
    _, gateway = gateway_for(store, seen)
    messages = envelope("合成题：核对缺口")
    with registered_graph_context("xiaopai"):
        gateway.turn(scope, system=system, messages=messages, tools=[],
                     output_schema=SCHEMA, prompt_identity=identity)
    assert seen[0] == messages


def test_native_candidate_replays_same_admitted_request(setup):
    from pdos_next.agent.domain_bindings.tools import default_registry
    from pdos_next.agent.kernel.graph import AgentKernel
    from pdos_next.agent.kernel.prompts import NATIVE_OUTPUT_VERSION

    store, scope = run(setup)
    prompt = PromptCatalog().version(NATIVE_OUTPUT_VERSION)
    engine = AgentKernel(None, default_registry(), prompt=prompt)
    seen = []
    client, gateway = gateway_for(store, seen)
    request = dict(system=engine.system, messages=envelope("合成题"), tools=[],
                   output_schema=engine.output_schema("main"),
                   prompt_identity=engine.prompt_identity)
    with registered_graph_context("xiaopai"):
        first = gateway.turn(scope, **request)
        again = gateway.turn(scope, **request)
    assert first.ledger_call_id == again.ledger_call_id and client.calls == 1
    assert [json.loads(m["content"])["type"] for m in seen[0]] == [
        "skill_body", "run_context", "run_envelope"]
