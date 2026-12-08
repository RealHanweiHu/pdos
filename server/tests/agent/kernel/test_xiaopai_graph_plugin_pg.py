"""The 小Pai main graph on the Temporal LangGraph plugin (P100), end to end on PostgreSQL."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.node_host import PluginHooks
from pdos_next.core.models import Receipt
from pdos_next.errors import DomainError
from tests.agent.kernel import xiaopai_graph_plugin_harness as harness
from tests.agent.kernel.xiaopai_graph_plugin_harness import final, prepare, serve, tool_turn

pytestmark = pytest.mark.skipif(
    not harness.BINARY.is_file(), reason="Inspected local Temporal binary required",
)


def test_history_candidate_sends_off_page_user_quote_and_time_on_first_model_call(
    setup, monkeypatch,
):
    import json
    from pathlib import Path
    from uuid import UUID, uuid4

    from pdos_next.agent.kernel.prompts import HISTORY_RECALL_VERSION, PromptCatalog
    from tests.agent.memory.support import episode, finish, start

    cases = (Path(__file__).resolve().parents[4] / "docs/evaluations/xiaopai-prompt-ab-v0"
             / "cases-d593-20261122.json")
    probe = next(case for case in json.loads(cases.read_text())["probes"] if case["id"] == "F12")
    monkeypatch.setattr(PromptCatalog, "active",
                        property(lambda catalog: catalog.version(HISTORY_RECALL_VERSION)))
    stack = prepare(setup, monkeypatch, [final()])
    parent = fact = None
    for index, turn in enumerate(probe["before"]):
        options = {"continue_from_run_id": str(parent)} if parent else {}
        if turn.get("memory_off"):
            options["memory_turn_off"] = True
        parent, _ = start(setup, goal=turn["goal"], **options)
        finish(setup, parent)
        if index == 1:
            fact = parent
    assert episode(setup, fact) is None

    async def body(context):
        response = await context.http.post(context.path, headers=setup.headers, json={
            "goal": probe["goal"], "continue_from_run_id": str(parent),
            "idempotency_key": str(uuid4()),
        })
        assert response.status_code == 202, response.text
        return await context.result(UUID(response.json()["run_id"]))

    assert serve(stack, body)["status"] == "completed"
    assert stack.client.calls == 1
    envelope = next(json.loads(message["content"]) for message in stack.client.requests[0]
                    if message["role"] == "user" and '"type": "run_envelope"' in message["content"])
    history = envelope["context"]["conversation"]
    match = next(turn for turn in history["turns"] if turn.get("earlier_match"))
    assert match["run_id"] == str(fact)
    assert match["completed_at"] and match["completed_at"] <= history["as_of"]
    assert "宁波北仑三号仓" in match["goal"] and "采购部的陈工" in match["goal"]


def test_completed_run_executes_node_by_node_with_one_request_per_turn(setup, monkeypatch):
    stack = prepare(setup, monkeypatch, [None, final()])
    stack.client.steps[0] = tool_turn(stack)

    async def body(context):
        run_id = await context.start()
        assert await context.result(run_id) == {"run_id": str(run_id), "status": "completed"}
        assert (await context.view(run_id))["status"] == "completed"
        description = await context.handle(run_id).describe()
        assert description.workflow_type == "XiaopaiGraphWork"
        history, = await context.histories(run_id)
        await context.replay(history)
        return run_id, history

    run_id, history = serve(stack, body)
    harness.record("xiaopai_completed_one_tool_round", [history])
    assert stack.client.calls == 2
    assert harness.scheduled(history) == [
        "open_xiaopai_graph_run", "xiaopai.prepare_context", "xiaopai.model",
        "xiaopai.tools", "xiaopai.model", "xiaopai.verify", "xiaopai.finalize",
    ]
    saved = harness.row(setup, run_id)
    assert saved.state == "completed" and saved.held_tokens == 0
    assert saved.versions["execution_engine"] == "temporal-langgraph/v1"
    assert ("evidence.claim.record", "completed") in saved.calls
    assert saved.calls.count(("model", "completed")) == 2
    with Session(setup.admin) as session:
        assert session.scalar(select(Receipt).where(
            Receipt.agent_run_id == run_id, Receipt.operation == "evidence.claim.record",
        )) is not None
    recorded = harness.payloads(history)
    assert "Synthetic actual source claim" in recorded  # run data may be in history
    assert harness.SECRET not in recorded


def test_partial_when_the_run_budget_cannot_cover_a_model_request(setup, monkeypatch):
    stack = prepare(setup, monkeypatch, [final()])

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        return run_id, result, history

    run_id, result, history = serve(stack, body, token_limit=100)
    assert result == {"run_id": str(run_id), "status": "partial"}
    assert stack.client.calls == 0  # refused before any request was sent
    assert harness.scheduled(history)[-2:] == ["xiaopai.verify", "xiaopai.finalize"]
    saved = harness.row(setup, run_id)
    assert saved.state == "partial" and saved.result["status"] == "partial"


def test_an_answer_written_as_plain_text_on_the_last_turn_reaches_the_saved_result(
        setup, monkeypatch):
    # P203: the active text-first prompt can finish after a tool without a form.
    from pdos_next.agent.kernel import graph
    from pdos_next.agent.kernel.types import ModelTurn
    from pdos_next.providers.types import ProviderUsage

    answer = "核对结论：没有查到 A12 项目的试产不良率数据。"
    stack = prepare(setup, monkeypatch, [])
    stack.client.steps = [tool_turn(stack), ModelTurn(text=answer, usage=ProviderUsage(20, 10))]
    budget = graph.Budget
    monkeypatch.setattr(graph, "Budget", lambda: budget(model_turns=2))

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        return run_id, result, history

    run_id, result, history = serve(stack, body)
    assert result == {"run_id": str(run_id), "status": "completed"} and stack.client.calls == 2
    assert harness.scheduled(history)[-3:] == [
        "xiaopai.model", "xiaopai.verify", "xiaopai.finalize"]
    saved = harness.row(setup, run_id)
    assert saved.calls.count(("evidence.claim.record", "completed")) == 1
    assert saved.calls.count(("model", "completed")) == 2
    assert saved.result["summary"] == answer
    assert saved.result["unfinished"] == [] and saved.result["questions"] == []


def test_cancelled_while_the_model_is_answering_stops_without_another_request(
    setup, monkeypatch
):
    import threading

    from temporalio.client import WorkflowFailureError

    release = threading.Event()

    def slow(_client):
        assert release.wait(30)
        return final()

    stack = prepare(setup, monkeypatch, [slow, final()])

    async def body(context):
        import asyncio

        run_id = await context.start()
        while stack.client.calls < 1:
            await asyncio.sleep(0.05)
        cancelled = await context.http.post(
            f"{context.path}/{run_id}/cancel", headers=setup.headers,
        )
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
        release.set()
        try:
            outcome = await context.result(run_id)
        except WorkflowFailureError as error:
            outcome = type(error.cause).__name__
        history, = await context.histories(run_id)
        return run_id, outcome, history

    run_id, outcome, history = serve(stack, body)
    assert outcome == "CancelledError" or outcome["status"] == "cancelled"
    assert stack.client.calls == 1
    assert "xiaopai.finalize" not in harness.scheduled(history)
    saved = harness.row(setup, run_id)
    assert saved.state == "cancelled" and saved.result is None and saved.held_tokens == 0


def test_failed_when_the_provider_refuses_and_the_request_is_not_repeated(setup, monkeypatch):
    from pdos_next.providers.types import ProviderError

    def refuse(_client):
        raise ProviderError("SOURCE_UNAVAILABLE")

    stack = prepare(setup, monkeypatch, [refuse, final()])

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        await context.replay(history)
        return run_id, result, history

    run_id, result, history = serve(stack, body)
    assert result["status"] == "failed" and result["error_code"] == "SOURCE_UNAVAILABLE"
    assert stack.client.calls == 1
    assert harness.scheduled(history)[-2:] == ["xiaopai.model", "close_xiaopai_graph_run"]
    saved = harness.row(setup, run_id)
    assert (saved.state, saved.error_code) == ("failed", "SOURCE_UNAVAILABLE")
    assert saved.held_tokens == 0
    # 11-19: the record said only that it failed. The stage and the server's own
    # message now survive the node's ApplicationError into the closed run.
    failure = saved.result["failure"]
    assert failure["stage"] == "model" and failure["reason"] == "SOURCE_UNAVAILABLE"
    assert failure["message"] == "模型调用未形成可用结果，请查看原调用回执。"


def test_a_refusal_at_open_closes_the_run_with_its_reason_and_runs_no_node(
        setup, monkeypatch):
    # Before D685 a refusal at open failed the workflow and left the run queued with
    # no reason. A synthetic refusal stands in for any that comes after the envelope
    # matched the run (a changed rule, a changed configuration); the close is real.
    from pdos_next.agent.session.graph_activities import GraphRunActivities

    stack = prepare(setup, monkeypatch, [final()])
    real, refused = GraphRunActivities._scope, []

    def refuse_once(self, ctx, run_id, writer):
        if not refused:
            refused.append(run_id)
            raise DomainError("VERSION_CONFLICT", "运行期间相关配置已经变化。")
        return real(self, ctx, run_id, writer)

    monkeypatch.setattr(GraphRunActivities, "_scope", refuse_once)

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        await context.replay(history)
        return run_id, result, history, await context.view(run_id)

    run_id, result, history, view = serve(stack, body)
    assert result == {"run_id": str(run_id), "status": "failed", "error_code": "VERSION_CONFLICT"}
    assert stack.client.calls == 0 and harness.scheduled(history) == ["open_xiaopai_graph_run"]
    saved = harness.row(setup, run_id)
    assert (saved.state, saved.error_code, saved.held_tokens) == ("failed", "VERSION_CONFLICT", 0)
    assert saved.result["failure"] == {
        "reason": "VERSION_CONFLICT", "stage": "open", "message": "运行期间相关配置已经变化。",
    }
    failure = view["failure"]
    assert failure["stage_label"] == "启动运行" and failure["cause"] == "运行期间相关配置已经变化。"
    assert failure["retry"] is True


def _cut_off(_client):
    from pdos_next.providers.types import ProviderError

    raise ProviderError("PROVIDER_RESULT_UNKNOWN", unknown=True, cause="ReadTimeout")


def test_a_cut_off_model_request_is_asked_again_inside_the_same_node(setup, monkeypatch):
    # P185 replaces "an unknown provider outcome goes to reconciliation": a model request
    # runs no business action, the cut-off call is charged at its estimate and closed,
    # and the gateway asks again. The run no longer waits five minutes and fails.
    monkeypatch.setattr("pdos_next.agent.governance.gateway.sleep", lambda _: None)
    stack = prepare(setup, monkeypatch, [_cut_off, final()])

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        await context.replay(history)
        return run_id, result, history

    run_id, result, history = serve(stack, body)
    assert stack.client.calls == 2
    names = harness.scheduled(history)
    # One model node, not retried by Temporal, and nothing to reconcile.
    assert names.count("xiaopai.model") == 1 and "reconcile_xiaopai_run" not in names
    saved = harness.row(setup, run_id)
    assert "model_resent" in saved.events and "reconciliation_required" not in saved.events
    assert saved.calls.count(("model", "failed")) == 1
    assert saved.calls.count(("model", "completed")) == 1
    assert ("model", "unknown") not in saved.calls and saved.held_tokens == 0
    assert result["status"] == saved.state == "completed"


def test_a_model_that_stays_cut_off_ends_the_run_with_what_it_has(setup, monkeypatch):
    monkeypatch.setattr("pdos_next.agent.governance.gateway.sleep", lambda _: None)
    stack = prepare(setup, monkeypatch, [_cut_off, _cut_off, _cut_off, final()])

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        await context.replay(history)
        return run_id, result, history

    run_id, result, history = serve(stack, body)
    assert stack.client.calls == 3  # the request and two resends, never a fourth
    names = harness.scheduled(history)
    assert "reconcile_xiaopai_run" not in names and names[-1] == "xiaopai.finalize"
    saved = harness.row(setup, run_id)
    assert "reconciliation_required" not in saved.events
    assert saved.calls.count(("model", "failed")) == 3 and saved.held_tokens == 0
    assert ("model", "unknown") not in saved.calls
    assert result["status"] == saved.state == "partial"


class WorkerDied(BaseException):
    """Leaves the attempt as a killed worker would: no settlement, no error handling."""


def test_worker_lost_during_resend_backoff_continues_the_decided_attempt(setup, monkeypatch):
    def die_during_backoff(_seconds):
        raise WorkerDied()

    monkeypatch.setattr("pdos_next.agent.governance.gateway.sleep", die_during_backoff)
    stack = prepare(setup, monkeypatch, [_cut_off, final()])

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        await context.replay(history)
        return run_id, result, history

    run_id, result, history = serve(stack, body)
    saved = harness.row(setup, run_id)
    assert result["status"] == saved.state == "completed"
    assert stack.client.calls == 2 and saved.held_tokens == 0
    assert saved.calls.count(("model", "failed")) == saved.calls.count(("model", "completed")) == 1
    assert saved.events.count("model_resent") == 1
    assert "reconcile_xiaopai_run" not in harness.scheduled(history)


def test_worker_lost_after_the_request_was_sent_is_reconciled_not_resent(setup, monkeypatch):
    def die(_client):
        raise WorkerDied()

    stack = prepare(setup, monkeypatch, [die, final()])

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        return run_id, result, history

    run_id, result, history = serve(stack, body)
    # The first attempt sent the request and vanished with its ledger row still open.
    # The retried attempt found that row and stopped before the gateway.
    assert stack.client.calls == 1
    names = harness.scheduled(history)
    assert names.count("xiaopai.model") == 1 and names[-1] == "reconcile_xiaopai_run"
    attempts = [
        event.activity_task_started_event_attributes.attempt for event in history.events
        if event.HasField("activity_task_started_event_attributes")
    ]
    assert 2 in attempts
    saved = harness.row(setup, run_id)
    assert ("model", "completed") not in saved.calls and saved.held_tokens == 0
    assert "reconciliation_required" in saved.events
    assert result["status"] == saved.state and saved.state in {"failed", "partial"}


def test_completed_request_is_replayed_from_the_ledger_when_its_result_was_lost(
    setup, monkeypatch
):
    from sqlalchemy.exc import OperationalError


    stack = prepare(setup, monkeypatch, [final()])
    original, lost = PluginHooks.dehydrate, []

    def lose_once(self, scope, messages):
        if not lost:
            lost.append(1)
            # After the gateway settled the call, before the node could return it.
            raise OperationalError("synthetic", {}, Exception("connection lost"))
        return original(self, scope, messages)

    monkeypatch.setattr(PluginHooks, "dehydrate", lose_once)

    async def body(context):
        run_id = await context.start()
        return run_id, await context.result(run_id)

    run_id, result = serve(stack, body)
    assert result["status"] == "completed" and lost
    assert stack.client.calls == 1  # the retry restored the recorded answer
    assert harness.row(setup, run_id).calls.count(("model", "completed")) == 1


def test_question_waits_for_a_committed_answer_and_ignores_duplicates(setup, monkeypatch):
    from uuid import uuid4

    from pdos_next.workflows.xiaopai_graph import XiaopaiGraphWork

    stack = prepare(setup, monkeypatch, [
        harness.question("market"), harness.question("voltage"), final(),
    ])

    async def body(context):
        run_id = await context.start()
        handle = context.handle(run_id)
        first, = await context.waiting(run_id)
        assert first["questions"][0]["id"] == "market"
        assert (await context.view(run_id))["status"] == "waiting_input"
        assert harness.row(setup, run_id).state == "waiting_input"
        await handle.signal(XiaopaiGraphWork.resume, "approved")  # not a reference
        market = await context.answer(run_id, {"market": "US"})
        await handle.signal(XiaopaiGraphWork.resume, market)  # duplicate delivery
        while True:
            pending = await context.waiting(run_id)
            if pending[0]["questions"][0]["id"] == "voltage":
                break
        await handle.signal(XiaopaiGraphWork.resume, market)  # late duplicate
        assert stack.client.calls == 2
        await context.answer(run_id, {"voltage": "120V"})
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        await context.replay(history)
        return run_id, result, history, str(uuid4())

    run_id, result, history, _ = serve(stack, body)
    harness.record("xiaopai_two_questions", [history])
    assert result["status"] == "completed" and stack.client.calls == 3
    # Each answer reached the model exactly once, in order.
    assert '"market": "US"' in stack.client.requests[1][-1]["content"]
    assert '"voltage": "120V"' in stack.client.requests[2][-1]["content"]
    assert sum('"market": "US"' in m["content"] for m in stack.client.requests[2]) == 1
    names = harness.scheduled(history)
    assert names.count("xiaopai.model") == 3 and names.count("xiaopai.route") == 4
    # Signals carried references only.
    signals = [
        event.workflow_execution_signaled_event_attributes for event in history.events
        if event.HasField("workflow_execution_signaled_event_attributes")
    ]
    assert len(signals) == 5 and "120V" not in str(signals)
    assert harness.row(setup, run_id).state == "completed"


def test_long_run_continues_as_new_without_rerunning_finished_nodes(setup, monkeypatch):
    from pdos_next.agent.kernel import plugin_graph

    stack = prepare(setup, monkeypatch, [None, None, final()])
    stack.client.steps[0] = tool_turn(stack, "first")
    stack.client.steps[1] = tool_turn(stack, "second")
    monkeypatch.setattr(plugin_graph, "ROLLOVER_MODEL_TURNS", 1)

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        histories = await context.histories(run_id)
        for history in histories:
            await context.replay(history)
        return run_id, result, histories

    run_id, result, histories = serve(stack, body)
    harness.record("xiaopai_two_tool_rounds_rolled_over", histories)
    assert result == {"run_id": str(run_id), "status": "completed"}
    assert len(histories) == 3  # rolled over after each tool round
    for history in histories[:-1]:
        assert history.events[-1].HasField(
            "workflow_execution_continued_as_new_event_attributes"
        )
    names = [name for history in histories for name in harness.scheduled(history)]
    assert names == [
        "open_xiaopai_graph_run", "xiaopai.prepare_context", "xiaopai.model", "xiaopai.tools",
        "xiaopai.model", "xiaopai.tools", "xiaopai.model", "xiaopai.verify",
        "xiaopai.finalize",
    ]
    assert stack.client.calls == 3
    saved = harness.row(setup, run_id)
    assert saved.state == "completed" and saved.calls.count(("model", "completed")) == 3
    assert saved.events.count("skill_loaded") == 1


def _read_turn(stack):
    import json

    from pdos_next.agent.kernel.types import ModelTurn, ToolCall
    from pdos_next.providers.agent_wire import tool_name
    from pdos_next.providers.types import ProviderUsage

    # D899: the active prompt discloses reads through the D792 facade only.
    arguments = {"kind": "assistant_materials",
                 "params": {"artifact_ids": [stack.f.arguments["artifact_id"]]}}
    return ModelTurn(
        calls=(ToolCall(id="read", name="workspace.inspect", arguments=arguments),),
        usage=ProviderUsage(20, 10),
        # Provider-private protocol data for the next request of the same route, in the
        # exact shape the real wire layer validates before it re-sends it.
        continuation={
            "protocol": stack.f.route.protocol, "route_digest": stack.f.route.digest,
            "message": {
                "role": "assistant", "content": "",
                "reasoning_content": "PRIVATE-REASONING-MARK",
                "tool_calls": [{"id": "read", "type": "function", "function": {
                    "name": tool_name("workspace.inspect"),
                    "arguments": json.dumps(arguments),
                }}],
            },
        },
    )


def test_read_results_and_provider_continuation_stay_in_the_ledger(setup, monkeypatch):
    stack = prepare(setup, monkeypatch, [None, final()])
    stack.client.steps[0] = _read_turn(stack)

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        return run_id, result, history

    run_id, result, history = serve(stack, body)
    harness.record("xiaopai_read_by_ledger_reference", [history])
    assert result["status"] == "completed", harness.row(setup, run_id).error_code
    recorded = harness.payloads(history)
    # Graph state carried references; the second request still got the real values.
    assert '"ledger_ref"' in recorded and '"result_digest"' in recorded
    assert '"provider_continuation_ref"' in recorded
    assert "PRIVATE-REASONING-MARK" not in recorded
    assistant, = [m for m in stack.client.requests[1] if m["role"] == "assistant"]
    assert assistant["provider_continuation"]["message"]["reasoning_content"] == (
        "PRIVATE-REASONING-MARK"
    )
    assert "provider_continuation_ref" not in assistant
    # The ledger keeps the facade call the model made (D792).
    assert ("workspace.inspect", "completed") in harness.row(setup, run_id).calls


def test_partial_result_lists_full_actions_restored_from_the_ledger(setup, monkeypatch):
    from pdos_next.agent.kernel import graph

    # Two turns: the read on the first runs; the last turn's call is not run (P122).
    stack = prepare(setup, monkeypatch, [None, None])
    stack.client.steps[0] = _read_turn(stack)
    stack.client.steps[1] = _read_turn(stack)
    budget = graph.Budget
    monkeypatch.setattr(graph, "Budget", lambda: budget(model_turns=2))

    async def body(context):
        run_id = await context.start()
        return run_id, await context.result(run_id)

    run_id, result = serve(stack, body)
    assert result["status"] == "partial" and stack.client.calls == 2
    action, = harness.row(setup, run_id).result["result"]["actions"]
    assert action["tool"] == "assistant.materials.read"
    assert "ledger_ref" not in action["value"] and "execution_ref" in action["value"]


def _blocking_read(monkeypatch, name="assistant.materials.read"):
    """Make one registered read wait inside the tools node until the test releases it."""
    import threading

    from pdos_next.agent.domain_bindings.host import BoundHost

    entered, release = threading.Event(), threading.Event()
    original = BoundHost._registered_read

    def slow(self, scope, spec, *args, **kwargs):
        # A facade call (D792) carries the registered read it dispatches to as ``target``.
        target = kwargs.get("target")
        if name in {spec.name, target[0].name if target else None}:
            entered.set()
            assert release.wait(30)
        return original(self, scope, spec, *args, **kwargs)

    monkeypatch.setattr(BoundHost, "_registered_read", slow)
    return entered, release


def test_cancelled_while_a_tool_is_running_stops_before_the_next_model_request(
    setup, monkeypatch
):
    import asyncio

    from temporalio.client import WorkflowFailureError

    stack = prepare(setup, monkeypatch, [None, final()])
    stack.client.steps[0] = _read_turn(stack)
    entered, release = _blocking_read(monkeypatch)

    async def body(context):
        run_id = await context.start()
        assert await asyncio.to_thread(entered.wait, 30)
        cancelled = await context.http.post(
            f"{context.path}/{run_id}/cancel", headers=setup.headers,
        )
        assert cancelled.json()["status"] == "cancelled"
        release.set()
        try:
            outcome = await context.result(run_id)
        except WorkflowFailureError as error:
            outcome = type(error.cause).__name__
        history, = await context.histories(run_id)
        return run_id, outcome, history

    run_id, outcome, history = serve(stack, body)
    assert outcome == "CancelledError" or outcome["status"] == "cancelled"
    assert stack.client.calls == 1
    names = harness.scheduled(history)
    assert names.count("xiaopai.model") == 1 and "xiaopai.finalize" not in names
    saved = harness.row(setup, run_id)
    assert saved.state == "cancelled" and saved.result is None and saved.held_tokens == 0
    assert ("model", "started") not in saved.calls


async def _revert(context, run_id):
    """The real whole-run revert: the person's preview, then their T1 command."""
    setup = context.setup
    candidate = await context.http.post(
        f"{context.path}/{run_id}/revert-preview", headers=setup.headers,
    )
    if candidate.status_code != 200:
        return candidate
    return await context.http.post(
        f"/v1/categories/{setup.category}/commands", headers=setup.headers,
        json=candidate.json()["command"],
    )


