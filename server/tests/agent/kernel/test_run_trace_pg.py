"""W19: one 小Pai request end to end — nodes, model calls, context, tools and time."""

from uuid import UUID

import pytest

from tests.agent.kernel import xiaopai_graph_plugin_harness as harness
from tests.agent.kernel.xiaopai_graph_plugin_harness import final, prepare, serve, tool_turn

pytestmark = pytest.mark.skipif(
    not harness.BINARY.is_file(), reason="Inspected local Temporal binary required",
)


def test_trace_shows_each_node_model_call_context_and_tool_of_one_request(setup, monkeypatch):
    stack = prepare(setup, monkeypatch, [None, final()])
    stack.client.steps[0] = tool_turn(stack)

    async def body(context):
        run_id = await context.start()
        assert (await context.result(run_id))["status"] == "completed"
        trace = await context.http.get(f"{context.path}/{run_id}/trace",
                                       headers=setup.headers)
        events = await context.http.get(f"{context.path}/{run_id}/events?page_size=200",
                                        headers=setup.headers)
        return run_id, trace, events

    run_id, response, events = serve(stack, body)
    assert response.status_code == 200, response.text
    trace = response.json()
    assert trace["run"]["run_id"] == str(run_id) and trace["run"]["nodes_recorded"]

    # Which nodes the request went through, in order, each with its own timing.
    main = [n for n in trace["nodes"] if n["graph"] == "main"]
    assert [n["node"] for n in main] == [
        "prepare_context", "model", "tools", "model", "verify", "finalize",
    ]
    assert all(n["outcome"] == "completed" and n["attempt"] == 1 for n in main)
    assert all(n["duration_ms"] is not None and n["queued_ms"] is not None
               and n["lease_ms"] is not None for n in main)

    # How many model calls, and what each carried and asked for.
    assert trace["summary"]["model_calls"] == 2 == stack.client.calls
    first, second = trace["model_calls"]
    assert first["state"] == second["state"] == "completed"
    assert first["requested_tools"] == ["evidence.claim.record"]
    assert first["context"]["segments"]["system"] and first["context"]["segments"]["tools"]
    assert second["context"]["segments"]["loop"]
    assert trace["context"]["projected"] and trace["context"]["projected"][-1]["fields"]

    # Which tools ran, how long, and with what outcome.
    tool, = trace["tools"]
    assert tool["tool"] == "evidence.claim.record" and tool["outcome"] == "completed"
    assert tool["duration_ms"] is not None

    # Where the time went adds up within the run.
    time = trace["time"]
    assert time["wall_ms"] >= time["node_ms"] >= time["model_ms"] >= 0
    assert time["gap_ms"] is not None and time["node_overhead_ms"] is not None
    assert isinstance(trace["findings"], list)

    # Content-free: no prompt, argument, result text or credential.
    for private in (harness.SECRET, "Synthetic actual source claim", '"arguments"',
                    '"messages"', '"text"'):
        assert private not in response.text

    # node_span is diagnostic only: the run's public event stream does not carry it.
    assert events.status_code == 200, events.text
    assert not any((item.get("event") or {}).get("type") == "node_span"
                   for item in events.json()["items"])
    UUID(trace["model_calls"][0]["call_id"])
