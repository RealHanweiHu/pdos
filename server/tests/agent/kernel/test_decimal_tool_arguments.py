"""D1022: a model writes 0.25, the ledger's read proofs take only whole numbers or text."""

import json

import pytest
from pydantic import SecretStr

from pdos_next.agent.domain_bindings.m3_calculators import ENGINES
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.errors import DomainError
from pdos_next.providers.agent_client import parse_turn
from pdos_next.providers.agent_wire import restore_assistant, tool_name
from pdos_next.providers.types import ProviderRoute
from tests.agent.kernel.test_read_proof_transactions import read, read_fixture

PRICE_BAND = {"quantiles": [0.25, 0.5, 0.75],
              "price_points": [{"amount": 39.9, "currency": "USD"},
                               {"amount": 49, "currency": "USD"},
                               {"amount": "59.90", "currency": "USD"}]}
SCORE = {"criteria": [{"key": "market", "score": 4.5, "weight": 0.6, "rationale": "合成"},
                      {"key": "pain", "score": 3, "weight": 0.4, "rationale": "合成"}]}


def route(model="qwen3.8-flash", protocol="openai-compatible"):
    return ProviderRoute(
        protocol, "https://models.example.test/v1", model, SecretStr("synthetic"), "v1",
        **({"openai_response_mode": "tools"} if protocol == "openai-compatible" else {}))


def definitions(*names):
    registry = default_registry()
    return [registry.get(name).definition() for name in names]


def returned(name, arguments, protocol="openai-compatible"):
    tools = definitions(name)
    if protocol == "anthropic-native":
        body = {"id": "r1", "type": "message", "role": "assistant", "stop_reason": "tool_use",
                "content": [{"type": "tool_use", "id": "c1", "name": tool_name(name),
                             "input": arguments}],
                "usage": {"input_tokens": 1, "output_tokens": 1}}
    else:
        body = {"id": "r1", "choices": [{"finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": "", "tool_calls": [{
                "id": "c1", "type": "function", "function": {
                    "name": tool_name(name), "arguments": json.dumps(arguments)}}]}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
    return parse_turn(body, route(protocol=protocol), tools=tools), tools


@pytest.mark.parametrize("protocol", ["openai-compatible", "anthropic-native"])
def test_decimals_are_recorded_as_the_text_the_model_wrote(protocol):
    turn, _ = returned("calc.price_band", PRICE_BAND, protocol)
    arguments = turn.calls[0].arguments
    assert arguments["quantiles"] == ["0.25", "0.5", "0.75"]
    # Whole numbers and text are already accepted and stay as they were.
    assert [point["amount"] for point in arguments["price_points"]] == ["39.9", 49, "59.90"]


def test_a_number_too_long_to_be_exact_is_left_for_the_calculator_to_refuse():
    turn, _ = returned("calc.price_band", {**PRICE_BAND, "quantiles": [0.1 + 0.2]})
    assert turn.calls[0].arguments["quantiles"] == [0.1 + 0.2]


def test_the_native_message_still_matches_the_recorded_call():
    turn, tools = returned("calc.opportunity_score", SCORE)
    recorded = {"role": "assistant", "content": turn.text,
                "tool_calls": [call.model_dump(mode="json") for call in turn.calls],
                "provider_continuation": turn.continuation}
    sent = restore_assistant(route(), recorded, tools=tools)
    assert json.loads(sent[0]["tool_calls"][0]["function"]["arguments"]) == SCORE
    # A call recorded before this rule keeps its raw numbers and still replays.
    older = {**recorded, "tool_calls": [{**recorded["tool_calls"][0], "arguments": SCORE}]}
    assert restore_assistant(route(), older, tools=tools) == sent


@pytest.mark.parametrize("tool,arguments", [
    ("calc.price_band", PRICE_BAND), ("calc.opportunity_score", SCORE),
])
def test_a_calculation_with_decimals_completes_with_its_proof(setup, tool, arguments):
    turn, _ = returned(tool, arguments)
    f = read_fixture(setup, tool=tool, arguments=turn.calls[0].arguments)
    result = read(f)
    assert result["execution_ref"]["call_id"]
    # Same answer as from the raw numbers; only the digest of the recorded input differs.
    recorded = {key: value for key, value in result.items() if key != "execution_ref"}
    raw = ENGINES[tool].calculate(arguments)
    assert recorded.pop("input_digest") != raw.pop("input_digest")
    assert recorded == raw
    assert read(f) == result


def test_a_decimal_anywhere_else_is_an_error_the_model_can_fix(setup):
    f = read_fixture(setup, tool="calc.price_band", arguments=PRICE_BAND)
    with pytest.raises(DomainError) as refused:
        read(f)
    assert refused.value.code == "VALIDATION_FAILED"
