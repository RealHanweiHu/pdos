"""D660 (context §6.1): admission from the previous call's actual input.

An append-only request is admitted as the previous call's actual input plus the
estimated increment times the calibrated factor; anything else multiplies the whole
estimate as before. A provider continuation is counted once, as it is sent.
"""

import json
import math
from dataclasses import replace

from pdos_next.agent.governance.gateway import AgentGateway
from pdos_next.agent.kernel.context_budget import (
    ESTIMATOR,
    LEGACY_ESTIMATOR,
    _text,
    estimate_tokens,
    measure,
    message_tokens,
    resolve,
    segments,
)
from pdos_next.agent.session.context_admission import fit_messages
from pdos_next.providers.types import ProviderUsage
from tests.agent.kernel.test_bound_read_host import make_host
from tests.agent.kernel.test_gateway import configured_route

TOOLS = [{"name": "registered.read", "description": "读取登记对象",
          "input_schema": {"type": "object"}}]
GROWTH = 1.75  # The MiniMax-M3 main-loop increment floor (context_calibration.json).


def envelope(summary="历史回答" * 50):
    return {"role": "user", "content": json.dumps({
        "goal": "当前原话", "context_ref": "synthetic", "context": {
            "conversation": {"turns": [{"run_id": "previous", "goal": "前轮原话",
                                        "historical_outcome": {"summary": summary}}]},
        },
    }, ensure_ascii=False)}


def assistant(call_id, text="先读取登记对象。", reasoning="核对范围" * 40):
    call = {"id": call_id, "name": "registered.read", "arguments": {"id": call_id}}
    return {
        "role": "assistant", "content": text, "tool_calls": [call],
        "provider_continuation": {
            "protocol": "openai-compatible", "route_digest": "a" * 64,
            "message": {"role": "assistant", "content": text, "reasoning_content": reasoning,
                        "tool_calls": [{"id": call_id, "type": "function", "function": {
                            "name": "registered_read",
                            "arguments": json.dumps({"id": call_id})}}]},
        },
    }


def tool(call_id, body="结果" * 200):
    return {"role": "tool", "tool_call_id": call_id, "content": body}


def observed(route, budget, actual):
    """What the gateway keeps after a call: its estimate, actual input and prefix."""
    return {"route_digest": route.digest, "estimated_total": budget["estimated_total"],
            "actual_input_tokens": actual, "prefix": budget["request_prefix"]}


def test_a_continuation_is_counted_once_as_the_adapter_sends_it():
    message = assistant("a")
    saved = message["provider_continuation"]
    assert message_tokens(message) == estimate_tokens(_text(saved["message"]))
    # Version 1 counted the text, the calls and the whole continuation.
    assert message_tokens(message, LEGACY_ESTIMATOR) == (
        estimate_tokens(message["content"]) + estimate_tokens(_text(message["tool_calls"]))
        + estimate_tokens(_text(saved))
    )
    assert message_tokens(message) < message_tokens(message, LEGACY_ESTIMATOR)
    anthropic = {"role": "assistant", "content": "完成", "provider_continuation": {
        "protocol": "anthropic-native", "route_digest": "b" * 64,
        "blocks": [{"type": "text", "text": "完成"}],
    }}
    assert message_tokens(anthropic) == (
        estimate_tokens(_text(anthropic["provider_continuation"]["blocks"]))
        + estimate_tokens('{"response_received":true}')
    )
    # Messages without a continuation are counted as before.
    plain = tool("a")
    assert message_tokens(plain) == message_tokens(plain, LEGACY_ESTIMATOR)
    loop = [envelope(), message, plain]
    assert segments("", [], loop)["segments"]["loop"] == (
        message_tokens(message) + message_tokens(plain))


