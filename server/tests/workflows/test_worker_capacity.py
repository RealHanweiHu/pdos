"""P288 S5. Isolated Temporal queues, offline graph nodes and a PostgreSQL lock test."""

import asyncio
import os
import threading
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from temporalio import activity, workflow

with workflow.unsafe.imports_passed_through():
    from temporalio.client import Client, WorkflowHistory
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Replayer, Worker

    from pdos_next.agent.enterprise_search import embedding_plugin
    from pdos_next.agent.memory.vector_workflow import MemoryEpisodeVectors
    from pdos_next.agent.subtasks import plugin_graph
    from pdos_next.ops import probe
    from pdos_next.ops.worker_metrics import ActivityMetrics, WorkerMetrics, queue_metrics
    from pdos_next.workflows.capacity import (
        ActivityQueueRouter,
        WorkerCapacity,
        WorkerGroup,
        activity_routes,
        build_worker_fleet,
        lane_queues,
        worker_capacity,
    )
    from pdos_next.workflows.graph_nodes import activity_node
    from pdos_next.workflows.graph_runtime import workflow_id
    from pdos_next.workflows.shutdown import GracefulShutdown, serve
    from pdos_next.workflows.subtask_graph import SubtaskGraphWork, child_id
    from pdos_next.workflows.worker import registered_graph_plugin, registered_workflows

ROOT = Path(__file__).parents[3]


def test_defaults_and_drain_capacity():
    capacity = worker_capacity({})
    assert capacity.slots == (4, 8, 2) and capacity.total_slots == 14
    drain = worker_capacity({"PDOS_WORKER_ACTIVITY_THREADS": "6", "PDOS_WORKER_SPLIT_QUEUES": "0"})
    assert drain.slots == (6, 1, 1) and drain.total_slots == 8
    assert lane_queues() == ("pdos-next-domain-v1", "pdos-next-model-v1", "pdos-next-background-v1")


@pytest.mark.parametrize(
    "index,key,limit",
    [
        (0, "PDOS_WORKER_ACTIVITY_THREADS", 64),
        (1, "PDOS_WORKER_MODEL_SLOTS", 32),
        (2, "PDOS_WORKER_BACKGROUND_SLOTS", 16),
    ],
)
def test_slot_limits(index, key, limit):
    for value in (1, limit):
        assert worker_capacity({key: str(value)}).slots[index] == value
    for value in ("", "0", "-1", "2.1", "1e2", "wrong", "²", "9" * 5000, str(limit + 1)):
        with pytest.raises(RuntimeError, match=key):
            worker_capacity({key: value})


@pytest.mark.parametrize("value", ["", "-1", "2", "yes", "1.0"])
def test_invalid_switch(value):
    with pytest.raises(RuntimeError, match="PDOS_WORKER_SPLIT_QUEUES"):
        worker_capacity({"PDOS_WORKER_SPLIT_QUEUES": value})


def test_routing_table_covers_registered_graphs_and_background_jobs():
    main, model, bg = lane_queues()
    routes = activity_routes()
    assert {name for name, q in routes.items() if q == model} == {
        "xiaopai.model",
        "xiaopai-subtask.model",
    }
    assert {name for name, q in routes.items() if q == bg} == set(
        """
        parse_uploaded_original queue_original_security scan_original_request
        advance_original_lifecycle reconcile_upload_terminal rescan_expired_originals
        project_enterprise_source plan_enterprise_embeddings enterprise-embedding.project
        embed_enterprise_batch memory-embedding.project embed_memory_episodes
        plan_enterprise_rebuild rebuild_enterprise_batch index_memory_episode
        memory_fanout_handle memory_daily_task purge_memory_retention automation_rule_tick
        deliver_dingtalk_completion cancel_dingtalk_native_execution deliver_dingtalk_summary
        deliver_discussion_agent_reply
    """.split()
    )
    graph_names = {
        activity._Definition.must_from_callable(a).name
        for a in registered_graph_plugin().activities
    }
    assert graph_names & routes.keys() == {
        "xiaopai.model",
        "xiaopai-subtask.model",
        "enterprise-embedding.project",
        "memory-embedding.project",
    }
    for name in ("xiaopai.tools", "xiaopai-subtask.settle", "open_xiaopai_graph_run", "new"):
        assert routes.get(name, main) == main


