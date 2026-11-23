"""Release suspended graph iterators on their workflow loop when a worker stops."""

import asyncio

from temporalio.bridge.proto.workflow_activation import WorkflowActivation
from temporalio.worker import Worker


class GraphWorker(Worker):
    _eviction: asyncio.Task[None] | None = None

    async def run(self) -> None:
        try:
            await super().run()
        finally:
            if self.is_shutdown:
                await self._wait_for_eviction()

    async def shutdown(self) -> None:
        await super().shutdown()
        # The SDK's async context manager cancels run() when shutdown() returns.
        await self._wait_for_eviction()

    async def _wait_for_eviction(self) -> None:
        if self._eviction is None:
            self._eviction = asyncio.create_task(self._evict_idle_workflows())
        await asyncio.shield(self._eviction)

    async def _evict_idle_workflows(self) -> None:
        # SDK 1.34 drains its pollers and completes pending evictions on shutdown,
        # but leaves idle sticky instances cached. Only inspect that cache after
        # shutdown. RemoveFromCache drains tasks on their own workflow loop.
        if self._workflow_worker is None:
            return
        loop = asyncio.get_running_loop()
        cached = self._workflow_worker._running_workflows
        for run_id, instance in list(cached.items()):
            if instance.deadlocked_activation_task is not None:
                await asyncio.gather(instance.deadlocked_activation_task, return_exceptions=True)
            activation = WorkflowActivation(run_id=run_id)
            activation.jobs.add().remove_from_cache.message = "Worker shutdown"
            completion = await loop.run_in_executor(None, instance.activate, activation)
            if completion.HasField("failed"):
                raise RuntimeError("Workflow cache eviction failed during worker shutdown")
            # The bridge has stopped. The eviction is local and its completion
            # must never be sent to the server as a workflow command.
            del cached[run_id]