def test_an_appended_request_is_admitted_as_previous_actual_plus_the_increment():
    route = configured_route()
    # A long run: the increment is a small part of what was already sent.
    previous = [envelope("历史回答" * 1_500), assistant("a"), tool("a")]
    first = measure(route, "fixed", TOOLS, previous, floor=1.22, increment_floor=GROWTH)
    assert first["estimation_basis"] == "first_call_estimate"
    actual = math.ceil(first["estimated_total"] * 1.05)  # the provider counted 5% more
    calibration = observed(route, first, actual)
    current = [*previous, assistant("b"), tool("b", "新结果" * 300)]
    value = measure(route, "fixed", TOOLS, current, calibration=calibration, floor=1.22,
                    increment_floor=GROWTH)
    increment = value["estimated_total"] - first["estimated_total"]
    assert increment == message_tokens(current[3]) + message_tokens(current[4])
    assert value["admission_tokens"] == math.ceil(actual + increment * GROWTH)
    assert value["estimation_basis"] == "previous_actual_input"
    assert value["baseline"] == {
        "prefix": "append_only", "previous_actual_input_tokens": actual,
        "previous_estimated_tokens": first["estimated_total"],
        "increment_estimated_tokens": increment, "increment_factor": GROWTH,
    }
    # The measured part is no longer multiplied again (the old rule: whole x 1.22).
    assert value["admission_tokens"] < math.ceil(value["estimated_total"] * 1.22)
    # A large increment can admit more than the old rule did: only it is uncertain.
    burst = [*previous, assistant("b"), tool("b", "新结果" * 3_000)]
    larger = measure(route, "fixed", TOOLS, burst, calibration=calibration, floor=1.22,
                     increment_floor=GROWTH)
    assert larger["admission_tokens"] > math.ceil(larger["estimated_total"] * 1.22)
    assert value["calibration_factor"] == (actual + increment * GROWTH) / value["estimated_total"]
    # A route without a measured increment floor keeps the whole-estimate rule.
    plain = measure(route, "fixed", TOOLS, current, calibration=calibration, floor=1.22)
    assert plain["baseline"] == {"prefix": "no_increment_floor"}
    assert plain["admission_tokens"] == math.ceil(plain["estimated_total"] * 1.22)


def test_a_request_that_does_not_extend_the_previous_one_multiplies_the_whole_estimate():
    route = configured_route()
    previous = [envelope(), assistant("a"), tool("a")]
    first = measure(route, "fixed", TOOLS, previous, floor=1.22)
    calibration = observed(route, first, first["estimated_total"])
    current = [*previous, assistant("b"), tool("b")]
    cases = {
        "fixed_changed": dict(system="changed"),
        "messages_changed": dict(messages=[envelope("改写过的回答"), *current[1:]]),
    }
    for reason, change in cases.items():
        arguments = {"system": "fixed", "tools": TOOLS, "messages": current, **change}
        value = measure(route, arguments["system"], arguments["tools"], arguments["messages"],
                        calibration=calibration, floor=1.22, increment_floor=GROWTH)
        assert value["baseline"] == {"prefix": reason}, reason
        assert value["admission_tokens"] == math.ceil(value["estimated_total"] * 1.22)
    # A skill load widens the tool list: the fixed part changed, the old rule applies.
    widened = [*TOOLS, {"name": "skill.tool", "input_schema": {"type": "object"}}]
    value = measure(route, "fixed", widened, current, calibration=calibration, floor=1.22,
                    increment_floor=GROWTH)
    assert value["baseline"] == {"prefix": "fixed_changed"}
    # An observation recorded before D660 has no prefix: ratio rule, as before.
    legacy = {key: calibration[key] for key in calibration if key != "prefix"}
    value = measure(route, "fixed", TOOLS, current, calibration=legacy, floor=1.22,
                    increment_floor=GROWTH)
    assert value["baseline"] == {"prefix": "no_prefix"}
    assert value["admission_tokens"] == math.ceil(value["estimated_total"] * 1.22)