def test_replay_recorded_main_queue_history_with_router():
    fixture = Path(__file__).parent / "fixtures" / "b3aac07b-model-retry.json"
    history = WorkflowHistory.from_json("w4-model-configuration-wait", fixture.read_text())
    asyncio.run(
        Replayer(
            workflows=registered_workflows(),
            plugins=[registered_graph_plugin()],
            interceptors=[ActivityQueueRouter(activity_routes())],
        ).replay_workflow(history)
    )


def _location():
    return [activity.info().task_queue, threading.current_thread().name.split("_")[0]]


@activity.defn(name="parse_uploaded_original")
def parse():
    return _location()


@activity.defn(name="xiaopai.model")
async def model():
    return activity.info().task_queue


@workflow.defn
class QueuePair:
    @workflow.run
    async def run(self):
        return await asyncio.gather(
            *(
                workflow.execute_activity(name, start_to_close_timeout=timedelta(seconds=10))
                for name in ("xiaopai.model", "parse_uploaded_original")
            )
        )


def _local(scenario):
    binary = ROOT / ".local/tools/temporal"
    address = os.environ.get("PDOS_TEMPORAL_ADDRESS")
    if not address and not binary.is_file():
        pytest.skip("Local Temporal required")

    async def exercise():
        if address:
            assert address.split(":")[0] in {"127.0.0.1", "localhost"}
            client = await Client.connect(address, namespace=os.environ["PDOS_TEMPORAL_NAMESPACE"])
            env = WorkflowEnvironment.from_client(client)
        else:
            env = await WorkflowEnvironment.start_local(dev_server_existing_path=str(binary))
        async with env:
            await scenario(env.client, f"capacity-{uuid4()}")

    asyncio.run(asyncio.wait_for(exercise(), 60))


@pytest.mark.parametrize("split", [True, False], ids=["upgrade", "drain"])
def test_already_queued_tasks_then_new_placement_and_reverse_replay(split):
    async def scenario(client, queue):
        main, model_q, bg = lane_queues(queue)
        router = ActivityQueueRouter(activity_routes(queue))
        # A workflow-only worker commits both schedules before *any* Activity can run.
        async with Worker(
            client, task_queue=queue, workflows=[QueuePair], interceptors=[] if split else [router]
        ):
            old = await client.start_workflow(QueuePair.run, id=str(uuid4()), task_queue=queue)
            while True:
                events = (await old.fetch_history()).events
                scheduled = [
                    e.activity_task_scheduled_event_attributes
                    for e in events
                    if e.HasField("activity_task_scheduled_event_attributes")
                ]
                if len(scheduled) == 2:
                    break
                await asyncio.sleep(0.05)
            assert {e.task_queue.name for e in scheduled} == ({main} if split else {model_q, bg})

        cap = WorkerCapacity(split_queues=split)
        metrics = WorkerMetrics(
            slots=cap.total_slots, queue_slots=dict(zip(lane_queues(queue), cap.slots, strict=True))
        )
        group = build_worker_fleet(
            client,
            task_queue=queue,
            workflows=[QueuePair],
            activities=[parse, model],
            plugins=[],
            capacity=cap,
            interceptors=[ActivityMetrics(metrics)],
        )
        try:
            assert (
                tuple(w.config()["max_concurrent_activities"] for w in group.workers) == cap.slots
            )
            async with group:
                first = await old.result()
                new = await client.start_workflow(QueuePair.run, id=str(uuid4()), task_queue=queue)
                second = await new.result()
                shared = [main, [main, "pdos-short"]]
                routed = [model_q, [bg, "pdos-bg"]]
                assert (first, second) == ((shared, routed) if split else (routed, shared))
                assert metrics.wait_count == {main: 2, model_q: 1, bg: 1}
                assert metrics.running == 0
                body = await queue_metrics(client, lane_queues(queue))
                for q in lane_queues(queue):
                    field = f'pdos_worker_queue_backlog_count{{queue="{q}"}} '
                    assert field in body and field + "NaN" not in body
            for handle, replay_split in ((old, split), (new, not split)):
                await Replayer(
                    workflows=[QueuePair], interceptors=[router] if replay_split else []
                ).replay_workflow(await handle.fetch_history())
        finally:
            group.shutdown_executors(wait=True)

    _local(scenario)


