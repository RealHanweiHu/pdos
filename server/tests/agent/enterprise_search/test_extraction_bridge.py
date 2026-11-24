"""D717: host-verified evidence.extract rows count as evidence of the issued original citation."""

import httpx
import pytest

from pdos_next.agent.enterprise_search.assistant_answer import bridged_evidence
from pdos_next.agent.enterprise_search.task_result import assemble
from pdos_next.errors import DomainError
from pdos_next.providers.types import ProviderError
from pdos_next.workflows.graph_nodes import failure_detail

ARTIFACT, HASH = "9e4b362b-c03f-42e6-89f8-9020f7ae4957", "6" * 64
BODY = ("询价规格表 QS-0457\n| 1 | 最大压力 | ≥ 7 | 打满一条 700×25C 外胎 |\n"
        "| 5 | 重量 | ≤ 380 | 含收纳袋 |\n")
CID = "06aadef1-7bd5-5713-a9bb-2f8d8dbaf027"


def issued(**changes):
    return {CID: {"source_type": "artifact", "source_id": ARTIFACT, "source_revision": 1,
                  "content_hash": HASH, **changes}}


def current():
    return {CID: {"body": BODY, "structured": None, "is_current": True, "source_revision": 1,
                  "read_basis_status": "current"}}


def row(locator="line:2", quote="最大压力 | ≥ 7", **changes):
    return {"artifact_id": ARTIFACT, "revision": 1, "content_hash": HASH,
            "locator": locator, "quote": quote, **changes}


def test_an_extracted_row_is_literal_evidence_of_the_same_original():
    [evidence] = bridged_evidence([row()], issued(), current())
    assert evidence["citation_id"] == CID and evidence["quote"] == "最大压力 | ≥ 7"
    start = evidence["locator"]["char_start"]
    assert BODY[start:start + len(evidence["quote"])] == evidence["quote"]
    assert evidence["locator"]["line_start"] == 2

    # A task cell that quotes inside that row now passes the same reference check.
    table, proofs, unknowns = assemble({"format": "blockers", "rows": [{"cells": {
        "conclusion": {"status": "recorded", "citation_id": CID, "quote": "≥ 7"},
        "blocker": {"status": "to_confirm"}, "owner": {"status": "unspecified"},
        "next_step": {"status": "to_confirm"}, "decision": {"status": "unspecified"},
    }}]}, [evidence], current())
    assert not unknowns and proofs[0]["citation_id"] == CID
    assert table["rows"][0]["cells"]["conclusion"]["status"] == "recorded"


@pytest.mark.parametrize("change", [
    {"content_hash": "7" * 64},          # another parse of the original
    {"revision": 2},                     # another version
    {"artifact_id": "00000000-0000-0000-0000-000000000000"},
    {"locator": "line:3"},               # the quote is not at the line it claims
    {"quote": "最大压力 | ≥ 8"},          # not in the body read now
])
def test_a_row_that_does_not_match_the_cited_original_is_not_evidence(change):
    assert bridged_evidence([row(**change)], issued(), current()) == []


def test_only_artifact_citations_are_bridged_and_other_locators_need_a_unique_quote():
    assert bridged_evidence([row()], issued(source_type="knowledge"), current()) == []
    assert len(bridged_evidence([row(locator="page:1")], issued(), current())) == 1
    repeated = {CID: {**current()[CID], "body": BODY + "最大压力 | ≥ 7\n"}}
    assert bridged_evidence([row(locator="page:1")], issued(), repeated) == []


def test_a_failed_model_call_keeps_its_provider_code_and_local_cause():
    error = DomainError("EXTERNAL_OUTCOME_UNKNOWN", "模型调用未形成可用结果，请查看原调用回执。",
                        detail={"provider_reason": "PROVIDER_RESULT_UNKNOWN",
                                "provider_cause": "ReadTimeout", "call_id": "x"})
    assert failure_detail(error) == {
        "reason": "EXTERNAL_OUTCOME_UNKNOWN",
        "message": "模型调用未形成可用结果，请查看原调用回执。",
        "provider_reason": "PROVIDER_RESULT_UNKNOWN", "provider_cause": "ReadTimeout",
    }
    odd = DomainError("EXTERNAL_OUTCOME_UNKNOWN", "x", detail={"provider_cause": "a b <c>"})
    assert "provider_cause" not in failure_detail(odd)


def test_an_unknown_outcome_names_the_local_cause_without_response_text():
    from pdos_next.providers.agent_client import AgentProviderClient
    from tests.agent.kernel.test_native_protocols import SCHEMA, TOOLS, route

    def timeout(request):
        raise httpx.ReadTimeout("secret-looking response text", request=request)

    client = AgentProviderClient(httpx.MockTransport(timeout))
    with pytest.raises(ProviderError) as raised:
        client.turn(route("openai-compatible"), system="fixed", messages=[], tools=TOOLS,
                    output_schema=SCHEMA, emit=lambda _: None)
    client.close()
    assert raised.value.code == "PROVIDER_RESULT_UNKNOWN" and raised.value.unknown
    assert raised.value.cause == "ReadTimeout"


