"""Unversioned queue statistics shared by the probe and the Worker scrape."""

import asyncio
from datetime import timedelta

from temporalio.api.enums.v1 import DescribeTaskQueueMode, TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest

WORKFLOW = TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW
ACTIVITY = TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY


async def describe_queues(client, queues, *, workflows=True) -> dict:
    """Only the main queue has workflows. Keep partial results on RPC errors."""

    async def describe(queue, kinds):
        request = DescribeTaskQueueRequest(
            namespace=client.namespace,
            task_queue=TaskQueue(name=queue),
            api_mode=DescribeTaskQueueMode.DESCRIBE_TASK_QUEUE_MODE_ENHANCED,
            task_queue_types=kinds,
            report_pollers=True,
            report_stats=True,
        )
        request.versions.unversioned = True
        try:
            response = await client.workflow_service.describe_task_queue(
                request, timeout=timedelta(seconds=2)
            )
        except Exception as error:
            return {f"{queue}:{label}": {"error": type(error).__name__} for label in kinds.values()}
        version = response.versions_info.get("")
        rows = {}
        for kind, label in kinds.items():
            key = f"{queue}:{label}"
            info = version.types_info.get(kind) if version else None
            if info is None:
                rows[key] = {"error": "missing_queue_info"}
                continue
            row = rows[key] = {"pollers": len(info.pollers)}
            if info.HasField("stats"):
                row["backlog_count"] = int(info.stats.approximate_backlog_count)
                age = info.stats.approximate_backlog_age
                row["backlog_age_seconds"] = age.ToTimedelta().total_seconds()
            else:
                row["error"] = "missing_stats"
        return rows

    both = {WORKFLOW: "workflow", ACTIVITY: "activity"}
    results = await asyncio.gather(
        *(
            describe(q, both if workflows and i == 0 else {ACTIVITY: "activity"})
            for i, q in enumerate(queues)
        )
    )
    return {key: row for result in results for key, row in result.items()}