@workflow.defn
class Parent:
    @workflow.run
    async def run(self, context: dict):
        work = {"execution_key": "offline", "profiles": {"test": {"next": "model"}}}
        return await workflow.execute_child_workflow(
            SubtaskGraphWork.run,
            args=[work, context, 1],
            id=child_id(context["subject_id"], work["execution_key"]),
        )


@pytest.mark.parametrize("split", [True, False], ids=["split", "rollback"])
def test_real_plugin_child_and_embedding_use_their_own_executors(monkeypatch, split):
    def node(name):
        def body(state, context, stop):
            return {"work": {**state["work"], "profiles": {}, name: _location()}}

        body.__name__ = body.__qualname__ = name
        return activity_node(body)

    monkeypatch.setattr(plugin_graph, "_activity", node)
    monkeypatch.setattr(
        embedding_plugin,
        "dependency",
        lambda _: SimpleNamespace(embed_memory=lambda _: _location()),
    )

    async def scenario(client, queue):
        main, model_q, bg = lane_queues(queue)
        group = build_worker_fleet(
            client,
            task_queue=queue,
            workflows=[Parent, SubtaskGraphWork, MemoryEpisodeVectors],
            activities=[],
            plugins=[registered_graph_plugin()],
            capacity=WorkerCapacity(split_queues=split),
        )
        try:
            async with group:
                context = {"tenant_id": str(uuid4()), "subject_id": str(uuid4())}
                child = await client.execute_workflow(
                    Parent.run,
                    context,
                    id=workflow_id(context["tenant_id"], context["subject_id"]),
                    task_queue=queue,
                )
                short = [main, "pdos-short"]
                assert child["model"] == ([model_q, "pdos-model"] if split else short)
                assert child["settle"] == short
                result = await client.execute_workflow(
                    MemoryEpisodeVectors.run, {}, id=str(uuid4()), task_queue=queue
                )
                assert result == ([bg, "pdos-bg"] if split else short)
        finally:
            group.shutdown_executors(wait=True)

    _local(scenario)


@pytest.mark.parametrize("fatal", [False, True], ids=["graceful", "startup_failure"])
def test_group_stops_every_poller_and_propagates_failure(fatal):
    async def scenario():
        release, intake = asyncio.Event(), asyncio.Event()

        class Poller:
            def __init__(self, fail=False):
                self.fail = fail
                self.started, self.stopping = asyncio.Event(), asyncio.Event()

            async def run(self):
                self.started.set()
                if self.fail:
                    raise RuntimeError("validation failed")
                await self.stopping.wait()
                await release.wait()

            async def shutdown(self):
                assert not self.fail  # SDK shutdown could hang forever after failed validation.
                self.stopping.set()
                await release.wait()

        async def stop_intake():
            intake.set()

        workers = [Poller(), Poller(fatal), Poller()]
        group = WorkerGroup(workers, [])
        shutdown = GracefulShutdown(timedelta(seconds=5))
        serving = asyncio.create_task(serve(group, shutdown, stop_intake=stop_intake))
        await asyncio.gather(*(w.started.wait() for w in workers))
        if not fatal:
            shutdown.request("test")
            await intake.wait()
        await asyncio.gather(*(w.stopping.wait() for w in workers if not w.fail))
        assert not serving.done()
        release.set()
        if fatal:
            with pytest.raises(RuntimeError, match="validation failed"):
                await serving
        else:
            assert await serving
        assert intake.is_set()

    asyncio.run(asyncio.wait_for(scenario(), 10))