def test_run_reverted_while_the_model_is_answering_stops_and_is_not_opened_again(
    setup, monkeypatch
):
    import asyncio
    import threading
    from uuid import uuid4

    from pdos_next.workflows.xiaopai_graph import XiaopaiGraphWork

    release = threading.Event()

    def slow(_client):
        assert release.wait(30)
        return final()

    stack = prepare(setup, monkeypatch, [None, slow, final()])
    stack.client.steps[0] = tool_turn(stack)

    async def body(context):
        run_id = await context.start()
        while stack.client.calls < 2:
            await asyncio.sleep(0.05)
        # The person reverts the whole run while its second model request is in flight.
        reverted = await _revert(context, run_id)
        assert reverted.status_code == 200, reverted.text
        release.set()
        result = await context.result(run_id)
        history, = await context.histories(run_id)
        # A later workflow for the reverted run stops at open and runs no node.
        again = await context.environment.client.start_workflow(
            XiaopaiGraphWork.run,
            {"tenant_id": str(setup.tenant), "category_id": str(setup.category),
             "actor_id": str(setup.human), "requester_id": str(setup.human),
             "subject_id": str(run_id)},
            id="reverted-" + str(uuid4()), task_queue=context.port.task_queue,
        )
        return run_id, result, history, await again.result(), await again.fetch_history()

    run_id, result, history, reopened, second = serve(stack, body)
    assert result["status"] == "cancelled", result
    assert stack.client.calls == 2  # the answer that arrived after the revert is unused
    names = harness.scheduled(history)
    assert "xiaopai.finalize" not in names and "xiaopai.verify" not in names
    assert reopened == {"run_id": str(run_id), "status": "cancelled", "reverted": True}
    assert harness.scheduled(second) == ["open_xiaopai_graph_run"]
    with Session(setup.admin) as session:
        from pdos_next.agent.session.models import AgentRun

        run = session.get(AgentRun, run_id)
        assert run.reverted_at and run.cancel_epoch == 1 and run.held_tokens == 0
        assert run.state != "completed" and run.result is None


