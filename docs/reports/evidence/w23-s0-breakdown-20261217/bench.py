import asyncio
import json
import os
import sys
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from functools import partial, wraps
from pathlib import Path

from pdos_agent_runtime.graph import in_registered_agent_graph
from pdos_next.agent.domain_bindings.host import BoundHost
from pdos_next.agent.governance import model_routes
from pdos_next.agent.governance.gateway import AgentGateway
from pdos_next.agent.kernel.nodes_turn import RunBinding
from pdos_next.agent.session import context_observability
from pdos_next.agent.session.scope_loader import ScopeLoader
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import QueuePool
from temporalio import activity
from temporalio.client import Client
from tests.agent.kernel import xiaopai_graph_plugin_harness as harness

lab = Path(__file__).parent
root = lab.parents[1]
report = root / "docs/reports/evidence/w23-s0-breakdown-20261217"
profile = os.environ["PROFILE"]
plans = {
    "two": [(2, 1, 0)] * 10,
    "load": [(2, size, 5) for size in (1, 4, 8)] * 3,
    "smoke": [(2, 1, 0)],
    "slots8": [(2, 8, 5)] * 3,
    "kms": [(2, 1, 0)] * 6,
}[profile]


def stamp():
    return time.time_ns() // 1000


async def connect(**kwargs):
    return harness.WorkflowEnvironment.from_client(
        await Client.connect("127.0.0.1:61596", namespace="pdos-agent-local")
    )


def bind(monkeypatch, spans, setup):
    def record(label, start=None):
        end = stamp()
        if activity.in_activity():
            info = activity.info()
            key = info.workflow_id.split(":")[-1]
            spans[key].append([info.activity_id, label, start or end, end])

    def wrap(owner, name, label=None):
        original = getattr(owner, name)

        @wraps(original)
        def timed(*args, **kwargs):
            start = stamp()
            try:
                return original(*args, **kwargs)
            finally:
                record(label or name, start)

        monkeypatch.setattr(owner, name, timed)

    original_transaction = ScopeLoader.transaction

    @contextmanager
    @wraps(original_transaction)
    def transaction(self, *args, **kwargs):
        caller = sys._getframe(2).f_code
        src = Path(caller.co_filename).stem + "." + caller.co_name
        start = stamp()
        try:
            with original_transaction(self, *args, **kwargs) as pair:
                yield pair
        finally:
            record("scope:" + src, start)

    monkeypatch.setattr(ScopeLoader, "transaction", transaction)

    def begin(connection):
        if isinstance(connection.engine.pool, QueuePool):
            record("tx")
        else:
            record("non_pool_begin")

    def after(connection, cursor, statement, parameters, context, many):
        if "kernel_model_configuration_lock(" in statement:
            assert connection.in_transaction()
            record("config_lock")

    event.listen(Engine, "after_cursor_execute", after)
    queue = setup.engine.pool._pool
    get = queue.get

    def timed_get(block=True, *args, **kwargs):
        if not block:
            return get(block, *args, **kwargs)
        start = stamp()
        try:
            return get(block, *args, **kwargs)
        finally:
            record("blocking_get", start)

    monkeypatch.setattr(queue, "get", timed_get)

    def checkout(*args):
        record("out:" + str(setup.engine.pool.checkedout()))

    event.listen(setup.engine, "checkout", checkout)

    def init(instance, args, kwargs):
        body = kwargs.get("body", {})
        kind = body.get("type")
        if kind in {
            "accepted",
            "model_started",
            "egress_checked",
            "context_observed",
            "context_projected",
            "finished",
        }:
            record(kind)

    event.listen(Engine, "begin", begin)
    event.listen(harness.AgentEvent, "init", init)
    wrap(setup.engine.pool, "_do_get", "pool")
    wrap(context_observability, "record_call")
    wrap(ScopeLoader, "scope")
    wrap(harness.graph_activities.GraphRunActivities, "_open")
    wrap(harness.Bootstrap, "check_conversation")
    wrap(ScopeLoader, "_shared_authority")
    wrap(model_routes.ModelBindings, "route_for")
    wrap(model_routes.ModelBindings, "route")
    wrap(model_routes, "current_secret")
    wrap(AgentGateway, "_recheck_dispatch")
    wrap(AgentGateway, "_count_context")
    wrap(BoundHost, "context_guard")
    wrap(RunBinding, "restore_loaded")
    return wrap, record


def history_rows(history):
    scheduled = {}
    started = {}
    for item in history.events:
        moment = item.event_time.ToMicroseconds()
        if item.HasField("activity_task_scheduled_event_attributes"):
            attr = item.activity_task_scheduled_event_attributes
            scheduled[item.event_id] = dict(
                id=attr.activity_id, kind=attr.activity_type.name, scheduled=moment
            )
        if item.HasField("activity_task_started_event_attributes"):
            attr = item.activity_task_started_event_attributes
            row = scheduled[attr.scheduled_event_id]
            row.update(started=moment, attempt=attr.attempt)
            started[item.event_id] = row
        if item.HasField("activity_task_completed_event_attributes"):
            attr = item.activity_task_completed_event_attributes
            started[attr.started_event_id]["end"] = moment
    return list(scheduled.values())