def _stream(argument_parts, *, padding=0):
    """A MiniMax-shaped SSE reply whose final report arrives in many small packets."""
    import json

    from pdos_next.providers.agent_wire import FINISH_TOOL

    deltas = [{"tool_calls": [{"index": 0, "id": "native-1", "type": "function",
                               "function": {"name": FINISH_TOOL, "arguments": ""}}]}]
    deltas += [{"tool_calls": [{"index": 0, "function": {"arguments": part}}]}
               for part in argument_parts]
    packets = [{"id": "synthetic-stream", "object": "chat.completion.chunk",
                "model": "MiniMax-M3", "padding": "x" * padding,
                "choices": [{"index": 0, "delta": delta}]} for delta in deltas]
    packets.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
    packets.append({"choices": [], "usage": {"prompt_tokens": 30, "completion_tokens": 20}})
    return ("".join("data: " + json.dumps(p) + "\n\n" for p in packets)
            + "data: [DONE]\n\n").encode()


def _turn(wire, *, response_bytes=4096):
    from dataclasses import replace

    from pdos_next.providers.agent_client import AgentProviderClient
    from tests.agent.kernel.test_minimax_wire import SCHEMA, TOOLS, minimax

    client = AgentProviderClient(httpx.MockTransport(lambda _: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, content=wire)))
    try:
        return client.turn(replace(minimax(), response_bytes=response_bytes), system="fixed",
                           messages=[], tools=TOOLS, output_schema=SCHEMA, emit=lambda _: None)
    finally:
        client.close()


def test_sse_framing_does_not_count_against_the_response_limit():
    # About 30 KB of SSE packets around an 11-byte report: the reply itself is small.
    parts = ['{"o', 'k":', "tr", "ue", "}"] + [""] * 120
    wire = _stream(parts, padding=200)
    assert len(wire) > 4096 * 4
    turn = _turn(wire)
    assert turn.structured == {"ok": True}


def test_an_assembled_reply_over_the_limit_is_still_refused():
    wire = _stream(['{"ok":true,"pad":"', "y" * 5000, '"}'])
    with pytest.raises(ProviderError) as raised:
        _turn(wire)
    assert raised.value.code == "PROVIDER_RESPONSE_TOO_LARGE"
    assert raised.value.cause == "assembled_body"


def test_a_streamed_reply_may_pause_longer_than_the_connect_limit():
    from pdos_next.providers.agent_client import STREAM_READ_SECONDS

    seen = {}
    wire = _stream(['{"ok":true}'])

    def handle(request):
        seen.update(request.extensions["timeout"])
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=wire)

    from dataclasses import replace

    from pdos_next.providers.agent_client import AgentProviderClient
    from tests.agent.kernel.test_minimax_wire import SCHEMA, TOOLS, minimax

    client = AgentProviderClient(httpx.MockTransport(handle))
    try:
        client.turn(replace(minimax(), timeout_seconds=30.0), system="fixed", messages=[],
                    tools=TOOLS, output_schema=SCHEMA, emit=lambda _: None)
    finally:
        client.close()
    assert seen["read"] == STREAM_READ_SECONDS == 180 and seen["connect"] == 30.0


def test_a_report_written_with_business_calls_is_dropped_and_the_calls_kept():
    # P185 (11-23, run c2983089): the model reported in the same turn as a tool call.
    # Nothing had run and the reply was complete, yet it ended the run as an unknown
    # outcome. The calls run; the model reports again when it has their results.
    import json

    from pdos_next.providers.agent_client import parse_turn
    from pdos_next.providers.agent_wire import FINISH_TOOL, restore_assistant
    from tests.agent.kernel.test_minimax_wire import SCHEMA, minimax

    body = {"id": "synthetic", "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": "", "tool_calls": [
            {"id": "a", "type": "function",
             "function": {"name": "proposal_read", "arguments": "{}"}},
            {"id": "b", "type": "function",
             "function": {"name": FINISH_TOOL, "arguments": json.dumps({"summary": "x"})}},
        ]}}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}}
    route = minimax()
    turn = parse_turn(body, route, output_schema=SCHEMA)
    [call] = turn.calls
    assert call.id == "a" and call.name != FINISH_TOOL
    assert turn.structured is None and turn.usage.output_tokens == 2
    # The message replayed to the provider holds the same single call, so every call in
    # it gets a result and the stored turn still decodes to what was recorded.
    assert FINISH_TOOL not in json.dumps(turn.continuation)
    stored = {"role": "assistant", "content": turn.text or "",
              "tool_calls": [call.model_dump()], "provider_continuation": turn.continuation}
    [replayed] = restore_assistant(route, stored, native=True)[0]["tool_calls"]
    assert replayed["id"] == "a"