def test_a_request_frozen_under_the_version_1_meter_replays_with_it():
    route = configured_route()
    previous = [envelope(), assistant("a"), tool("a")]
    first = measure(route, "fixed", TOOLS, previous, floor=1.22)
    calibration = observed(route, first, first["estimated_total"])
    current = [*previous, assistant("b"), tool("b")]
    value = measure(route, "fixed", TOOLS, current, calibration=calibration, floor=1.22,
                    estimator=LEGACY_ESTIMATOR, increment_floor=GROWTH)
    old = segments("fixed", TOOLS, current, estimator=LEGACY_ESTIMATOR)["estimated_total"]
    assert value["estimated_total"] == old
    assert value["admission_tokens"] == math.ceil(old * 1.22)
    assert not {"estimator", "baseline", "request_prefix"} & set(value)


def test_cuts_are_measured_with_the_factor_of_the_arriving_request():
    """A cut that rewrites the envelope breaks the prefix of the cut request, not the
    factor: what the cut frees stays comparable with the uncut request (D591)."""
    route = replace(configured_route(), context_window_tokens=8_192, max_output_tokens=1_024)
    previous = [envelope("历史回答" * 125), assistant("a"), tool("a", "旧" * 10)]
    first = measure(route, "fixed", [], previous, floor=1.15)
    calibration = observed(route, first, math.ceil(first["estimated_total"] * 1.05))
    current = [*previous, assistant("b"), tool("b", "新" * 1_400)]
    arriving = resolve(route, "fixed", [], current, calibration=calibration, floor=1.15,
                       increment_floor=GROWTH)
    assert arriving["prefix"] == "append_only" and arriving["admission_tokens"] > 3_168
    admitted, budget = fit_messages(route, "fixed", [], current, allow_envelope=True,
                                    calibration=arriving, floor=1.15)
    assert admitted[0] != current[0]  # the history answer was cut
    assert not budget["over_focus"]
    assert budget["calibration_factor"] == arriving["factor"]
    assert budget["admission_tokens"] == math.ceil(budget["estimated_total"] * arriving["factor"])
    assert budget["cleanup"]["saved_tokens"] > 0
    assert budget["baseline"]["prefix"] == "append_only"
    # The record for the next call describes what was admitted, cut included.
    assert budget["request_prefix"]["messages"] == len(admitted)
    following = observed(route, budget, budget["admission_tokens"])
    after = [*admitted, assistant("c"), tool("c")]
    assert resolve(route, "fixed", [], after, calibration=following, floor=1.15,
                   increment_floor=GROWTH)["prefix"] == "append_only"


def test_the_gateway_keeps_the_prefix_and_the_next_request_uses_it():
    route = replace(configured_route(), model="MiniMax-M3")
    f = make_host()
    gateway = AgentGateway(f.store, route_for=lambda _: route, cost_required=False,
                           client=object())
    previous = [envelope(), assistant("a"), tool("a")]
    budget = measure(route, "fixed", TOOLS, previous, floor=1.22)
    gateway.observe_context(f.scope, route, budget, ProviderUsage(2_000, 50))
    calibration, floor, meter = gateway._admission(f.scope, route, "next")
    assert (floor, meter) == (1.22, {"estimator": ESTIMATOR, "increment_floor": GROWTH})
    assert f.run.versions["context_admissions"]["next"] == {
        "calibration": calibration, "floor": 1.22, "estimator": ESTIMATOR,
        "increment_floor": GROWTH,
    }
    assert calibration["prefix"] == budget["request_prefix"]
    assert calibration["actual_input_tokens"] == 2_000
    value = measure(route, "fixed", TOOLS, [*previous, assistant("b"), tool("b")],
                    calibration=calibration, floor=floor, **meter)
    assert value["baseline"]["prefix"] == "append_only"
    assert value["baseline"]["previous_actual_input_tokens"] == 2_000
    # A replayed request keeps what it was admitted with.
    assert gateway._admission(f.scope, route, "next") == (calibration, floor, meter)
    # A route with no measured increment floor freezes None and keeps the old rule.
    other = configured_route()
    assert gateway._admission(f.scope, other, "other")[2] == {
        "estimator": ESTIMATOR, "increment_floor": None,
    }