def test_s0(setup, monkeypatch):
    assert setup.engine.url.port == 57764 and setup.engine.url.database == "pdos_test"
    code = root / "server"
    assert Path(model_routes.__file__).is_relative_to(code), model_routes.__file__
    monkeypatch.setattr(harness.WorkflowEnvironment, "start_local", connect)
    slots = 8 if profile == "slots8" else 4
    if slots == 8:
        from concurrent.futures import ThreadPoolExecutor

        monkeypatch.setattr(
            harness, "ThreadPoolExecutor", lambda max_workers: ThreadPoolExecutor(max_workers=slots)
        )
    monkeypatch.setattr(harness, "Worker", partial(harness.Worker, max_concurrent_activities=slots))
    spans = defaultdict(list)
    assert setup.engine.url.host == "127.0.0.1"
    assert os.environ.get("PDOS_TEST_LLM_TRIPWIRE") == "1"
    wrap, record = bind(monkeypatch, spans, setup)
    if profile == "kms":
        from kms_s0 import attach

        attach(setup, monkeypatch, record)
        from pdos_next.agent.domain_bindings.category_overlays import CategoryOverlayCatalog
        from pdos_next.agent.memory import assemble, recall, scope_assemble
        from pdos_next.domain.my_work import preferences

        wrap(preferences, "context_preferences")
        wrap(recall, "frozen_catalog")
        wrap(assemble, "frozen", "frozen_notes")
        wrap(scope_assemble, "frozen", "frozen_scope")
        wrap(CategoryOverlayCatalog, "mount_context")
    stack = harness.prepare(setup, monkeypatch, [])
    wrap(type(stack.runtime_ports.secrets), "resolve")
    count = Counter()
    turns, delay = 0, 0

    def turn(route, **kwargs):
        assert in_registered_agent_graph()
        key = activity.info().workflow_id.split(":")[-1]
        count[key] += 1
        index = count[key]
        assert index <= turns
        if delay:
            time.sleep(delay)
        if index == turns:
            return harness.final()
        arguments = {
            "kind": "assistant_materials",
            "params": {"artifact_ids": [stack.f.arguments["artifact_id"]]},
        }
        call = harness.ToolCall(id=f"read-{index}", name="workspace.inspect", arguments=arguments)
        return harness.ModelTurn(calls=(call,), usage=harness.ProviderUsage(20, 10))

    monkeypatch.setattr(stack.client, "turn", turn)
    wrap(stack.client, "turn")
    report.mkdir(exist_ok=True, parents=True)
    folder = lab if profile == "smoke" else report
    target = folder / (profile + ".jsonl")
    print(
        "profile",
        profile,
        "slots",
        slots,
        code.name,
        setup.engine.pool.status(),
        "max_overflow",
        setup.engine.pool._max_overflow,
        flush=True,
    )

    async def body(context):
        nonlocal turns, delay

        async def one():
            start = stamp()
            run_id = await context.start()
            sent = stamp()
            result = await context.result(run_id, 120)
            end = stamp()
            key = str(run_id)
            assert result["status"] == "completed", (result["status"], count[key])
            assert count[key] == turns
            return run_id, start, sent, end

        async def extract(entry):
            run_id, start, sent, end = entry
            response = await context.http.get(
                f"{context.path}/{run_id}/trace", headers=setup.headers
            )
            assert response.status_code == 200
            trace = response.json()
            history = history_rows(await context.handle(run_id).fetch_history())
            assert len(history) == 7 and all(a["attempt"] == 1 for a in history)
            assert trace["summary"]["model_resends"] == trace["summary"]["model_failovers"] == 0
            observed = []
            with harness.Session(setup.admin) as session:
                for item in session.scalars(
                    harness.select(harness.AgentEvent)
                    .where(harness.AgentEvent.run_id == run_id)
                    .order_by(harness.AgentEvent.sequence)
                ):
                    kind = item.body.get("type")
                    if kind in {
                        "accepted",
                        "model_started",
                        "egress_checked",
                        "context_observed",
                        "context_projected",
                        "finished",
                    }:
                        observed.append([kind, round(item.created_at.timestamp() * 1000000)])
            nodes = [
                {
                    name: node[name]
                    for name in (
                        "node",
                        "duration_ms",
                        "queued_ms",
                        "lease_ms",
                        "attempt",
                        "outcome",
                    )
                }
                for node in trace["nodes"]
            ]
            assert len(nodes) == 2 * turns + 2 and all(
                node["outcome"] == "completed" for node in nodes
            )
            assert all(
                tool["tool"] == "workspace.inspect" and tool["outcome"] == "completed"
                for tool in trace["tools"]
            )
            assert len(trace["tools"]) == turns - 1
            assert [n["node"] for n in nodes] == [
                "prepare_context",
                "model",
                "tools",
                "model",
                "verify",
                "finalize",
            ]
            return dict(
                turns=turns,
                size=size,
                delay=delay,
                batch=batch,
                start=start,
                sent=sent,
                end=end,
                activities=history,
                events=observed,
                nodes=nodes,
                time=trace["time"],
                spans=sorted(spans[str(run_id)], key=lambda span: span[2]),
            )

        with target.open("w") as output:
            for batch, (turns, size, delay) in enumerate(plans):  # noqa: B007 (turn reads delay)
                entries = await asyncio.gather(*(one() for index in range(size)))
                for entry in entries:
                    row = await extract(entry)
                    print(json.dumps(row, separators=(",", ":")), file=output, flush=True)
                    print(
                        batch,
                        size,
                        turns,
                        round((row["end"] - row["start"]) / 1000),
                        len(row["spans"]),
                        flush=True,
                    )

    harness.serve(stack, body, timeout=950)