def test_retried_node_repeats_its_progress_event_but_no_ledger_call(setup, monkeypatch):
    from sqlalchemy.exc import OperationalError


    stack = prepare(setup, monkeypatch, [None, final()])
    stack.client.steps[0] = tool_turn(stack)
    original, lost = PluginHooks.dehydrate, []

    def lose_once(self, scope, messages):
        if not lost:
            lost.append(1)
            raise OperationalError("synthetic", {}, Exception("connection lost"))
        return original(self, scope, messages)

    monkeypatch.setattr(PluginHooks, "dehydrate", lose_once)

    async def body(context):
        run_id = await context.start()
        result = await context.result(run_id)
        process = await context.http.get(
            f"{context.path}/{run_id}/process", headers=setup.headers,
        )
        return run_id, result, process.json()

    run_id, result, process = serve(stack, body)
    assert result["status"] == "completed" and stack.client.calls == 2
    saved = harness.row(setup, run_id)
    # Known and cosmetic (P100 R7): the retried attempt announced its turn again.
    assert saved.events.count("model_started") == 3
    # Everything that is counted, charged or shown as a call comes from the ledger,
    # which has exactly the two model calls and the one tool call.
    assert saved.events.count("egress_checked") == 2
    assert saved.events.count("tool_started") == saved.events.count("tool_finished") == 1
    assert saved.calls.count(("model", "completed")) == 2 and len(saved.calls) == 3
    assert process["call_counts"] == {"total": 3, "completed": 3, "pending": 0, "failed": 0}
    # The public projection shows the first start for each numbered model turn.
    assert [s["kind"] for s in process["steps"]].count("model_started") == 2


