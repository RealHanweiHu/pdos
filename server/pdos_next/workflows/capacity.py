"""P288 S5: route Activities at schedule time, leaving workflows on the main queue.

Only the main Worker loads the LangGraph plugin. The other Workers register a
subset of the very same Activities. Never drop a poller on rollback: previously
scheduled attempts (including retries) can wait indefinitely on their old queue.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

from temporalio import activity
from temporalio.worker import (
    Interceptor,
    StartActivityInput,
    WorkflowInboundInterceptor,
    WorkflowInterceptorClassInput,
    WorkflowOutboundInterceptor,
)

from pdos_next.workflows.graph_nodes import LaneExecutor
from pdos_next.workflows.graph_worker import GraphWorker

DEFAULT_MAIN_QUEUE = "pdos-next-domain-v1"
DEFAULT_MODEL_QUEUE = "pdos-next-model-v1"
DEFAULT_BACKGROUND_QUEUE = "pdos-next-background-v1"

MODEL_ACTIVITIES: frozenset[str] = frozenset(
    {
        "xiaopai.model",
        "xiaopai-subtask.model",
    }
)

BACKGROUND_ACTIVITIES: frozenset[str] = frozenset(
    {
        "parse_uploaded_original",
        "queue_original_security",
        "scan_original_request",
        "advance_original_lifecycle",
        "reconcile_upload_terminal",
        "rescan_expired_originals",
        "project_enterprise_source",
        "plan_enterprise_embeddings",
        "embed_enterprise_batch",
        "embed_memory_episodes",
        "plan_enterprise_rebuild",
        "rebuild_enterprise_batch",
        "index_memory_episode",
        "memory_fanout_handle",
        "memory_daily_task",
        "purge_memory_retention",
        "automation_rule_tick",
        "deliver_dingtalk_completion",
        "cancel_dingtalk_native_execution",
        "deliver_dingtalk_summary",
        "deliver_discussion_agent_reply",
        "enterprise-embedding.project",
        "memory-embedding.project",
    }
)


def _bounded_int(environ: Mapping[str, str], name: str, default: int, *, upper: int) -> int:
    raw = environ.get(name, str(default))
    digits = raw.lstrip("0")
    value = int(digits) if digits.isascii() and digits.isdigit() and len(digits) <= 2 else 0
    if not 1 <= value <= upper:
        raise RuntimeError(f"{name} must be a whole number from 1 to {upper}")
    return value


@dataclass(frozen=True)
class WorkerCapacity:
    short_slots: int = 4
    model_slots: int = 8
    background_slots: int = 2
    split_queues: bool = True

    @property
    def slots(self) -> tuple[int, int, int]:
        if not self.split_queues:
            return self.short_slots, 1, 1
        return self.short_slots, self.model_slots, self.background_slots

    @property
    def total_slots(self) -> int:
        return sum(self.slots)


def worker_capacity(environ: Mapping[str, str] = os.environ) -> WorkerCapacity:
    split = environ.get("PDOS_WORKER_SPLIT_QUEUES", "1")
    if split not in {"0", "1"}:
        raise RuntimeError("PDOS_WORKER_SPLIT_QUEUES must be 0 or 1")
    return WorkerCapacity(
        short_slots=_bounded_int(environ, "PDOS_WORKER_ACTIVITY_THREADS", 4, upper=64),
        model_slots=_bounded_int(environ, "PDOS_WORKER_MODEL_SLOTS", 8, upper=32),
        background_slots=_bounded_int(environ, "PDOS_WORKER_BACKGROUND_SLOTS", 2, upper=16),
        split_queues=split == "1",
    )


def lane_queues(main_queue: str = DEFAULT_MAIN_QUEUE) -> tuple[str, str, str]:
    """Return ``(main_queue, model_queue, background_queue)`` for a base queue."""
    if main_queue == DEFAULT_MAIN_QUEUE:
        return main_queue, DEFAULT_MODEL_QUEUE, DEFAULT_BACKGROUND_QUEUE
    return main_queue, f"{main_queue}:model", f"{main_queue}:background"


def activity_routes(main_queue: str = DEFAULT_MAIN_QUEUE) -> dict[str, str]:
    _, model, background = lane_queues(main_queue)
    return {
        **dict.fromkeys(MODEL_ACTIVITIES, model),
        **dict.fromkeys(BACKGROUND_ACTIVITIES, background),
    }


class ActivityQueueRouter(Interceptor):
    """Route selected Activity types to dedicated task queues on schedule."""

    def __init__(self, routes: Mapping[str, str]):
        self._routes = dict(routes)

    def workflow_interceptor_class(
        self, input: WorkflowInterceptorClassInput
    ) -> type[WorkflowInboundInterceptor]:
        routes = self._routes

        class Outbound(WorkflowOutboundInterceptor):
            def start_activity(self, input: StartActivityInput):
                target = routes.get(input.activity)
                if target and input.task_queue is None:
                    input = replace(input, task_queue=target)
                return super().start_activity(input)

        class Inbound(WorkflowInboundInterceptor):
            def init(self, outbound: WorkflowOutboundInterceptor) -> None:
                super().init(Outbound(outbound))

        return Inbound


class WorkerGroup:
    """One stop signal, one grace window, including when a poller fails."""

    def __init__(self, workers: Iterable[GraphWorker], executors: Iterable[ThreadPoolExecutor]):
        self.workers = tuple(workers)
        self.executors = tuple(executors)
        self._stop = asyncio.Event()
        self._stopped = asyncio.Event()

    async def _run_one(self, worker: GraphWorker) -> None:
        running = asyncio.create_task(worker.run())
        stopping = asyncio.create_task(self._stop.wait())
        try:
            await asyncio.wait((running, stopping), return_when=asyncio.FIRST_COMPLETED)
            if not running.done():
                # SDK validation can fail before shutdown's completion event exists.
                # Never wait on shutdown alone in that case.
                stopping = asyncio.create_task(worker.shutdown())
                await asyncio.wait((running, stopping), return_when=asyncio.FIRST_COMPLETED)
                if stopping.done():
                    stopping.result()
            await running
        finally:
            self._stop.set()
            stopping.cancel()
            if not running.done():
                running.cancel()
            await asyncio.gather(running, stopping, return_exceptions=True)

    async def run(self) -> None:
        try:
            results = await asyncio.gather(
                *(self._run_one(w) for w in self.workers), return_exceptions=True
            )
            for result in results:
                if isinstance(result, BaseException):
                    raise result
        finally:
            self._stopped.set()

    async def shutdown(self) -> None:
        self._stop.set()
        await self._stopped.wait()

    def shutdown_executors(self, *, wait: bool) -> None:
        for executor in self.executors:
            executor.shutdown(wait=wait, cancel_futures=True)

    async def __aenter__(self) -> WorkerGroup:
        self._tasks = asyncio.TaskGroup()
        await self._tasks.__aenter__()
        self._tasks.create_task(self.run())
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self._stop.set()
        await self._tasks.__aexit__(exc_type, exc, tb)


def build_worker_fleet(
    client,
    *,
    task_queue: str,
    workflows: list,
    activities: list,
    plugins: list,
    capacity: WorkerCapacity,
    graceful_shutdown_timeout=None,
    interceptors: list | None = None,
) -> WorkerGroup:
    # Route only registered definitions. A missing definition must not send
    # work to a queue which has no poller in a partial/test registry.
    candidates = [*activities, *(a for p in plugins for a in p.activities)]
    by_name = {activity._Definition.must_from_callable(fn).name: fn for fn in candidates}
    routes = {name: q for name, q in activity_routes(task_queue).items() if name in by_name}
    queues = lane_queues(task_queue)
    workers, executors = [], []
    try:
        for queue, slots, lane in zip(
            queues, capacity.slots, ("short", "model", "bg"), strict=True
        ):
            kwargs = {}
            shared = list(interceptors or ())
            if graceful_shutdown_timeout is not None:
                kwargs["graceful_shutdown_timeout"] = graceful_shutdown_timeout
            if queue == task_queue:
                # Keep every registration here for pre-upgrade and explicit main tasks.
                kwargs.update(workflows=workflows, plugins=plugins, activities=activities)
                if capacity.split_queues:
                    shared.append(ActivityQueueRouter(routes))
            else:
                selected = [fn for name, fn in by_name.items() if routes.get(name) == queue]
                if not selected:
                    continue
                kwargs["activities"] = selected
            executor = ThreadPoolExecutor(max_workers=slots, thread_name_prefix=f"pdos-{lane}")
            executors.append(executor)
            workers.append(
                GraphWorker(
                    client,
                    task_queue=queue,
                    activity_executor=executor,
                    max_concurrent_activities=slots,
                    interceptors=[LaneExecutor(executor), *shared],
                    **kwargs,
                )
            )
    except BaseException:
        for executor in executors:
            executor.shutdown(wait=False)
        raise
    return WorkerGroup(workers, executors)