def test_probe_and_scrape_keep_each_queue_separate(monkeypatch):
    from temporalio.api.workflowservice.v1 import DescribeTaskQueueResponse

    main, model_q, bg = lane_queues()

    async def describe(request, *, timeout):
        queue = request.task_queue.name
        if queue == bg:
            raise TimeoutError()
        response = DescribeTaskQueueResponse()
        for kind in request.task_queue_types:
            row = response.versions_info[""].types_info[kind]
            if queue == main:
                row.pollers.add()
            row.stats.approximate_backlog_count = 120 if queue == model_q else 0
            row.stats.approximate_backlog_age.seconds = 350 if queue == model_q else 0
        return response

    client = SimpleNamespace(
        namespace="offline", workflow_service=SimpleNamespace(describe_task_queue=describe)
    )

    async def connect(*args, **kwargs):
        return client

    monkeypatch.setattr(Client, "connect", connect)
    config = probe.load_config(ROOT / "config/ops/monitoring.pilot.example.json")
    queues = config["targets"]["temporal_task_queue"]
    rows = asyncio.run(probe.temporal_queue("offline", "offline", queues))
    assert rows == asyncio.run(probe.temporal_queue("offline", "offline", main))
    assert set(rows) == {f"{main}:workflow", *(f"{q}:activity" for q in queues)}
    alerts, _ = probe.evaluate(probe.Signals(temporal=rows), {}, config["thresholds"])
    assert {a.key for a in alerts} == {
        f"backlog:pollers:{model_q}:activity",
        f"backlog:temporal_age:{model_q}:activity",
        f"backlog:temporal_count:{model_q}:activity",
        f"probe:temporal:{bg}:activity",
    }
    text = asyncio.run(queue_metrics(client, queues))
    assert f'pdos_worker_queue_backlog_age_seconds{{queue="{model_q}"}} 350.0' in text
    assert f'pdos_worker_queue_backlog_count{{queue="{bg}"}} NaN' in text


def test_composition_sessions_are_bounded_and_release_on_failure(setup, monkeypatch):
    from pdos_next.errors import DomainError
    from tests.agent.kernel.test_transactions import run

    store, scope = run(setup)
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(setup.engine, "_pdos_composition_slots", slots, raising=False)
    monkeypatch.setattr(setup.engine.pool, "timeout", lambda: 0.01)
    with pytest.raises(DomainError) as raised:
        with store.composition_lock(scope, "outer"):
            with store.composition_lock(scope, "inner"):
                pytest.fail("must not open another independent session")
    assert raised.value.reason == "DATABASE_BUSY"
    with store.composition_lock(scope, "outer"):
        assert not slots.acquire(blocking=False)


def test_probe_alerts_on_queue_wait_between_scrapes_only(monkeypatch):
    queues = lane_queues()
    slots = dict(zip(queues, (4, 8, 2), strict=True))
    metrics = WorkerMetrics(slots=14, queue_slots=slots)
    config = probe.load_config(ROOT / "config/ops/monitoring.example.json")
    config["targets"] = {"worker_metrics_url": "offline"}

    def sample(state):
        body = metrics.render(database_up=1, stopping=False)
        monkeypatch.setattr(probe, "http_ok", lambda *args, **kwargs: (True, body))
        signals = probe.collect(config, {"PDOS_METRICS_TOKEN": "x" * 40})
        return probe.evaluate(signals, state, config["thresholds"])

    alerts, state = sample({})
    assert not alerts
    for queue, wait in zip(queues, (0, 1.25, 5), strict=True):
        metrics.begin(queue, wait)
        metrics.end("completed", 0.05, queue)
    alerts, state = sample(state)
    assert [a.key for a in alerts] == [f"backlog:temporal_wait:{queues[2]}:activity"]
    assert not sample(state)[0]
    metrics = WorkerMetrics(slots=14, queue_slots=slots)
    assert not sample(state)[0]