def test_rebuilding_scope_and_ports_for_each_node_is_cheap(setup, monkeypatch):
    import threading
    import time

    from pdos_next.agent.kernel import graph, plugin_graph

    stack = prepare(setup, monkeypatch, [None, final()])
    stack.client.steps[0] = tool_turn(stack)
    started, setups, lock = {}, [], threading.Lock()
    dependency, nodes = plugin_graph.dependency, graph.AgentKernel.nodes

    def begin(name):
        started[threading.get_ident()] = time.perf_counter()  # first thing a node does
        return dependency(name)

    def ready(self, scope, **kwargs):
        with lock:
            setups.append(time.perf_counter() - started[threading.get_ident()])
        return nodes(self, scope, **kwargs)

    monkeypatch.setattr(plugin_graph, "dependency", begin)
    monkeypatch.setattr(graph.AgentKernel, "nodes", ready)

    async def body(context):
        run_id = await context.start()
        return await context.result(run_id)

    assert serve(stack, body)["status"] == "completed"
    assert len(setups) == 6  # one per node Activity
    ordered = sorted(setups)
    harness.record_value("xiaopai_node_setup_seconds", {
        "nodes": len(setups), "median": round(ordered[len(ordered) // 2], 4),
        "max": round(ordered[-1], 4), "total": round(sum(setups), 4),
    })
    # Scope from the database, a host with its gateway, the kernel, the run lease and,
    # for the first node, the preload. Generous bound: this guards against a regression
    # to seconds per node, not a benchmark.
    assert ordered[len(ordered) // 2] < 0.5 and ordered[-1] < 2.0


def test_worker_process_killed_after_the_request_was_sent_is_reconciled_not_resent(
    setup, monkeypatch, tmp_path
):
    """G3: a real worker process, really killed, with the request already on the wire."""
    import asyncio
    import json
    import os
    import signal
    import subprocess
    import sys
    from pathlib import Path

    stack = prepare(setup, monkeypatch, [final()])
    journal = tmp_path / "journal.txt"
    hang = journal.with_suffix(".hang")
    hang.touch()
    binding = stack.runtime_ports.secrets.binding
    described = json.dumps([
        str(binding.tenant_id), str(binding.reference), str(binding.version),
        binding.protocol, binding.available,
    ])

    def lines():
        return journal.read_text().split() if journal.exists() else []

    async def body(context):
        target = context.environment.client.service_client.config.target_host
        command = [sys.executable, "-m", "tests.agent.kernel.xiaopai_graph_plugin_worker",
                   target, context.environment.client.namespace, context.port.task_queue,
                   described]

        def spawn():
            return subprocess.Popen(
                command, cwd=Path(__file__).resolve().parents[3],
                env={**os.environ, "PDOS_GRAPH_PILOT_JOURNAL": str(journal)},
            )

        async def until(line, count=1):
            while lines().count(line) < count:
                await asyncio.sleep(0.05)

        first, second = spawn(), None
        try:
            await until("worker:ready")
            run_id = await context.start()
            await until("request")
            first.send_signal(signal.SIGKILL)  # the request is out; nothing was settled
            first.wait()
            assert ("model", "started") in harness.row(setup, run_id).calls
            hang.unlink()
            second = spawn()
            # Temporal notices the dead attempt by its 45 s heartbeat timeout.
            result = await context.result(run_id, seconds=150)
            history, = await context.histories(run_id)
            return run_id, result, history
        finally:
            for process in (first, second):
                if process and process.poll() is None:
                    process.kill()
                    process.wait()

    run_id, result, history = serve(stack, body, timeout=200, in_process_worker=False)
    assert lines().count("request") == 1  # the new process never sent it again
    names = harness.scheduled(history)
    assert names.count("xiaopai.model") == 1 and names[-1] == "reconcile_xiaopai_run"
    assert names.count("xiaopai.prepare_context") == 1
    saved = harness.row(setup, run_id)
    assert ("model", "completed") not in saved.calls and saved.held_tokens == 0
    assert "reconciliation_required" in saved.events
    assert result["status"] == saved.state and saved.state in {"failed", "partial"}