def test_two_reports_in_one_turn_are_a_known_failed_turn_not_an_unknown_one():
    import json

    from pdos_next.providers.agent_client import parse_turn
    from pdos_next.providers.agent_wire import FINISH_TOOL
    from tests.agent.kernel.test_minimax_wire import SCHEMA, minimax

    report = {"type": "function",
              "function": {"name": FINISH_TOOL, "arguments": json.dumps({"summary": "x"})}}
    body = {"id": "synthetic", "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": "",
        "tool_calls": [{"id": "a", **report}, {"id": "b", **report}],
    }}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}}
    with pytest.raises(ProviderError) as raised:
        parse_turn(body, minimax(), output_schema=SCHEMA)
    assert raised.value.code == "PROVIDER_INVALID_RESPONSE"
    assert raised.value.cause == "report_mixed_with_calls"
    # The reply arrived whole: its cost is known and is charged as used.
    assert raised.value.unknown is False and raised.value.usage.output_tokens == 2


def test_a_business_call_with_broken_json_is_a_known_turn():
    import json

    from pdos_next.agent.kernel.types import UNPARSED_ARGUMENTS
    from pdos_next.providers.agent_client import parse_turn
    from tests.agent.kernel.test_minimax_wire import SCHEMA, minimax

    body = {"id": "synthetic", "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": "", "tool_calls": [
            {"id": "a", "type": "function", "function": {
                "name": "proposal_item_patch", "arguments": '{"items": [{"key": "最大压力", '}},
        ]}}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}}
    route = minimax()
    turn = parse_turn(body, route, output_schema=SCHEMA)
    [call] = turn.calls
    assert call.id == "a" and set(call.arguments) == {UNPARSED_ARGUMENTS}
    shape = call.arguments[UNPARSED_ARGUMENTS]
    assert shape["length"] == len('{"items": [{"key": "最大压力", ')
    assert shape["error"].startswith("Expecting") and "最大压力" not in json.dumps(shape)
    assert turn.usage.output_tokens == 2
    assert "最大压力" not in json.dumps(turn.continuation, ensure_ascii=False)

    # The graph stores the turn and replays it with the result; the saved native message
    # must decode to the very call it recorded (11-23 round 3 failed here).
    from pdos_next.providers.agent_wire import restore_assistant

    stored = {"role": "assistant", "content": turn.text or "",
              "tool_calls": [call.model_dump()], "provider_continuation": turn.continuation}
    replay = restore_assistant(route, stored, native=True)
    assert replay[0]["tool_calls"][0]["id"] == "a"


def test_a_resent_argument_text_is_labelled_as_extra_data():
    from pdos_next.providers.agent_client import _broken_shape

    once = '{"items": [{"key": "max"}]}'
    shape = _broken_shape(once + once)
    assert shape["error"] == "Extra data" and shape["restarts"] is True
    assert shape["at"] == len(once)



def test_a_reply_requested_whole_may_take_minutes():
    """D718: a route with streaming off waits for the whole generation, not 30 seconds."""
    import json
    from dataclasses import replace

    from pdos_next.providers.agent_client import WHOLE_READ_SECONDS, AgentProviderClient
    from pdos_next.providers.agent_wire import FINISH_TOOL
    from tests.agent.kernel.test_minimax_wire import SCHEMA, TOOLS, minimax

    seen = {}
    whole = {"id": "synthetic", "choices": [{"index": 0, "finish_reason": "tool_calls",
             "message": {"role": "assistant", "content": "", "tool_calls": [
                 {"id": "a", "type": "function",
                  "function": {"name": FINISH_TOOL, "arguments": '{"ok":true}'}}]}}],
             "usage": {"prompt_tokens": 3, "completion_tokens": 2}}

    def handle(request):
        seen["body"] = json.loads(request.content)
        seen["timeout"] = request.extensions["timeout"]
        return httpx.Response(200, json=whole)

    client = AgentProviderClient(httpx.MockTransport(handle))
    try:
        turn = client.turn(replace(minimax(), timeout_seconds=30.0, streaming=False),
                           system="fixed", messages=[], tools=TOOLS, output_schema=SCHEMA,
                           emit=lambda _: None)
    finally:
        client.close()
    assert turn.structured == {"ok": True} and not turn.timing["streamed"]
    assert seen["body"].get("stream") in (False, None)
    assert seen["timeout"]["read"] == WHOLE_READ_SECONDS == 300
    assert seen["timeout"]["connect"] == 30.0



def _without_done(wire):
    return wire.replace(b"data: [DONE]\n\n", b"")


@pytest.mark.parametrize("cut, cause", [
    (None, "stream_incomplete_finish_usage"),       # usage arrived, no terminal marker
    ("usage", "stream_incomplete_finish_nousage"),  # cut before the usage packet
])
def test_a_stream_without_its_terminal_marker_is_unknown_and_says_what_arrived(cut, cause):
    wire = _without_done(_stream(['{"ok":true}']))
    if cut == "usage":
        wire = wire[:wire.rfind(b"data: ")]
    with pytest.raises(ProviderError) as raised:
        _turn(wire)
    assert raised.value.code == "PROVIDER_RESULT_UNKNOWN" and raised.value.unknown
    assert raised.value.cause == cause
